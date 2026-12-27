"""Полный набор V2. Старые или частично заполненные базы не изменяем."""

import argparse
import getpass
import re
import sys
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_bytes

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.orm import Session

from .config import get_settings, strong_secret
from .dataset import DORMS, FAVORITES, LISTINGS, TEST_EMAIL, VERSION, participants
from .db import Base, get_engine
from .models import (
    Admin, Dormitory, Favorite, HousingListing, Preferences, Profile, SeedState, Swipe, University,
    User, WebSession,
)

PASSWORDS = PasswordHasher()
# Сервер не принимает этот формат для входа. Одноразовые исходные байты нигде не сохраняются.
DISABLED = re.compile(r"!disabled:[0-9a-f]{64}")


class SeedError(RuntimeError):
    pass


def _verify(encoded, password):
    try:
        return PASSWORDS.verify(encoded, password)
    except (InvalidHashError, VerificationError):
        return False


def _validate_server(db: Session, admin_password: str):
    state = db.get(SeedState, 1)
    if not state or state.version != VERSION or not state.server_mode or not strong_secret(admin_password):
        raise SeedError("Для сервера требуется отдельный полный набор с безопасными настройками.")
    admins = db.scalars(select(Admin)).all()
    if len(admins) != 1 or admins[0].username != "admin" or not _verify(admins[0].password_hash, admin_password):
        raise SeedError("Проверь серверные реквизиты администратора.")
    identities = set()
    for email, encoded, expiry in db.execute(
        select(User.email, User.password_hash, User.password_expires_at).where(User.is_seed)
    ):
        if expiry is None:
            allowed = DISABLED.fullmatch(encoded)
        else:
            try:
                allowed = (
                    email != TEST_EMAIL and encoded.startswith("$argon2id$")
                    and not PASSWORDS.check_needs_rehash(encoded)
                    and expiry <= datetime.now(UTC) + timedelta(hours=1)
                )
            except InvalidHashError:
                allowed = False
        if not allowed or encoded in identities:
            raise SeedError("Запрещён общий или некорректный доступ к демонстрационным записям.")
        identities.add(encoded)
    if len(identities) != 1000 or not db.scalar(select(User.id).where(User.is_seed, User.email == TEST_EMAIL)):
        raise SeedError("Нарушена целостность исходных учётных записей.")


def assert_safe_dataset(db: Session):
    cfg = get_settings()
    if not cfg.server_mode:
        raise SeedError("Проверка предназначена для серверного режима.")
    _validate_server(db, cfg.admin_password.get_secret_value())


def _fill(db: Session, password: str, server_mode: bool, admin_password: str):
    misis, mgu = db.scalars(
        insert(University).returning(University.id, sort_by_parameter_order=True),
        [{"name": "НИТУ МИСИС"}, {"name": "МГУ"}],
    )
    dorm_ids = list(db.scalars(
        insert(Dormitory).returning(Dormitory.id, sort_by_parameter_order=True),
        [dict(university_id=misis, code=code, name=name, address=address, metro=metro, aliases=aliases)
         for code, name, address, metro, aliases in DORMS],
    ))
    listing_ids = list(db.scalars(
        insert(HousingListing).returning(HousingListing.id, sort_by_parameter_order=True), LISTINGS,
    ))
    db.add(Admin(username="admin", password_hash=PASSWORDS.hash(admin_password if server_mode else "admin")))
    # Локально единственный закрытый пароль стенда, его соль меняется при каждом создании.
    local_hash = None if server_mode else PASSWORDS.hash(password)
    records = list(participants(misis, mgu, dorm_ids))
    users = []
    for alias, _, _ in records:
        if server_mode:
            encoded = "!disabled:" + sha256(token_bytes(32)).hexdigest()
        else:
            encoded = PASSWORDS.hash("test") if alias == "test" else local_hash
        users.append(dict(email=f"{alias}@example.com", is_seed=True, password_hash=encoded))
    user_ids = dict(db.execute(insert(User).returning(User.email, User.id), users).all())
    ids = {alias: user_ids[f"{alias}@example.com"] for alias, _, _ in records}
    db.execute(insert(Profile), [dict(user_id=ids[key], **profile) for key, profile, _ in records])
    db.execute(insert(Preferences), [dict(user_id=ids[key], **prefs) for key, _, prefs in records])
    db.execute(insert(Favorite), [
        dict(user_id=ids[key], listing_id=listing_ids[index - 1])
        for key, flats in FAVORITES.items() for index in flats
    ])
    db.add(Swipe(actor_id=ids["mila"], target_id=ids["test"], action="like"))
    db.add(SeedState(id=1, version=VERSION, server_mode=server_mode))
    db.flush()


