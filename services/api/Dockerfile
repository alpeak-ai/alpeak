# Backend image. Build context is the REPO ROOT (needs packages/exercise-db too); what it
# may read is listed in Dockerfile.dockerignore next to this file.
#
# Supply chain (security review M13): base images pinned by digest (Dependabot bumps them),
# and dependencies installed from services/api/uv.lock with --frozen, so production runs
# exactly the set CI tested and pip-audit checked, not whatever PyPI serves at build time.
ARG PYTHON_IMAGE=python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b

# Build stage: resolve nothing, install the locked set into /app/.venv. The llm + garmin +
# garmin-personal-api + db extras let the deployed API make real LLM calls, read via the
# official Personal API (and the unofficial push/fallback lib) and talk to Postgres.
FROM ${PYTHON_IMAGE} AS deps
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /app
COPY services/api/pyproject.toml services/api/uv.lock ./
RUN uv sync --frozen --no-dev --no-cache \
      --extra llm --extra garmin --extra garmin-personal-api --extra db

FROM ${PYTHON_IMAGE}

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

COPY --from=deps /app/.venv /app/.venv
COPY services/api/app ./app
COPY packages ./packages
# Single source of the app version (app/version.py reads it).
COPY VERSION ./VERSION
COPY services/api/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# The app runs as an unprivileged user. The entrypoint starts as root only to hand /data
# (the apidata volume, created root-owned by earlier images) to that user, then drops to it.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app \
    && chmod 0755 /usr/local/bin/docker-entrypoint.sh \
    && mkdir -p /data && chown app:app /data

EXPOSE 8080
# Read by Coolify's rolling update when the API runs as its own app (docs/deploys.md): the
# new copy takes traffic only once this passes, checked every second while it starts.
# docker-compose.yml sets its own check for the compose stack.
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --start-interval=1s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8080/healthz', timeout=4)"]
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
# On stop (a deploy), answers already being written get 25 s to finish (a coach turn takes
# up to ~30 s of model calls at worst); docker-compose.yml gives the container 30 s.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--timeout-graceful-shutdown", "25"]
