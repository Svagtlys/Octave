# Octave, one container: FastAPI + static SPA + the server-side pi harness.
#
# Build context is the REPO ROOT (docker-compose.yml at the root sets it):
# we bake the built frontend, the backend venv, the pi agent runtime, and
# the gate extensions into one image. Data lives in volumes (/data/...).
#
#   docker compose up -d --build        # from the repo root
#   http://<host>:8000                  # UI + API, same origin

# -- stage: frontend build ------------------------------------------------------
FROM node:22-bookworm-slim AS ui
WORKDIR /fe
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# -- stage: pi harness (exact pin; see ARCHITECTURE.md "pi version pin") --------
FROM node:22-bookworm-slim AS pi
RUN npm install -g --no-audit --no-fund --prefix /opt/pi \
      @earendil-works/pi-coding-agent@1.10.0

# Extension-pack deps (pi-local-models & friends) pre-resolved: homes get
# node_modules via symlink the moment they render, so the first spawn
# never waits on — nor races — an install.
COPY runtime/pi-template/npm/ /opt/npm/
RUN cd /opt/npm && npm install --omit=dev --no-audit --no-fund
# Lemonade reports modalities only in ``labels``; teach the pinned
# pi-local-models to read them so vision models register image input
# (see the script for anchors — a drift in upstream FAILS this build).
COPY backend/patches/apply-pi-local-models-labels.cjs /tmp/patch-labels.cjs
RUN node /tmp/patch-labels.cjs /opt/npm/node_modules/pi-local-models/extensions/local-models.ts

# -- stage: runtime --------------------------------------------------------------
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1

# node runtime (for pi + the recall MCP bridge) + ripgrep (pi's search).
COPY --from=pi /usr/local/bin/node /usr/local/bin/node
COPY --from=pi /opt/pi/ /usr/local/
COPY --from=pi /opt/npm/ /app/npm/
RUN apt-get update \
    && apt-get install -y --no-install-recommends ripgrep ca-certificates libatomic1 poppler-utils \
    && rm -rf /var/lib/apt/lists/* \
    && pi --version  # build fails loudly if the harness is broken

WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-install-project

COPY backend/src/ src/
# alembic resolves backend/alembic.ini as <cwd>/alembic.ini (see
# octave.db.migrations.__init__ — parents[3] of the package dir).
COPY backend/alembic.ini ./alembic.ini
RUN uv sync --frozen

# Baked assets: the pi extensions Octave injects into every home, the
# built UI served same-origin, and the generic pi-home template the
# volume seeds itself from on first boot (operator edits the VOLUME
# copy afterwards; baked copy stays as the factory default).
COPY runtime/extensions/ /app/extensions/
COPY runtime/pi-template/ /app/pi-template/
# Device-host sources for GET /api/devices/host.mjs (single-file pairing
# assembly). routes/hostdist.py resolves src=/host/src AND the entry
# bootstrap=/host/bin/octave-pi-host.js (+ README.dist.md) as siblings, so
# bake the whole host/ tree (.dockerignore drops host/dist + node_modules).
# Was 503 (no /host/src) then 'missing entry bootstrap' (no /host/bin).
COPY host/ /host/
COPY --from=ui /fe/dist /app/static

# Data layout. Volumes created here inherit this ownership — see compose.
RUN useradd --create-home --uid 1000 octave \
    && mkdir -p /data/db /data/pihomes /data/pi-template /data/certs \
    && chown -R octave:octave /app /data
USER octave

# Image defaults for the split-runtime deployment. Everything is still
# env-overridable (see .env.example); dev mode (no static dir) unaffected.
ENV OCTAVE_DB_URL="sqlite+aiosqlite:////data/db/octave.db" \
    OCTAVE_PI_RUNTIME_ENABLED=1 \
    OCTAVE_PI_INGEST_ENABLED=1 \
    OCTAVE_PI_BIN=/usr/local/bin/pi \
    OCTAVE_PI_HOME_ROOT=/data/pihomes \
    OCTAVE_PI_TEMPLATE_DIR=/data/pi-template \
    OCTAVE_PI_EXTENSIONS_DIR=/app/extensions \
    OCTAVE_PI_NPM_DIR=/app/npm \
    OCTAVE_STATIC_DIR=/app/static \
    OCTAVE_DB_EMBEDDING_DIM=2560

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
  CMD ["/app/.venv/bin/python", "-c", \
       "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=5)"]

# Seed the template volume once (cp -n = never clobber operator edits),
# export NODE_EXTRA_CA_CERTS only when the operator has dropped a CA bundle
# (a self-signed Lemonade root, e.g. Caddy Local Authority) so every spawned
# pi trusts it, then hand PID 1 to uvicorn. Missing file => untouched
# (public-trust engines keep normal verification).
CMD ["/bin/sh", "-c", "cp -rn /app/pi-template/. /data/pi-template/; if [ -f /data/certs/ca-bundle.crt ]; then export NODE_EXTRA_CA_CERTS=/data/certs/ca-bundle.crt; fi; exec /app/.venv/bin/uvicorn octave.app:app --host 0.0.0.0 --port 8000"]
