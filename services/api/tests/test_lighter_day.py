"""A lighter weekday stays lighter (app/coach/lighter_day.py; plan doc PR 6).

"Fridays I'm always wiped" takes a set off each lift on Fridays at the build (PR 4). The
paths that change the plan afterwards, with no model involved, keep it: a session moved onto
Friday is lightened, one moved off it gets its sets back, and an extra workout on a Friday
is built lighter.
"""

from __future__ import annotations

from datetime import date, timedelta

from app.coach import ad_hoc, adaptation, lighter_day
from app.coach.plan_brief import PlanBrief
from app.coach.planner import generate_plan
from app.data.exercise_db import get_catalog
from app.models import UserModel
from app.models.diff import DiffOp, DiffOpType, PlanDiff
from app.models.user import ExperienceLevel

START = date(2026, 1, 5)  # a Monday
FRIDAY = 4


def _user() -> UserModel:
    return UserModel(goals=["build muscle"], experience_level=ExperienceLevel.intermediate,
                     days_per_week=3, session_minutes=60,
                     equipment=["barbell", "dumbbell", "machine", "cable"])


def _plan():
    return generate_plan(_user(), get_catalog(), weeks=4, start=START,
                         brief=PlanBrief(lighter_days=frozenset({FRIDAY})))


def _week1(plan):
    return next(w for w in plan.blocks[0].weeks if w.index == 1)


def _sets(session) -> dict[str, int]:
    return {p.id: p.sets for p in session.prescriptions}


def test_the_plan_keeps_the_lighter_weekdays():
    assert _plan().lighter_weekdays == [FRIDAY]
    plain = generate_plan(_user(), get_catalog(), weeks=4, start=START)
    assert plain.lighter_weekdays == []


def test_trading_days_moves_the_lighter_load_with_the_day():
    """Wednesday's full session goes to Friday and Friday's to Wednesday (an event that
    week): Friday is still the lighter one."""
    plan = _plan()
    week = _week1(plan)
    wed = next(s for s in week.sessions if s.date.weekday() == 2)
    fri = next(s for s in week.sessions if s.date.weekday() == FRIDAY)
    wed_sets, fri_sets = _sets(wed), _sets(fri)
    assert lighter_day.is_lightened(fri) and not lighter_day.is_lightened(wed)

    after = adaptation.apply_diff(plan, PlanDiff(ops=[
        DiffOp(op=DiffOpType.move_session, session_id=wed.id, new_date=fri.date),
        DiffOp(op=DiffOpType.move_session, session_id=fri.id, new_date=wed.date),
    ]), get_catalog())
    new_fri = next(s for s in after.all_sessions() if s.id == wed.id)
    new_wed = next(s for s in after.all_sessions() if s.id == fri.id)
    assert new_fri.date.weekday() == FRIDAY and lighter_day.is_lightened(new_fri)
    assert sum(_sets(new_fri).values()) < sum(wed_sets.values())
    assert all(new_fri_sets >= 2 for new_fri_sets in _sets(new_fri).values())
    # Friday's session on Wednesday gets back exactly the sets it lost.
    assert not lighter_day.is_lightened(new_wed)
    assert sum(_sets(new_wed).values()) > sum(fri_sets.values())
    built = generate_plan(_user(), get_catalog(), weeks=4, start=START)
    plain_fri = next(s for s in _week1(built).sessions if s.date.weekday() == FRIDAY)
    assert sorted(_sets(new_wed).values()) == sorted(_sets(plain_fri).values())


def test_a_move_between_ordinary_days_changes_nothing():
    plan = _plan()
    week = _week1(plan)
    mon = next(s for s in week.sessions if s.date.weekday() == 0)
    after = adaptation.apply_diff(plan, PlanDiff(ops=[
        DiffOp(op=DiffOpType.move_session, session_id=mon.id,
               new_date=mon.date + timedelta(days=1)),
    ]), get_catalog())
    moved = next(s for s in after.all_sessions() if s.id == mon.id)
    assert _sets(moved) == _sets(mon) and not lighter_day.is_lightened(moved)


def test_an_extra_workout_on_the_tired_day_is_lighter():
    plan = _plan()
    week = _week1(plan)
    fri = next(s for s in week.sessions if s.date.weekday() == FRIDAY)
    # a Friday well past the block, so the day is free
    day = fri.date + timedelta(days=7 * 10)
    plain = ad_hoc.build_session(plan.model_copy(update={"lighter_weekdays": []}), _user(),
                                 get_catalog(), day)
    light = ad_hoc.build_session(plan, _user(), get_catalog(), day)
    assert lighter_day.is_lightened(light) and not lighter_day.is_lightened(plain)
    assert sum(p.sets for p in light.prescriptions) < sum(p.sets for p in plain.prescriptions)


def test_lighten_twice_takes_one_set_once():
    plan = _plan()
    fri = next(s for s in _week1(plan).sessions if s.date.weekday() == FRIDAY)
    before = _sets(fri)
    lighter_day.lighten(fri, get_catalog())
    assert _sets(fri) == before


def test_the_tired_day_has_fewer_sets_than_every_other_day_each_week():
    """Coach eval heard_tired_fridays (2026-12-03): Friday lost a set per lift but, with
    more exercises on it, still had 24 sets against 22 on the other days."""
    from app.models.user import ExperienceLevel as XL

    for days, level in ((3, XL.intermediate), (3, XL.beginner), (4, XL.intermediate),
                        (2, XL.advanced)):
        user = _user().model_copy(update={"days_per_week": days, "experience_level": level})
        plan = generate_plan(user, get_catalog(), weeks=4, start=START,
                             brief=PlanBrief(lighter_days=frozenset({FRIDAY})))
        for w in (w for b in plan.blocks for w in b.weeks if not w.is_deload):
            fri = [s for s in w.sessions if s.date.weekday() == FRIDAY]
            rest = [s for s in w.sessions if s.date.weekday() != FRIDAY]
            if not fri or not rest:
                continue
            total = sum(p.sets for p in fri[0].prescriptions)
            assert total < min(sum(p.sets for p in s.prescriptions) for s in rest), (days, w.index)

