"""The week writer starts each workout from its programme version as it stands, and the
model can say every kind of day (app/coach/week_writer.py).

Live report (2026-12-21): on a no-equipment trip week, "I'll do Tuesday's workout today,
I'll have a full gym" moved the workout but kept its no-equipment version (the model had no
way to say "full gym"), and a workout the following week went back to an exercise it had
before a later swap (the writer rebuilt it from the copy it kept on its first run)."""

from __future__ import annotations

from datetime import timedelta
from typing import get_args

import pytest

from app import clock
from app.coach import adaptation, away, novelty, week_writer
from app.coach.profile import ProfileService
from app.coach.week_writer import Kit, WriterDay, WriterOut, WriterWorkout
from app.models import DiffOp, DiffOpType, Plan, PlanDiff
from tests.test_planned_events import _api_plan, catalog, client  # noqa: F401  (fixtures)


class Scripted:
    """Answers the writer with the next scripted weeks (the review is off)."""

    def __init__(self):
        self.answers: list[WriterOut] = []

    def complete_json(self, **_kw):
        return self.answers.pop(0), None


def _commit(c, written):
    [option] = written.reschedule.options
    after = adaptation.apply_diff(written.plan, PlanDiff(ops=option.ops), c.catalog)
    return c.repo.save_plan(after)


def test_every_kit_the_app_knows_can_be_written():
    assert set(get_args(Kit)) == set(away.KITS)


@pytest.mark.parametrize("trip_by", ["writer", "saved_before_the_writer"])
@pytest.mark.parametrize("today_is", [
    WriterDay(date="", kind="equipment", equipment=["full_gym"], label="Full gym"),
    WriterDay(date="", kind="usual"),
], ids=["full_gym", "usual"])
def test_moving_a_trip_workout_to_a_gym_day_gives_its_gym_version_and_leaves_the_rest(
        client, today_is, trip_by):  # noqa: F811
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    today = clock.today()
    first = today - timedelta(days=today.weekday())
    last = first + timedelta(days=7 * week_writer.WEEKS - 1)
    pool = week_writer._pool(plan, first, last, today)
    taken = {s.date for s in plan.all_sessions()}
    s = min((x for x in pool.values() if x.date - timedelta(days=1) >= today
             and x.date - timedelta(days=1) not in taken), key=lambda x: x.date)
    gym_version = [(p.exercise_id, p.sets) for p in s.prescriptions]
    move_to = s.date - timedelta(days=1)
    sunday = s.date + timedelta(days=6 - s.date.weekday())
    trip = WriterDay(date=today.isoformat(), until=sunday.isoformat(), kind="equipment",
                     equipment=["nothing"], label="Trip")
    gw = Scripted()

    # 1. "I'm travelling this week, no equipment": written by the writer, or saved before
    #    it (with the workouts' programme versions kept on the trip).
    if trip_by == "writer":
        gw.answers.append(WriterOut(days=[trip], workouts=[
            WriterWorkout(id=x.id, date=x.date.isoformat()) for x in pool.values()],
            summary="x"))
        plan = _commit(c, week_writer.write(c.repo, c.catalog, gw, plan,
                                            "No equipment this week", today=today))
    else:
        # Saved before the writer: the trip's workouts in their no-equipment version, the
        # programme versions kept on the event (`originals`, read into each workout's
        # programme version when the plan loads).
        user = c.repo.get_user_model(plan.user_id)
        inputs = ProfileService(c.repo).get_planning_inputs(plan.user_id)
        raw = plan.model_dump(mode="json")
        kept = {}
        for w in raw["blocks"][0]["weeks"]:
            for x in w["sessions"]:
                if x["id"] in pool and today.isoformat() <= x["date"] <= sunday.isoformat():
                    session = next(y for y in plan.all_sessions() if y.id == x["id"])
                    new = away.adapt_session(session, c.catalog, [away.BODY_ONLY], user,
                                             inputs, novelty.history_for([], user, c.catalog),
                                             rationale="Away")
                    if new:
                        kept[x["id"]] = x["prescriptions"]
                        x["prescriptions"] = [p.model_dump(mode="json") for p in new]
        raw["events"] = [{"date": today.isoformat(), "end_date": sunday.isoformat(),
                          "activity": "Travel", "equipment": [away.BODY_ONLY],
                          "originals": kept}]
        plan = c.repo.save_plan(Plan.model_validate(raw))
    on_trip = next(x for x in plan.all_sessions() if x.id == s.id)
    assert [(p.exercise_id, p.sets) for p in on_trip.prescriptions] != gym_version

    # 2. A later change to a workout after the trip (a swap the athlete asked for).
    later = min((x for x in plan.all_sessions() if x.id in pool and x.date > sunday),
                key=lambda x: x.date)
    p0 = later.prescriptions[0]
    was = c.catalog.get(p0.exercise_id)
    assert was is not None
    other = next(e for e in c.catalog.all() if e.id != was.id
                 and e.movement_pattern == was.movement_pattern)
    plan = c.repo.save_plan(adaptation.apply_diff(plan, PlanDiff(ops=[DiffOp(
        op=DiffOpType.swap_exercise, session_id=later.id, prescription_id=p0.id,
        new_exercise_id=other.id, new_display_name=other.name)]), c.catalog))
    later_now = [(p.exercise_id, p.sets)
                 for p in next(x for x in plan.all_sessions() if x.id == later.id).prescriptions]

    # 3. "I'll do that workout the day before, with a full gym."
    gw.answers.append(WriterOut(
        days=[trip, today_is.model_copy(update={"date": move_to.isoformat()})],
        workouts=[WriterWorkout(id=x.id, date=(move_to if x.id == s.id else x.date).isoformat())
                  for x in week_writer._pool(plan, first, last, today).values()],
        summary="x"))
    written = week_writer.write(c.repo, c.catalog, gw, plan, "Doing it today, full gym",
                                today=today)
    assert not any(o.session_id == later.id for o in written.reschedule.options[0].ops)
    plan = _commit(c, written)
    moved = next(x for x in plan.all_sessions() if x.id == s.id)
    assert moved.date == move_to
    assert [(p.exercise_id, p.sets) for p in moved.prescriptions] == gym_version
    assert [(p.exercise_id, p.sets) for p in next(
        x for x in plan.all_sessions() if x.id == later.id).prescriptions] == later_now
    # The gym day is not a day away: the trip keeps its other days.
    assert not any(e.date <= move_to <= (e.end_date or e.date) and e.equipment
                   and away.BODY_ONLY in e.equipment for e in plan.events)


