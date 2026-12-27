"""Проверки на настоящей PostgreSQL в отдельной схеме на каждый тест."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier
from secrets import token_urlsafe

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from dormbuddy.models import (
    Dormitory, Favorite, HousingListing, Match, Preferences, Profile, Swipe, University, User,
)
from dormbuddy.seed import seed


@pytest.fixture
def records(postgres):
    with Session(postgres) as db:
        seed(db, token_urlsafe(24))
        users = sorted(db.scalars(select(User.id).where(User.email.in_(
            ["alisa@example.com", "boris@example.com", "vera@example.com"]
        ))))
        listing = db.scalar(select(HousingListing.id).where(HousingListing.slug == "lefortovo-apartment"))
    return *users, listing


@contextmanager
def rejected(conn, sqlstate, constraint=None):
    # После ошибки откатывается точка сохранения. Внешняя транзакция остаётся рабочей.
    with pytest.raises(DBAPIError) as exc:
        with conn.begin_nested():
            yield
    assert exc.value.orig.sqlstate == sqlstate
    if constraint:
        assert exc.value.orig.diag.constraint_name == constraint


def favorite(conn, user, listing, action):
    conn.execute(
        text("CALL set_favorite(:user_id, :listing_id, :action)"),
        {"user_id": user, "listing_id": listing, "action": action},
    )


def like(conn, actor, target):
    conn.execute(insert(Swipe).values(actor_id=actor, target_id=target, action="like"))


def test_downgrade_and_upgrade_preserve_favorites(postgres, records):
    first, _, _, listing = records
    config = Config("alembic.ini")
    objects = text("""
        SELECT to_regprocedure('set_favorite(integer, integer, text)') IS NOT NULL,
               to_regprocedure('check_mutual_likes()') IS NOT NULL,
               EXISTS (SELECT FROM pg_trigger WHERE tgrelid = 'matches'::regclass
                       AND tgname = 'match_requires_mutual_likes')
    """)
    with postgres.begin() as conn:
        favorite(conn, first, listing, "add")
    command.downgrade(config, "337c041f6ccb")
    with postgres.connect() as conn:
        assert conn.execute(objects).one() == (False, False, False)
        assert conn.execute(select(Favorite).where(Favorite.listing_id == listing)).all() == [(first, listing)]
    command.upgrade(config, "head")
    with postgres.begin() as conn:
        assert conn.execute(objects).one() == (True, True, True)
        assert conn.execute(select(Favorite).where(Favorite.listing_id == listing)).all() == [(first, listing)]
        favorite(conn, first, listing, "remove")
        assert not conn.execute(select(Favorite).where(Favorite.listing_id == listing)).all()


def test_profile_composite_fk_and_cascades(postgres, records):
    first, second, _, listing = records
    with postgres.begin() as conn:
        schools = conn.scalars(insert(University).returning(University.id), [
            {"name": "Университет А"}, {"name": "Университет Б"}
        ])
        school, other = schools
        dorm = conn.scalar(
            insert(Dormitory).values(name="Корпус", university_id=school).returning(Dormitory.id)
        )
        conn.execute(Profile.__table__.delete().where(Profile.user_id.in_([first, second])))
        profile = insert(Profile).values(user_id=first, mode="dorm", dormitory_id=dorm)
        with rejected(conn, "23514", "profile_dorm_university"):
            conn.execute(profile)
        with rejected(conn, "23503", "profiles_university_id_dormitory_id_fkey"):
            conn.execute(profile.values(university_id=other))
        conn.execute(profile.values(university_id=school))
        conn.execute(insert(Preferences).values(user_id=first, guests=5))
        with rejected(conn, "23514", "profile_budget"):
            conn.execute(insert(Profile).values(user_id=second, budget_min=20000, budget_max=19999))
        favorite(conn, first, listing, "add")
        favorite(conn, second, listing, "add")
        conn.execute(User.__table__.delete().where(User.id == first))
        assert not conn.execute(select(Profile).where(Profile.user_id == first)).all()
        assert not conn.execute(select(Preferences).where(Preferences.user_id == first)).all()
        assert conn.execute(select(Favorite).where(Favorite.listing_id == listing)).all() == [(second, listing)]


def test_match_guard_insert_update_and_unique_pair(postgres, records):
    first, second, other, _ = records
    pair = insert(Match).values(first_id=first, second_id=second)
    with postgres.begin() as conn:
        with rejected(conn, "23514", "match_requires_mutual_likes"):
            conn.execute(pair)
        like(conn, first, second)
        with rejected(conn, "23514", "match_requires_mutual_likes"):
            conn.execute(pair)
        with rejected(conn, "23514", "match_requires_mutual_likes"):
            conn.execute(insert(Swipe).values(actor_id=second, target_id=first, action="skip"))
            conn.execute(pair)
        like(conn, second, first)
        assert not conn.execute(select(Match)).all()
        conn.execute(pair)
        with rejected(conn, "23505"):
            conn.execute(pair)
        with rejected(conn, "23514", "match_canonical_order"):
            conn.execute(insert(Match).values(first_id=second, second_id=first))
        with rejected(conn, "23514", "match_requires_mutual_likes"):
            conn.execute(Match.__table__.update().values(second_id=other))
        like(conn, first, other)
        like(conn, other, first)
        conn.execute(Match.__table__.update().values(second_id=other))
        assert conn.execute(select(Match.first_id, Match.second_id)).all() == [(first, other)]


def test_trigger_locks_likes_until_transaction_ends(postgres, records):
    first, second, _, _ = records
    with postgres.begin() as conn:
        like(conn, first, second)
        like(conn, second, first)
    with postgres.connect() as writer, postgres.connect() as other:
        writer.execute(insert(Match).values(first_id=first, second_id=second))
        other.execute(text("SET LOCAL lock_timeout = '300ms'"))
        for actor in (first, second):
            with rejected(other, "55P03"):
                other.execute(Swipe.__table__.delete().where(Swipe.actor_id == actor))
        writer.rollback()
        assert other.execute(Swipe.__table__.delete().where(Swipe.actor_id.in_([first, second]))).rowcount == 2
        assert not other.execute(select(Match)).all()


def test_rollback_of_likes_match_and_procedure_in_one_transaction(postgres, records):
    first, second, _, listing = records
    with postgres.connect() as conn:
        like(conn, first, second)
        like(conn, second, first)
        conn.execute(insert(Match).values(first_id=first, second_id=second))
        favorite(conn, first, listing, "add")
        queries = (select(Swipe).where(Swipe.actor_id.in_([first, second])),
                   select(Match), select(Favorite).where(Favorite.listing_id == listing))
        for query in queries:
            assert conn.execute(query).first() is not None
        conn.rollback()
    with postgres.connect() as conn:
        for query in queries:
            assert not conn.execute(query).all()


def test_schema_is_bound_at_installation(postgres, records):
    first, second, _, listing = records
    with postgres.connect() as conn:
        schema = conn.scalar(text("SELECT current_schema()"))
        assert schema.startswith("dormbuddy_test_")
        like(conn, first, second)
        like(conn, second, first)
        # У вызывающего кода теперь есть одноимённые пустые временные таблицы.
        conn.execute(text("CREATE TEMP TABLE swipes (LIKE swipes)"))
        conn.execute(text("CREATE TEMP TABLE favorites (LIKE favorites INCLUDING INDEXES)"))
        conn.execute(text(f"SET LOCAL search_path TO pg_temp, {schema}"))
        conn.execute(insert(Match).values(first_id=first, second_id=second))
        favorite(conn, first, listing, "add")
        assert not conn.execute(select(Favorite).where(Favorite.listing_id == listing)).all()
        assert conn.execute(text(
            f"SELECT user_id, listing_id FROM {schema}.favorites WHERE listing_id=:listing"
        ), {"listing": listing}).all() == [(first, listing)]


def test_favorite_owner_validation_and_rollback(postgres, records):
    first, second, _, listing = records
    with postgres.begin() as conn:
        favorite(conn, second, listing, "add")
    with postgres.connect() as conn:
        for action in ("", "toggle", "ADD", None):
            with rejected(conn, "22023"):
                favorite(conn, first, listing, action)
        for user_id, listing_id in ((None, listing), (first, None)):
            with rejected(conn, "22023"):
                favorite(conn, user_id, listing_id, "remove")
        for user_id, listing_id in ((-first, listing), (first, -listing)):
            with rejected(conn, "23503"):
                favorite(conn, user_id, listing_id, "add")
        for _ in range(2):
            favorite(conn, first, listing, "add")
            favorite(conn, second, listing, "remove")
        assert conn.execute(select(Favorite).where(Favorite.listing_id == listing)).all() == [(first, listing)]
        conn.rollback()
        assert conn.execute(select(Favorite).where(Favorite.listing_id == listing)).all() == [(second, listing)]


def test_concurrent_repeated_favorites(postgres, records):
    first, _, _, listing = records
    ready = Barrier(2)

    def request(action):
        with postgres.begin() as conn:
            conn.execute(text("SET LOCAL lock_timeout = '5s'"))
            ready.wait(timeout=10)
            favorite(conn, first, listing, action)

    with ThreadPoolExecutor(max_workers=2) as pool:
        for action, expected in (("add", [(first, listing)]), ("remove", [])):
            list(pool.map(request, [action, action]))
            with postgres.connect() as conn:
                assert conn.execute(select(Favorite).where(Favorite.listing_id == listing)).all() == expected
