# Alpeak

An AI strength coach. Chat with a science-based coach, get a periodized plan on a calendar,
send it to your Garmin watch, and let what you tell the coach shape every workout.

- **Hosted:** the Alpeak app at [alpeak.ai](https://alpeak.ai) runs this code, nothing more.
- **Self-host:** everything here runs on your own server with Docker Compose (below).
- **License:** [AGPL-3.0](LICENSE) for the code; the knowledge packs and rule book text are
  [CC BY 4.0](LICENSES/CC-BY-4.0.txt) (see [NOTICE](NOTICE)). The Alpeak name and logo are
  not covered by either: see [TRADEMARKS.md](TRADEMARKS.md).
- **Contributing:** see [CONTRIBUTING.md](CONTRIBUTING.md). **Security issues:** see
  [SECURITY.md](SECURITY.md), never a public issue.

> **Garmin.** Reading your data uses Garmin's official Personal API. Sending workouts to the
> watch uses the unofficial `python-garminconnect` library, which signs in with your Garmin
> password and is not allowed by Garmin's terms. It is off unless you turn it on
> (`GARMIN_UNOFFICIAL_ENABLED`), and the hosted app keeps it off.

The design — what this app is and why — lives in [`DESIGN.md`](./DESIGN.md). This file is
only how to run it. How we build it (agent workflow, testing, CI, cost/security rules) lives
in [`.vibe/`](./.vibe) — the skills, agents, and hooks loaded by Vibe sessions in this repo.

## Layout

```
apps/web/              TypeScript web app (React 18 + Vite 6 + vite-plugin-pwa): self-hosted PWA
                       (Capacitor store wrapper planned — DESIGN.md §16 step 8)
services/api/          FastAPI backend (Python 3.12, uv)
  app/coach/           orchestrator, intake/onboarding, planner, safety validator,
                       adaptation loops (short/medium/long), profile + memory
  app/integrations/    Garmin adapters behind the IntegrationAdapter seam (official Personal API
                       read, unofficial python-garminconnect push)
  app/llm/             LLMGateway: model-agnostic routing (anthropic | google | mistral),
                       per-request cost metering; no key ⇒ LLMNotConfiguredError and chat
                       is disabled (503 no_llm_key)
  app/knowledge/       curated knowledge packs + curation gate + RAG
  app/data/            Repository seam (memory:// | sqlite:// | postgresql://), observation
                       store, exercise-catalog loader
  app/routers/         REST endpoints (chat, plans, log, sync, adapt, readiness, usage, debug)
  app/tools/           export_session CLI (full session dump for debugging)
packages/exercise-db/  vendored public-domain exercise catalog (761 exercises) with Garmin enum
                       mapping + offline regen scripts (see the exercise-db skill in .vibe/)
deploy/                docker-compose (Coolify-friendly): db + api + web
.vibe/                 agent workflow: skills/, agents/, hooks.toml, prompts/
```

## Quickstart (dev)

### Nix + direnv (recommended)

```bash
direnv allow        # flake.nix pins uv + Node 22, sets UV_PYTHON=3.12, and uv-syncs the extras
cd services/api && uvicorn app.main:app --reload --port 8080   # http://localhost:8080/docs
cd apps/web && npm ci && npm run dev                            # http://localhost:5173 — open the LAN URL on your phone
```

### Without Nix

```bash
cd services/api
uv sync --extra llm --extra garmin --extra garmin-personal-api  # add --extra db for Postgres
uv run uvicorn app.main:app --reload --port 8080
uv run pytest                                                   # unit suite, no keys needed
cd apps/web && npm ci && npm run dev
```

Runs with **no API keys** — planning, validation, sync logic, calendar and logging all work,
but **chat is LLM-only**: without a key `POST /chat` returns 503 `no_llm_key` and the UI
pauses the composer behind an explicit "chat unavailable" banner (there is no stub or
deterministic coach). Add a key for the real LLM coach; add Garmin credentials for sync
(below).

## Testing

No mocks anywhere — tests are either unit tests for simple/deterministic components, or real
integration tests against the live LLM / Garmin APIs:

```bash
cd services/api
uv run pytest                                    # unit tests (no keys needed)
uv run pytest -m "llm or garmin" tests/integration   # REAL LLM + REAL Garmin (read-only)
```

- `tests/` — unit tests: pure components (planner, validator, diff, extractors, models,
  observation store, Garmin payload mappers, pull→fold) over real objects, plus real
  `TestClient` API flows on non-chat endpoints (auth, budget cap,
  version-checked apply, sync wiring). No mocks, no fixtures, no network.
- `tests/integration/` — real integration tests, marked `llm` / `garmin`. They self-skip
  without credentials and run with keys via `uv sync --extra llm --extra garmin-personal-api`.
  The maintainers run them with real keys outside this repository, never on pull requests;
  `ci.yml` runs the keyless suites.
- `apps/web/e2e/` — browser tests (Playwright): the production web build against the real
  API, keyless, in shared-token mode, on a fresh SQLite database. They walk onboarding taps
  to a plan, Today (tappable days, check-in), Plan, logging and You. No mocks. Run
  `cd apps/web && npx playwright install chromium && npm run e2e` (starts both servers
  itself; needs `uv`). CI runs them on every PR.

Full stack (Coolify / local): `docker compose -f deploy/docker-compose.yml up --build`

(services `db` = Postgres+pgvector, `api`, `web`; the web container's nginx proxies `/api/` to
the API and injects the `APP_TOKEN` bearer header; the DB port is never exposed).

## Versioning

The app follows [semantic versioning](https://semver.org). The repo-root `VERSION` file is
the single source; `/healthz` reports it and Settings shows it (plus the server's
version if the web bundle is older). PRs don't touch it: label a PR `minor` for a feature or
`major` for a breaking change (no label = patch), and after the merge master bumps the
version, tags it `vX.Y.Z` and deploys (`.github/workflows/release.yml`).

```sh
python3 scripts/version.py check   # VERSION is semver and every manifest agrees with it
```

## Configuration

Settings come from environment variables or `services/api/.env` (git-ignored; copy
`services/api/.env.example`).

| Variable | Default | What it does |
|---|---|---|
| `APP_ENV` / `TZ` | `production` / `Europe/Paris` | `dev`, `test`, `e2e` or `preview`; anything else (or unset) is production, with all its start-up checks. `.env.example` sets `dev` for local runs. Timezone for date arithmetic and the scheduled pull |
| `DATABASE_URL` | `sqlite:///./data/coach.db` | `memory://` (tests), `sqlite:///path`, or `postgresql://…` (needs the `db` extra) |
| `AUTH_MODE` | _(empty: inferred)_ | `oidc` (account sign-in), `token` (shared `APP_TOKEN`) or `local` (no token, loopback only; dev and tests). Production refuses anything but complete account sign-in unless `ALLOW_TOKEN_AUTH_IN_PRODUCTION=true` (docs/auth.md) |
| `APP_TOKEN` | _(empty; dev only)_ | Shared bearer token (token mode); fail-closed when set, loopback clients only when unset. Ignored with account sign-in on |
| `OPS_TOKEN` | _(empty)_ | Account sign-in only: a 32+ character owner token for operator scripts; every use is logged |
| `CORS_ORIGINS` | _(empty)_ | Extra browser origins allowed to call the API (the phone app's are built in) |
| `ACCOUNT_HASH_KEY` | _(empty)_ | Keys the fingerprint a deleted account keeps of its email (HMAC) |
| `LLM_PROVIDER` | `anthropic` | `anthropic`, `google`, or `mistral`; any other value (e.g. `offline`) ⇒ offline mode |
| `ANTHROPIC_API_KEY` / `GOOGLE_API_KEY` / `MISTRAL_API_KEY` | _(empty)_ | Key for the selected provider; empty ⇒ offline mode |
| `LLM_MONTHLY_BUDGET_USD` | `0` (no cap) | Per-user monthly LLM budget; at the cap `POST /chat` returns 429 budget-reached and the UI pauses chat |
| `GARMIN_PERSONAL_API_KEY` | _(empty)_ | Official Garmin Personal API key for **read** (activities, recovery, sleep, HRV). No email/password. Needs the `garmin-personal-api` extra. Get one at https://connect.garmin.com/app/settings/personalApiToken |
| `GARMIN_EMAIL` / `GARMIN_PASSWORD` | _(empty)_ | Garmin login (unofficial `python-garminconnect`, `garmin` extra) for **push** and pull fallback |
| `GARMIN_TOKENSTORE` | `./data/garminconnect` | Cached Garmin OAuth tokens |
| `CONTEXT_TOKEN_BUDGET` / `COMPACTION_TURN_THRESHOLD` / `RECENT_TURNS_VERBATIM` | `12000` / `16` / `6` | Chat context-discipline knobs |
| `COMPACTION_BATCH_MESSAGES` / `ROLLING_SUMMARY_MAX_TOKENS` | `6` / `800` | LLM rolling summary: re-summarize once this many older messages are uncovered; hard cap on its length |
| `LLM_TIMEOUT_SECONDS` | `30` | Per-request LLM timeout |

## Garmin sync

- **Read** (activities, recovery, sleep, HRV): official Personal API — set
  `GARMIN_PERSONAL_API_KEY` (and `uv sync --extra garmin-personal-api`). Endpoints:
  `POST /sync/garmin/pull`, `GET /recovery`. When credentials are configured, the API's
  background scheduler also pulls the last 3 days automatically every morning (~6am).
- **Push** (create + schedule workouts on the watch): unofficial lib — needs the `garmin`
  extra, `GARMIN_EMAIL`/`GARMIN_PASSWORD`, and a one-time token seeding:

  ```bash
  cd services/api
  uv run --extra garmin python -m app.integrations.garmin.seed_tokens   # prompts for MFA once
  ```

  Push via `POST /sync/garmin` — `dry_run=true` by default (builds and returns the Connect
  payloads without uploading); pass `dry_run=false` to really push.

## Debugging a run

Dump a whole session — every prompt and reply, plan versions, learnings, per-request cost:

```bash
cd services/api
uv run python -m app.tools.export_session               # Markdown transcript to stdout
uv run python -m app.tools.export_session --format json # machine-readable full dump
uv run python -m app.tools.export_session -o run.md     # write to a file
uv run python -m app.tools.export_session --conversation <id>   # one conversation only
```

It reads through the same `Repository` seam the app uses, so it works against any backend —
point `DATABASE_URL` at the store to inspect.

Garmin read-path health (credentials configured? Personal API SDK present in this
deployment? last pull outcome ok/error): `GET /sync/garmin/status` — also shown in the
app's Calendar tab. There are also debug endpoints: `POST
/debug/wipe` (wipe all user data) and `GET /debug/conversations` (conversation JSON dump;
in-memory backend only).
