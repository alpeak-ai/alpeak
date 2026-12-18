"""Every plan change says what it did (AGENTS.md rule 13: basic UX, feedback after every
action): each workout a change touches carries plain lines saying what changed, in the
reader's language, and an event's options list the same lines for the card shown after
Apply."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import i18n
from app.coach import adaptation, change_log, events, planner, rescheduler
from app.data.exercise_db import get_catalog
from app.models import ChangeItem, Session, SessionStatus, UserModel
from app.models.diff import DiffOp, DiffOpType, PlanDiff
from app.models.plan import WarmUpStyle

MONDAY = date(2026, 11, 30)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


@pytest.fixture(scope="module")
def plan(catalog):
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR)
    return planner.generate_plan(user, catalog, weeks=4, start=MONDAY - timedelta(days=5))


def _ahead(plan) -> list[Session]:
    return [s for s in plan.all_sessions() if s.date >= MONDAY + timedelta(weeks=1)
            and s.status == SessionStatus.planned]


def _ops(plan, catalog) -> dict[str, list[DiffOp]]:
    """One change of every kind the app makes to a workout."""
    s, other = _ahead(plan)[0], _ahead(plan)[1]
    p = s.prescriptions[0]
    others = [x.date for x in plan.all_sessions() if x.id != s.id]
    free = next(s.date + timedelta(days=d) for d in (-1, 1, -2, 2, 3, -3)
                if all(abs((x - (s.date + timedelta(days=d))).days) > 1 for x in others))
    ex = catalog.get(p.exercise_id)
    swap = next(a for a in catalog.all() if a.id != ex.id and a.equipment == ex.equipment
                and a.primary_muscles == ex.primary_muscles)
    fewer = [q.model_copy() for q in other.prescriptions[:-1]]
    return {
        "sets": [DiffOp(op=DiffOpType.adjust_sets, session_id=s.id, prescription_id=p.id, sets_delta=-1)],
        "effort": [DiffOp(op=DiffOpType.adjust_intensity, session_id=s.id, prescription_id=p.id,
                          intensity_delta=1.0)],
        "move": [DiffOp(op=DiffOpType.move_session, session_id=s.id, new_date=free)],
        "skip": [DiffOp(op=DiffOpType.set_session_status, session_id=s.id, new_status="skipped")],
        "swap": [DiffOp(op=DiffOpType.swap_exercise, session_id=s.id, prescription_id=p.id,
                        new_exercise_id=swap.id, new_display_name=swap.name)],
        "exercises": [DiffOp(op=DiffOpType.set_exercises, session_id=other.id, new_prescriptions=fewer)],
        "warm_up": [DiffOp(op=DiffOpType.set_warm_up, session_id=s.id,
                           warm_up_style=WarmUpStyle(moves_only=True))],
    }


@pytest.mark.parametrize("kind", ["sets", "effort", "move", "skip", "swap", "exercises", "warm_up"])
def test_every_change_the_plan_takes_says_what_it_did_on_the_workout(plan, catalog, kind):
    ops = _ops(plan, catalog)[kind]
    result = adaptation.validate_and_apply(plan, PlanDiff(ops=ops), catalog)
    if not result.applied:
        pytest.skip(f"{kind}: refused by the plan checks here ({result.new_issues})")
    touched = {op.session_id for op in ops}
    for s in result.plan.all_sessions():
        if s.id in touched:
            assert s.change is not None and s.change.lines, kind
            assert all(line.strip() for line in s.change.lines)
    dumped = result.plan.model_dump(mode="json")
    assert any(s.get("change") for w in dumped["blocks"][0]["weeks"] for s in w["sessions"])


def test_a_lighter_exercise_reads_as_one_plain_line():
    item = ChangeItem(kind="adjusted", exercise_id=None, name="Seated Cable Row", sets=(3, 2),
                      effort="easier")
    assert change_log.line(item) == "Seated Cable Row: 2 sets instead of 3, a bit easier"
    assert change_log.tag([item]) == "lighter"
    with i18n.use("fr"):
        assert change_log.line(item) == "Seated Cable Row : 2 séries au lieu de 3, un peu plus facile"


def test_an_events_options_list_what_changes_in_each_workout(catalog):
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR)
    plan = planner.generate_plan(user, catalog, weeks=4, start=MONDAY - timedelta(days=5))
    for s in plan.all_sessions():  # Tue / Thu / Sat
        s.date += timedelta(days=1)
    ev = events.make_event(activity="climbing", iso=(MONDAY + timedelta(days=9)).isoformat(),
                           minutes=60, intensity="moderate", today=MONDAY)
    r = rescheduler.options(plan, ev, catalog, today=MONDAY)
    assert r.options
    for o in r.options:
        if o.ops:
            assert o.changes, o.label
            assert {c.session_id for c in o.changes} == {op.session_id for op in o.ops}
            assert all(c.lines for c in o.changes)
    best = r.options[0]
    assert all(c.tag == "lighter" for c in best.changes)
    with i18n.use("fr"):
        fr = rescheduler.options(plan, ev, catalog, today=MONDAY).options[0]
    for c in fr.changes:
        for line in c.lines:
            assert "sets" not in line and "easier" not in line, line


def test_a_change_saved_outside_the_plan_checks_still_says_what_it_did(plan):
    # Automatic eases, swaps ahead and level steps write the plan directly: the workout
    # still says what changed.
    from app.coach import plan_service
    from app.data.repository import InMemoryRepository

    repo = InMemoryRepository()
    repo.save_plan(plan.model_copy(deep=True))
    target = _ahead(plan)[0]

    def _ease(p) -> None:
        s = next(x for x in p.all_sessions() if x.id == target.id)
        s.prescriptions[0].sets -= 1
        p.version += 1

    after = plan_service.update_plan(repo, plan.id, _ease)
    s = next(x for x in after.all_sessions() if x.id == target.id)
    assert s.change is not None and s.change.tag == "lighter"
    assert all(x.change is None for x in after.all_sessions() if x.id != target.id)
