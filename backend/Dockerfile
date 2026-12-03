FROM ghcr.io/astral-sh/uv:0.11.17 AS uv
FROM python:3.12.13-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy
WORKDIR /app

COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable
RUN groupadd --gid 10001 backtest && useradd --uid 10001 --gid backtest --create-home backtest

USER backtest:backtest
EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "backtest.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
