"""Journey — "this update was huge, nobody will go through that" (live feedback 2026-11-30).

Asked for "more emphasis on upper body", the coach added a set to every chest, back and
shoulder exercise in every workout of a 4-week, 3-day plan. The card listed all 12
workouts one under the other, each with four or five "3×6-12 → 4×6-12" rows, then twelve
"Tuesday: about 47 min, over your usual 45" lines (four of them saying "Tuesday").

Now a change that touches several workouts leads with a few lines that say what changes,
where and what it costs in time; each workout's rows are there on demand.
"""

from __future__ import annotations

from app.models import MovementPattern

from .harness import Scenario

# Pushing work only: a set more on every pull too goes past what the lats recover from
# in a week, and the checks trim it (fine, but not this journey).
UPPER = {MovementPattern.horizontal_push, MovementPattern.vertical_push}


def _upper_body_ask(s: Scenario, plan: dict, more: int = 1) -> dict:
    ops = []
    for session in s.sessions(plan):
        ex = []
        for p in session["prescriptions"]:
            upper = s.exercise(p["exercise_id"]).movement_pattern in UPPER
            ex.append({"prescription_id": p["id"],
                       **({"sets": p["sets"] + more} if upper else {})})
        ops.append({"action": "set_exercises", "session_id": session["id"], "exercises": ex})
    return s.coach_tool("propose_plan_change", {
        "rationale": "To give the athlete more upper-body work, one more set on chest "
                     "and shoulders in every workout.",
        "ops": ops,
    }, athlete_words="I want more emphasis on upper body")


def test_a_change_to_every_workout_leads_with_a_short_summary(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake(session_minutes=45, goals=["build muscle"])
    plan = s.build_plan(starts_in_weeks=1)
    out = _upper_body_ask(s, plan)
    assert out["ok"] and out["applicable"], out
    n = len(s.sessions(plan))
    assert len(out["ops"]) == n
    summary = out["summary"]
    # A few lines, not a page: what changes, where, and the time it costs.
    assert 1 <= len(summary) <= 3, summary
    pushes = [{p["exercise_id"] for p in ses["prescriptions"]
               if s.exercise(p["exercise_id"]).movement_pattern in UPPER}
              for ses in s.sessions(plan)]
    assert summary[0] == f"One more set on {len(set().union(*pushes))} exercises", summary
    # "In each" when every workout changes the same way, else "across all".
    where = "In each of your" if len({len(x) for x in pushes}) == 1 else "Across all"
    assert summary[1] == f"{where} {n} workouts", summary
    longest = max(x["minutes"] for x in out["session_length"])
    assert summary[2].endswith(f"min longer each, up to {longest} min (your usual is 45)"), summary
    # Short lines: nothing a phone wraps into a paragraph.
    assert all(len(line) <= 90 for line in summary), summary


def test_the_reply_is_told_not_to_repeat_the_card(scenario):
    from app.coach import session_length, tools

    s: Scenario = scenario("steady_intermediate")
    s.declare_intake(session_minutes=45, goals=["build muscle"])
    # Two sets more, so some workouts run past the usual 45 min.
    out = _upper_body_ask(s, s.build_plan(starts_in_weeks=1), more=2)
    assert out["over_time"], out["summary"]
    seen = tools.for_model("propose_plan_change", out)
    assert seen["card_shows"] == out["summary"]
    assert "Don't list days" in seen["reply_length"]
    longest = max(o["minutes"] for o in out["over_time"])
    assert f"up to about {longest} min" in seen["over_time"]
    # A reply that gives the longest workout's minutes has said it runs over.
    reply = f"More chest and shoulder work, so workouts run up to {longest} min. OK with that?"
    assert session_length.ensure_flagged(reply, out["over_time"]) == reply
