# ClientOS AI backend (15F): one image for the API, the worker and migrations.
#   docker build -f backend/Dockerfile -t clientos-backend .   (context = repo root)
#   API:        docker run clientos-backend                      (uvicorn on :8000)
#   Worker:     docker run clientos-backend worker
#   Migrations: docker run clientos-backend migrate
#   Backup:     docker run -e BACKUP_TARGET=gs://bucket/env clientos-backend backup
#   API+worker: docker run clientos-backend all                 (free tier, one container)
# Configuration comes from environment variables only (no .env in the image).

ARG PYTHON_VERSION=3.13

FROM python:${PYTHON_VERSION}-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so code changes do not reinstall them.
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY backend/ ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

FROM python:${PYTHON_VERSION}-slim AS runtime
# Chromium renders proposal PDFs (6O); fonts keep Hindi text readable. Set
# --build-arg WITH_CHROMIUM=false for a smaller image without PDF export.
# postgresql-client gives pg_dump / pg_restore for backups (15H).
ARG WITH_CHROMIUM=false
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client \
    && if [ "$WITH_CHROMIUM" = "true" ]; then \
         apt-get install -y --no-install-recommends chromium fonts-noto-core; \
       fi \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --system app && useradd --system --gid app --home /app app
WORKDIR /app
COPY --from=build --chown=app:app /app /app
# The app reads knowledge/ from one level above its own folder (BACKEND_DIR.parent).
COPY --chown=app:app knowledge /knowledge
COPY --chmod=755 backend/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LOG_JSON=true \
    PORT=8000
ARG GIT_SHA=unknown
ENV GIT_SHA=${GIT_SHA}
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/health', timeout=4)" || exit 1
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["api"]
