FROM ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d AS uv
FROM caddy:2.11-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 AS caddy
FROM python:3.14-slim-bookworm@sha256:4d84f2ac464feeb211ba2fdc3e8766446938404b01ab71b16171404119d20b85 AS base

FROM base AS deps
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-python-downloads --no-cache

FROM base AS runtime-files
WORKDIR /release
COPY alembic.ini .
COPY migrations migrations
COPY dormbuddy dormbuddy
COPY scripts/buddy_mock.py buddy_mock.py
COPY deploy/Caddyfile deploy/tls-internal.caddy deploy/tls-public.caddy ./deploy/
# Strip source-specific modes before creating the final copy layer.
RUN find . -type d -exec chmod 0555 {} + && find . -type f -exec chmod 0444 {} +

FROM base
ARG SOURCE_SHA256
LABEL org.dormbuddy.source-sha256=$SOURCE_SHA256
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=deps /app/.venv .venv
COPY --from=runtime-files /release/ ./
COPY --from=caddy --chown=0:0 /usr/bin/caddy /usr/bin/caddy
USER 10001:10001
RUN test -x dormbuddy/templates && test -x dormbuddy/static/media && test -x migrations/versions \
 && for file in alembic.ini buddy_mock.py dormbuddy/main.py dormbuddy/templates/base.html \
                dormbuddy/static/media/attribution.html dormbuddy/static/credits.css \
                migrations/env.py deploy/Caddyfile deploy/tls-internal.caddy deploy/tls-public.caddy; do \
      test -r "$file" && test ! -w "$file" || exit 1; \
    done
CMD ["uvicorn", "dormbuddy.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
