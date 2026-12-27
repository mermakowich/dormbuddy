"""Серверные сеансы, проверка пароля и ограничение запросов одного процесса web."""

from collections import OrderedDict, deque
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
from threading import BoundedSemaphore, Lock
from time import monotonic

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Admin, User, WebSession

PASSWORDS = PasswordHasher()
DUMMY_HASH = PASSWORDS.hash(token_urlsafe(32))
# В серверном Compose один процесс. Одновременно не более двух вычислений Argon2.
PASSWORD_SLOTS = BoundedSemaphore(2)


class RateLimits:
    """Скользящее окно. Ключи и очередь ограничены, после рестарта счётчики пусты."""

    def __init__(self):
        self.events = OrderedDict()
        self.lock = Lock()

    def allow(self, key: tuple, limit: int, seconds=60) -> bool:
        with self.lock:
            now = monotonic()
            bucket = self.events.setdefault(key, deque())
            self.events.move_to_end(key)
            if len(self.events) > 4096:
                self.events.popitem(last=False)
            while bucket and bucket[0] <= now - seconds:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True


limits = RateLimits()


def limit_auth(request: Request, identifier: str):
    host = request.client.host if request.client else ""
    identity = sha256(identifier.strip().casefold().encode()).digest()
    if not limits.allow(("login", host), 60) or not limits.allow(("identity", identity), 12):
        raise HTTPException(429, "Слишком много попыток. Попробуй через минуту.")


def hash_password(password: str) -> str:
    with PASSWORD_SLOTS:
        return PASSWORDS.hash(password)


def verify_password(encoded: str, password: str) -> bool:
    if not 1 <= len(password) <= 128:
        return False
    try:
        with PASSWORD_SLOTS:
            return PASSWORDS.verify(encoded, password)
    except (InvalidHashError, VerificationError):
        return False


def session_digest(request: Request) -> str | None:
    sid = request.session.get("sid")
    return sha256(sid.encode()).hexdigest() if sid else None


def current_session(request: Request, db: Session, *, lock=False) -> WebSession | None:
    digest = session_digest(request)
    if not digest:
        return None
    query = select(WebSession).where(WebSession.token_hash == digest, WebSession.expires_at > func.now())
    session = db.scalar(query.with_for_update() if lock else query)
    if session is None:
        request.session.clear()
    return session


def start_session(request: Request, db: Session, *, user_id=None, admin_id=None, guest_data=None):
    now = datetime.now(UTC)
    expires = now + timedelta(minutes=20 if admin_id is not None else 30 if guest_data is not None else 1440)
    if user_id is not None:
        user = db.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))
        if not user or not user_allowed(user):
            raise HTTPException(403, "Вход в этот аккаунт недоступен.")
        if user.password_expires_at:
            expires = min(expires, user.password_expires_at)
    old = session_digest(request)
    expired = WebSession.expires_at <= now
    db.execute(delete(WebSession).where(expired | (WebSession.token_hash == old) if old else expired))
    sid = token_urlsafe(32)
    db.add(WebSession(
        token_hash=sha256(sid.encode()).hexdigest(), user_id=user_id, admin_id=admin_id,
        guest_data=guest_data, expires_at=expires,
    ))
    db.commit()
    request.session.clear()
    request.session.update(sid=sid, csrf=token_urlsafe(32))


def end_session(request: Request, db: Session):
    if digest := session_digest(request):
        db.execute(delete(WebSession).where(WebSession.token_hash == digest))
        db.commit()
    request.session.clear()


def user_allowed(user: User) -> bool:
    if user.blocked or (user.password_expires_at and user.password_expires_at <= datetime.now(UTC)):
        return False
    if get_settings().server_mode and (
        user.email.casefold() == "test@example.com" or (user.is_seed and not user.password_expires_at)
    ):
        return False
    return True


def optional_admin(request: Request, db: Session) -> Admin | None:
    session = current_session(request, db)
    return db.get(Admin, session.admin_id) if session and session.admin_id is not None else None


def admin_login(request: Request, db: Session, form):
    from .web import redirect, render

    limit_auth(request, "admin")
    cfg = get_settings()
    dedicated = request.url.path == "/admin/login"
    password = form.get("password", "")
    admin = db.scalar(select(Admin).where(Admin.username == "admin"))
    valid = verify_password(admin.password_hash if admin else DUMMY_HASH, password)
    if cfg.server_mode:
        gate = form.get("gate", "")
        valid = (
            valid and dedicated and len(password) >= 32 and gate.isascii()
            and compare_digest(gate, cfg.admin_gate.get_secret_value())
        )
    if not valid or not admin or form.get("email", "").strip().casefold() != "admin":
        return render(
            request, "admin/login.html" if dedicated else "auth.html", status=401,
            errors={"credentials": "Не удалось войти. Проверь данные для входа."},
        )
    start_session(request, db, admin_id=admin.id)
    return redirect("/admin")
