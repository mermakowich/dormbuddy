"""Доступ к отдельному поиску и диалогу проверяется сервером, включая старые формы."""

from secrets import token_urlsafe

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from dormbuddy.main import app
from dormbuddy.models import (
    Dormitory, Match, MatchMessage, Profile, Swipe, University, User, WebSession,
)
from dormbuddy.neighbors import eligible
from dormbuddy.profiles import questionnaire
from dormbuddy.seed import seed


def post(browser, path, **fields):
    token = browser.get("/profile").context["csrf"]
    return browser.post(path, data={"csrf": token, **fields}, follow_redirects=False)


@pytest.fixture
def accounts(postgres):
    password = token_urlsafe(24)
    with Session(postgres) as db:
        seed(db, password)
        ids = {email.partition("@")[0]: user_id for email, user_id in db.execute(select(User.email, User.id))}

    def login(alias):
        browser = TestClient(app)
        result = browser.post("/login", data={
            "csrf": browser.get("/login").context["csrf"], "email": f"{alias}@example.com",
            "password": "test" if alias == "test" else password,
        }, follow_redirects=False)
        assert result.status_code == 303
        return browser

    return ids, login


def test_directory_and_explicit_consent_only(postgres, accounts):
    ids, login = accounts
    nadya, oleg, sonya, waiting, tenant = map(login, ("nadya", "oleg", "sonya", "dorm-0500", "alisa"))
    detail = f"/elsewhere/{ids['oleg']}"
    old = oleg.get("/profile").context["values"]
    assert old["lives_elsewhere"] == "yes" and old["overnights"] == "rarely"
    assert nadya.get("/profile").context["values"]["lives_elsewhere"] == "no"
    assert nadya.get("/profile").context["values"]["overnights"] == "rarely"
    assert "Олег" in nadya.get("/elsewhere").text
    assert "Соня" not in nadya.get("/elsewhere?dormitory_id=2&dorm_scope=university").text
    assert nadya.get(detail).status_code == 200
    assert nadya.get(f"/elsewhere/{ids['dorm-0004']}").status_code == 404
    assert nadya.get(f"/elsewhere/{ids['sonya']}").status_code == 404
    assert sonya.get(detail).status_code == 404
    assert sonya.get("/neighbors?q=Олег").context["candidate"].user_id == ids["oleg"]
    assert "Живу в другом месте." not in sonya.get("/neighbors?q=Олег").text
    for viewer in (waiting, tenant):
        assert viewer.get("/elsewhere?dormitory_id=1").status_code == 404
        assert viewer.get(detail).status_code == 404
    for viewer in (sonya, waiting, tenant, oleg):
        assert post(viewer, detail + "/swipe", action="like").status_code in (400, 404)
    guest = TestClient(app)
    assert guest.get("/elsewhere", follow_redirects=False).headers["location"] == "/login"
    assert guest.get(detail, follow_redirects=False).status_code == 303
    csrf = guest.get("/").context["csrf"]
    assert guest.post("/try", data={"mode": "dorm", "csrf": csrf}, follow_redirects=False).status_code == 303
    assert guest.get("/elsewhere", follow_redirects=False).status_code == 303
    assert guest.get(detail, follow_redirects=False).status_code == 303
    token = nadya.get(detail).context["csrf"]
    assert post(oleg, "/profile", **(old | {"lives_elsewhere": "no", "overnights": "never"})).status_code == 303
    assert "Олег" not in nadya.get("/elsewhere").text
    assert nadya.get(detail).status_code == 404
    assert nadya.post(detail + "/swipe", data={"csrf": token, "action": "like"}).status_code == 404
    assert post(oleg, "/profile", **old).status_code == 409
    updated = oleg.get("/profile").context["values"]
    assert updated["lives_elsewhere"] == "no" and updated["overnights"] == "never"
    assert post(oleg, "/profile", **(updated | {"lives_elsewhere": "yes", "overnights": "often"})).status_code == 303
    assert "Ночую в общежитии" in nadya.get(detail).text
    with Session(postgres) as db:
        assert not db.get(Swipe, (ids["nadya"], ids["oleg"]))


