from contextlib import asynccontextmanager
from ipaddress import ip_address

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.staticfiles import StaticFiles

from . import admin, auth, buddy, db, guests, housing, neighbors, profiles, security, swipes
from .config import get_settings
from .models import SeedState
from .web import DB, PACKAGE, redirect, render, wants_json

settings = get_settings()
MAX_FORM = 32_768
HEALTH = {"/health/live", "/health/ready"}


@asynccontextmanager
async def lifespan(app):
    if settings.server_mode:
        # Не обслуживаем трафик на локальной или непроверенной копии под видом серверной.
        from .seed import assert_safe_dataset

        with Session(db.get_engine()) as session:
            assert_safe_dataset(session)
    yield


class RequestBoundary:
    """Работает до чтения формы, включая запросы с порционной передачей тела."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        remote = (scope.get("client") or ("", 0))[0]
        health = scope["path"] in HEALTH and scope["method"] == "GET"
        if settings.server_mode:
            if remote in {"127.0.0.1", "::1"} and health:
                return await self.app(scope, receive, send)
            # uvicorn запускается с --no-proxy-headers. Только собственный Caddy
            # перезаписывает эти заголовки и имеет согласованный адрес в сети Docker.
            try:
                if (
                    remote != str(settings.trusted_proxy)
                    or headers.getlist("x-forwarded-proto") != ["https"]
                    or len(headers.getlist("x-real-ip")) != 1
                    or len(headers.getlist("host")) != 1
                    or headers["host"].split(":")[0].lower() != settings.public_host
                ):
                    raise ValueError
                remote = str(ip_address(headers["x-real-ip"]))
            except (KeyError, ValueError):
                return await PlainTextResponse("Требуется защищённое подключение.", 403)(scope, receive, send)
            scope = {**scope, "scheme": "https", "client": (remote, 0)}
            if not scope["path"].startswith("/static/") and not health:
                write = scope["method"] == "POST"
                if not security.limits.allow(("http", remote, write), 180 if write else 600):
                    return await PlainTextResponse("Повтори через минуту.", 429)(scope, receive, send)
        if scope["method"] != "POST":
            return await self.app(scope, receive, send)
        origin = headers.get("origin")
        if origin and origin != f'{scope["scheme"]}://{headers.get("host")}':
            return await PlainTextResponse("Открой форму на этом сайте.", 403)(scope, receive, send)
        size = headers.get("content-length", "0")
        error = PlainTextResponse("Форма слишком большая.", 413)
        if not size.isascii() or not size.isdecimal() or len(size) > 10 or int(size) > MAX_FORM:
            return await error(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > MAX_FORM:
                return await error(scope, receive, send)
            if not message.get("more_body"):
                break
        ready = True

        async def replay():
            nonlocal ready
            if ready:
                ready = False
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)


app = FastAPI(title="DormBuddy", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(
    SessionMiddleware, secret_key=settings.session_secret.get_secret_value(),
    session_cookie=settings.session_cookie,
    max_age=60 * 60 * 24, https_only=settings.cookie_secure, same_site="lax",
)
app.add_middleware(RequestBoundary)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", settings.public_host if settings.server_mode else "testserver"],
    www_redirect=False,
)
app.mount("/static", StaticFiles(directory=PACKAGE / "static"), name="static")
for module in (auth, profiles, neighbors, swipes, housing, buddy, admin, guests):
    app.include_router(module.router)


@app.get("/health/live")
def live():
    return {"status": "live"}


@app.get("/health/ready")
def ready(session: DB):
    state = session.get(SeedState, 1)
    if not state or state.version != 2 or state.server_mode != settings.server_mode:
        return JSONResponse({"status": "unavailable"}, 503)
    return {"status": "ready"}


@app.middleware("http")
async def response_headers(request: Request, call_next):
    try:
        response = await call_next(request)
    except SQLAlchemyError:
        # Не возвращаем запросы, параметры или сведения о соединении клиенту и в журнал.
        response = JSONResponse({"detail": "База данных временно недоступна."}, 503)
    except Exception:
        if not settings.server_mode:
            raise
        response = PlainTextResponse("Не получилось выполнить запрос. Попробуй позже.", 500)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
    )
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if settings.server_mode:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    response.headers["Cache-Control"] = (
        "public, max-age=86400" if request.url.path.startswith("/static/media/") and response.status_code == 200
        else "no-store"
    )
    return response


@app.exception_handler(HTTPException)
async def http_error(request: Request, error: HTTPException):
    if error.status_code == 303:
        if wants_json(request):
            return JSONResponse({"detail": "Сеанс завершён. Войди заново."}, 401)
        return redirect(error.headers["Location"])
    messages = {404: "Страница не найдена.", 405: "Это действие недоступно."}
    message = messages.get(error.status_code, error.detail)
    if wants_json(request):
        return JSONResponse({"detail": message}, error.status_code)
    return render(
        request, "error.html", status=error.status_code, message=message,
        signed_in=getattr(request.state, "signed_in", False),
    )


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    return await http_error(request, HTTPException(422, "Проверь адрес страницы. Указан неверный номер записи."))
