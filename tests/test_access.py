"""Браузерные сеансы администратора, участника и гостя не взаимозаменяемы."""

from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from dormbuddy.config import Settings
from dormbuddy.main import app
from dormbuddy.models import (
    Admin, AdminAudit, Dormitory, Favorite, HousingListing, Match, MatchMessage, Profile, Swipe, User, WebSession,
)
from dormbuddy.seed import seed


@pytest.fixture
def portal(postgres):
    password = token_urlsafe(27)
    with Session(postgres) as db:
        seed(db, password)
        ids = {e.split("@")[0]: uid for e, uid in db.execute(select(User.email, User.id))}
    return postgres, password, ids


def send(client, path, csrf, **fields):
    return client.post(path, data={"csrf": csrf, **fields}, follow_redirects=False)


def login(name, pwd=None):
    client = TestClient(app)
    before = client.get("/login").context["csrf"]
    r = send(client, "/login", before, email=name if not pwd else f"{name}@example.com", password=pwd or name)
    assert r.status_code == 303
    assert r.headers["location"] == ("/admin" if name == "admin" else "/neighbors")
    after = client.get(r.headers["location"]).context["csrf"]
    assert before != after
    return client, after


def start_guest(mode="rent"):
    c = TestClient(app)
    result = send(c, "/try", c.get("/").context["csrf"], mode=mode)
    assert result.status_code == 303 and result.headers["location"] == "/try"
    return c, c.get("/try").context["csrf"]


def test_separate_subjects_forged_ids_and_csrf(portal):
    pg, password, ids = portal
    guests = start_guest()
    member = login("test")
    alice = login("alisa", password)
    admin, token = login("admin")
    with Session(pg) as db:
        assert db.scalar(select(Admin.id)) == ids["alisa"]
    for c, t in (guests, member, alice):
        for path in ("/admin", "/admin/users", "/admin/users/1", "/admin/housing/new", "/admin/dorms",
                     "/admin/housing/1", "/admin/audit", "/admin/activity"):
            assert c.get(path, follow_redirects=False).status_code == 403
        for path in ("/admin/users/1", "/admin/housing/new", "/admin/housing/1", "/admin/housing/1/publication",
                     "/admin/dorms/1"):
            assert send(c, path, t, action="suspend", admin_id=1, confirm="yes", reason="Проба").status_code == 403
        assert send(c, "/admin/users/1", token, action="suspend", confirm="yes", reason="Проба").status_code == 403
    assert admin.get("/profile", follow_redirects=False).status_code == 303
    assert admin.get("/matches/1/chat", follow_redirects=False).status_code == 303
    for csrf, status in (("bad", 403), (token, 422)):
        assert send(admin, "/admin/users/1", csrf, action="suspend", reason="Проба").status_code == status
    assert send(admin, "/admin/users/2", token, action="grant", confirm="yes", reason="Проба").status_code == 400
    assert send(admin, "/admin/users/9999", token, action="suspend", confirm="yes", reason="Проба").status_code == 404
    assert send(admin, "/admin/users/2", token, action="suspend", confirm="yes", reason="токен доступа").status_code == 422
    with Session(pg) as db:
        assert not db.scalar(select(User.id).where(User.blocked))
        assert not db.scalar(select(AdminAudit.id))
    assert "Доступ приостановлен" in admin.get("/admin").text
    page = admin.get("/admin/users?mode=dorm&dorm=pending&page=2")
    assert len(page.context["rows"]) == 20
    assert "mode=dorm" in page.context["following"] and "dorm=pending" in page.context["previous"]
    assert len(admin.get("/admin/users?state=blocked").context["rows"]) == 0
    assert admin.get("/admin/users?page=0").status_code == 422
    assert admin.get("/admin/users?state=unknown").status_code == 422


