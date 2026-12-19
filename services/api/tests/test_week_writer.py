"""The week writer's code side (app/coach/week_writer.py): what it builds from a written
week. The model's answer is given here as the plain data it returns; the model itself is
exercised by the live scenarios (tag life_days)."""

from __future__ import annotations

from datetime import timedelta

from app import clock
from app.coach import days, week_writer
from app.coach.week_writer import WriterDay, WriterOut, WriterWorkout
from app.data.exercise_db import fits
from app.models import DiffOpType, PlanDiff, SessionStatus
from tests.test_planned_events import _api_plan, catalog, client  # noqa: F401  (fixtures)


def _window(plan):
    today = clock.today()
    first = today - timedelta(days=today.weekday())
    last = first + timedelta(days=7 * week_writer.WEEKS - 1)
    return today, first, last, week_writer._pool(plan, first, last, today)


def _first_open(pool):
    return min(pool.values(), key=lambda s: s.date)


def test_a_day_off_then_bands_puts_the_workout_back_in_its_bands_version(client):  # noqa: F811
    from app.coach import adaptation
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    today, first, last, pool = _window(plan)
    s = _first_open(pool)
    ctx = days._context(c.repo, c.catalog, plan)
    # "Friday is off": skipped.
    off = WriterOut(days=[WriterDay(date=s.date.isoformat(), kind="off")],
                    workouts=[WriterWorkout(id=x.id, date=None if x.id == s.id
                                            else x.date.isoformat()) for x in pool.values()],
                    summary="x")
    placed, wrong = week_writer._placed(off, pool, first, last, today)
    assert not wrong and placed[s.id] is None
    ops = week_writer._ops(plan, pool, placed, week_writer._events(off, first, last),
                           c.catalog, ctx)
    assert [(o.op, o.session_id) for o in ops] == [(DiffOpType.set_session_status, s.id)]
    after = adaptation.apply_diff(plan, PlanDiff(ops=ops), c.catalog)
    s_after = next(x for x in after.all_sessions() if x.id == s.id)
    s_after.base_date, s_after.base_prescriptions = s.date, list(s.prescriptions)
    # "Actually Friday with bands": nothing remembered, it's written again from the
    # programme: back on its day, planned, every exercise doable with bands.
    pool2 = week_writer._pool(after, first, last, today)
    assert s.id in pool2
    bands = WriterOut(days=[WriterDay(date=s.date.isoformat(), kind="equipment",
                                      equipment=["bands"])],
                      workouts=[WriterWorkout(id=x.id, date=(x.base_date or x.date).isoformat())
                                for x in pool2.values()], summary="x")
    placed2, wrong2 = week_writer._placed(bands, pool2, first, last, today)
    assert not wrong2 and placed2[s.id] == s.date
    written = week_writer._events(bands, first, last)
    assert written[0].equipment == ["bands"]
    ops2 = week_writer._ops(after, pool2, placed2, written, c.catalog, ctx)
    back = adaptation.apply_diff(after, PlanDiff(ops=ops2), c.catalog)
    w = next(x for x in back.all_sessions() if x.id == s.id)
    assert w.status == SessionStatus.planned and w.date == s.date
    assert all(fits(c.catalog.get(p.exercise_id), ["bands"]) for p in w.prescriptions
               if c.catalog.get(p.exercise_id))


def test_a_run_of_the_same_days_is_one_event_and_off_days_never_hold_a_workout(client):  # noqa: F811
    plan = _api_plan(4)
    today, first, last, pool = _window(plan)
    s = _first_open(pool)
    d = s.date
    out = WriterOut(days=[WriterDay(date=(d + timedelta(days=i)).isoformat(), kind="off",
                                    label="Flu") for i in range(3)],
                    workouts=[WriterWorkout(id=x.id, date=x.date.isoformat())
                              for x in pool.values()], summary="x")
    written = week_writer._events(out, first, last)
    assert [(e.date, e.end_date, e.unavailable) for e in written] == [
        (d, d + timedelta(days=2), True)]
    placed, wrong = week_writer._placed(out, pool, first, last, today)
    # The model left a workout on a day off: the code skips it and says why (the model
    # gets that back once).
    assert placed[s.id] is None and any("can't train" in w for w in wrong)


def test_a_short_day_trims_the_workout_from_its_programme_version(client):  # noqa: F811
    from app.container import get_container
    from app.models.plan import session_seconds

    c = get_container()
    plan = _api_plan(4)
    today, first, last, pool = _window(plan)
    s = _first_open(pool)
    out = WriterOut(days=[WriterDay(date=s.date.isoformat(), kind="short", max_minutes=20)],
                    workouts=[WriterWorkout(id=x.id, date=x.date.isoformat())
                              for x in pool.values()], summary="x")
    placed, _ = week_writer._placed(out, pool, first, last, today)
    ops = week_writer._ops(plan, pool, placed, week_writer._events(out, first, last),
                           c.catalog, days._context(c.repo, c.catalog, plan))
    [op] = [o for o in ops if o.session_id == s.id]
    assert op.op == DiffOpType.set_exercises
    shorter = s.model_copy(update={"prescriptions": op.new_prescriptions})
    assert session_seconds(shorter) < session_seconds(s)


def test_the_switch_is_off_without_a_working_model(client):  # noqa: F811
    from app.coach.tools import ToolContext, _writer_on
    from app.container import get_container
    from app.models import SINGLE_USER_ID

    c = get_container()
    plan = _api_plan(4)
    ctx = ToolContext(repo=c.repo, catalog=c.catalog, memory=None, user_id=SINGLE_USER_ID,
                      conversation_id="main", plan_provider=lambda: plan, gateway=c.gateway)
    # Keyless tests run offline: the day records path answers.
    assert _writer_on(ctx) is False


