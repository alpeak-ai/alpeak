---
name: adapter-seam
description: "Load when adding or changing an integration (Garmin, on-device health, LLM provider, storage). Everything external sits behind a seam — IntegrationAdapter, LLMGateway, Repository/MemoryStore — exchanging provider-neutral types; the core never sees provider payloads (DESIGN.md §2.8, §3, §11, §14)."
---

# Adapter seams

Everything swappable lives behind an interface; providers slot in as implementations and a
swap is a config change, never a redesign (§2.8):

- **`IntegrationAdapter` v2** (`services/api/app/integrations/base.py`) —
  capability-described: `activities`, `strength_sets`, `health_series`, `body_metrics`,
  `workout_push`, `workout_schedule`, exchanging provider-neutral types (`ActivitySummary`,
  `PerformedSet`, `HealthSample`, `BodyMeasurement`) (§11). Garmin implementations live in
  `app/integrations/garmin/` (Personal API read, unofficial push).
- **`LLMGateway`** (`services/api/app/llm/gateway.py`) — model-agnostic
  (`anthropic` | `google` | `mistral`), task-routed, per-request timeout and cost metering
  (§8).
- **`Repository` / `MemoryStore`** (`app/data/repository*.py`, `app/coach/memory/store.py`)
  — one JSON-document store keyed by id; `memory://` / `sqlite://` / `postgresql://`
  selected by `DATABASE_URL` (§14).

Rules:

- The core never imports provider payloads or SDK types; adapters translate at the edge.
  Missing provider fields are `None`, never fabricated (§11).
- Unmatched/conflicting observations are **stored, never dropped** — they feed the profile
  (§11); manual entries win on reconcile (§2.6).
- Garmin push is droppable and never load-bearing (FIT/iCal export is the fallback); raw
  on-device health data never leaves the phone, raw provider payloads are never re-stored
  server-side (§6, §11).
- Tests never use fake implementations of the seams. Unit tests exercise the pure
  mapper/fold functions with real objects and plain payload dicts; anything that must hit
  a provider (LLM, Garmin) is a real integration test in `services/api/tests/integration/`
  (markers `llm` / `garmin`, self-skipping without credentials).