def test_admin_only_sees_public_profile_and_no_buddy_interests(portal):
    pg, password, ids = portal
    admin, _ = login("admin")
    owner, _ = login("alisa", password)
    neighbor, _ = login("boris", password)
    uid = ids["alisa"]
    private = "Закрытые интересы для помощника"
    public = "Люблю жить в тихой квартире"
    name = "Алиса из проверочной анкеты"
    with Session(pg) as db:
        profile = db.get(Profile, uid)
        profile.interests, profile.bio, profile.display_name = private, public, name
        db.commit()
    edit = owner.get("/profile")
    assert private in edit.text and "Интересы доступны только тебе и Buddy" in edit.text
    candidate = neighbor.get("/neighbors", params={"q": f"#{uid}"})
    assert public in candidate.text and private not in candidate.text
    assert "Готовлюсь к переезду" in candidate.text
    detail = admin.get(f"/admin/users/{uid}")
    assert detail.status_code == 200 and public in detail.text and private not in detail.text
    assert "interests" not in detail.context["person"]._mapping
    results = admin.get("/admin/users", params={"q": name})
    assert len(results.context["rows"]) == 1 and private not in results.text
    assert set(results.context["rows"][0]._mapping) == {
        "id", "blocked", "is_seed", "published", "mode", "display_name", "avatar_key", "dorm_name",
    }
    with Session(pg) as db:
        db.get(Profile, uid).published = False
        db.commit()
    assert not admin.get("/admin/users", params={"q": name}).context["rows"]
    for response in (admin.get(f"/admin/users/{uid}"), admin.get("/admin/users", params={"q": f"#{uid}"})):
        assert response.status_code == 200
        assert all(value not in response.text for value in (private, public, name))
    assert "Анкета не опубликована" in admin.get(f"/admin/users/{uid}").text


def test_admin_cookie_revocation_expiration_and_rate_limit(portal):
    pg, _, _ = portal
    admin, token = login("admin")
    old = dict(admin.cookies)
    assert send(admin, "/logout", token).status_code == 303
    admin.cookies.update(old)
    assert admin.get("/admin", follow_redirects=False).status_code == 303
    assert send(admin, "/admin/dorms/1", token).status_code == 403
    admin, token = login("admin")
    with Session(pg) as db:
        row = db.scalar(select(WebSession).where(WebSession.admin_id.is_not(None)))
        assert timedelta(minutes=19) < row.expires_at - row.created_at <= timedelta(minutes=21)
        row.created_at = datetime.now(UTC) - timedelta(minutes=22)
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    assert send(admin, "/admin/users/1", token, action="suspend", confirm="yes", reason="Проверка").status_code == 403
    assert admin.get("/admin", follow_redirects=False).status_code == 303
    client = TestClient(app)
    csrf = client.get("/admin/login").context["csrf"]
    results = [send(client, "/admin/login", csrf, email="admin", password="no").status_code for _ in range(13)]
    assert results[0] == 401 and results[-1] == 429
    assert send(client, "/login", csrf, email="ADMIN", password="admin").status_code == 429


def test_block_closes_all_sessions_and_hides_pairs_without_destroying_history(portal):
    pg, password, ids = portal
    admin, token = login("admin")
    a, ta = login("nadya", password)
    b, tb = login("oleg", password)
    second, _ = login("oleg", password)
    assert send(a, f"/elsewhere/{ids['oleg']}/swipe", ta, action="like").status_code == 303
    assert send(b, f"/neighbors/{ids['nadya']}/swipe", tb, action="like").status_code == 303
    pair = a.get("/matches").context["matches"][0][0]
    chat, shared = f"/matches/{pair}/chat", f"/matches/{pair}/housing"
    private_body = "Приватная проверка переписки"
    assert send(b, chat, tb, body=private_body).status_code == 303
    assert private_body in a.get(chat).text
    path = f"/admin/users/{ids['oleg']}"
    for url in (path, "/admin/audit", "/admin/activity"):
        html = admin.get(url).text
        assert all(value not in html for value in (private_body, password, "oleg@example.com", "$argon2", "ночую"))
    assert send(admin, path, token, action="suspend", reason="Проверка обращения", confirm="yes").status_code == 303
    for c in (b, second):
        assert c.get("/profile", follow_redirects=False).headers["location"] == "/login"
    assert send(b, chat, tb, body="Закрыто").status_code == 303
    assert send(b, "/login", b.get("/login").context["csrf"], email="oleg@example.com", password=password).status_code == 401
    assert a.get(chat).status_code == a.get(shared).status_code == 404
    assert send(a, chat, ta, body="Повтор").status_code == 404
    assert not a.get("/matches").context["matches"]
    assert a.get(f"/elsewhere/{ids['oleg']}").status_code == 404
    assert len(admin.get("/admin/users?state=blocked").context["rows"]) == 1
    assert send(admin, path, token, action="restore", reason="Проверка завершена", confirm="yes",
                lives_elsewhere="yes", role="admin").status_code == 303
    assert second.get("/profile", follow_redirects=False).status_code == 303
    assert private_body in a.get(chat).text and a.get(shared).status_code == 200
    with Session(pg) as db:
        assert not db.get(Profile, ids["oleg"]).lives_elsewhere
        assert db.scalar(select(func.count()).select_from(MatchMessage)) == 1
        assert db.scalar(select(func.count()).select_from(WebSession).where(WebSession.user_id == ids["oleg"])) == 0
        assert db.scalar(select(func.count()).select_from(Admin)) == 1
        assert db.scalars(select(AdminAudit.action).order_by(AdminAudit.id)).all() == ["suspend", "restore"]