def test_mode_unpublish_and_building_change_reset_consent(postgres, accounts):
    ids, login = accounts
    oleg, nadya, waiting = map(login, ("oleg", "nadya", "dorm-0500"))
    detail = f"/elsewhere/{ids['oleg']}"
    with Session(postgres) as db:
        other = db.scalar(select(Dormitory.id).where(Dormitory.code == "G1"))
    existing = oleg.get("/profile").context["values"]
    for change in (
        {"published": "no"}, {"dormitory_id": str(other)}, {"dormitory_id": ""},
        {"mode": "rent", "budget_min": "20000", "budget_max": "30000"},
    ):
        now = oleg.get("/profile").context["values"]
        assert now["lives_elsewhere"] == "yes"
        assert post(oleg, "/profile", **(now | change)).status_code == 303
        assert oleg.get("/profile").context["values"]["lives_elsewhere"] == "no"
        assert nadya.get(detail).status_code == 404
        assert post(nadya, detail + "/swipe", action="like").status_code == 404
        assert post(oleg, "/profile", **(existing | {"lives_elsewhere": "no"})).status_code == 303
        assert nadya.get(detail).status_code == 404
        restored = oleg.get("/profile").context["values"] | {"lives_elsewhere": "yes"}
        assert post(oleg, "/profile", **restored).status_code == 303
        assert nadya.get(detail).status_code == 200
    page = waiting.get("/neighbors")
    assert page.context["candidate"].dorm_scope == "university"
    data = waiting.get("/profile").context["values"]
    assert not data["dormitory_id"]
    assert post(waiting, "/profile", **(data | {"dorm_scope": "dormitory"})).status_code == 303
    assert not waiting.get("/neighbors").context["ready"]
    assert not waiting.get("/neighbors?q=Олег").context["candidate"]
    assert post(waiting, f"/neighbors/{ids['oleg']}/swipe", action="like").status_code == 404


def test_other_university_and_direct_database_changes_rollback(postgres, accounts):
    ids, _ = accounts
    with Session(postgres) as db:
        school = db.scalar(select(University.id).where(University.name == "МГУ"))
        dorm = Dormitory(university_id=school, name="Временный корпус")
        db.add(dorm)
        db.flush()
        oleg = db.get(Profile, ids["oleg"])
        nadya = db.get(Profile, ids["nadya"])
        nadya.dorm_scope = "university"
        oleg.university_id, oleg.dormitory_id = school, dorm.id
        db.flush()
        db.refresh(oleg)
        assert not oleg.lives_elsewhere
        oleg.lives_elsewhere = True
        db.flush()
        for separate in (False, True):
            assert ids["oleg"] not in db.scalars(eligible(questionnaire(nadya), elsewhere=separate)).all()
        db.rollback()
        assert db.get(Profile, ids["oleg"]).lives_elsewhere
        assert not db.scalar(select(Dormitory.id).where(Dormitory.university_id == school))


