"""The mobility programme (rule book `mobility.daily_routine.v1`): for someone who picked
"Improve mobility" in setup, a plan whose workouts are the routines of
app/coach/daily_routine.py, on the days they chose.

Its workouts are ordinary ones of the plan (moved, counted and done like any other). Their
exercises are what the routine would be that day if every one before it is done and leaves
them fine; `project` writes the ones ahead again whenever something they did or said changes
what comes next.
"""

from __future__ import annotations

from datetime import date, timedelta

from app import i18n
from app.coach import daily_routine, planner
from app.data.exercise_db import ExerciseCatalog
from app.models import (
    Block,
    Discipline,
    IntensityType,
    Plan,
    Prescription,
    ProgressionRule,
    Session,
    SessionStatus,
    UserModel,
    Week,
)
from app.models.plan import LOOSEN_UP
from app.models.profile import PlanningInputs
from app.models.routine import Limit, Routine

#: The goal as stored; `app.coach.rest.goal_kind` reads it as health.
GOAL = i18n.N_("better mobility and less stiffness")
#: How long one can be, as setup asks it.
MINUTES = (5, 8, 10)


def chosen(user: UserModel) -> bool:
    """They picked it as their goal."""
    return user.goals[:1] == [GOAL]


def is_one(plan: Plan | None) -> bool:
    return plan is not None and any(s.focus == LOOSEN_UP for s in plan.all_sessions())


def first_limits(user: UserModel) -> list[Limit]:
    """What to plan around before they said anything: from 60, nothing on the floor."""
    return [Limit.no_floor] if user.age_group() in planner.OLDER_BANDS else []


def build(user: UserModel, catalog: ExerciseCatalog, routine: Routine, inputs: PlanningInputs, *,
          weeks: int, start: date | None = None, from_day: date | None = None,
          start_today: bool = False) -> Plan:
    days = user.days_per_week or 3
    wanted = planner._preferred_schedule(days, inputs.training_days)
    schedule = wanted or planner.default_weekdays(days)
    monday = planner.block_start_for(start, from_day)
    built = [Week(index=w + 1, sessions=[Session(date=monday + timedelta(weeks=w, days=d), focus=LOOSEN_UP)
                                         for d in schedule]) for w in range(weeks)]
    if from_day is not None and from_day < monday:
        lead = planner.lead_in_days(schedule, monday, from_day, start_today and wanted is None)
        if lead:
            built.insert(0, Week(index=0, sessions=[Session(date=d, focus=LOOSEN_UP) for d in lead]))
    plan = Plan(
        user_id=user.user_id, discipline=Discipline.mobility,
        title=i18n._("Mobility: {weeks} weeks", weeks=weeks),
        blocks=[Block(name="Block 1", goal=GOAL, base_weeks=weeks, weeks=built, progression=ProgressionRule.none,
                      why=[daily_routine.RULE.trace(kind="goal"),
                           planner.BOOK.rule("frequency.athlete.v1").trace(kind="frequency", days=days)])],
    )
    project(plan, routine, user, catalog, from_day or monday)
    return plan


def project(plan: Plan, routine: Routine, user: UserModel, catalog: ExerciseCatalog,
            since: date) -> None:
    """Write the exercises of the workouts still to do, from `since` on."""
    routine = routine.model_copy(deep=True)
    ahead = sorted((s for s in plan.all_sessions() if s.focus == LOOSEN_UP and s.date >= since
                    and s.status in (SessionStatus.planned, SessionStatus.synced)), key=lambda s: s.date)
    for s in ahead:
        said = routine.on(s.date)
        if said is not None and said.done:
            continue  # begun: it stays what they are doing
        today = daily_routine.on_day(routine, user, s.date, catalog)
        s.prescriptions = [prescribe(i, catalog) for i in today.items]
        # What they asked for when it's within a minute of it (as the phone says it).
        close = abs(today.seconds - routine.minutes * 60) <= 60
        s.own_minutes = routine.minutes if close else max(1, round(today.seconds / 60))
        day = daily_routine.said_on(routine, user, s.date)
        day.done = [i.move.id for i in today.items]
        day.practised = daily_routine.practised(routine, day.done)
        day.finished = True


def prescribe(item: daily_routine.Item, catalog: ExerciseCatalog) -> Prescription:
    ex = catalog.get(item.move.id)
    change = int(daily_routine.RULE.then["change_seconds"])
    return Prescription(
        exercise_id=item.move.id, display_name=ex.name if ex else item.move.id, sets=item.rounds,
        rep_low=item.reps or None, rep_high=item.reps or None,
        work_seconds=None if item.reps else item.seconds, per_side=item.move.sides,
        intensity_type=IntensityType.none, progression=ProgressionRule.none,
        rest_seconds=change, rest_after_seconds=change,
    )