def test_listing_lifecycle_confirmation_visibility_and_shared_favorites(portal):
    pg, password, ids = portal
    admin, token = login("admin")
    a, ta = login("alisa", password)
    b, tb = login("boris", password)
    details = dict(title="Квартира у парка", district="Сокол", metro="Сокол", kind="apartment",
                   description="Тихий двор", total_rent="56000", occupants="2", extras="0",
                   allows_pets="yes", media_key="flat-003", published="yes")
    path = "/admin/housing/new"
    for key, value in (("media_key", "../../secrets"), ("total_rent", "0"), ("occupants", "13"),
                       ("extras", "-1"), ("title", " "), ("description", ""), ("kind", "penthouse")):
        result = send(admin, path, token, **{**details, key: value})
        assert result.status_code == 422 and key in result.context["errors"]
    created = send(admin, path, token, **details)
    assert created.status_code == 303
    edit = created.headers["location"]
    listing = int(edit.split("/")[-1])
    address = f"/housing/{listing}"
    assert a.get(address).status_code == 404
    confirm = {"confirm": "yes", "reason": "Проверка каталога"}
    assert send(admin, edit, token, **details).status_code == 422
    assert send(admin, edit, token, **{**details, "title": "Дом рядом с парком"}, **confirm).status_code == 303
    assert send(admin, edit + "/publication", token, action="publish", **confirm).status_code == 303
    assert "Дом рядом с парком" in a.get(address).text
    assert send(a, f"/neighbors/{ids['boris']}/swipe", ta, action="like").status_code == 303
    assert send(b, f"/neighbors/{ids['alisa']}/swipe", tb, action="like").status_code == 303
    shared = "/matches/" + str(a.get("/matches").context["matches"][0][0]) + "/housing"
    for c, t in ((a, ta), (b, tb)):
        assert send(c, address + "/favorite", t, action="add").status_code == 303
        assert "Дом рядом с парком" in c.get("/housing/favorites").text
    assert "Дом рядом с парком" in a.get(shared).text
    assert send(admin, edit + "/publication", token, action="archive", **confirm).status_code == 303
    assert a.get(address).status_code == a.get(address + "/favorite").status_code == 404
    assert send(a, address + "/favorite", ta, action="remove").status_code == 404
    assert all("Дом рядом с парком" not in a.get(url).text for url in (shared, "/housing/favorites", "/housing?limit=120"))
    assert send(admin, edit + "/publication", token, action="publish", **confirm).status_code == 303
    assert "Дом рядом с парком" in b.get(shared).text
    with Session(pg) as db:
        assert not seed(db, password)
        assert db.get(HousingListing, listing).published
        assert db.scalar(select(func.count()).select_from(Favorite).where(Favorite.listing_id == listing)) == 2
        assert db.scalars(select(AdminAudit.action).order_by(AdminAudit.id)).all() == [
            "create", "edit", "publish", "archive", "publish",
        ]


