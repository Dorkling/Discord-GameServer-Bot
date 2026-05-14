# Multi-stage: builder installs deps with uv, runtime is a slim
# image with just the venv. Non-root user inside the container.

FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.5.4 /uv /uvx /usr/local/bin/

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /build

# Deps first so they cache when only source changes.
COPY pyproject.toml uv.lock* ./
RUN uv sync --frozen --no-install-project --no-dev || \
    uv sync --no-install-project --no-dev

COPY src/ ./src/
RUN uv sync --frozen --no-dev || uv sync --no-dev


FROM python:3.12-slim AS runtime

RUN groupadd --system --gid 1000 bot && \
    useradd --system --uid 1000 --gid bot --create-home --shell /bin/bash bot

COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY --chown=bot:bot src/ ./src/
ENV PYTHONPATH=/app/src

USER bot

CMD ["python", "-m", "deadlock_bot"]
