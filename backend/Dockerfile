# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY src ./src
RUN uv sync --frozen --no-dev

FROM python:3.12-slim
ARG GIT_SHA=unknown
ENV PYTHONUNBUFFERED=1 GIT_SHA=${GIT_SHA} PATH="/app/.venv/bin:$PATH" \
    HEARTBEAT_FILE=/tmp/ctrt-heartbeat STOP_FILE=/tmp/ctrt-stop
RUN useradd --system --uid 10001 ctrt
COPY --from=build /app /app
USER ctrt
WORKDIR /app
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=60s --timeout=10s --start-period=120s --retries=3 CMD ["ctrt", "healthcheck"]
ENTRYPOINT ["ctrt"]
CMD ["collect"]
