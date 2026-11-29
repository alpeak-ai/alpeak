# Deploys without downtime

A release reaches production without a gap: the new API and web app start next to the old
ones, take traffic once healthy, and the old ones finish what they were doing and stop.
Old and new code run side by side for a few seconds on every deploy, so every change
follows AGENTS.md rule 7.

## Layout

Production is three Coolify resources on one server, all on the server's `coolify` network:

| Resource | Coolify type | What | Updated by a release |
| --- | --- | --- | --- |
| `alpeak-api` | Dockerfile app (`services/api/Dockerfile`, base directory `/`) | the API, `/data` persistent storage | yes, rolling |
| `alpeak-web` | Dockerfile app (`apps/web/Dockerfile`, base directory `/`) | nginx + the web app, serves `app.alpeak.ai` and proxies `/api` | yes, rolling |
| `alpeak-data` | Docker Compose (`deploy/prod/data.compose.yml`) | Postgres + nightly backups | no (only for a Postgres or backup change) |

PR previews and local runs keep the one `docker-compose.yml` stack: nobody needs a
gap-free deploy there.

How it fits together:

- `alpeak-web` reaches the API by the API app's **network alias** (`alpeak-api`, set under
  the app's network settings), through `API_UPSTREAM=alpeak-api:8080`. nginx looks the
  alias up again every 5 s, so during a deploy it finds whichever copy answers and retries a
  read on the other one (`apps/web/nginx.conf`).
- `alpeak-api` reaches Postgres at the data stack's `db` container name (Coolify names it
  `db-<resource uuid>`; "Connect To Predefined Network" and "Consistent Container Names"
  are on for that stack), in `DATABASE_URL`. Without consistent names Coolify adds a
  timestamp to compose container names and the API can't find `db`. Only `alpeak-data` has
  them: the two apps keep generated names, or rolling updates turn off.
- `alpeak-data` has base directory `/deploy/prod` and compose file `/data.compose.yml`, so
  the backup service's build context `../..` resolves to the repository root.
- The API's variables are runtime only (not build arguments), so secrets never reach an
  image layer.
- Rolling updates stay on only while neither app has a host port, a fixed or custom
  container name, or a fixed IP ([Coolify: rolling updates](https://coolify.io/docs/applications/deployments/rolling-updates)).
  Coolify waits for the image's health check (`HEALTHCHECK` in each Dockerfile, checked
  every second while a copy starts) before the new copy takes traffic, and keeps the old
  one if the new one never gets healthy.
- On stop, the API finishes requests in flight for up to 25 s (`uvicorn
  --timeout-graceful-shutdown 25`); set the app's stop grace period to 30 s.
- Only one API copy runs the background jobs (a Postgres advisory lock), and the order of
  chat messages comes from a Postgres sequence, so the overlap is safe (PR #16).
- If no API answers at all, the web app shows "Alpeak is updating" and retries reads, and
  writes say to try again in a moment (`apps/web/src/lib/updating.ts`).

## Environment variables

Each variable lives only on the resource that reads it:

- `alpeak-api`: everything the `api` service lists in `docker-compose.yml`, with
  `DATABASE_URL=postgresql+psycopg://coach:<password>@db-<data uuid>:5432/coach`.
- `alpeak-web`: `APP_ENV`, `OIDC_ISSUER`, `HSTS_MAX_AGE`, `REAL_IP_FROM`, `REAL_IP_HEADER`,
  `API_UPSTREAM=alpeak-api:8080`; build argument `VITE_API_URL=/api`.
- `alpeak-data`: `POSTGRES_PASSWORD`, the `RESTIC_*` and `BACKUP_*` settings, `TZ`,
  `APP_ENV`, `DBDATA_VOLUME` (the Docker volume holding Postgres's files) and
  `APIDATA_VOLUME` (the Docker volume name of the API app's `/data` storage, so the backup
  still includes it).

## Moving production to this layout (once)

Done on 2026-11-29 (about 11 minutes of downtime, 20:57 to 21:08 UTC, most of it fixing the
two Coolify settings above). The steps, for a rebuild:

1. Create `alpeak-data` from `deploy/prod/data.compose.yml` with the current stack's data
   variables, "Connect To Predefined Network" on. Don't deploy it yet.
2. Stop the old stack. Its volumes are reused by name, nothing is copied:
   `DBDATA_VOLUME` = the old stack's Postgres volume, and the API app's `/data` storage
   is given the old `apidata` volume's name. Never run the old and new Postgres at once on
   the same volume, and never delete the old resource with its volumes.
3. Deploy `alpeak-data`; check `pg_isready` and the backup container's start log.
4. Create `alpeak-api` (network alias `alpeak-api`, persistent storage `/data` on the old
   `apidata` volume, no domain,
   stop grace 30 s), set its variables, deploy, and check `/healthz` from the server.
5. Create `alpeak-web` with the domain `https://app.alpeak.ai`, set its variables, deploy.
6. Check the live site, sign-in and a chat turn. Leave the old stack stopped; delete it
   (without its volumes, which the new resources now use) once the first nightly backup
   from `alpeak-data` has gone through.
7. Point the deploy job at the two apps (`COOLIFY_API_APP_UUID`, `COOLIFY_WEB_APP_UUID`,
   `PRODUCTION_URL` in the `production` environment) and delete `COOLIFY_APP_UUID`. The job
   refuses to run without the two app ids and never deploys the old stack: started again,
   it would open the same Postgres volume as `alpeak-data`.

## Checking a deploy

The deploy job checks the public address twice a second during every deploy
(`scripts/deploy-probe.sh`, `/api/healthz` and `/`) and fails if any request answers
anything but 200. At the switch, an API redeploy saw 214 requests, all 200.
