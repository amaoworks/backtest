# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.11.17 AS uv
FROM caddy:2.10-alpine AS caddy

FROM python:3.12.13-slim-bookworm AS backend
ENV PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy
WORKDIR /app

COPY --from=uv /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY backend/src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable
RUN groupadd --gid 10001 backtest && useradd --uid 10001 --gid backtest --create-home backtest
COPY --chmod=755 scripts/start-backend.sh /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]

FROM node:24.21.0-bookworm-slim AS frontend-build
WORKDIR /app
RUN corepack enable
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
COPY frontend/public ./public
RUN pnpm build

FROM backend AS app
ENV WEB_PORT=8080 \
    BACKTEST_API_UPSTREAM=127.0.0.1:8000
COPY --from=caddy /usr/bin/caddy /usr/local/bin/caddy
COPY --from=frontend-build /app/dist /srv
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --chmod=755 scripts/start-app.sh /usr/local/bin/start-app
EXPOSE 8080
CMD ["/usr/local/bin/start-app"]
