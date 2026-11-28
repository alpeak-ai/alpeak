---
name: deterministic-core
description: "Load when touching the planner, safety validator, feature extractors, or anything in services/api/app/coach that computes numbers. These are pure functions — no I/O, no LLM, no clock, no randomness — and the LLM proposes while the validator disposes (DESIGN.md §2.2, §10)."
---

# Deterministic core

The planner, safety validator, and feature extractors are the pure-math heart of the app
(`DESIGN.md` §10). They live in `services/api/app/coach/` (`planner.py`, `safety.py`,
`adaptation.py` feature extraction) and must stay **side-effect-free**:

- No I/O, no network, no LLM calls, no global state.
- No wall clock and no `random` — inject time and the RNG (or a seed) as parameters so
  tests are deterministic.
- The validator loads only catalog files and never trusts generated ids (§10).

Rules:

- **The LLM proposes; the validator disposes** (§2.2). The model may draft structured
  changes; all numeric invariants are owned by deterministic code. Never move a numeric
  decision into a prompt.
- Deterministic extractors own **all** numeric profile traits (e1RM, baselines, load
  metrics, ACWR, readiness z-scores — §5 catalog). LLM synthesis may only propose nuance
  traits; numeric proposals that disagree with the extractor are rejected.
- Property-test the core offline before any LLM code exists (`dev-workflow` §1): random
  typed `PlanDiff`s applied to a plan copy must never introduce a new hard violation after
  re-running the full validator.
- Tests go in `services/api/tests/`, written before the implementation; run with
  `cd services/api && uv run pytest` (unit tests need no keys; live LLM/Garmin integration
  tests live in `tests/integration/` and self-skip without credentials).