def test_pair_chat_is_private_and_blocking_revokes_consent(postgres, accounts):
    ids, login = accounts
    nadya, oleg, third = map(login, ("nadya", "oleg", "dorm-0004"))
    propose = f"/elsewhere/{ids['oleg']}/swipe"
    assert post(nadya, propose, action="skip").status_code == 400
    assert post(nadya, propose, action="like").headers["location"] == "/elsewhere"
    assert not nadya.get("/matches").context["matches"]
    assert nadya.get(f"/elsewhere/{ids['oleg']}").status_code == 404
    assert post(oleg, f"/neighbors/{ids['nadya']}/swipe", action="like").status_code == 303
    pair = nadya.get("/matches").context["matches"][0][0]
    chat = f"/matches/{pair}/chat"
    assert post(oleg, chat, body=" ").status_code == 422
    assert post(oleg, chat, body="я" * 1001).status_code == 422
    body = "Давай обсудим <выбор> комнаты"
    assert post(nadya, chat, body=body, sender_id=ids["oleg"]).status_code == 303
    response = oleg.get(chat)
    assert response.context["messages"][0].sender_id == ids["nadya"]
    assert "&lt;выбор&gt;" in response.text and "<выбор>" not in response.text
    assert third.get(chat).status_code == post(third, chat, body="Чужой текст").status_code == 404
    assert post(oleg, f"/neighbors/{ids['dorm-0004']}/swipe", action="like").status_code == 303
    assert post(third, f"/neighbors/{ids['oleg']}/swipe", action="like").status_code == 303
    other = third.get("/matches").context["matches"][0][0]
    assert not oleg.get(f"/matches/{other}/chat").context["messages"]
    with Session(postgres) as db:
        assert db.scalar(select(MatchMessage.body)) == body
        with pytest.raises(IntegrityError) as rejected, db.begin_nested():
            db.add(MatchMessage(match_id=pair, sender_id=ids["dorm-0004"], body="Чужой текст"))
            db.flush()
        assert rejected.value.orig.diag.constraint_name == "sender_membership"
        db.execute(update(User).where(User.id == ids["oleg"]).values(blocked=True))
        db.commit()
        assert not db.get(Profile, ids["oleg"]).lives_elsewhere
        assert not db.scalar(select(WebSession).where(WebSession.user_id == ids["oleg"]))
    assert oleg.get(chat, follow_redirects=False).status_code == 303
    assert nadya.get(chat).status_code == post(nadya, chat, body="Новое").status_code == 404
    assert nadya.get(f"/matches/{pair}/housing").status_code == 404
    assert not nadya.get("/matches").context["matches"]
    assert post(nadya, f"/neighbors/{ids['oleg']}/swipe", action="like").status_code == 404
    with Session(postgres) as db:
        db.execute(update(User).where(User.id == ids["oleg"]).values(blocked=False))
        db.commit()
    assert nadya.get(chat).context["messages"][0].body == body
    assert nadya.get(f"/elsewhere/{ids['oleg']}").status_code == 404
    assert login("oleg").get("/profile").context["values"]["lives_elsewhere"] == "no"


def test_first_match_and_common_home(postgres, accounts):
    ids, login = accounts
    actor, other, outsider = map(login, ("test", "mila", "vera"))
    assert actor.get("/neighbors").context["candidate"].user_id == ids["mila"]
    action = f"/neighbors/{ids['mila']}/swipe"
    response = actor.post(action, headers={"Accept": "application/json"}, data={
        "csrf": actor.get("/neighbors").context["csrf"], "action": "like",
    })
    assert response.json() == {"target_id": ids["mila"], "matched": True, "next_url": "/neighbors?matched=1"}
    with Session(postgres) as db:
        match_id = db.scalars(select(Match.id)).one()
    path = f"/matches/{match_id}/housing"
    assert outsider.get(path).status_code == 404
    assert not actor.get(path).context["listings"]
    listing = other.get("/housing/favorites").context["listings"][0]
    for action, count in (("add", 1), ("remove", 0)):
        assert post(actor, f"/housing/{listing.id}/favorite", action=action).status_code == 303
        assert len(actor.get(path).context["listings"]) == len(other.get(path).context["listings"]) == count


def test_query_count_is_independent_of_cohort_size(postgres, accounts):
    _, login = accounts
    tenant, resident, applicant = map(login, ("alisa", "nadya", "dorm-0500"))
    calls = []

    @event.listens_for(postgres, "before_cursor_execute")
    def count(conn, cursor, statement, params, context, many):
        calls.append(statement)

    for client in (tenant, resident, applicant):
        calls.clear()
        assert client.get("/neighbors").context["candidate"]
        assert len(calls) == 4  # Сеанс, учётная запись, анкета, лучшая карточка.
    calls.clear()
    assert len(resident.get("/elsewhere").context["candidates"]) >= 2
    assert len(calls) == 4
