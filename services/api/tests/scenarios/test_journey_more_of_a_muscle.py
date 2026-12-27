"""Journey — "I'd like a bit more triceps training starting from next week" is done.

The plan had no exercise of its own for the triceps, only presses. The coach added one to
each workout: 2 sets, three times a week, is 6 more than the week before, over the weekly
step of 4, and with 2 sets as the least an exercise can have, no version with fewer sets
passed. The athlete read "I can't make that change as it is: it would mean adding work for
your triceps faster than is safe". Now the first week takes what fits, in fewer of its
workouts, and the next weeks build on it (app/coach/plan_fix.py).
"""

from __future__ import annotations

import pytest

from app.coach import plan_fix, safety
from app.models import Plan
from app.models.diff import DiffOp, DiffOpType, PlanDiff

from .harness import Scenario

ASKED = "I'd like a bit more triceps training starting from next week"


def _plan(s: Scenario) -> Plan:
    s.connect_garmin()
    s.declare_intake()
    return Plan.model_validate(s.build_plan(weeks=6))


def _weeks(plan: Plan):
    return [w for b in plan.blocks for w in b.weeks]


def _add(plan: Plan, exercise: str, sets: int, first_week: int = 2) -> dict:
    return {"every_week": True, "ops": [
        {"action": "add_exercise", "session_id": x.id,
         "exercises": [{"exercise": exercise, "sets": sets}]}
        for w in _weeks(plan) if w.index >= first_week for x in w.sessions]}


def _applied(s: Scenario, plan: Plan, out: dict) -> Plan:
    from app.coach import adaptation

    diff = PlanDiff(ops=[DiffOp.model_validate({k: v for k, v in op.items() if k != "card"})
                         for op in out["ops"]])
    return adaptation.apply_diff(plan, diff, s.container.catalog)


@pytest.mark.parametrize("sets", [2, 3])
def test_more_triceps_from_next_week_builds_up(scenario, sets):
    s: Scenario = scenario("steady_intermediate")
    plan = _plan(s)
    catalog = s.container.catalog
    assert not any(w.get("triceps") for w in safety.weekly_volume(plan, catalog).values())

    out = s.coach_tool("propose_plan_change", _add(plan, "Cable Triceps Pushdown", sets),
                       message=ASKED)

    assert out["applicable"], out.get("blocked_why")
    assert out["adjusted"] == (
        f"I'm easing your triceps in: 4 sets the first week, then up to {3 * sets} a week.")
    after = _applied(s, plan, out)
    triceps = [w.get("triceps", 0) for _, w in sorted(safety.weekly_volume(after, catalog).items())]
    assert triceps[0] == 0
    assert triceps[1] == safety.MAX_WEEKLY_SET_INCREASE_PER_MUSCLE  # some from the week asked for
    assert triceps[2:] == [min(3 * sets, 8), *[3 * sets] * 3]  # and all of it soon after
    # Nothing else in the workouts changed, and each one's line says the sets it has now.
    before = {p.id for x in plan.all_sessions() for p in x.prescriptions}
    assert before == {p.id for x in after.all_sessions() for p in x.prescriptions} & before
    for op in out["ops"]:
        new = next(p for p in op["new_prescriptions"] if p["id"] not in before)
        assert f"({new['sets']}×" in op["rationale"], op["rationale"]


def test_the_card_says_the_extra_time_in_every_language(scenario):
    """The card's days are in the reader's language: the time line went missing outside
    English, where the days didn't match."""
    from app import i18n

    s: Scenario = scenario("steady_intermediate")
    plan = _plan(s)
    with i18n.use("fr"):
        out = s.coach_tool("propose_plan_change", _add(plan, "Cable Triceps Pushdown", 2),
                           message=ASKED)
    assert len(out["summary"]) == 3 and "min" in out["summary"][-1], out["summary"]


def test_swaps_to_the_same_muscle_all_week_keep_the_ones_that_fit(scenario):
    """The same limit reached by swapping exercises, which have no sets to give."""
    s: Scenario = scenario("steady_intermediate")
    plan = _plan(s)
    catalog = s.container.catalog
    from app.coach import adaptation

    pushdown = next(e for e in catalog.all() if e.name == "Cable Triceps Pushdown")
    diff = PlanDiff(ops=[
        DiffOp(op=DiffOpType.swap_exercise, session_id=x.id, prescription_id=x.prescriptions[-1].id,
               new_exercise_id=pushdown.id, new_display_name=pushdown.name)
        for x in _weeks(plan)[1].sessions])
    from app import clock

    refused = adaptation.validate_and_apply(plan, diff, catalog, today=clock.today())
    assert {i.kind for i in refused.new_issues} == {"jump"}, refused.new_issues
    fix = plan_fix.find(plan, diff, refused, catalog, today=clock.today())
    assert fix is not None and 0 < len(fix.diff.ops) < len(diff.ops)


def test_going_back_up_after_a_lighter_week_is_no_jump():
    """12 sets, a lighter week of 6, then 14: two more than usual, not eight."""
    weeks = {1: {"chest": 12}, 2: {"chest": 6}, 3: {"chest": 14}}
    assert safety._progression_issues(weeks, lighter={2}) == []
    (issue,) = safety._progression_issues(weeks)
    assert (issue.kind, issue.muscle, issue.week) == ("jump", "chest", 3)
    (issue,) = safety._progression_issues({**weeks, 3: {"chest": 17}}, lighter={2})
    assert issue.week == 3
