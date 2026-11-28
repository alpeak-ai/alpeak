---
name: dev-workflow
description: "Load at the start of any build session. The dev playbook (formerly DEV_SETUP.md): golden rules, definition of done, working with agents, testing strategy, CI, cost control, security, toolchain, dogfooding, committing/branching, GitHub & CI secrets. Product contract is DESIGN.md; this skill is how we build it."
---

# Dev workflow (how we build)

`DESIGN.md` is the product truth — what the app is and why; only architect sessions edit it,
and only when reality diverges. `README.md` is how to run it. **This skill is how we build
it.** Process decisions live here as facts, the same way product decisions live in
`DESIGN.md`.

## 1. Golden rules

1. **Design-as-contract.** Every task starts by quoting the relevant `DESIGN.md` section and
   listing the invariants it must preserve. Tests that pin those invariants are written
   before the implementation (see `design-contract`).
2. **Deterministic core first.** Planner, safety validator, and feature extractors are pure
   functions — no I/O, no LLM (`deterministic-core`). The LLM proposes; the validator
   disposes (`DESIGN.md` §2.2, §10).
3. **One build step at a time, each green.** Follow `DESIGN.md` §16 in order (steps 1–6 are
   done). Parallelize within a step, never across steps.
4. **No mocks in tests.** Tests are either unit tests for simple/deterministic components
   (pure functions, models, real `TestClient` flows on non-chat endpoints)
   or real integration tests against the live LLM / Garmin APIs (`services/api/tests/integration/`,
   markers `llm` / `garmin`, self-skipping without credentials; CI runs them with secrets
   by the maintainers only — `integration-live.yml`). Never mock the LLM or Garmin.
5. **Secrets stay out of git, logs, and prompts.** `.env` is git-ignored and never read or
   written by agents — the user edits it themselves (template: `services/api/.env.example`)
   (`security-baseline`).

## 2. Definition of done (per build step)

A step is done when: unit test suite green (`cd services/api && uv run pytest`) · CI green
· the feature works against the self-hosted dev stack from the phone (LAN URL) ·
`uv run python -m app.tools.export_session` shows a clean evidence trail for what the step
changed · commit lands with a message naming the `DESIGN.md` section it implements.

## 3. Working with agents (Vibe)

- **One orchestrator session per workstream** (see the `orchestrator` agent in
  `.vibe/agents/`). The orchestrator owns the plan; it spawns child agents for subtasks and
  reviews their output against `DESIGN.md`.
- **Strict file ownership** to avoid conflicts: `services/api/app/coach` ·
  `services/api/app/integrations` · `apps/web` · `packages/exercise-db` — one worker per
  area at a time.
- **Parallel branches** go in git worktrees (`vibe --worktree`), never as two agents editing
  the same checkout.
- **Custom subagents** live in `.vibe/agents/`: `orchestrator` (plan owner),
  `reviewer` (tries to prove the change wrong and checks it against `DESIGN.md`),
  `test-writer` (unit tests first), `coach-worker`, `integration-worker`, `ui-worker`.
- **`/goal` with a token budget** per build step, so long steps stay on track and spend is
  visible.
- **Skills** (`.vibe/skills/`) carry the operational rules; **hooks** (`.vibe/hooks.toml`)
  enforce the mechanical ones: `design-contract`, `deterministic-core`, `plan-diff`,
  `adapter-seam`, `llm-eval`, `security-baseline`,
  `dev-workflow` (this one), `exercise-db`.
- **Reusable startup prompts** live in `.vibe/prompts/` (e.g. `/build-scaffold`).
- The repo root must be a **trusted folder** in Vibe (`/trusted-folders`) or `.vibe/` won't
  load.

## 4. Testing strategy

