import json
from functools import lru_cache
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.datastructures import FormData
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse, RedirectResponse

from .config import get_settings
from .db import database
from .security import current_session, end_session, user_allowed
from .models import User

PACKAGE = Path(__file__).parent
templates = Jinja2Templates(directory=PACKAGE / "templates")
DB = Annotated[Session, Depends(database)]


def redirect(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def optional_user(request: Request, db: DB) -> User | None:
    session = current_session(request, db)
    if not session or session.user_id is None:
        return None
    user = db.get(User, session.user_id)
    if not user or not user_allowed(user):
        end_session(request, db)
        return None
    request.state.signed_in = True
    return user


def require_user(user: Annotated[User | None, Depends(optional_user)]) -> User:
    if user is None:
        raise HTTPException(303, headers={"Location": "/login"})
    return user


CurrentUser = Annotated[User, Depends(require_user)]


async def verified_form(request: Request) -> FormData:
    try:
        form = await request.form(max_files=0, max_fields=40, max_part_size=16_384)
    except StarletteHTTPException:
        raise HTTPException(400, "Проверь данные формы. Отправляй только текстовые поля допустимого размера.") from None
    token = form.get("csrf")
    expected = request.session.get("csrf")
    if (
        not isinstance(token, str) or not token.isascii()
        or not expected or not compare_digest(token, expected)
    ):
        raise HTTPException(403, "Срок действия формы истёк. Открой её заново.")
    if len(form) != len(form.multi_items()):
        raise HTTPException(400, "Поле формы передано несколько раз.")
    if any("\0" in value for _, value in form.multi_items()):
        raise HTTPException(400, "Форма содержит недопустимый символ.")
    return form


Form = Annotated[FormData, Depends(verified_form)]


def render(request: Request, template: str, *, user: User | None = None, status: int = 200, **values):
    if "csrf" not in request.session:
        request.session["csrf"] = token_urlsafe(32)
    return templates.TemplateResponse(
        request=request,
        name=template,
        context={"user": user, "csrf": request.session["csrf"], "server_mode": get_settings().server_mode, **values},
        status_code=status,
    )


def rubles(value) -> str:
    whole, separator, decimals = f"{value:,.2f}".partition(".")
    suffix = "," + decimals.rstrip("0") if separator and decimals.rstrip("0") else ""
    return whole.replace(",", " ") + suffix + " ₽"


templates.env.filters["rubles"] = rubles


def read_int(values, key, low, high, errors, message):
    raw = values[key]
    if raw:
        if len(raw) <= len(str(high)) and raw.isascii() and raw.isdigit() and low <= int(raw) <= high:
            return int(raw)
        errors[key] = message
    return None


def wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "").lower()


def swipe_response(request: Request, target_id: int, matched: bool):
    request.session["swipe_matched"] = matched
    destination = "/neighbors?matched=1" if matched else "/neighbors"
    if wants_json(request):
        return JSONResponse({"target_id": target_id, "matched": matched, "next_url": destination})
    return redirect(destination)


@lru_cache
def media_library() -> dict:
    manifest = PACKAGE / "static" / "media" / "manifest.json"
    if not manifest.is_file():
        return {}
    return json.loads(manifest.read_text(encoding="utf-8"))["listings"]


def photo(key: str | None) -> dict:
    return media_library().get(key) or {
        "src": "/static/media/fallback.svg", "thumb": "/static/media/fallback.svg",
        "alt": "Фотография квартиры пока недоступна", "width": 600, "height": 450, "gallery": [],
    }


templates.env.globals["photo"] = photo
