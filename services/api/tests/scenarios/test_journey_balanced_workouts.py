"""The app warns, the athlete decides (AGENTS.md rule 12, change.balanced_patterns.v1).

With `balanced_workouts` on, a coach change that leaves a workout with two lifts for one
movement and none for another (a pulldown swapped for a second row):
- goes in when the athlete asked for that exercise by name, with a heads-up for the reply;
- is refused when it is the coach's own pick (the coach then picks within the movement).
"""

from __future__ import annotations

from app.coach.orchestrator import _latest_plan
from app.models import SINGLE_USER_ID, MovementPattern

from .harness import Scenario
from .test_journey_named_day_edit import _ctx, _tomorrow_and_later


def _pulldown_and_new_row(s: Scenario):
    c = s.container
    for session in _latest_plan(c.repo, SINGLE_USER_ID).all_sessions():
        if session.status.value != "planned":
            continue
        by = {c.catalog.get(p.exercise_id).movement_pattern: p for p in session.prescriptions}
        if MovementPattern.vertical_pull in by and MovementPattern.horizontal_pull in by:
            used = {p.exercise_id for p in session.prescriptions}
            row = next(e for e in c.catalog.by_pattern(MovementPattern.horizontal_pull,
                                                       s.persona.equipment if hasattr(
                                                           s.persona, "equipment") else None)
                       if e.id not in used and e.mechanic == "compound"
                       and e.equipment in ("dumbbell", "cable", "machine"))
            return session, by[MovementPattern.vertical_pull], row
    raise AssertionError("no planned workout with both pulls")


def _swap(session, pulldown, row) -> dict:
    return {"ops": [{"action": "swap", "session_id": session.id,
                     "prescription_id": pulldown.id, "exercise": pulldown.display_name,
                     "swap_to": row.name}]}


def test_an_exercise_the_athlete_names_goes_in_with_a_heads_up(scenario):
    from app.coach import tools

    s: Scenario = scenario("steady_intermediate")
    _tomorrow_and_later(s, goals=["build muscle"])  # long enough for a row and a pulldown
    session, pulldown, row = _pulldown_and_new_row(s)
    words = f"Swap the {pulldown.display_name} for {row.name} please"
    out = tools.execute_tool("propose_plan_change",
                             {**_swap(session, pulldown, row), "as_asked": True},
                             _ctx(s, words))
    assert out["ok"] and out["applicable"], out
    assert out.get("heads_up") and out.get("accepted")
    assert "heads-up" in out["note"]


def test_the_coachs_own_pick_follows_the_rule(scenario):
    from app.coach import tools

    s: Scenario = scenario("steady_intermediate")
    _tomorrow_and_later(s, goals=["build muscle"])  # long enough for a row and a pulldown
    session, pulldown, row = _pulldown_and_new_row(s)
    out = tools.execute_tool("propose_plan_change", _swap(session, pulldown, row),
                             _ctx(s, "Change up my back exercises a bit"))
    assert not out.get("applicable"), out
    assert not out.get("heads_up")