| Layer | How | Cost |
|---|---|---|
| Simple/deterministic components (validator, planner, diff, extractors, models, observation store, Garmin payload mappers, pull→fold) | Unit tests over real objects — no mocks: the real `ExerciseCatalog` over an explicit test set, real models, plain payload dicts into the pure mappers | free |
| API (non-chat endpoints, keyless) | FastAPI `TestClient` against `DATABASE_URL=memory://`: auth, chat status/budget-429 (chat itself is 503 keyless), version-checked apply, medium-loop preview, sync status wiring | free |
| Athlete journeys (keyless, end to end) | `tests/scenarios/` — realistic personas (generated multi-month Garmin histories + declared intake) driven through the real API/scheduler/planner/loops; asserts what the coach should conclude and do. Unmet DESIGN promises are pinned as strict `gap(...)` xfails (`pytest -rx` lists them). See `tests/scenarios/README.md` | free |
| Real LLM | `tests/integration/test_llm_live.py` (marker `llm`) — gateway calls + full chat spine against the live provider; needs `LLM_PROVIDER` + key; self-skips otherwise | real spend, small |
| Real Garmin | `tests/integration/test_garmin_live.py` (marker `garmin`) — read-only Personal API pulls + HTTP ingest/pull/recovery against the real account; needs `GARMIN_PERSONAL_API_KEY` + the `garmin-personal-api` extra | free (Garmin read) |

Commands: `cd services/api && uv run pytest` (unit; integration self-skips) ·
`uv run pytest -m "llm or garmin" tests/integration` (live, needs keys) · `uv run ruff check .` ·
`cd apps/web && npm run typecheck` (tsc). The web app has no mock e2e suite anymore — the
API-level integration tests cover the chat spine end to end.

## 5. CI

`.github/workflows/ci.yml` runs on PRs and `master` with no secrets: lint (`uv run ruff
check`, `npm run typecheck`) → dependency audits (`pip-audit`, `npm audit --audit-level=high`)
→ unit pytest (`DATABASE_URL=memory://`; the live integration tests self-skip without keys)
→ `docker compose -f deploy/docker-compose.yml build`, plus a `version` job
(`scripts/version.py check`: `VERSION` is semver and the manifests agree with it; see §10).
`.github/workflows/integration-live.yml` runs the real LLM + Garmin integration tests with
secrets by the maintainers (push to `master` / manual dispatch, never `pull_request`).
`.github/workflows/release.yml` bumps + tags the version after a green CI on `master`, then
`.github/workflows/deploy.yml` triggers the Coolify webhook.

### PR monitoring & merge policy (every session)

- Whenever a session opens or updates a PR, it **always monitors that PR's CI until green**:
  poll with `gh pr checks <n> --repo alpeak-ai/alpeak --watch` (or `gh run list --branch <head>`),
  on failure read the logs (`gh run view <run-id> --log-failed`), find the evidence-backed root
  cause, push a focused fix to the PR branch, and repeat until every required check passes.
- A PR is merged to `master` **only when all checks are green** (branch protection enforces this
  too): mark it ready (`gh pr ready <n>`) then `gh pr merge <n> --repo alpeak-ai/alpeak --merge`.
- Never merge with red or pending checks, never force-push to bypass protection, and never delete
  a PR's head branch. If a check fails for reasons unrelated to the PR (pre-existing breakage on
  `master`), surface it to the user instead of merging blindly.
- After merging, the branch's work is on `master` and CI re-runs there (`integration-live.yml`
  and the Coolify deploy trigger on push to `master`).

## 6. Cost control

- No LLM key in dev/unit-tests/CI ⇒ chat is disabled (503), everything else runs, and
  ~zero spend while iterating; the live integration tests are the only place real provider
  spend happens.
- Production prompts: caching on the stable prefix, cheap-model routing for chat/intake
  (`app/llm/routing.py`), per-request metering at `GET /usage`.
- Per-user hard cap `LLM_MONTHLY_BUDGET_USD`; at the cap, `POST /chat` returns 429
  budget-reached and the UI pauses chat (`DESIGN.md` §2.10, §8).
- Agent runs that might loop get `--max-price` / `--max-tokens`.
- Mistral API keys and usage/billing are managed in Mistral Studio / La Plateforme; use the
  EU endpoint (`api.eu.mistral.ai`) for data residency.

## 7. Security baseline

Covered in depth by the `security-baseline` skill: `APP_TOKEN` fail-closed, DB port never
exposed, TLS via Coolify in deploy; gitleaks + built-in secret patterns in the `post_agent`
hook (`.vibe/hooks.toml`) on changed files; `.gitignore` covers `.env`, `data/`, Garmin
tokenstores; no secrets in prompts, logs, or `export_session` output; dependency audits in
CI; per-user encrypted secrets only arrive with the SaaS step (`DESIGN.md` §14).

## 8. Environment & toolchain

