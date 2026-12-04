# Self-hosting

Run Alpeak on your own computer or server, for yourself. You bring a key for an AI
service, or your own model. Without one, everything works except chatting with the coach.

## What you need

- Docker with Compose v2 (`docker compose version`) and git, on Linux, macOS or Windows
  (WSL 2), on a 64-bit x86 or ARM machine.
- Memory: the app and its web server use under 100 MB together when idle; 1 GB of RAM is
  enough. Building the images yourself (instead of the ready-made ones) needs more.
- Disk: about 650 MB for the images, plus your data (small: plans, logs and chat).

## Quick start

```bash
git clone https://github.com/alpeak-ai/alpeak.git && cd alpeak
./alpeak init      # makes the secrets, asks which AI service and its key
./alpeak up        # then open http://localhost:8080
```

`./alpeak init` writes everything to `.env` in that folder: keep it private, and back it up
with your password manager. Your data is one SQLite file in a Docker volume; nothing else
to run.

There are no accounts in this setup: whoever can reach the address is you. That's why it
listens on this machine only (`WEB_PORT=127.0.0.1:8080`). To use it from your phone, see
[From your phone](#from-your-phone), not a public port.

| Command | Does |
| --- | --- |
| `./alpeak up` | Starts it, or applies a changed `.env`. Uses the ready-made images of the release you're on, else builds them here. `--build` always builds. |
| `./alpeak update` | Moves to the latest release and restarts on it. Your data stays. |
| `./alpeak check` | Checks `.env`, tries the AI key (a free call that lists the models) and the running app. |
| `./alpeak logs` | Follows the logs. |
| `./alpeak backup` | Writes a copy of your data to `backups/` (the last 14 are kept). |
| `./alpeak restore FILE` | Puts a copy back, replacing what's there now. |
| `./alpeak stop` | Stops it. Your data stays (Docker volumes). |

## The AI service

Set by `./alpeak init`, or by hand in `.env` (then `./alpeak up`):

| `LLM_PROVIDER` | Key | Notes |
| --- | --- | --- |
| `mistral` | `MISTRAL_API_KEY` | Uses Mistral's EU endpoint unless `MISTRAL_SERVER_URL` says otherwise. |
| `anthropic` | `ANTHROPIC_API_KEY` | |
| `google` | `GOOGLE_API_KEY` | |
| `openai_compatible` | `OPENAI_COMPATIBLE_API_KEY` (if it needs one) | Any service or model that speaks the OpenAI Chat Completions API: your own with Ollama or vLLM, or a hosted one. Set `OPENAI_COMPATIBLE_BASE_URL` and `OPENAI_COMPATIBLE_MODELS`. |

**Your own model.** With Ollama on the same machine, the address is
`http://host.docker.internal:11434/v1` (it works on Linux too) and the model is the name
Ollama shows, e.g. `OPENAI_COMPATIBLE_MODELS=llama3.1:8b`. Ollama listens on 127.0.0.1 by
default, which the container can't reach: start it with `OLLAMA_HOST=0.0.0.0`. The app
needs a price for every model it uses; for your own, `OPENAI_COMPATIBLE_PRICES=llama3.1:8b=0/0`.
Small models coach noticeably worse than the hosted services: plans stay correct (the code
checks them), but the conversation is weaker.

**Cost.** You pay the AI service for what the coach uses. Set a monthly spend limit in the
service's own console, and optionally `LLM_MONTHLY_BUDGET_USD` (the app stops calling the
model once it's reached; 0 = no cap). See [cost-control.md](cost-control.md).

## From your phone

Installing the app on a phone needs HTTPS. Keep the port closed to the internet and use one
of these:

**Tailscale (simplest).** Install Tailscale on the server and on your phone, signed in to
the same account. In the Tailscale admin console, turn on MagicDNS and HTTPS certificates
(DNS page). Then on the server:

```bash
tailscale serve --bg 8080
```

It prints the address, `https://<machine>.<your-tailnet>.ts.net`. Open it on your phone
and add it to the home screen. Only your own devices can reach it. Stop with
`tailscale serve reset`.

**Your own reverse proxy** (Caddy, Traefik, nginx) with a real certificate. Because this
setup has no accounts, the proxy must ask for a password itself, or anyone who finds the
address is you. A Caddy example, after `caddy hash-password`:

```
coach.example.com {
    basic_auth {
        me <the hash>
    }
    reverse_proxy 127.0.0.1:8080
}
```

Then tell the app its name: `ALLOWED_HOSTS=coach.example.com` in `.env`, and
`./alpeak up`. Without accounts the app answers only to names nobody else can point at your
machine (localhost, an IP address, a home-network name, Tailscale's `.ts.net`) and the ones
you list, so a website you visit can't reach it under a name of its own.

The app trusts the visitor's address and scheme from proxies on private networks
(the Docker host included). If your proxy reaches it from a public address, list it in
`REAL_IP_FROM` (see [deploy/.env.example](../deploy/.env.example)).

## Updates

`./alpeak update` moves the checkout to the newest release (a git tag) and restarts. The
database keeps working across releases on its own: there is no migration step. To stay on
one release, `git checkout v1.53.0` and `./alpeak up`.

## Backups

Backing up is yours to set up. `./alpeak backup` writes one complete copy of your data
(made safely while the app runs) to `backups/` in this folder; point your usual backup tool
at that folder, and run it from cron for a daily copy:

```
15 3 * * * cd /path/to/alpeak && ./alpeak backup
```

`./alpeak restore backups/alpeak-<date>.tar.gz` puts one back.

## Postgres instead of SQLite

For several people, or if you prefer it: `DATABASE=postgres` in `.env`, then `./alpeak up`
starts a Postgres container too (`POSTGRES_PASSWORD` is already made). `./alpeak backup`
then writes a Postgres dump. It also enables the built-in nightly encrypted off-site
backups, used by the hosted service: [backups.md](backups.md). Switching doesn't move
existing data: back up first, and enter it again or restore into the same kind of database.

## Several people with their own accounts

Possible, with Postgres (above) and sign-in through ZITADEL (cloud or self-hosted): see
[auth.md](auth.md).
Every setting is listed in [deploy/.env.example](../deploy/.env.example).

## Without the script

```bash
cp deploy/selfhost.env.example .env    # fill in the secrets (openssl rand -hex 32) and a key
docker compose -f docker-compose.yml -f deploy/selfhost.compose.yml up -d
```

Add `--build` to build the images here. For Postgres: `--profile postgres` and
`DATABASE_URL=postgresql+psycopg://coach:<POSTGRES_PASSWORD>@db:5432/coach` in `.env`.

## When something's wrong

- **`./alpeak check`** first: it names a missing or malformed setting, a refused AI key,
  or a database that doesn't answer.
- **"Cross-site request refused" when saving:** open the app at one address and stay on
  it; a proxy in front must pass the address the browser used (`Host`, or
  `X-Forwarded-Host`) and `X-Forwarded-Proto`.
- **Port 8080 is taken:** `WEB_PORT=127.0.0.1:8090` in `.env`, then `./alpeak up`.
- **The coach says it's unavailable:** no key, or the key was refused; `./alpeak check`
  says which. Logs: `./alpeak logs`.
- **Your own model doesn't answer:** `OLLAMA_HOST=0.0.0.0` (above), and the model name in
  `OPENAI_COMPATIBLE_MODELS` exactly as Ollama lists it.