def test_a_sport_day_is_its_own_event_with_the_sports_muscles():
    today = clock.today()
    first = today - timedelta(days=today.weekday())
    last = first + timedelta(days=27)
    wed = first + timedelta(days=9)
    out = WriterOut(days=[WriterDay(date=wed.isoformat(), kind="sport", label="climbing",
                                    intensity="hard", minutes=120)], summary="x")
    [e] = week_writer._events(out, first, last)
    assert (e.date, e.intensity.value, e.unavailable, e.equipment) == (wed, "hard", False, None)
    assert e.muscles  # climbing loads the back and arms


def test_weeks_that_break_a_rule_are_never_saved(client):  # noqa: F811
    """The model's own picks follow the rules: when its answer puts a workout on a day
    they can't train, nothing is saved, the week stays as it was, and the reply says so."""
    import pytest

    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    today, _first, _last, pool = _window(plan)
    s = _first_open(pool)
    asked = []

    class Stubborn:
        def complete_json(self, **kw):
            asked.append(kw)
            return WriterOut(days=[WriterDay(date=s.date.isoformat(), kind="off")],
                             workouts=[WriterWorkout(id=x.id, date=x.date.isoformat())
                                       for x in pool.values()], summary="x"), None

    with pytest.raises(week_writer.WriterGaveUp):
        week_writer.write(c.repo, c.catalog, Stubborn(), plan, "Friday is off", today=today)
    # Each retry got the checks' words; then nothing was saved.
    assert len(asked) == week_writer.ATTEMPTS
    assert "can't train" in asked[-1]["messages"][-1]["content"]
    saved = c.repo.get_plan(plan.id)
    assert saved is not None and not saved.day_notes and saved.version == plan.version


def test_a_stretch_is_every_day_from_its_first_to_its_last():
    today = clock.today()
    first = today - timedelta(days=today.weekday())
    last = first + timedelta(days=27)
    sat = first + timedelta(days=5)
    out = WriterOut(days=[WriterDay(date=sat.isoformat(), until=(sat + timedelta(days=8))
                                    .isoformat(), kind="equipment", equipment=["dumbbells"],
                                    label="Trip")], summary="x")
    [e] = week_writer._events(out, first, last)
    assert (e.date, e.end_date) == (sat, sat + timedelta(days=8))
    assert e.equipment is not None and not e.unavailable


def test_a_day_named_inside_a_stretch_is_that_day_whatever_the_order():
    """A travel day off on a trip's first day: the day off holds, the trip keeps the rest,
    whether the answer lists the day before or after the trip."""
    today = clock.today()
    first = today - timedelta(days=today.weekday())
    last = first + timedelta(days=27)
    sat = first + timedelta(days=5)
    trip = WriterDay(date=sat.isoformat(), until=(sat + timedelta(days=6)).isoformat(),
                     kind="equipment", equipment=["dumbbells"], label="Trip")
    travel = WriterDay(date=sat.isoformat(), kind="off", label="Travel")
    for listed in ([travel, trip], [trip, travel]):
        evs = week_writer._events(WriterOut(days=listed, summary="x"), first, last)
        assert [(e.date, e.end_date, e.unavailable) for e in evs] == [
            (sat, None, True), (sat + timedelta(days=1), sat + timedelta(days=6), False)]


def test_what_they_will_have_on_their_days_goes_to_the_writer_unasked():
    """With the writer, "I'll have dumbbells there" or "I can train Friday, bands only"
    is about their days even when the app never asked; their own named edit still goes."""
    from app.coach.tools import _is_about_days
    from app.models import Plan

    plan = Plan(user_id="u", title="p", start_date=clock.today(), weeks=[])
    for said in ("Actually I can train on Friday, but only with resistance bands.",
                 "wait i have a pair of light dumbbells out there. can you redo it with those"):
        assert _is_about_days(said, plan, writer=True)
        assert not _is_about_days(said, plan)
    assert not _is_about_days("Swap squats for something with my dumbbells", plan,
                              writer=True)


def test_short_days_all_week_never_make_the_next_week_a_jump(client):  # noqa: F811
    """Every workout of a week cut to 20 minutes: the full workouts the week after are
    the programme coming back, not more work (nightly short_on_time gave up on
    "middle back jumps 4→9 sets")."""
    from app.coach import adaptation, safety
    from app.container import get_container
    from app.models.diff import PlanDiff

    c = get_container()
    plan = _api_plan(4)
    today, first, last, pool = _window(plan)
    ahead = sorted((x for x in pool.values() if x.date > today), key=lambda x: x.date)
    monday = ahead[0].date - timedelta(days=ahead[0].date.weekday())
    week = [x for x in ahead if x.date < monday + timedelta(days=7)]
    out = WriterOut(days=[WriterDay(date=x.date.isoformat(), kind="short", max_minutes=20)
                          for x in week],
                    workouts=[WriterWorkout(id=x.id, date=x.date.isoformat())
                              for x in pool.values()], summary="x")
    placed, _ = week_writer._placed(out, pool, first, last, today)
    written = week_writer._events(out, first, last)
    ops = week_writer._ops(plan, pool, placed, written, c.catalog,
                           days._context(c.repo, c.catalog, plan))
    probe = plan.model_copy(deep=True)
    probe.events = written
    after = adaptation.apply_diff(probe, PlanDiff(ops=ops), c.catalog)
    assert not [i for i in safety.validate_plan(after, c.catalog, today=today)
                if i.kind == "jump"]