- Nix + direnv recommended (`direnv allow`; `flake.nix` pins `uv`, `nodejs_22`, `git`, sets
  `UV_PYTHON=3.12`, and on entry runs `uv sync --extra llm --extra garmin` in
  `services/api`). Without Nix: `uv` in `services/api` —
  `uv sync --extra llm --extra garmin --extra garmin-personal-api` (add `--extra db` for
  Postgres) — and `npm ci` in `apps/web`. See the `README.md` quickstart.
- API: `cd services/api && uvicorn app.main:app --reload --port 8080` · tests: `uv run pytest`.
- Web: `cd apps/web && npm run dev` — open the LAN URL on the phone (Vite binds the host).
- Config via env or `services/api/.env` (copy `.env.example`; never commit it).

## 9. Dogfooding loop (the real eval)

Self-host with `docker compose -f deploy/docker-compose.yml up --build`, use the app daily
from the phone, and weekly review `uv run python -m app.tools.export_session` (Markdown or
JSON) — evidence trails, plan diffs, per-request cost. What the review surfaces goes into
the next build step's task.

## 10. Committing & branching

- Small commits; message names the `DESIGN.md` section implemented.
- **Semantic versioning:** `VERSION` (repo root) is the single source of the app version.
  PRs never change it: label a PR `minor` (user-visible feature) or `major` (breaking
  change: API contract, stored data, required config), no label = `patch`. After the merge
  and a green CI, `.github/workflows/release.yml` runs `scripts/version.py release`, which
  bumps `VERSION` and mirrors it into `services/api/pyproject.toml`, `uv.lock`,
  `apps/web/package.json`, `package-lock.json` and the Xcode project, then commits
  `Release X.Y.Z`, tags `vX.Y.Z`, and production deploys. The API reports it on `/healthz`
  (`app/version.py`); the web bundle bakes it at build time (`__APP_VERSION__`, vite.config)
  and Settings shows it, plus the server's version when the two differ. CI's `version`
  job runs `scripts/version.py check` (files agree). On a conflict in a version file, take
  `master`'s.
- Always commit with the Mistral Vibe footer (`Generated by Mistral Vibe.` +
  `Co-Authored-By: Mistral Vibe <vibe@mistral.ai>`).
- Design and scaffolding commits go straight to `master`; application features may go on a
  `vibe/<topic>` branch + PR when a review pass is wanted.
- Never push without the user saying so; one push per session per branch unless
  pre-authorized.

## 11. GitHub, remote agents & CI secrets

- **The repo lives on GitHub, private:** `gh repo create ai_gym_coach --private --source . --remote origin --push`
  (or create it on the web, then `git remote add origin …`). `gh auth login` needs the `repo`
  scope; once set, Vibe's `/pr` footer monitoring and the GitHub connector work in every
  session.
- **Cloud remote agents** (Vibe Code Web / Le Chat, from phone or browser) pin a GitHub
  project to this repo and work in managed sandboxes. Sandboxes get the **code only** — no
  `.env`, no `data/`, no Garmin tokens (all git-ignored), which matches the `DESIGN.md` §6
  locality posture. Use them for code-only work (refactors, unit tests — the default pytest
  run needs no keys) ending in a PR; anything needing real keys or user data (the
  `llm`/`garmin` integration tests) runs in a local laptop session. Remote agents bill against the Mistral plan (Pro/Team/Enterprise);
  local sessions bill against your own API key.
- **CI secrets** live in GitHub *Settings → Actions → Secrets and variables* — never in the
  repo. `ci.yml` needs none (unit tests only); `integration-live.yml` and `deploy.yml` use the
  provider keys, `GARMIN_PERSONAL_API_KEY`, registry and Coolify secrets (maintainers
  only, never on PRs).
- Branch protection on `master` (require green CI).

## 12. Where things live

| Question | Answer |
|---|---|
| What is the product and why? | `DESIGN.md` (architect-only edits) |
| How do I run it? | `README.md` |
| How do we build it? | this skill (`dev-workflow`) + the other `.vibe/skills/` |
| What rules do agents follow per role? | `.vibe/agents/` |
| What is enforced mechanically? | `.vibe/hooks.toml` + CI |
| How do I kick off a standard session? | `.vibe/prompts/` (e.g. `/build-scaffold`) |
| How do I regenerate the exercise catalog? | `exercise-db` skill (`.vibe/skills/`) |
| Where does the code live / PRs flow? | GitHub, private repo; PR monitoring in Vibe (`/pr`) |
