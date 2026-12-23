"""Days away: how a stretch's last day and a calendar date read, the equipment stand-ins
for a trip, and a sport's name in the app's language. (The weeks around a trip are the
week writer's: tests/test_week_writer*.py.)"""

from __future__ import annotations

from datetime import date

import pytest

from app.coach import ad_hoc, events
from tests.test_planned_events import _api_plan, catalog, client  # noqa: F401  (fixtures)

SAT = date(2026, 12, 19)


@pytest.mark.parametrize(("said", "end"), [
    ("the week after that", date(2026, 12, 27)),
    ("until 27/12", date(2026, 12, 27)),
    ("27 Dec", date(2026, 12, 27)),
    ("December 27th", date(2026, 12, 27)),
    ("27 décembre", date(2026, 12, 27)),
    ("la semaine d'après", date(2026, 12, 27)),
    ("for a week", date(2026, 12, 25)),
    ("the next couple weeks", date(2027, 1, 1)),
    ("10 days", date(2026, 12, 28)),
    ("sunday", date(2026, 12, 20)),
])
def test_the_end_of_a_stretch_reads_as_people_say_it(said, end):
    assert events._end_day(said, SAT) == end


def test_a_calendar_date_is_the_next_one_from_today():
    today = date(2026, 12, 13)
    assert ad_hoc.resolve_day("19/12", today) == SAT
    assert ad_hoc.resolve_day("3/1", today) == date(2027, 1, 3)  # day first, next year
    assert ad_hoc.resolve_day("sat 19 dec", today) == SAT


@pytest.mark.parametrize("kit", ["nothing", "dumbbells", "bands", ["dumbbells", "bench"], "kettlebell"])
@pytest.mark.parametrize("days", [2, 3, 4])
def test_an_away_stand_in_is_real_training_never_a_stretch(kit, days):
    # A lift swapped for the away equipment becomes another lift for the same muscles
    # (a pull-up never becomes a stretch), over every workout of a whole plan.
    from app.coach import away, novelty, planner, safety
    from app.data.exercise_db import get_catalog
    from app.models import PlanningInputs, UserModel

    catalog = get_catalog()  # noqa: F811
    user = UserModel(days_per_week=days, goals=["hypertrophy"],
                     equipment=["barbell", "dumbbell", "cable", "machine", "body only"])
    plan = planner.generate_plan(user, catalog, weeks=4, start=date(2026, 11, 30))
    history = novelty.history_for([], user, catalog)
    from app.coach import adaptation
    from app.models.diff import DiffOp, DiffOpType, PlanDiff
    for s in plan.all_sessions():
        new = away.adapt_session(s, catalog, away.equipment_for(kit), user, PlanningInputs(),
                                 history, rationale="away")
        if new:
            # Alpeak's own change follows its own rules: the plan checks take it.
            after = adaptation.apply_diff(plan, PlanDiff(ops=[DiffOp(
                op=DiffOpType.set_exercises, session_id=s.id, new_prescriptions=new)]), catalog)
            assert not safety.pattern_gaps(plan, after, catalog), [p.exercise_id for p in new]
        for p in new or []:
            if p.exercise_id in {q.exercise_id for q in s.prescriptions}:
                continue
            ex = catalog.get(p.exercise_id)
            olds = [catalog.get(o) for o in p.stands_for]
            assert ex is not None and ex.category not in away._NOT_A_STAND_IN, ex
            assert all(o is None or o.category not in away._LOADED
                       or ex.category in away._LOADED for o in olds), (ex.name, olds)




def test_a_common_sport_reads_in_the_apps_language():
    from app import i18n
    climb = events.make_event(activity="escalade", day="wednesday", intensity="moderate",
                              today=date(2026, 12, 13))
    with i18n.use("en"):
        assert events.shown(climb).startswith("Climbing,")
    with i18n.use("fr"):
        assert events.shown(climb).startswith("Escalade")


