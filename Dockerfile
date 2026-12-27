FROM ghcr.io/astral-sh/uv:0.13.9 AS uv
FROM python:3.14-slim-bookworm AS buddy
WORKDIR /demo
COPY --chmod=0444 scripts/buddy_mock.py .
USER 10001:10001
RUN test -r /demo/buddy_mock.py
CMD ["python", "-B", "/demo/buddy_mock.py", "--host", "0.0.0.0"]

FROM python:3.14-slim-bookworm AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-python-downloads --no-cache

FROM python:3.14-slim-bookworm AS sources
WORKDIR /source
COPY alembic.ini .
COPY migrations migrations
COPY dormbuddy dormbuddy
# После распаковки с umask 077 каталоги могут быть доступны только владельцу.
RUN chmod -R u=rwX,go=rX /source

FROM python:3.14-slim-bookworm
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=dependencies /app/.venv .venv
COPY --from=sources /source/ ./
USER 10001:10001
RUN test -r dormbuddy/templates/home.html && test -r dormbuddy/templates/admin/users.html && test -r dormbuddy/static/media/manifest.json
EXPOSE 8000
CMD ["sh", "-ec", "alembic upgrade head && python -m dormbuddy.seed && exec uvicorn dormbuddy.main:app --host 0.0.0.0 --port 8000 --no-access-log --no-proxy-headers"]
