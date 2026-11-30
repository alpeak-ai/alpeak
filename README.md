# Alpeak

An AI strength coach that adapts to you. You tell it your goal, your week and your
equipment; it builds a training plan, explains every choice, and changes the plan as it
learns what works for you. Every coaching rule rests on published research, and the
code, not the AI, enforces it.

[alpeak.ai](https://alpeak.ai) · [Self-host it](#self-host-it) · [Contribute](CONTRIBUTING.md)

> **Status:** early. The hosted app opens by invitation; the code here is what it runs,
> nothing more and nothing less. Expect rough edges and fast changes.

## What it does

- **A coach you talk to.** Chat about your goal, injuries, schedule or a bad night's sleep;
  the coach answers and adjusts your plan, and tells you what changed and why.
- **A plan built for you.** Weekly structure, exercises, sets, reps and rest come from your
  goal, experience and equipment, and progress week to week.
- **It learns from you.** What you say and what you log build a profile of you: likes and
  dislikes, how you recover, what you can do. You can see and edit all of it.
- **Science you can check.** The rule book and knowledge packs cite their studies
  (DOIs), and deterministic checks keep every plan inside them, whatever the AI suggests.
- **Your watch.** Pulls your activities, sleep and recovery from Garmin, and can send
  workouts to the watch (see [Garmin](#garmin)).
- **On your phone.** Installs as a web app, or builds as an iOS and Android app (neither
  is in the app stores yet). The Android app reads your workouts, sleep, resting heart rate
  and heart rate variability from Health Connect each time you tap Sync; it never writes
  there. Reading Apple Health on iPhone is written the same way but not yet tried on a real
  iPhone. See [the phone app](docs/native.md#apple-health-and-health-connect).

## Hosted or self-hosted

- **Hosted** at [alpeak.ai](https://alpeak.ai): accounts, the official Garmin connection,
  phone apps from the stores, and the research kept up to date. This is how the project is
  paid for.
- **Self-hosted**: everything in this repository runs on your own machine with Docker
  Compose, for you or your household. You bring your own AI key.

## Self-host it

You need Docker with Compose, and a key for one AI service (Mistral, Anthropic or Google).
Without a key everything works except chatting with the coach.

```bash
git clone https://github.com/alpeak-ai/alpeak.git && cd alpeak
cp deploy/selfhost.env.example .env        # fill in the values; each line says how
docker compose -f docker-compose.yml -f deploy/selfhost.compose.yml up -d --build
```

Open http://localhost:8080. This setup has no accounts: everyone who can reach that address
is you, so it listens on this machine only. To use it from your phone, reach it through a
VPN such as Tailscale, or an HTTPS reverse proxy with its own sign-in. For several people
with their own accounts, see [docs/auth.md](docs/auth.md).

Nightly encrypted backups are built in and off until you configure them:
[docs/backups.md](docs/backups.md). Every setting is listed in
[`deploy/.env.example`](deploy/.env.example).

### Garmin

- **Reading** activities, sleep, HRV and recovery uses Garmin's official Personal API: set
  `GARMIN_PERSONAL_API_KEY`
  ([get one here](https://connect.garmin.com/app/settings/personalApiToken)). The app pulls
  the last 3 days every morning.
- **Sending workouts to the watch** uses the unofficial
  [`python-garminconnect`](https://github.com/cyberjunky/python-garminconnect) library,
  which signs in with your Garmin password. **Garmin's terms don't allow it**, so use it at
  your own risk; turn it off with `GARMIN_UNOFFICIAL_ENABLED=false`. The hosted app keeps
  it off.

## Develop

The stack: FastAPI on Python 3.12 (uv) for the API, React with Vite as a PWA for the web
app, Capacitor for the phone apps, Postgres (SQLite works for development).

```bash
# With Nix + direnv: `direnv allow` pins uv, Node 22 and Python 3.12. Otherwise install uv and Node 22.
cd services/api
uv sync --extra llm --extra garmin --extra garmin-personal-api   # add --extra db for Postgres
cp .env.example .env                                             # APP_ENV=dev, add an AI key
uv run uvicorn app.main:app --reload --port 8080                 # http://localhost:8080/docs

cd apps/web && npm ci && npm run dev                             # http://localhost:5173
```

### Tests

There are no mocks: tests use real objects, or the real services.

```bash
cd services/api && uv run --extra llm --extra garmin --extra db pytest -q -n auto   # no keys needed
cd apps/web && npm run typecheck                 # types
cd apps/web && npx playwright install chromium && npm run e2e   # browser tests, real API
```

Tests against the live AI and Garmin services (`tests/integration`, markers `llm` and
`garmin`) skip without keys; the maintainers run them separately. CI on every pull
request runs everything that needs no secret: lint and types, unit, scenario and browser
tests, dependency audits, a secret scan and the Docker builds.

### Where things are

```
services/api/          the API (FastAPI)
  app/coach/           the coach: conversation, planner, safety checks, adaptation, profile
  app/rulebook/        the research rules every plan must pass, with their sources
  app/knowledge/       knowledge packs the coach reads from
  app/llm/             one gateway for the AI services, with cost metering and budgets
  app/integrations/    Garmin
  app/data/            storage (memory, SQLite, Postgres)
apps/web/              the web app, plus ios/ and android/ phone shells (Capacitor)
packages/exercise-db/  the exercise catalog and its build scripts
site/                  the public website
deploy/                Compose files, backups
docs/                  how parts of the system work (auth, backups, deploys, security, ...)
```

[`DESIGN.md`](DESIGN.md) is the product contract: what the app is and why. Coding agents
working in this repository follow [`AGENTS.md`](AGENTS.md) and the skills in
[`.vibe/`](.vibe).

Versions follow [semantic versioning](https://semver.org) from the root `VERSION` file.
Pull requests don't edit it: label one `minor` or `major` when it is more than a fix, and
the release workflow bumps and tags after the merge.

## Contributing

Issues and pull requests are welcome; [CONTRIBUTING.md](CONTRIBUTING.md) says how. Your
first pull request asks you to sign the [Contributor License Agreement](CLA.md) once.
Report security problems privately, never in a public issue: [SECURITY.md](SECURITY.md).

## License

The code is under the [GNU AGPL v3](LICENSE): you can run, change and share it, and if you
offer a changed version to others over a network, you share your changes too. The
coaching knowledge text and the rule book are under [CC BY 4.0](LICENSES/CC-BY-4.0.txt).
See [NOTICE](NOTICE) for the details and [THIRD_PARTY.md](THIRD_PARTY.md) for content
made by others.

The Alpeak name and logo are not covered by either license: if you run a changed version
for other people, give it your own name ([TRADEMARKS.md](TRADEMARKS.md)).
