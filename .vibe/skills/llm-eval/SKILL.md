---
name: llm-eval
description: "Load before any run that might call a live LLM. Live LLM happens only in the real integration tests (tests/integration/, marker `llm`) — never in dev default, unit tests, or PR CI. Covers cost metering, the monthly budget kill-switch, live-test policy, and secret hygiene (DESIGN.md §8, §2.10; `dev-workflow` §4, §6)."
---

# LLM eval & cost control

- **There is no offline stub and no cassette replay.** `LLMGateway` only calls real
  providers; keyless it raises `LLMNotConfiguredError`, so chat is disabled end to end
  (`POST /chat` → 503 `no_llm_key`, UI composer paused) — no LLM, no chat. Tests never
  impersonate the model.
- **Real LLM tests live in `services/api/tests/integration/test_llm_live.py`** (marker
  `llm`). They self-skip unless `LLM_PROVIDER` + the matching API key are set:

  ```bash
  cd services/api
  uv sync --extra llm
  uv run pytest -m llm tests/integration          # real provider, real metering
  ```

  CI never runs them on PRs: `.github/workflows/integration-live.yml` runs
  `pytest -m "llm or garmin" tests/integration` with secrets on the **self-hosted** runner
  only (push to master / manual dispatch — never `pull_request`). Local live runs are the
  same command on a laptop with keys in `.env`.
- **Cost is observable from day one** (§2.10, §8): every real LLM call is metered per request
  per user and surfaced at `GET /usage` and in the app (`app/llm/pricing.py`,
  `app/models/usage.py`). Hard per-user monthly cap `LLM_MONTHLY_BUDGET_USD`; at the cap,
  `POST /chat` returns 429 budget-reached and chat pauses (kill-switch), non-chat features
  unaffected.
- Prompt discipline (§8): bounded working set (~8–12k tokens), prompt-cached stable prefix,
  cheap-model routing for chat/intake (`app/llm/routing.py` — routing/price tables are data,
  not code paths), structured output first, per-request timeout (`LLM_TIMEOUT_SECONDS`).
- Secret hygiene: never put keys or credentials in prompts, tests, logs, or
  `export_session` output — the export tool must redact. Agents never read `.env`.
- Gateway changes stay behind `LLMGateway` (`adapter-seam`).
