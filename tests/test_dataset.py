"""Проверки целого набора. Прогон с -s печатает только обезличенные метрики."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from statistics import median
from threading import Barrier
from time import perf_counter

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, event, func, select, update
from sqlalchemy.orm import Session

from dormbuddy import auth, security
from dormbuddy import seed as dataset
from dormbuddy.config import get_settings
from dormbuddy.dataset import DORMS, TEST_EMAIL
from dormbuddy.main import app
from dormbuddy.matching import accepts, compare, rank, ready
from dormbuddy.models import (
    Admin, AdminAudit, Dormitory, Favorite, HousingListing, Match, Preferences, Profile, SeedState,
    Swipe, User,
)
from dormbuddy.neighbors import best_candidate, eligible
from dormbuddy.profiles import PROFILES_WITH_PREFERENCES, questionnaire
from dormbuddy.seed import SeedError, assert_safe_dataset, is_fresh, issue, seed


def test_full_coverage_and_equivalence_with_python(postgres):
    with Session(postgres) as db:
        start = perf_counter()
        assert seed(db, token_urlsafe(24))
        print("local cold", round(perf_counter() - start, 3))
        assert is_fresh(db)
        profiles = db.scalars(PROFILES_WITH_PREFERENCES.order_by(Profile.user_id)).all()
        assert Counter(p.mode for p in profiles) == {"rent": 500, "dorm": 500}
        assert db.scalar(select(func.count(User.id)).where(User.is_seed)) == 1000
        assert db.scalar(select(func.count(Preferences.user_id))) == len(profiles) == 1000
        assert db.scalar(select(func.count(Admin.id))) == 1
        assert len({p.avatar_key for p in profiles}) == 1000
        assert all(p.interests and p.bio and p.category and p.move_stage for p in profiles)
        assert all(p.dormitory is None or p.dormitory.university_id == p.university_id for p in profiles)
        assert len({p.university_id for p in profiles if p.mode == "dorm"}) == 1
        assert {p.dormitory.code for p in profiles if p.dormitory} == {d[0] for d in DORMS}
        assert {p.category for p in profiles if p.dormitory and p.dormitory.code == "DK"} >= {
            "master", "postgraduate", "teacher", "staff",
        }
        for code, *_ in DORMS:
            group = [p for p in profiles if p.dormitory and p.dormitory.code == code]
            assert len(group) == 50 and 2 <= sum(p.lives_elsewhere for p in group) <= 48
        assert all(p.category == "applicant" for p in profiles if p.mode == "dorm" and not p.dormitory)
        people = [questionnaire(p) for p in profiles]
        assert all(ready(p) and None not in p.preferences.values() for p in people)
        flats = db.scalars(select(HousingListing)).all()
        assert len(flats) == len({f.slug for f in flats}) == len({f.media_key for f in flats}) == 100
        assert all(f.kind == "apartment" and f.published for f in flats)
        handled = set(db.execute(select(Swipe.actor_id, Swipe.target_id)))
        assert all(a != b for a, b in handled)
        counts = {"rent": [], "dorm": [], "waiting": [], "flats": []}
        for me in people:
            available = set(db.scalars(eligible(me)))
            expected = {
                other.user_id for other in people if me.mode == other.mode and me.user_id != other.user_id
                and (me.user_id, other.user_id) not in handled
                and accepts(me, other) and accepts(other, me)
            }
            assert available == expected and available
            key = "waiting" if me.mode == "dorm" and not me.dormitory_id else me.mode
            counts[key].append(len(available))
            if me.mode == "rent":
                affordable = [
                    f for f in flats if me.budget_min * f.occupants <= f.total_rent <= me.budget_max * f.occupants
                    and (not me.has_pet or f.allows_pets) and (not me.smokes or f.allows_smoking)
                ]
                assert affordable
                counts["flats"].append(len(affordable))
        for key, values in counts.items():
            print(key, len(values), min(values), median(values), max(values))
        assert list(map(len, counts.values())) == [500, 450, 50, 500]


def test_top_card_matches_previous_ranking_without_n_plus_one(postgres):
    with Session(postgres) as db:
        seed(db, token_urlsafe(24))
        profiles = db.scalars(PROFILES_WITH_PREFERENCES.order_by(Profile.user_id)).all()
        sample = [questionnaire(profiles[i]) for i in [0, 4, 5, 241, 500, 501, 888, 950]]
    calls = []

    @event.listens_for(postgres, "before_cursor_execute")
    def count(conn, cursor, statement, params, context, many):
        calls.append(statement)

    def previous(db, person):
        handled = select(Swipe.target_id).where(Swipe.actor_id == person.user_id)
        rows = db.scalars(PROFILES_WITH_PREFERENCES.where(
            Profile.user_id != person.user_id, Profile.user_id.not_in(handled), Profile.mode == person.mode,
        )).all()
        return rank(person, map(questionnaire, rows))[0]

    def current(db, person):
        row = db.scalar(PROFILES_WITH_PREFERENCES.where(
            Profile.user_id == best_candidate(person).scalar_subquery(),
        ))
        return compare(person, questionnaire(row))

    for person in sample:
        results = []
        for method in (previous, current):
            with Session(postgres) as db:
                calls.clear()
                results.append(method(db, person))
                assert len(calls) == 1
        assert results[0] == results[1]

    # Для измерений берём одинаковый вход и прогретый пул. Отрисовка HTML не входит.
    for person in (sample[0], sample[4], sample[-1]):
        for method in (previous, current):
            timings = []
            for _ in range(30):
                with Session(postgres) as db:
                    db.connection()
                    start = perf_counter()
                    method(db, person)
                    timings.append(1000 * (perf_counter() - start))
            print(person.user_id, method.__name__, "ms", round(median(timings), 2))


def test_racing_seed_and_restart_preserve_operations(postgres):
    password, start = token_urlsafe(22), Barrier(2)

    def load(_):
        with Session(postgres) as db:
            start.wait(timeout=10)
            return seed(db, password)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(load, range(2))) == [False, True]
    with Session(postgres) as db:
        assert is_fresh(db)
        users = dict(db.execute(select(User.email, User.id)).all())
        alice, boris = users["alisa@example.com"], users["boris@example.com"]
        db.add(Swipe(actor_id=alice, target_id=boris, action="like"))
        db.execute(delete(Favorite).where(Favorite.user_id == alice))
        db.execute(update(Profile).where(Profile.user_id == boris).values(bio="Изменение"))
        db.execute(update(Profile).where(Profile.user_id == users["oleg@example.com"]).values(lives_elsewhere=False))
        db.execute(update(User).where(User.id == alice).values(blocked=True))
        db.execute(delete(HousingListing).where(HousingListing.media_key == "flat-100"))
        db.execute(update(Dormitory).where(Dormitory.code == "M1").values(name="Другое название"))
        db.add(AdminAudit(admin_id=db.scalar(select(Admin.id)), action="block", object_id=alice,
                          object_type="user", reason="Причина"))
        old_hash = db.get(User, boris).password_hash
        db.commit()
        start_time = perf_counter()
        assert not seed(db, token_urlsafe(18))
        print("local restart", round(perf_counter() - start_time, 3))
        assert not is_fresh(db)
        assert db.get(User, boris).password_hash == old_hash
        assert db.get(User, alice).blocked and db.get(Profile, boris).bio == "Изменение"
        assert not db.get(Profile, users["oleg@example.com"]).lives_elsewhere
        assert db.get(Swipe, (alice, boris)).action == "like"
        assert not db.scalar(select(Favorite).where(Favorite.user_id == alice))
        assert db.scalar(select(func.count(HousingListing.id))) == 99
        assert db.scalar(select(Dormitory.name).where(Dormitory.code == "M1")) == "Другое название"
        assert db.scalar(select(AdminAudit.reason)) == "Причина"


def test_occupied_unmarked_database_is_untouched(postgres):
    with Session(postgres) as db:
        db.add(User(email="alisa@example.com", password_hash="disabled"))
        db.commit()
        with pytest.raises(SeedError):
            seed(db, token_urlsafe(24))
        assert db.scalar(select(func.count(User.id))) == 1
        assert not db.get(SeedState, 1)
        assert not db.scalar(select(Admin))
        assert not db.scalar(select(Dormitory))
        assert not db.scalar(select(HousingListing))


def test_marker_alone_cannot_bypass_incomplete_import_check(postgres):
    with Session(postgres) as db:
        db.add(SeedState(id=1, version=dataset.VERSION, server_mode=False))
        db.commit()
        with pytest.raises(SeedError):
            seed(db, token_urlsafe(24))
        assert not db.scalar(select(User.id))


def test_failed_import_is_atomic(postgres, monkeypatch):
    def interrupted(*args):
        yield "registered", {}, {}
        raise RuntimeError("прервано")

    with Session(postgres) as db, monkeypatch.context() as patch:
        patch.setattr(dataset, "participants", interrupted)
        with pytest.raises(RuntimeError, match="прервано"):
            seed(db, token_urlsafe(24))
        assert all(db.scalar(select(func.count()).select_from(table)) == 0 for table in dataset.Base.metadata.tables.values())
    with Session(postgres) as db:
        assert seed(db, token_urlsafe(24)) and is_fresh(db)


def login(email, password, expected):
    browser = TestClient(app)
    response = browser.post("/login", data={
        "csrf": browser.get("/login").context["csrf"], "email": email, "password": password,
    }, follow_redirects=False)
    assert response.status_code == expected
    return browser


def test_local_logins_and_previously_seeded_server_restrictions(postgres, monkeypatch):
    password = token_urlsafe(24)
    with Session(postgres) as db:
        seed(db, password)
    for alias in ("alisa", "boris", "vera", "nadya", "oleg", "rent-0500", "dorm-0450", "dorm-0500"):
        assert login(f"{alias}@example.com", password, 303).get("/neighbors").context["candidate"]
    assert login("test", "test", 303).get("/neighbors").context["candidate"].display_name == "Мила"
    login(" TEST@EXAMPLE.COM ", "test", 303)
    login("test", password, 401)
    login("boris@example.com", "test", 401)
    with Session(postgres) as db:
        test = db.scalar(select(User).where(User.email == TEST_EMAIL))
        test.password_hash = security.hash_password(password)
        db.commit()
    login("test", "test", 401)
    login("test", password, 303)
    server_settings(monkeypatch)
    with Session(postgres) as db, pytest.raises(SeedError):
        assert_safe_dataset(db)
    for identifier in (" test ", TEST_EMAIL.upper(), "alisa@example.com"):
        login(identifier, password, 401)


def server_settings(monkeypatch):
    settings = get_settings().model_copy(update={
        "server_mode": True, "admin_password": SecretStr(token_urlsafe(48)),
        "admin_gate": SecretStr(token_urlsafe(48)), "dormbuddy_demo_password": SecretStr(""),
    })
    for module in (auth, dataset, security):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    return settings.admin_password.get_secret_value()


def test_server_seed_private_temporary_credentials(postgres, monkeypatch):
    admin_password = server_settings(monkeypatch)
    with Session(postgres) as db:
        start = perf_counter()
        assert seed(db, server_mode=True, admin_password=admin_password)
        print("server cold", round(perf_counter() - start, 3))
        start = perf_counter()
        assert not seed(db, server_mode=True, admin_password=admin_password)
        print("server restart", round(perf_counter() - start, 3))
        assert_safe_dataset(db)
        assert db.scalar(select(func.count(func.distinct(User.password_hash)))) == 1000
        assert db.scalar(select(func.count(User.id)).where(User.password_expires_at.is_not(None))) == 0
        db.rollback()
        for email, secret in ((TEST_EMAIL, token_urlsafe(32)), ("alisa@example.com", "short"),
                              ("absent@example.com", token_urlsafe(32)), ("alisa@example.com", admin_password)):
            with pytest.raises(SeedError):
                issue(db, email, secret)
        secret = token_urlsafe(32)
        issue(db, "alisa@example.com", secret)
        with pytest.raises(SeedError):
            issue(db, "boris@example.com", secret)
        user = login("alisa@example.com", secret, 303)
        login("boris@example.com", secret, 401)
        login("test", "test", 401)
        login(TEST_EMAIL, "test", 401)
        assert user.get("/neighbors").status_code == 200
        other = token_urlsafe(32)
        issue(db, "alisa@example.com", other)
        assert user.get("/neighbors", follow_redirects=False).status_code == 303
        login("alisa@example.com", secret, 401)
        login("alisa@example.com", other, 303)
        db.execute(update(User).where(User.email == "alisa@example.com").values(
            password_expires_at=datetime.now(UTC) - timedelta(seconds=1),
        ))
        db.commit()
        login("alisa@example.com", other, 401)
        db.execute(update(User).where(User.email == TEST_EMAIL).values(password_hash=security.hash_password("test")))
        db.commit()
        with pytest.raises(SeedError):
            assert_safe_dataset(db)