def test_undo_puts_back_the_notes_days_and_kept_versions_too(client):  # noqa: F811
    """Undo on a written change restores the plan as it was before the athlete spoke:
    the note, the days and the kept programme versions are part of the change (live
    report: after Undo, asking again still built from the copy that change had kept)."""
    from app.coach import change_commit, event_service
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    today = clock.today()
    first = today - timedelta(days=today.weekday())
    last = first + timedelta(days=7 * week_writer.WEEKS - 1)
    pool = week_writer._pool(plan, first, last, today)
    s0 = min(pool.values(), key=lambda x: x.date)
    sunday = s0.date + timedelta(days=6 - s0.date.weekday())
    gw = Scripted()
    gw.answers.append(WriterOut(
        days=[WriterDay(date=today.isoformat(), until=sunday.isoformat(), kind="equipment",
                        equipment=["nothing"], label="Trip")],
        workouts=[WriterWorkout(id=x.id, date=x.date.isoformat()) for x in pool.values()],
        summary="x"))
    w = week_writer.write(c.repo, c.catalog, gw, plan, "No equipment this week", today=today)
    saved = change_commit.commit(c.repo, c.catalog, plan.user_id,
                                 event_service.preview_out(w.plan, w.reschedule),
                                 before=w.before)
    assert saved is not None
    change_commit.undo(c.repo, plan.user_id, plan.id, saved.expected_version)
    back = c.repo.get_plan(plan.id)
    assert back is not None
    assert not back.day_notes and back.events == plan.events
    assert all(s.base_date is None and s.base_prescriptions is None
               for s in back.all_sessions())
    assert [[p.exercise_id for p in s.prescriptions] for s in back.all_sessions()] == [
        [p.exercise_id for p in s.prescriptions] for s in plan.all_sessions()]
