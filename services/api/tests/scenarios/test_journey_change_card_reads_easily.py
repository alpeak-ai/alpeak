"""Journey — "this is hard to read, it's a block of text" (live feedback 2026-11-29).

Asked to swap barbell lifts for dumbbell ones, the coach's card read as one paragraph per
day: "Monday 30 Nov: added Stiff-Legged Dumbbell Deadlift (3×6-12, 1 to 2 reps in the
tank); removed Romanian Deadlift; Barbell Back Squat → Goblet Squat (3×6-12, 1 to 2 reps
in the tank); …", under a reason that spoke about "the athlete's preference" and "the
unavailable 'Dumbbell Romanian Deadlift'" (an exercise the app couldn't place).

Now each reshaped day carries rows for the card: one per exercise, old → new, a dose only
where it changes; and the reason is written to the athlete, with no app internals.
"""

from __future__ import annotations

from app.coach import turn_status
from app.models.user import SINGLE_USER_ID

from .harness import Scenario


def test_a_swap_card_is_one_row_per_exercise_and_speaks_to_you(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(starts_in_weeks=0)
    session = next(x for x in s.sessions(plan) if len(x["prescriptions"]) >= 3)
    first, second, third, *rest = session["prescriptions"]
    found = s.coach_tool("find_exercises", {"query": "dumbbell", "limit": 30})
    names = [e["exercise"] for e in found["exercises"]
             if e["exercise"] not in {p["display_name"] for p in session["prescriptions"]}]
    assert len(names) >= 2, found

    out = s.coach_tool("propose_plan_change", {
        "rationale": "Swap barbell lifts for dumbbell alternatives to match the athlete's "
                     "preference for dumbbells over barbells. Replace the unavailable "
                     "'Dumbbell Romanian Deadlift' with 'Stiff-Legged Dumbbell Deadlift'.",
        "ops": [{
            "action": "set_exercises", "session_id": session["id"],
            "exercises": [
                # Same place, same dose: a swap with no numbers repeated.
                {"exercise": names[0], "sets": first["sets"], "rep_low": first["rep_low"],
                 "rep_high": first["rep_high"]},
                # Same exercise, one more set: its old and new dose.
                {"prescription_id": second["id"], "sets": second["sets"] + 1},
                {"prescription_id": third["id"]},
                *({"prescription_id": p["id"]} for p in rest),
                # A new one at the end: its dose.
                {"exercise": names[1], "sets": 2, "rep_low": 10, "rep_high": 12},
            ],
        }],
    })
    assert out["ok"] and out["ops"], out
    (op,) = [o for o in out["ops"] if o["session_id"] == session["id"]]
    card = op["card"]
    assert card["day"].split()[0] in {"Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                                      "Saturday", "Sunday"}
    rows = card["rows"]
    swap, dose, add = rows[0], rows[1], rows[-1]
    assert swap == {"kind": "swap", "from": first["display_name"], "to": names[0],
                    "dose": None}, rows
    assert dose["kind"] == "dose" and dose["name"] == second["display_name"], rows
    assert dose["from_dose"].startswith(f"{second['sets']}×"), dose
    assert dose["to_dose"].startswith(f"{second['sets'] + 1}×"), dose
    assert add == {"kind": "add", "name": names[1], "dose": "2×10-12"}, rows
    # Unchanged exercises aren't rows, and the effort target isn't repeated on every one.
    assert len(rows) == 3, rows
    assert not any("tank" in str(r.get("dose") or "") for r in rows), rows

    # The reason speaks to you, and the exercise the app couldn't place isn't mentioned.
    why = out["rationale"]
    assert "your preference for dumbbells" in why, why
    for internal in ("athlete", "unavailable", "'"):
        assert internal not in why, why


def test_an_effort_only_change_names_just_the_effort():
    from app.coach.session_edit import change_rows
    from app.models import IntensityType, Prescription

    old = Prescription(id="p1", exercise_id="pull_up", display_name="Pull-Up", sets=3,
                       rep_low=5, rep_high=10, intensity_type=IntensityType.rir,
                       intensity_value=1)
    new = old.model_copy(update={"intensity_value": 2.0})
    assert change_rows([old], [new]) == [{"kind": "dose", "name": "Pull-Up",
                                          "from_dose": "1 to 2 more",
                                          "to_dose": "stop when you could do 2 to 3 more"}]
    assert change_rows([old], [old.model_copy()]) == []


def test_the_chat_screen_can_read_what_the_coach_is_doing(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    # Between turns there is nothing to show.
    assert s.client.get("/chat/progress").json() == {"status": None, "draft": None,
                                                   "writing_week": False}
    # While a turn runs, the step in plain words (the tool loop sets it per tool).
    turn_status.set_tool(SINGLE_USER_ID, "get_plan")
    assert s.client.get("/chat/progress").json()["status"] == "Reading your plan"
    turn_status.set_tool(SINGLE_USER_ID, "report_health_concern")
    assert s.client.get("/chat/progress").json()["status"] == turn_status.THINKING
    # The reply as far as it is written (app/coach/draft.py), once it says something.
    sink = turn_status.drafter(SINGLE_USER_ID)
    sink("Step")
    assert s.client.get("/chat/progress").json()["draft"] is None
    sink("Step-ups are in for today. Quick rep")
    assert s.client.get("/chat/progress").json()["draft"] == "Step-ups are in for today."
    # A finished turn (answered or refused) leaves nothing behind.
    s.client.post("/chat", json={"message": "hello"})
    assert s.client.get("/chat/progress").json() == {"status": None, "draft": None,
                                                   "writing_week": False}
    # No line names a tool or anything inside the app.
    for line in turn_status.TOOL_STEPS.values():
        assert "_" not in line and "tool" not in line.lower() and "model" not in line.lower()
