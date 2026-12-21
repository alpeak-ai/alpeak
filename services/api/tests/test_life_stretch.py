"""Sick and busy stretches (app/coach/life_stretch.py, rules ramp.after_sick.v1 and
maintenance.keep_built.v1), on real plans from the planner.

Pinned:
1. sick: nothing is moved, asked or emailed while it lasts; "better" skips the workouts left
   on the sick days and eases the next ones (more of them after a longer illness), with
   Undo; logging a workout ends it too;
2. keep what you've built: each week keeps its couple of workouts (the ones done count),
   with every main movement of the week and the main exercises at their weights; the rest
   become rest days; new weeks follow; back to full training puts every workout ahead back
   exactly as it was;
3. both behind the switch: off, the routes are not there.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import clock, features, rulebook
from app.coach import change_commit, life_stretch, missed_week, plan_service
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Plan, SessionStatus, UserModel
from app.models.plan import Session

from .sources import client  # noqa: F401 (fixture)

MONDAY = date(2026, 11, 2)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _setup(catalog, days: int = 3, age: int | None = None):
    repo = InMemoryRepository()
    user = UserModel(days_per_week=days, goals=["hypertrophy"], equipment=GEAR, age=age)
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, catalog, user, start=MONDAY)
    return repo, user, plan


def _plan(repo, plan_id) -> Plan:
    plan = repo.get_plan(plan_id)
    assert plan is not None
    return plan


def _sessions(plan: Plan) -> list[Session]:
    return sorted((s for s in plan.all_sessions() if not s.ad_hoc), key=lambda s: s.date)


def _shape(s: Session):
    return [(p.exercise_id, p.sets, p.intensity_value) for p in s.prescriptions]


# ------------------------------------------------------------------ sick

def test_sick_then_better_skips_the_sick_days_and_eases_the_next_workout(catalog):
    repo, user, plan = _setup(catalog)
    first = _sessions(plan)[0]
    plan = life_stretch.start_sick(repo, plan, first.date)
    assert life_stretch.sick(plan)
    # Two days later: nothing was moved for the missed workout while sick.
    today = first.date + timedelta(days=2)
    assert missed_week.missed(plan, today) is not None, "a workout did go undone"
    before = {s.id: _shape(s) for s in _sessions(plan)}
    out = life_stretch.better(repo, catalog, user, plan, today)
    after = _plan(repo, plan.id)
    assert after.sick_since is None and not life_stretch.sick(after)
    left = [s for s in _sessions(after) if first.date <= s.date < today]
    assert left and all(s.status == SessionStatus.skipped for s in left)
    ahead = [s for s in _sessions(after) if s.date >= today]
    eased = ahead[0]
    assert any(w.rule == life_stretch.SICK_RULE for w in eased.why)
    old = {p[0]: p for p in before[eased.id]}
    for ex, sets, rir in _shape(eased):
        o = old[ex]
        assert sets == max(2, o[1] - 1) or sets == o[1] <= 2
        if rir is not None and o[2] is not None:
            assert rir == o[2] + 1
    assert not any(w.rule == life_stretch.SICK_RULE for w in ahead[1].why), "2 days: one workout"
    assert out.note.startswith("Welcome back") and out.undo_version == after.version
    # Undo puts the workouts back.
    back = change_commit.undo(repo, user.user_id, plan.id, out.undo_version)
    assert _shape(next(s for s in back.all_sessions() if s.id == eased.id)) == before[eased.id]


def test_a_longer_illness_eases_more_workouts():
    assert life_stretch.ramp_length(2) == 1
    assert life_stretch.ramp_length(5) == 2
    assert life_stretch.ramp_length(12) == 3


def test_the_first_workout_back_has_no_hard_intervals(catalog):
    repo, user, plan = _setup(catalog)
    target = _sessions(plan)[1]
    interval = target.prescriptions[-1]

    def _mark(p: Plan) -> None:
        s = next(x for x in p.all_sessions() if x.id == target.id)
        s.prescriptions[-1].why.append(
            rulebook.get().rule("cardio.hard_efforts.v1").trace("fitness", kind="cardio"))

    plan = plan_service.update_plan(repo, plan.id, _mark)
    plan = life_stretch.start_sick(repo, plan, target.date - timedelta(days=1))
    life_stretch.better(repo, catalog, user, plan, target.date)
    s = next(x for x in _plan(repo, plan.id).all_sessions() if x.id == target.id)
    assert interval.id not in {p.id for p in s.prescriptions}
    assert next(w for w in s.why if w.rule == life_stretch.SICK_RULE).variant in ("first_intervals", "first_sets_intervals")


def test_a_workout_done_ends_being_sick(catalog):
    repo, _user, plan = _setup(catalog)
    first = _sessions(plan)[0]
    plan = life_stretch.start_sick(repo, plan, first.date)

    def _done(p: Plan) -> None:
        next(x for x in p.all_sessions() if x.id == first.id).status = SessionStatus.done

    assert not life_stretch.sick(plan_service.update_plan(repo, plan.id, _done))


# ------------------------------------------------------------------ keep what you've built

def _patterns(s: Session, catalog) -> set[str]:
    return {pt for p in s.prescriptions if (pt := life_stretch._pattern(p, catalog))}


@pytest.mark.parametrize("days", [3, 4, 5])
def test_keep_keeps_two_workouts_a_week_with_every_main_movement(catalog, days):
    repo, user, plan = _setup(catalog, days=days)
    before = {s.id: s.model_copy(deep=True) for s in _sessions(plan)}
    out = life_stretch.start_keep(repo, catalog, user, plan, MONDAY)
    after = _plan(repo, plan.id)
    assert after.keep is not None and after.keep.per_week == 2
    assert "2 short workouts a week" in out.note
    weeks: dict[date, list[Session]] = {}
    for s in _sessions(after):
        weeks.setdefault(s.date - timedelta(days=s.date.weekday()), []).append(s)
    for monday, week in weeks.items():
        kept = [s for s in week if s.status != SessionStatus.skipped]
        assert len(kept) == min(2, len(week)), monday
        movements = set().union(*(_patterns(before[s.id], catalog) for s in week))
        have = set().union(*(_patterns(s, catalog) for s in kept))
        # Every main movement of the week, as long as the kept workouts had room.
        cap = int(rulebook.get().rule(life_stretch.KEEP_RULE).then["max_exercises"])
        if all(len(s.prescriptions) < cap for s in kept):
            assert movements <= have, (monday, movements - have)
        for s in kept:
            assert all(p.sets <= 2 for p in s.prescriptions if life_stretch._pattern(p, catalog))
            for p in s.prescriptions:
                o = next((q for q in before[s.id].prescriptions if q.id == p.id), None)
                if o is not None:
                    assert (p.start_kg, p.intensity_value) == (o.start_kg, o.intensity_value)


def test_back_to_full_training_puts_every_workout_ahead_back(catalog):
    repo, user, plan = _setup(catalog, days=4)
    before = {s.id: (_shape(s), s.status) for s in _sessions(plan)}
    plan = life_stretch.start_keep(repo, catalog, user, plan, MONDAY).plan
    today = MONDAY + timedelta(days=7)
    life_stretch.end_keep(repo, user, plan, today)
    after = _plan(repo, plan.id)
    assert after.keep is None
    for s in _sessions(after):
        if s.date >= today:
            assert (_shape(s), s.status) == before[s.id], s.date
            assert not any(w.rule == life_stretch.KEEP_RULE for w in s.why)


def test_a_workout_done_this_week_counts_and_new_weeks_follow(catalog):
    repo, user, plan = _setup(catalog, days=4)
    first = _sessions(plan)[0]

    def _done(p: Plan) -> None:
        next(x for x in p.all_sessions() if x.id == first.id).status = SessionStatus.done

    plan = plan_service.update_plan(repo, plan.id, _done)
    plan = life_stretch.start_keep(repo, catalog, user, plan, first.date + timedelta(days=1)).plan
    week = [s for s in _sessions(plan) if s.date < MONDAY + timedelta(days=7)]
    assert sum(s.status != SessionStatus.skipped for s in week) == 2, "one done + one kept"
    # Nothing new: keeping up changes nothing.
    assert life_stretch.keep_up(repo, catalog, plan, first.date + timedelta(days=1)) is None


def test_two_training_days_keep_one_and_older_adults_keep_two():
    assert life_stretch.per_week(UserModel(days_per_week=2)) == 1
    assert life_stretch.per_week(UserModel(days_per_week=2, age=67)) == 2
    assert life_stretch.per_week(UserModel(days_per_week=5)) == 2


# ------------------------------------------------------------------ the switch

def test_the_routes_behind_the_switch(client):  # noqa: F811 (fixture)
    from app.container import get_container
    from app.models import SINGLE_USER_ID

    c = get_container()
    user = UserModel(user_id=SINGLE_USER_ID, days_per_week=3, goals=["hypertrophy"],
                     equipment=GEAR)
    c.repo.save_user_model(user)
    plan = plan_service.create_plan(c.repo, c.catalog, user, start=clock.today())
    features.set_everyone(c.repo, life_stretch.FEATURE, "off")
    assert client.post(f"/plans/{plan.id}/sick").status_code == 404
    features.set_everyone(c.repo, life_stretch.FEATURE, "on")
    sick = client.post(f"/plans/{plan.id}/sick")
    assert sick.status_code == 200 and sick.json()["plan"]["sick_since"] == clock.today().isoformat()
    back = client.post(f"/plans/{plan.id}/sick/better").json()
    assert back["plan"]["sick_since"] is None and back["note"].startswith("Welcome back")
    assert client.get(f"/plans/{plan.id}/keep").json() == {"per_week": 2}
    kept = client.post(f"/plans/{plan.id}/keep").json()
    assert kept["plan"]["keep"]["per_week"] == 2
    full = client.delete(f"/plans/{plan.id}/keep").json()
    assert full["plan"]["keep"] is None and full["note"].startswith("Back to full training")


def test_the_daily_pass_leaves_a_sick_person_alone_and_keeps_new_weeks(client):  # noqa: F811
    from app.container import get_container
    from app.models import SINGLE_USER_ID
    from app.scheduler import BackgroundScheduler

    c = get_container()
    features.set_everyone(c.repo, life_stretch.FEATURE, "on")
    user = UserModel(user_id=SINGLE_USER_ID, days_per_week=3, goals=["hypertrophy"],
                     equipment=GEAR)
    c.repo.save_user_model(user)
    plan = plan_service.create_plan(c.repo, c.catalog, user, start=MONDAY)
    ss = _sessions(plan)
    ss[0].status = SessionStatus.done
    c.repo.save_plan(plan)
    today = ss[1].date + timedelta(days=1)
    plan = life_stretch.start_sick(c.repo, _plan(c.repo, plan.id), ss[1].date)
    BackgroundScheduler(c)._check_in_for(SINGLE_USER_ID, today)
    after = _plan(c.repo, plan.id)
    assert next(s for s in after.all_sessions() if s.id == ss[1].id).date == ss[1].date, \
        "sick: the missed workout isn't moved"
    assert not any(b.check_ins for b in after.blocks), "sick: no check-in"
    # Keeping what they've built: workouts added later (a new week) follow it.
    plan = life_stretch.better(c.repo, c.catalog, user, after, today).plan
    plan = life_stretch.start_keep(c.repo, c.catalog, user, plan, today).plan

    def _forget(p: Plan) -> None:
        assert p.keep is not None
        last = max(p.all_sessions(), key=lambda s: s.date)
        p.keep.kept = [x for x in p.keep.kept if x != last.id]
        if last.id in p.keep.dropped:
            p.keep.dropped.remove(last.id)
            last.status = SessionStatus.planned

    plan_service.update_plan(c.repo, plan.id, _forget)
    BackgroundScheduler(c)._check_in_for(SINGLE_USER_ID, today)
    keep = _plan(c.repo, plan.id).keep
    last = max(_plan(c.repo, plan.id).all_sessions(), key=lambda s: s.date)
    assert keep is not None and (last.id in keep.kept or last.id in keep.dropped)


def test_a_busy_stretch_saved_with_its_own_copies_loads_into_one():
    """Plans saved when a busy stretch kept its own copy of each workout it shortened load
    that copy as the workout's programme version, the one copy kept."""
    from app.models import Plan

    raw = {"title": "p", "blocks": [{"name": "b", "goal": "g", "weeks": [{"index": 1, "sessions": [
        {"id": "s1", "date": "2026-12-22", "prescriptions": []}]}]}],
        "keep": {"since": "2026-12-20", "originals": {"s1": []}}}
    plan = Plan.model_validate(raw)
    assert plan.keep is not None and plan.keep.kept == ["s1"]
    s = plan.all_sessions()[0]
    assert s.base_prescriptions == [] and s.base_date == s.date
