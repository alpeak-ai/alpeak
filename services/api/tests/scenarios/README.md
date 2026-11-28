# Scenario tests: athlete journeys, end to end, no keys

Unit tests prove each module does what it says. These tests check that the **product does
the right thing for realistic athletes**: months of real-shaped Garmin history go through the
real app (HTTP API, scheduler, extractors, trait governance, planner, validator, adaptation
loops), and each test asserts what a good coach would conclude or do.

They run in the default `uv run pytest` (and so in PR CI). They're free and need no keys.

```bash
cd services/api
uv run pytest tests/scenarios -rx        # -rx lists the known gaps with their reasons
```

## Layout

| File | What it holds |
|---|---|
| `history.py` | Deterministic history generator: `Phase`s of training (weekdays, A/B workouts, load progression, attendance, RPE drift) and recovery (HRV/RHR/sleep with trends) → `ActivitySummary` + `RecoverySnapshot` |
| `personas.py` | The athletes: steady intermediate, returning after a layoff, home dumbbell beginner, knee injury, overreaching, fat-loss beginner, and a capability spread with no data (new to training at a gym, at home with no kit, 64 and starting out, many years with no watch) plus a seasoned lifter whose watch says more than their onboarding answer. Each has a declared `intake` and a `history` (`NO_HISTORY` lists the ones with nothing to sync) |
| `harness.py` | `Scenario`: one persona on a fresh app. Verbs a user would do: `connect_garmin`, `daily_pull`, `declare_intake`, `build_plan`, `log_session`, `skip_session`, `review_progress`, `apply`, `garmin_preview`, `train_on_watch`, `import_from_garmin`, `coach_tool` (run a chat tool as the coach's tool loop does), plus readers (`profile`, `trait`, `plan`, `report`, `coach_messages`) |
| `gaps.py` | `gap(reason, design)`: a strict expected failure for behaviour DESIGN.md promises but the product doesn't deliver yet |
| `test_journey_*.py` | One file per user journey: connect Garmin, my profile means something (only plannable traits, one key per fact, plan on my training days), the plan fits me, training adapts, corrections stick, rest on the watch (plan rests → Garmin rest steps → rest taken read back), extra sessions (log an outside workout, add workouts before the plan starts, push them) |

## No mocks

The only substitution is the network edge: `ScenarioGarminAdapter` subclasses the real
`GarminAdapter` and answers `pull_activities` / `pull_recovery` from the generated history.
This is the same pattern as `DeterministicGarminAdapter` in `test_garmin_sync.py`. Everything
the LLM does (chat intake, the message-driven short loop, LLM profile suggestions) is out of
scope here. Here the declared intake is written to the user model directly. LLM behaviour
belongs to the live layers by the maintainers: `tests/integration` (mechanics) and the
coaching eval suite `tests/evals`, which reuses these personas as simulated athletes.

## Known gaps

A failing expectation that reflects a real product gap is kept, not deleted, and marked
`@gap("what is wrong", "DESIGN.md §")`. That keeps the suite green and the gap visible in
every run. Because the mark is strict, the test **turns red when someone fixes the
behaviour**. Then delete the mark and the expectation becomes a regular guard.

Never use `gap` to paper over a regression in something that used to work.

## Adding a scenario

1. A new athlete type goes in `personas.py`. Keep the numbers plausible: these are the people
   the coach is for, not fuzz.
2. A new conclusion for an existing persona is one `pytest.param(...)` in the
   `EXPECTATIONS` table of `test_journey_connect_garmin.py`.
3. A new journey goes in a new `test_journey_<what the user does>.py`, using `Scenario` verbs.
   Add a verb to the harness when the user can do something new.
