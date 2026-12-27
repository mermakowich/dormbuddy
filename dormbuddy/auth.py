from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from .config import get_settings, strong_secret
from .dataset import TEST_EMAIL
from .models import Preferences, Profile, User
from .security import (
    DUMMY_HASH, PASSWORDS, admin_login, end_session, hash_password, limit_auth, optional_admin, start_session,
    user_allowed, verify_password,
)
from .web import DB, Form, optional_user, redirect, render

router = APIRouter()


def normalize_email(value: str) -> str:
    if len(value) > 254:
        raise EmailNotValidError("Email is too long")
    normalized = validate_email(value.strip(), check_deliverability=False).normalized.casefold()
    if len(normalized) > 254:
        raise EmailNotValidError("Email is too long")
    return normalized


@router.get("/login")
@router.get("/register")
def auth_page(request: Request, db: DB, user: User | None = Depends(optional_user)):
    if user:
        return redirect("/neighbors")
    if optional_admin(request, db):
        return redirect("/admin")
    return render(request, "auth.html", register=request.url.path == "/register")


@router.post("/register")
def register(request: Request, db: DB, form: Form):
    raw_email, password = form.get("email", ""), form.get("password", "")
    errors = {}
    try:
        email = normalize_email(raw_email)
    except EmailNotValidError:
        errors["email"] = "Введи действительный email."
    if not 10 <= len(password) <= 128:
        errors["password"] = "Пароль должен содержать от 10 до 128 символов."
    limit_auth(request, raw_email if "email" in errors else email)
    if not errors:
        if email != TEST_EMAIL:
            user_id = db.scalar(
                insert(User).values(email=email, password_hash=hash_password(password))
                .on_conflict_do_nothing(index_elements=[User.email]).returning(User.id)
            )
            if user_id is not None:
                db.add(Profile(user_id=user_id, preferences=Preferences()))
                start_session(request, db, user_id=user_id)
                return redirect("/profile")
        errors["email"] = "Этот email уже зарегистрирован. Войди в аккаунт."
    return render(request, "auth.html", status=422, register=True, email=raw_email[:254], errors=errors)


@router.post("/login")
def login(request: Request, db: DB, form: Form):
    raw_email, password = form.get("email", ""), form.get("password", "")
    identifier = raw_email.strip().casefold()
    if identifier == "admin":
        return admin_login(request, db, form)
    try:
        email = TEST_EMAIL if identifier == "test" else normalize_email(raw_email)
    except EmailNotValidError:
        email = None
    limit_auth(request, email or raw_email)
    user = db.scalar(select(User).where(User.email == email)) if email else None
    allowed = user is not None and user_allowed(user)
    if email == TEST_EMAIL:
        allowed = allowed and user.is_seed and not get_settings().server_mode
    if allowed and user.is_seed and get_settings().server_mode:
        allowed = strong_secret(password)
    encoded = user.password_hash if allowed else DUMMY_HASH
    valid = verify_password(encoded, password)
    if valid and allowed:
        # Пароль мог быть заменён владельцем во время дорогой проверки.
        db.refresh(user, with_for_update=True)
        if user.password_hash == encoded and user_allowed(user):
            if PASSWORDS.check_needs_rehash(encoded):
                user.password_hash = hash_password(password)
            destination = "/neighbors" if user.profile and user.profile.display_name else "/profile"
            start_session(request, db, user_id=user.id)
            return redirect(destination)
    return render(
        request, "auth.html", status=401, email=raw_email[:254],
        errors={"credentials": "Email или пароль не подошёл. Проверь данные и попробуй ещё раз."},
    )


@router.post("/logout")
def logout(request: Request, db: DB, form: Form):
    end_session(request, db)
    return redirect("/login")
