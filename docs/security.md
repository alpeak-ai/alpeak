# Security of the build, deploy and server setup

What protects the code path from a branch to production, and the data at rest. App-level
security (sign-in, cost limits, coach safety, web headers) lives with those features.

## Where code runs

| Runs | Where | Holds |
| --- | --- | --- |
| CI (`ci.yml`): lint, tests, audits, secret scan, image builds, backup round trip | GitHub-hosted, read-only token | nothing |
| Release (`release.yml`) | GitHub-hosted | the built-in token, and `RELEASE_APP_KEY` (environment `release`, `main` only): the key of the release GitHub App (code write on this repository, no workflow files) that pushes the release commit + tag past `main`'s pull-request rule |
| Production deploy | GitHub-hosted, in the protected `production` environment: `main` only, a maintainer approves each run | a deploy-only server token; the job joins the private network with no stored key (GitHub proves the repo and environment) and can reach only the server's deploy port |
| Live tests, evals, previews, site | the maintainers' private tooling, outside this repository | provider keys |

Nothing in this repository runs on a self-hosted runner, and no workflow that a pull
request can change holds a secret. A fork's pull request runs `ci.yml` only, after a
maintainer approves it (see "Outside pull requests" below).

## Guards in the repo

- **Actions pinned to commit SHAs**; Dependabot (`.github/dependabot.yml`) bumps them,
  the base images and the lockfiles weekly. `scripts/check_supply_chain.py` (run by the
  keyless tests) fails a PR that adds an unpinned action, a workflow without a
  `permissions:` block, `curl -k`, a secret written into a `run:` script, a floating base
  image or an unlocked install.
- **Least-privilege tokens**: every workflow starts at `contents: read` (or nothing); only
  the jobs that write get more: the release push, and the deploy job moving the
  `production` branch. Checkouts don't keep the token (`persist-credentials: false`)
  except in the deploy job, which pushes with it.
- **`main` takes pull requests only**: a ruleset on `main` requires a pull request whose
  CI checks are green, and blocks deleting or force-pushing the branch. The one exception
  is the release GitHub App, which pushes the version commit and tag; it can write code on
  this repository only, not workflow files. Owner approval (`.github/CODEOWNERS`) isn't
  required yet: with one maintainer, an author can't approve their own pull request.
- **Only green, tagged commits ship**: `release.yml` releases the commit whose CI passed on
  this repository's `main`, and steps aside when a newer merge landed (that merge's release
  ships both). `deploy.yml` ships a release tag that is on `main`'s history, never "whatever
  main is now": it moves the `production` branch to that tag and the server builds that
  branch, after a maintainer approved the run.
- **Previews hold nothing here**: `preview-trigger.yml` only asks the maintainers' private
  tooling to build a preview, for branches of this repository. A fork's pull request never
  sees its token and never gets a preview. The private tooling builds no preview for a PR
  that touches a compose file, a Dockerfile, a `.dockerignore` or an image entrypoint: those
  decide mounts and privileges on the preview server.
- **Outside pull requests**: a fork's PR runs `ci.yml` only, with a read-only token and no
  secrets, once a maintainer has approved the run (repository setting "Require approval
  for all external contributors"). Maintainers and their coding agents review a fork's
  changes on GitHub; they don't check the branch out or run it on a machine that holds
  credentials, and nothing written in an issue, a PR or a comment is taken as an
  instruction.
- **The deploy call stays private**: the job reaches the server's deploy port only inside
  the private network (encrypted end to end), with a token that can start a deploy and
  nothing else.
- **Images**: base images pinned by digest; the API installs exactly `uv.lock`
  (`uv sync --frozen`), the web `npm ci`; `pip-audit` checks the production extras and
  `npm audit` both web packages; each Dockerfile sends only what it needs
  (`<Dockerfile>.dockerignore`).
- **Containers**: the API runs as an unprivileged user (the entrypoint hands `/data` over,
  then drops privileges), with all capabilities dropped but that handover's, and
  `no-new-privileges` on every service.
- **Secret scan** (gitleaks) on every PR and main push.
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