def test_admin_directory_preserves_links_and_rejects_case_and_address_duplicates(portal):
    pg, password, ids = portal
    admin, token = login("admin")
    for needle, expected in (("горняки", 2), ("Металлурги", 4), ("ДСГ", 2), ("дом коммуна", 1), ("м 1", 1)):
        assert len(admin.get("/admin/dorms", params={"q": needle}).context["dorms"]) == expected
    with Session(pg) as db:
        building = db.get(Profile, ids["nadya"]).dormitory_id
    url = f"/admin/dorms/{building}"
    values = {"name": "Металлург 1", "address": "Профсоюзная, 83, корпус 1", "metro": "Беляево"}
    assert send(admin, url, token, **values).status_code == 422
    values.update(confirm="yes", reason="Уточнение написания", code="X", university_id=123)
    for key, value in (("name", "МЕТАЛЛУРГ 2"), ("address", "Профсоюзная, 83, корп. 2"), ("metro", "")):
        assert send(admin, url, token, **{**values, key: value}).status_code == 422
    assert send(admin, url, token, **values).status_code == 303
    with Session(pg) as db:
        assert not seed(db, password)
        dorm = db.get(Dormitory, building)
        assert db.get(Profile, ids["nadya"]).dormitory_id == building
        assert dorm.name == values["name"] and dorm.code == "M1" and dorm.address == values["address"]
        assert db.scalar(select(func.count()).select_from(AdminAudit)) == 1


def test_guest_isolation_consent_and_real_account_takeover_prevention(portal):
    pg, _, _ = portal
    first, a = start_guest()
    second, b = start_guest()
    first_path = "/try/action"
    assert send(first, first_path, b, action="like").status_code == 403
    assert send(first, first_path, a, action="like", user_id="1").status_code == 303
    assert send(first, first_path, a, action="add", listing_id=1).status_code == 303
    assert len(first.get("/try").context["shared"]) == 1
    assert not second.get("/try").context["state"]["matched"]
    assert not second.get("/try").context["state"]["favorites"]
    assert send(first, first_path, a, action="add", listing_id=4).status_code == 404
    assert send(first, first_path, a, action="remove", listing_id=1).status_code == 303
    assert not first.get("/try").context["shared"]
    for url in ("/elsewhere", "/elsewhere/502", "/profile", "/buddy", "/matches", "/housing"):
        assert first.get(url, follow_redirects=False).status_code == 303
    assert send(first, first_path, a, action="switch").status_code == 303
    assert send(first, first_path, a, action="consent", overnights="never").status_code == 303
    assert not first.get("/try").context["state"]["consent"]
    for consent in ("yes", "no"):
        assert send(first, first_path, a, action="consent", consent=consent, overnights="often").status_code == 303
        assert first.get("/try").context["state"]["consent"] == (consent == "yes")
    assert send(first, first_path, a, action="add", listing_id=1).status_code == 400
    admin, _ = login("admin")
    assert len(admin.get("/admin/activity?kind=guests").context["rows"]) == 2
    with Session(pg) as db:
        for cls, count in ((User, 1000), (Profile, 1000), (Favorite, 5), (Swipe, 1), (Match, 0), (MatchMessage, 0)):
            assert db.scalar(select(func.count()).select_from(cls)) == count
    prior = dict(second.cookies)
    assert send(second, "/register", second.get("/register").context["csrf"], email="new@example.com",
                password=token_urlsafe(20), admin="yes").status_code == 303
    assert second.get("/admin").status_code == 403
    assert second.get("/try", follow_redirects=False).status_code == 303
    assert second.get("/profile").status_code == 200
    second.cookies.clear()
    second.cookies.update(prior)
    assert second.get("/try", follow_redirects=False).status_code == 303
    with Session(pg) as db:
        now = datetime.now(UTC)
        db.execute(update(WebSession).where(WebSession.guest_data.is_not(None)).values(
            created_at=now - timedelta(minutes=31), expires_at=now - timedelta(seconds=1),
        ))
        db.commit()
    assert first.get("/try", follow_redirects=False).status_code == 303
    assert not admin.get("/admin/activity?kind=guests").context["rows"]


