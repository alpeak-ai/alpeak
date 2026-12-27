"""Journey — "the cable station is taken" (live workout, wave 1 of the adaptation plan).

Mid-workout the athlete taps "Taken?" and swaps the exercise for now. The choices come with
a first guess at the weight for this athlete at the slot's reps (load.first_guess.v2), so
the swap opens with a number instead of an empty box. Bodyweight choices carry none.
"""

from __future__ import annotations

from app import clock

from .harness import Scenario


def _loaded_slot(s: Scenario, plan: dict) -> tuple[dict, dict]:
    for session in sorted(s.sessions(plan), key=lambda x: x["date"]):
        for p in session["prescriptions"]:
            ex = s.exercise(p["exercise_id"])
            if ex.equipment in ("dumbbell", "barbell", "cable", "machine") and p.get("rep_low"):
                return session, p
    raise AssertionError("no loaded lift in the plan")


def test_swap_choices_open_with_a_weight(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.history.activities = [a for a in s.history.activities if a.day < clock.today()]
    s.declare_intake()
    plan = s.build_plan()
    session, slot = _loaded_slot(s, plan)
    r = s.client.get(f"/plans/{plan['id']}/sessions/{session['id']}/prescriptions/{slot['id']}/swap")
    assert r.status_code == 200, r.text
    options = r.json()["options"]
    assert options, "a loaded lift has swaps"
    weighted = [o for o in options if o["weighted"]]
    assert weighted, "at least one swap takes a weight"
    for o in weighted:
        if s.exercise(o["exercise_id"]).equipment in ("dumbbell", "barbell", "cable", "machine"):
            assert o["guess_kg"] and o["guess_kg"] > 0, o
            assert f"{o['guess_kg']:g} kg" in o["cue"], o
    for o in options:
        if not o["weighted"]:
            assert o["guess_kg"] is None, o
            assert " kg" not in o["cue"], o


def test_taken_is_offered_only_at_shared_stations(scenario):
    """Machines, cables and barbell racks or benches get queued for; dumbbells, kettlebells
    and bodyweight work can be done with whatever is free."""
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    seen = set()
    for session in s.sessions(plan):
        for p in session["prescriptions"]:
            eq = s.exercise(p["exercise_id"]).equipment
            assert p["needs_station"] == (eq in ("barbell", "cable", "machine")), (p["exercise_id"], eq)
            seen.add(p["needs_station"])
    assert seen == {True, False}, "a full-gym plan has both kinds"
