"""Проверки через HTTP с независимыми сессиями и чтением результата из PostgreSQL."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from secrets import token_urlsafe
from threading import Barrier, Event
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from dormbuddy import buddy, llm
from dormbuddy.config import get_settings
from dormbuddy.main import app
from dormbuddy.models import (
    BuddyConversation, BuddyMessage, Favorite, HousingListing, Match, Preferences, Profile, Swipe, User,
)
from dormbuddy.seed import seed


def csrf(client, path):
    page = client.get(path)
    assert page.status_code == 200
    return re.search(r'name="csrf" value="([^"]+)"', page.text)[1]


def post(client, path, token, **fields):
    return client.post(path, data={"csrf": token, **fields}, follow_redirects=False)


def together(*operations):
    """Каждая операция использует свой клиент. Фиксировать победителя гонки заранее нельзя."""
    start = Barrier(len(operations))

    def run(operation):
        start.wait(timeout=10)
        return operation()

    with ThreadPoolExecutor(max_workers=len(operations)) as pool:
        futures = [pool.submit(run, operation) for operation in operations]
        return [future.result(timeout=15) for future in futures]


@pytest.fixture
def accounts(postgres):
    password = token_urlsafe(16)
    with Session(postgres) as db:
        seed(db, password)
        ids = dict(db.execute(select(User.email, User.id)).all())

    def login(name):
        client = TestClient(app)
        email = f"{name}@example.com"
        response = post(client, "/login", csrf(client, "/login"), email=email, password=password)
        assert response.status_code == 303
        return client, csrf(client, "/profile"), ids[email]

    return login


def test_parallel_registration_creates_one_complete_account(postgres):
    with Session(postgres) as session:
        seed(session, token_urlsafe(24))
    first, second = TestClient(app), TestClient(app)
    one, two = csrf(first, "/register"), csrf(second, "/register")
    password = token_urlsafe(16)
    results = together(
        lambda: post(first, "/register", one, email="student@example.com", password=password),
        lambda: post(second, "/register", two, email="STUDENT@EXAMPLE.COM", password=password),
    )
    assert sorted(result.status_code for result in results) == [303, 422]
    assert sorted(
        client.get("/profile", follow_redirects=False).status_code for client in (first, second)
    ) == [200, 303]
    with Session(postgres) as db:
        user, = db.scalars(select(User).where(~User.is_seed)).all()
        profile, = db.scalars(select(Profile).join(User).where(~User.is_seed)).all()
        preferences, = db.scalars(select(Preferences).where(Preferences.user_id == user.id)).all()
        assert user.email == "student@example.com"
        assert user.id == profile.user_id == preferences.user_id


def test_profile_limits_are_atomic_and_old_forms_expire(postgres, accounts):
    alice, token, alice_id = accounts("alisa")
    boris, other_token, boris_id = accounts("boris")
    profile = {
        "display_name": "Ш" * 80, "mode": "rent", "budget_min": "1", "budget_max": "1000000",
        "district": "Р" * 80, "interests": "И" * 240, "cleaning": "1", "noise": "5",
        "user_id": boris_id,
    }
    assert post(alice, "/profile", other_token, **profile).status_code == 403
    assert post(alice, "/profile", token, **profile).status_code == 303
    for field, invalid in (
        ("display_name", " "), ("display_name", "Я" * 81), ("district", "Д" * 81),
        ("interests", "А" * 241), ("budget_min", "0"), ("budget_max", "1000001"),
        ("budget_min", "2.5"), ("budget_min", ""), ("smokes", "maybe"),
        ("cleaning", "0"), ("noise", "6"), ("sleep", "night"), ("move_stage", "other"),
    ):
        changes = profile | {"display_name": "Черновик", "noise": "2", field: invalid}
        response = post(alice, "/profile", token, **changes)
        assert response.status_code == 422, field
        assert f'id="{field}-error"' in response.text
    # Значения на границах сохранены, ошибочные формы не изменили даже корректные поля.
    with Session(postgres) as db:
        me = db.get(Profile, alice_id)
        assert (me.display_name, me.district, me.interests) == ("Ш" * 80, "Р" * 80, "И" * 240)
        assert (me.budget_min, me.budget_max) == (1, 1_000_000)
        assert (me.preferences.cleaning, me.preferences.noise) == (1, 5)
        assert me.smokes is None
        assert db.get(Profile, boris_id).display_name == "Борис"
    assert "Заполни условия подбора" in alice.get("/neighbors").text
    assert post(boris, f"/neighbors/{alice_id}/swipe", other_token, action="like").status_code == 404
    assert post(alice, "/logout", token).status_code == 303
    assert alice.get("/profile", follow_redirects=False).headers["location"] == "/login"
    assert post(alice, "/profile", token, **profile).headers["location"] == "/login"
    assert post(boris, "/profile", token, **profile).status_code == 403
    with Session(postgres) as db:
        assert db.get(Swipe, (boris_id, alice_id)) is None
        assert db.get(Profile, boris_id).display_name == "Борис"


def test_invalid_urls_and_outdated_recommendation_have_no_side_effects(postgres, accounts):
    alice, a, alice_id = accounts("alisa")
    boris, b, boris_id = accounts("boris")
    for path in ("/housing/0", "/housing/abc", "/matches/2147483648/housing"):
        page = alice.get(path)
        assert page.status_code == 422 and "text/html" in page.headers["content-type"]
        assert "Проверь адрес" in page.text
    for path, action in (("/neighbors/0/swipe", "like"), ("/housing/abc/favorite", "add")):
        page = post(alice, path, a, action=action)
        assert page.status_code == 422 and "text/html" in page.headers["content-type"]
        assert "Проверь адрес" in page.text
    path = f"/neighbors/{boris_id}/swipe"
    assert path in alice.get("/neighbors?q=Борис").text
    # Борис изменил условия, пока у Алисы ещё открыта старая карточка.
    changed = post(
        boris, "/profile", b, display_name="Борис", mode="rent", budget_min="32001",
        budget_max="33000", smokes="no", allows_smoking="no", has_pet="no", allows_pets="yes",
    )
    assert changed.status_code == 303
    assert post(alice, path, a, action="like").status_code == 404
    assert path not in alice.get("/neighbors?q=Борис").text
    with Session(postgres) as db:
        assert db.get(Swipe, (alice_id, boris_id)) is None
        assert db.scalar(select(Match)) is None


@pytest.mark.parametrize(("first", "second"), [("skip", "like"), ("like", "skip")])
def test_first_swipe_survives_opposite_action_and_replay(postgres, accounts, first, second):
    alice, a, alice_id = accounts("alisa")
    boris, b, boris_id = accounts("boris")
    path = f"/neighbors/{boris_id}/swipe"
    assert post(alice, path, a, action="other").status_code == 400
    for action in (first, second):
        assert post(alice, path, a, action=action).status_code == 303
    with Session(postgres) as db:
        assert db.get(Swipe, (alice_id, boris_id)).action == first
        assert db.scalar(select(Match)) is None
    reverse = post(boris, f"/neighbors/{alice_id}/swipe", b, action="like")
    assert reverse.status_code == 303
    assert ("matched=1" in reverse.headers["location"]) == (first == "like")
    assert post(alice, path, a, action=second).status_code == 303
    with Session(postgres) as db:
        assert set(db.execute(select(Swipe.actor_id, Swipe.target_id, Swipe.action).where(
            Swipe.actor_id.in_((alice_id, boris_id))
        ))) == {
            (alice_id, boris_id, first), (boris_id, alice_id, "like"),
        }
        pairs = db.execute(select(Match.first_id, Match.second_id)).all()
        assert pairs == ([tuple(sorted((alice_id, boris_id)))] if first == "like" else [])


def test_two_tabs_and_reciprocal_like_are_consistent(postgres, accounts):
    tab1, t1, alice_id = accounts("alisa")
    tab2, t2, _ = accounts("alisa")
    boris, b, boris_id = accounts("boris")
    path = f"/neighbors/{boris_id}/swipe"
    results = together(
        lambda: post(tab1, path, t1, action="like"),
        lambda: post(tab2, path, t2, action="skip"),
        lambda: post(boris, f"/neighbors/{alice_id}/swipe", b, action="like"),
    )
    assert all(result.status_code == 303 for result in results)
    with Session(postgres) as db:
        decision = db.get(Swipe, (alice_id, boris_id)).action
        assert decision in ("like", "skip")
        assert db.get(Swipe, (boris_id, alice_id)).action == "like"
        assert len(db.scalars(select(Swipe)).all()) == 3
        pairs = db.scalars(select(Match)).all()
        assert len(pairs) == int(decision == "like")
    assert ("Общее жильё" in tab1.get("/matches").text) == (decision == "like")
    assert "Борис" not in tab2.get("/neighbors").text


def test_common_housing_tracks_both_accounts_without_exposing_private_lists(postgres, accounts):
    alice, a, alice_id = accounts("alisa")
    boris, b, boris_id = accounts("boris")
    mila, m, mila_id = accounts("mila")
    other_mila, other_m, _ = accounts("mila")
    with Session(postgres) as db:
        listings = dict(db.execute(select(HousingListing.slug, HousingListing.id)).all())
    room = listings["academ-apartment"]
    sokol = listings["sokol-apartment"]
    assert post(mila, f"/housing/{sokol}/favorite", m, action="remove").status_code == 303
    path = f"/housing/{room}/favorite"
    assert post(mila, path, m, action="save").status_code == 400
    assert post(mila, "/housing/2147483647/favorite", m, action="add").status_code == 404

    # У Милы нет избранного. Алиса и Борис уже сохранили одно и то же объявление.
    for client, token, target in ((alice, a, boris_id), (alice, a, mila_id)):
        assert post(client, f"/neighbors/{target}/swipe", token, action="like").status_code == 303
    assert "Общее жильё" not in alice.get("/matches").text
    for client, token in ((boris, b), (mila, m)):
        assert post(client, f"/neighbors/{alice_id}/swipe", token, action="like").status_code == 303
    with Session(postgres) as db:
        pairs = {
            frozenset((pair.first_id, pair.second_id)): f"/matches/{pair.id}/housing"
            for pair in db.scalars(select(Match))
        }
    first = pairs[frozenset((alice_id, boris_id))]
    second = pairs[frozenset((alice_id, mila_id))]
    assert "Общих вариантов пока нет" in mila.get(second).text
    assert first not in mila.get("/matches").text and second not in boris.get("/matches").text
    assert mila.get(first).status_code == boris.get(second).status_code == 404
    assert TestClient(app).get(first, follow_redirects=False).headers["location"] == "/login"

    for action in ("add", "remove"):
        responses = together(
            lambda: post(mila, path, m, action=action, user_id=alice_id),
            lambda: post(other_mila, path, other_m, action=action, user_id=boris_id),
        )
        assert all(result.status_code == 303 for result in responses)
        with Session(postgres) as db:
            owners = db.scalars(select(Favorite.user_id).where(Favorite.listing_id == room)).all()
            assert sorted(owners) == sorted([alice_id, mila_id] if action == "add" else [alice_id])
        for viewer in (alice, mila):
            page = viewer.get(second)
            assert page.status_code == 200 and "Двухкомнатная у Сокола" not in page.text
            assert ("Квартира на Академической" in page.text) == (action == "add")
            assert (not page.context["listings"]) == (action == "remove")
        for viewer in (alice, boris):
            page = viewer.get(first)
            assert page.status_code == 200 and len(page.context["listings"]) == 1
            assert "Двухкомнатная у Сокола" in page.text and "Квартира на Академической" not in page.text


def test_filters_use_exact_share_and_literal_location(postgres, accounts):
    client, token, _ = accounts("vera")
    with Session(postgres) as db:
        listing = HousingListing(
            slug="qa-share", title="Три жильца", district="Район_1", metro="Тестовая", kind="apartment",
            total_rent=100_001, occupants=3, extras=6_000, description="Учебный пример",
            allows_pets=True, allows_smoking=False,
        )
        db.add(listing)
        db.commit()
        path = f"/housing/{listing.id}/favorite"
    # Доля 33 333,666… находится строго между соседними целыми значениями.
    for bounds in ("minimum=33334", "maximum=33333"):
        assert "Три жильца" not in client.get(f"/housing?{bounds}").text
    query = "location=_&minimum=33333&maximum=33334"
    page = client.get(f"/housing?{query}")
    assert page.status_code == 200 and len(page.context["listings"]) == 1
    assert "Три жильца" in page.text and "33 333,67 ₽" in page.text
    assert "Варианты не найдены" in client.get("/housing?location=%25").text
    for value in ("minimum=0", "maximum=1000001", "pets=other", "kind=hostel", "location=%00"):
        assert client.get(f"/housing?{value}").status_code == 422
    saved = post(client, f"{path}?{query}&unknown=value", token, source="feed", action="add")
    assert saved.status_code == 303
    assert dict(httpx.URL(saved.headers["location"]).params) == dict(httpx.QueryParams(query))
    assert "Три жильца" in client.get("/housing/favorites").text


def mock_provider(monkeypatch, handler):
    settings = get_settings().model_copy(update={
        "buddy_api_key": SecretStr("qa-only"), "buddy_base_url": "http://127.0.0.1",
        "buddy_timeout": 15,
    })
    monkeypatch.setattr(buddy, "get_settings", lambda: settings)
    original = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kw: original(transport=transport, **kw))


def test_buddy_multiline_limit_and_recovery_from_invalid_provider_text(postgres, accounts, monkeypatch):
    client, token, _ = accounts("mila")
    # JSON корректен по структуре, но NUL и одиночный суррогат нельзя записать в PostgreSQL.
    replies = iter(["текст\0", "текст\ud800", "Список готов"])

    def provider(request):
        body = json.dumps({"choices": [{"message": {"content": next(replies)}}]})
        return httpx.Response(200, content=body)

    mock_provider(monkeypatch, provider)
    question = "А" * 599 + "\n" + "Б" * 600
    form = {"request_id": str(uuid4())}
    assert post(client, "/buddy", token, request_id="нет", question="План").status_code == 400
    for invalid in ("   ", question + "В"):
        assert post(client, "/buddy", token, **form, question=invalid).status_code == 422
    with Session(postgres) as db:
        assert db.scalar(select(BuddyMessage)) is None
    # Браузер кодирует один перенос строки в textarea двумя символами формы.
    for attempt in (1, 2, 3):
        data = {"question": question.replace("\n", "\r\n")} if attempt == 1 else {"retry": "1"}
        assert post(client, "/buddy", token, **form, **data).status_code == 303
        with Session(postgres) as db:
            message, = db.scalars(select(BuddyMessage)).all()
            assert message.question == question and message.attempt == attempt
            if attempt < 3:
                assert message.status == "failed" and message.answer is None
                assert "Повторить вопрос" in client.get("/buddy").text
            else:
                assert message.status == "answered" and message.answer == "Список готов"
    assert "Список готов" in client.get("/buddy").text


def test_buddy_slow_request_replay_and_account_isolation(postgres, accounts, monkeypatch):
    alice, a, alice_id = accounts("alisa")
    second, a2, _ = accounts("alisa")
    boris, b, boris_id = accounts("boris")
    started, release = Event(), Event()
    received = []

    def provider(request):
        messages = json.loads(request.content)["messages"]
        received.append(messages)
        if len(received) == 1:
            started.set()
            assert release.wait(timeout=10)
            raise httpx.ConnectError("Имитация обрыва соединения", request=request)
        answer = "Ответ на " + messages[-1]["content"]
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

    mock_provider(monkeypatch, provider)
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(post, alice, "/buddy", a, request_id=key, question="План Алисы")
        try:
            assert started.wait(timeout=10)
            repeat = post(second, "/buddy", a2, request_id=key, question="Дубликат")
            assert repeat.status_code == 303
            busy = post(second, "/buddy", a2, request_id=str(uuid4()), question="Мой черновик")
            assert busy.status_code == 422 and "Мой черновик" in busy.text
            assert "Buddy ещё отвечает" in busy.text
            assert second.get("/neighbors").status_code == second.get("/housing").status_code == 200
            assert post(boris, "/buddy", b, request_id=key, retry="1").status_code == 404
            # Одинаковый UUID может встречаться в разных диалогах.
            assert post(boris, "/buddy", b, request_id=key, question="План Бориса").status_code == 303
            assert "План Алисы" not in boris.get("/buddy").text
            assert len(received) == 2 and "План Алисы" not in str(received[1])
        finally:
            release.set()
        assert pending.result(timeout=10).status_code == 303
    assert "Повторить вопрос" in alice.get("/buddy").text
    assert post(second, "/buddy", a2, request_id=key, retry="1").status_code == 303
    assert len(received) == 3 and "План Бориса" not in str(received[2])
    assert "План Бориса" not in second.get("/buddy").text
    with Session(postgres) as db:
        rows = db.execute(select(
            BuddyConversation.user_id, BuddyMessage.question, BuddyMessage.answer,
            BuddyMessage.status, BuddyMessage.attempt,
        ).join(BuddyMessage)).all()
        assert len(rows) == 2 and set(rows) == {
            (alice_id, "План Алисы", "Ответ на План Алисы", "answered", 2),
            (boris_id, "План Бориса", "Ответ на План Бориса", "answered", 1),
        }