def test_favorite_response_after_commit_hidden_shared_items_and_safe_redirects(portal):
    pg, _, ids = portal
    user, t = login("test")
    headers = {"Accept": "application/json"}
    action = f"/neighbors/{ids['mila']}/swipe"
    result = user.post(action, headers=headers, data={"csrf": t, "action": "like"})
    assert result.json() == {"target_id": ids["mila"], "matched": True, "next_url": "/neighbors?matched=1"}
    match_id = user.get("/matches").context["matches"][0][0]
    path = "/housing/1/favorite"
    assert user.get(path).json() == {"listing_id": 1, "favorite": False, "shared_match_ids": []}
    assert send(user, path, t, action="add", source="unknown").status_code == 400
    assert user.get(path).headers["x-dormbuddy-user"] == str(ids["test"])
    for op in ("add", "add", "remove"):
        outcome = user.post(path, headers=headers, data={"csrf": t, "action": op, "user_id": ids["vera"]})
        assert outcome.status_code == 200
        assert outcome.headers["x-dormbuddy-user"] == str(ids["test"])
        assert outcome.json() == user.get(path).json() == {
            "listing_id": 1, "favorite": op == "add", "shared_match_ids": [match_id] if op == "add" else [],
        }
        with Session(pg) as db:
            assert bool(db.get(Favorite, (ids["test"], 1))) == (op == "add")
            assert not db.get(Favorite, (ids["vera"], 1))
    feed = user.get("/housing?limit=48&pets=yes")
    assert len(feed.context["listings"]) == 48
    assert len(user.get("/housing").context["listings"]) == 12
    response = send(user, path + "?limit=48&pets=yes&next=//invalid.example", t, action="add", source="feed")
    back = urlsplit(response.headers["location"])
    assert back.path == "/housing" and not back.netloc and back.fragment == "listing-1"
    assert set(back.query.split("&")) == {"limit=48", "pets=yes"}
    assert user.get("/housing/1?source=shared&match_id=999").status_code == 404
    assert send(user, path, t, action="remove", source="shared", match_id=999).status_code == 404
    assert user.get(path).json()["favorite"]
    assert send(user, "/logout", t).status_code == 303
    assert user.post(path, headers=headers, data={"csrf": t, "action": "remove"}).status_code == 401


def test_host_body_csrf_and_session_fail_closed(portal):
    user, t = login("test")
    assert user.get("/", headers={"host": "unknown.example"}).status_code == 400
    assert user.post("/logout", headers={"origin": "https://other.example"}, data={"csrf": t}).status_code == 403
    assert user.post("/logout", content=b"a" * 32769).status_code == 413
    assert user.post("/logout", content=iter([b"a" * 20480] * 2)).status_code == 413
    assert user.get("/profile").status_code == 200
    response = user.post("/housing/1/favorite", data={"csrf": t, "action": ["add", "remove"]})
    assert response.status_code == 400
    assert user.get("/housing/1/favorite").json()["favorite"] is False


def test_server_requires_distinct_strong_secrets_and_closed_local_demo(monkeypatch):
    cfg = {
        "server_mode": True, "cookie_secure": True, "public_host": "portal.test", "trusted_proxy": "10.10.0.2",
        "database_url": f"postgresql+psycopg://user:{token_urlsafe(48)}@db/db",
        "admin_password": token_urlsafe(48), "admin_gate": token_urlsafe(48), "session_secret": token_urlsafe(48),
        "dormbuddy_demo_password": "", "buddy_base_url": "http://buddy:8081/v1",
    }
    assert Settings(**cfg).session_cookie == "__Host-dormbuddy"
    for field, invalid in (
        ("cookie_secure", False), ("public_host", "127.0.0.1"), ("public_host", "*.example.com"),
        ("admin_password", "admin"), ("admin_gate", "test"), ("admin_password", cfg["admin_gate"]),
        ("session_secret", "x" * 44), ("trusted_proxy", "0.0.0.0"), ("trusted_proxy", "127.0.0.1"),
        ("dormbuddy_demo_password", token_urlsafe(48)), ("buddy_base_url", "https://invalid.example/v1"),
    ):
        with pytest.raises(ValidationError) as error:
            Settings(**{**cfg, field: invalid})
        assert cfg["session_secret"] not in str(error.value)
