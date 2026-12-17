# Tommy Production Docker — Multi-stage Linux Image (Option A: Standalone Compose)
# Identical /app/.venv absolute path in builder & runtime so console_scripts shebangs work cleanly.
# Non-root (UID/GID 10001), read-only rootfs compatible, frozen uv.lock, zero demo/DB/secrets.

ARG PYTHON_IMAGE=python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.6.14@sha256:3362a526af7eca2fcd8604e6a07e873fb6e4286d8837cb753503558ce1213664

FROM ${UV_IMAGE} AS uv-bin

FROM ${PYTHON_IMAGE} AS builder
COPY --from=uv-bin /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONDONTWRITEBYTECODE=1

# Use /app in builder so /app/.venv matches runtime /app/.venv byte-for-byte
WORKDIR /app

# 1. Dependency layer cached strictly against pyproject.toml + uv.lock (no auto-lock update)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# 2. Explicit allowlist copy of audited production runtime files only (no demo, no tests, no storage)
COPY src/ ./src/
COPY migrations/ ./migrations/
COPY contracts/ ./contracts/
COPY intelligence/rules/ ./intelligence/rules/
COPY intelligence/skills/ ./intelligence/skills/
COPY intelligence/prompts/ ./intelligence/prompts/
COPY intelligence/workflows/ ./intelligence/workflows/
COPY docs/blueprint/source-manifest.json ./docs/blueprint/source-manifest.json
RUN uv sync --frozen --no-dev --no-editable


FROM ${PYTHON_IMAGE} AS runtime

ARG TOMMY_VERSION=1.2.0-rc.3
ARG TOMMY_REVISION=unknown
ARG TOMMY_CREATED=unknown

LABEL org.opencontainers.image.title="roadguard-tommy-api" \
      org.opencontainers.image.description="Hoang Hai RoadGuard Tommy AI Assistant Runtime" \
      org.opencontainers.image.tommy.schema="0002_integration" \
      org.opencontainers.image.version="${TOMMY_VERSION}" \
      org.opencontainers.image.revision="${TOMMY_REVISION}" \
      org.opencontainers.image.created="${TOMMY_CREATED}"

# Runtime OS packages: security upgrades + CA certificates + tzdata for Asia/Ho_Chi_Minh quota boundary
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

# Fixed non-root UID/GID 10001
RUN groupadd --gid 10001 tommy \
    && useradd --uid 10001 --gid 10001 --home-dir /app --shell /usr/sbin/nologin --no-create-home tommy \
    && mkdir -p /app /data \
    && chown -R 10001:10001 /data

WORKDIR /app

# Copy virtual environment (same /app/.venv path!) and immutable runtime assets read-only for non-root user
COPY --from=builder --chown=root:root /app/.venv /app/.venv
COPY --from=builder --chown=root:root /app/migrations /app/migrations
COPY --from=builder --chown=root:root /app/contracts /app/contracts
COPY --from=builder --chown=root:root /app/intelligence /app/intelligence
COPY --from=builder --chown=root:root /app/docs/blueprint/source-manifest.json /app/docs/blueprint/source-manifest.json

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=UTC \
    TOMMY_WORKSPACE_DIR=/app \
    TOMMY_DEPLOY_PROFILE=server \
    TOMMY_STORAGE_DIR=/data \
    TOMMY_NLU_EGRESS_APPROVED=0 \
    TOMMY_ALLOW_DEMO_KNOWLEDGE_IN_LIVE=0 \
    TOMMY_LOCAL_DEMO=0

EXPOSE 18010

USER 10001:10001

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["/app/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:18010/healthz', timeout=3).read()"]

# Single worker (in-memory session registry + SQLite WAL). Exec form ensures SIGTERM reaches Uvicorn.
ENTRYPOINT ["/app/.venv/bin/uvicorn", "tommy.server:app", "--host", "0.0.0.0", "--port", "18010", "--workers", "1"]
