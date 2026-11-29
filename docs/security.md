# Security of the build, deploy and server setup

What protects the code path from a branch to production, and the data at rest. App-level
security (sign-in, cost limits, coach safety, web headers) lives with those features.

## Where code runs

| Runs | Where | Holds |
| --- | --- | --- |
| CI (`ci.yml`): lint, tests, audits, secret scan, image builds, backup round trip | GitHub-hosted, read-only token | nothing |
| Release (`release.yml`) | GitHub-hosted | the built-in token that pushes the release commit + tag |
| Production deploy | GitHub-hosted, in the protected `production` environment: `master` only, a maintainer approves each run | a deploy-only server token; the job joins the private network with no stored key (GitHub proves the repo and environment) and can reach only the server's deploy port |
| Live tests, evals, previews, site | the maintainers' private tooling, outside this repository | provider keys |

Nothing in this repository runs on a self-hosted runner, and no workflow that a pull
request can change holds a secret. A fork's pull request runs `ci.yml` only, after a
maintainer approves it.

## Guards in the repo

- **Actions pinned to commit SHAs**; Dependabot (`.github/dependabot.yml`) bumps them,
  the base images and the lockfiles weekly. `scripts/check_supply_chain.py` (run by the
  keyless tests) fails a PR that adds an unpinned action, a workflow without a
  `permissions:` block, `curl -k`, a secret written into a `run:` script, a floating base
  image or an unlocked install.
- **Least-privilege tokens**: every workflow starts at `contents: read`; only the jobs that
  write (release push, test-build release, preview comment) get more. Checkouts don't keep
  the token (`persist-credentials: false`) except where a job pushes.
- **Only green commits ship**: `release.yml` releases the commit whose CI passed, and steps
  aside when a newer merge landed (that merge's release ships both). `deploy.yml` deploys
  only when master's tip is that tagged release.
- **Previews can't change the server**: a preview is never built for a PR that touches
  `deploy/`, a Dockerfile, a `.dockerignore` or an image entrypoint: a compose file decides
  host mounts and privileges. Fork PRs never get a preview.
- **Verified TLS to Coolify** (no `curl -k`). For an internal address with a private CA,
  set the repo variable `COOLIFY_CA_FILE` (path on the runner), or reach Coolify through
  `tailscale serve`, which has a valid certificate.
- **Images**: base images pinned by digest; the API installs exactly `uv.lock`
  (`uv sync --frozen`), the web `npm ci`; `pip-audit` checks the production extras and
  `npm audit` both web packages; each Dockerfile sends only what it needs
  (`<Dockerfile>.dockerignore`).
- **Containers**: the API runs as an unprivileged user (the entrypoint hands `/data` over,
  then drops privileges), with all capabilities dropped but that handover's, and
  `no-new-privileges` on every service.
- **Secret scan** (gitleaks) on every PR and master push.
- **Test builds for the phone** are signed with a private key from Actions secrets, never
  the committed debug key (docs/native.md).

## Data at rest

- **Garmin tokens** are encrypted with `GARMIN_TOKEN_KEY` (Fernet). An existing plain token
  file is encrypted on its next use. Keep the key with the other Coolify env vars (it must
  move with the tokens).
- Once the Garmin connection is made in the app, `GARMIN_EMAIL` / `GARMIN_PASSWORD` are
  removed from the production env: the tokens refresh themselves.
- **Backups**: nightly, encrypted, off-site, with a monthly restore check
  (docs/backups.md). On the cloud VM, use the provider's encrypted volumes too.

## Reporting a vulnerability

Privately, through GitHub's "Report a vulnerability" button: see [SECURITY.md](../SECURITY.md).
