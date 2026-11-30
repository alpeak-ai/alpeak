# Contributing to Alpeak

Thanks for wanting to help. Issues and pull requests are welcome.

## Before you start

- **Security problems** go through private reporting, never a public issue: see
  [SECURITY.md](SECURITY.md).
- For anything larger than a fix, open an issue first so we can agree on the shape.
- [DESIGN.md](DESIGN.md) is the product contract: what the app is and why. A change that
  goes against it needs a design discussion first.

## Contributor agreement

Before your first pull request can be merged, you sign the
[Contributor License Agreement](CLA.md) once. A bot comments on your pull request with a
link; it takes a minute. You keep the copyright on what you write; the agreement lets the
project use it, including under other licenses later.

## How we work

- **No mocks.** Tests are unit tests over real objects, or real integration tests against
  the live services (run by the maintainers with real keys). See the Testing section of the
  [README](README.md).
- **Keyless CI.** Everything in `.github/workflows/ci.yml` runs without secrets: lint, type
  check, unit and scenario tests, browser tests, audits, image builds. It must be green.
- **Plain words for people.** Anything a user reads says what it means for their training,
  never how the app works inside.
- **Versioning.** Don't edit `VERSION`; label the pull request `minor` or `major` if it is
  more than a fix. The release workflow bumps and tags after the merge.
- **Small pull requests**, one goal each, with a description of what changed and why.

## Running it

See the Quickstart in the [README](README.md). The keyless test suites:

```bash
cd services/api && uv run --extra llm --extra garmin --extra db pytest -q -n auto  # parallel, as CI
cd apps/web && npm ci && npm run typecheck && npm run e2e
```

## Code of conduct

Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).