def seed(db: Session, password: str | None = None, *, server_mode=False, admin_password: str | None = None) -> bool:
    if server_mode:
        if password or not admin_password or not strong_secret(admin_password):
            raise SeedError("Для серверного набора запрещён общий пароль. Проверь секрет администратора.")
    elif password is None or not 10 <= len(password) <= 128:
        raise SeedError("Задай DORMBUDDY_DEMO_PASSWORD от 10 до 128 символов.")
    # Ключ включает схему, чтобы не блокировать независимые прогоны тестов.
    with db.begin():
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(current_schema()), -216402)"))
        state = db.get(SeedState, 1)
        if state is not None:
            if state.version != VERSION or server_mode != state.server_mode:
                raise SeedError("Версия или окружение не совпадают. Создай отдельный стенд.")
            if server_mode:
                _validate_server(db, admin_password)
            elif db.scalar(select(func.count(User.id)).where(User.is_seed)) != 1000 or not db.scalar(
                select(Admin.id).where(Admin.username == "admin")
            ):
                raise SeedError("Набор неполный. Учётные записи не восстанавливались автоматически.")
            return False
        # До фиксации маркера не даём регистрации или вставкам вклиниться в импорт.
        tables = sorted(Base.metadata.tables)
        db.execute(text("LOCK TABLE " + ", ".join(tables) + " IN SHARE ROW EXCLUSIVE MODE"))
        if any(db.scalar(select(select(table).exists())) for table in Base.metadata.tables.values()):
            raise SeedError("Непустая база без отметки набора. Данные не изменены. Создай отдельный стенд.")
        _fill(db, password, server_mode, admin_password)
        if server_mode:
            _validate_server(db, admin_password)
    return True


def is_fresh(db: Session) -> bool:
    """Сверяем сценарии, все анкеты, ответы, справочник и объявления, не извлекая пароли."""
    state = db.get(SeedState, 1)
    if not state or state.version != VERSION or state.server_mode:
        return False
    if any(db.scalar(select(select(Base.metadata.tables[name]).exists())) for name in (
        "web_sessions", "matches", "buddy_messages", "admin_audit",
    )):
        return False
    schools = dict(db.execute(select(University.name, University.id)).all())
    if set(schools) != {"НИТУ МИСИС", "МГУ"}:
        return False
    buildings = list(db.scalars(select(Dormitory).order_by(Dormitory.id)))
    if [(d.code, d.name, d.address, d.metro, d.aliases) for d in buildings] != list(DORMS):
        return False
    if any(d.university_id != schools["НИТУ МИСИС"] for d in buildings):
        return False
    listings = list(db.scalars(select(HousingListing).order_by(HousingListing.id)))
    if len(listings) != len(LISTINGS) or any(
        not row.published or any(getattr(row, k) != v for k, v in expected.items())
        for row, expected in zip(listings, LISTINGS)
    ):
        return False
    users = {u.email: u.id for u in db.execute(select(User.email, User.id).where(User.is_seed, ~User.blocked))}
    if len(users) != 1000 or db.scalar(select(func.count(User.id))) != 1000:
        return False
    profiles = {p.user_id: p for p in db.scalars(select(Profile))}
    preferences = {p.user_id: p for p in db.scalars(select(Preferences))}
    for alias, fields, answers in participants(schools["НИТУ МИСИС"], schools["МГУ"], [d.id for d in buildings]):
        uid = users.get(f"{alias}@example.com")
        profile, pref = profiles.get(uid), preferences.get(uid)
        if not profile or not pref or not profile.published or profile.consent_version:
            return False
        if any(getattr(profile, k) != v for k, v in fields.items()) or any(
            getattr(pref, k) != v for k, v in answers.items()
        ):
            return False
    favorites = {(users[f"{key}@example.com"], listings[i-1].id) for key, flats in FAVORITES.items() for i in flats}
    return (
        set(db.execute(select(Favorite.user_id, Favorite.listing_id))) == favorites
        and db.execute(select(Swipe.actor_id, Swipe.target_id, Swipe.action)).all()
        == [(users["mila@example.com"], users[TEST_EMAIL], "like")]
    )


def issue(db: Session, email: str, password: str):
    """Только локальная консоль владельца серверного окружения. Сеансы отзываются в той же транзакции."""
    cfg = get_settings()
    if not strong_secret(password) or password in (
        cfg.admin_password.get_secret_value(), cfg.admin_gate.get_secret_value(), cfg.session_secret.get_secret_value(),
    ):
        raise SeedError("Нужен отдельный случайный пароль, от 32 до 128 символов.")
    with db.begin():
        db.get(SeedState, 1, with_for_update=True)
        assert_safe_dataset(db)
        user = db.scalar(select(User).where(
            User.is_seed, User.email == email, User.email != TEST_EMAIL, ~User.blocked,
        ).with_for_update())
        if not user:
            raise SeedError("Выбери доступную демонстрационную запись, кроме test.")
        hashes = db.scalars(select(User.password_hash).where(User.is_seed, User.password_expires_at.is_not(None)))
        if any(_verify(encoded, password) for encoded in hashes):
            raise SeedError("Выбери новый уникальный пароль.")
        user.password_hash = PASSWORDS.hash(password)
        user.password_expires_at = datetime.now(UTC) + timedelta(hours=1)
        db.execute(delete(WebSession).where(WebSession.user_id == user.id))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issue", metavar="EMAIL", help="Задать временный пароль одному участнику на час")
    args = parser.parse_args()
    cfg = get_settings()
    with Session(get_engine()) as db:
        if args.issue:
            if not cfg.server_mode or not sys.stdin.isatty() or not sys.stderr.isatty():
                raise SeedError("Нужен серверный режим и интерактивный терминал владельца.")
            issue(db, args.issue.strip().casefold(), getpass.getpass("Новый случайный пароль (от 32 символов): "))
            print("Пароль действует один час, прежние сеансы участника закрыты.")
            return
        added = seed(
            db, cfg.dormbuddy_demo_password.get_secret_value(), server_mode=cfg.server_mode,
            admin_password=cfg.admin_password.get_secret_value(),
        )
        print("Набор загружен." if added else "Набор уже загружен. Изменения сохранены.")


if __name__ == "__main__":
    try:
        main()
    except SeedError as exc:
        raise SystemExit(str(exc)) from None
