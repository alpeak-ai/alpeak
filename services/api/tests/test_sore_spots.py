"""Working around a sore spot in a normal workout (app/coach/sore_spots.py, rule
readiness.sore_spot.v1): the check-in and "It hurts" swap what loads it, for today only."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import athlete_state, change_commit, exercise_swap, plan_service, readiness_ease
from app.coach import sore_spots as ss
from app.coach.session_edit import Screen
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import ExperienceLevel, UserModel
from app.models.readiness import ReadinessEntry

MONDAY = date(2026, 11, 2)
CATALOG = get_catalog()
GYM = ["barbell", "dumbbell", "cable", "machine", "body only"]
PEOPLE = {
    "gym": {"equipment": GYM, "goals": ["hypertrophy"], "experience_level": ExperienceLevel.intermediate},
    "strong": {"equipment": GYM, "goals": ["strength"], "experience_level": ExperienceLevel.advanced},
    "dumbbells": {"equipment": ["dumbbell", "body only"], "goals": ["lose fat"]},
    "nothing": {"equipment": ["body only"], "goals": ["general fitness"]},
    "older": {"equipment": ["body only"], "goals": ["health"], "age": 66},
}


def _setup(who: str = "gym", **kw):
    repo = InMemoryRepository()
    user = UserModel(days_per_week=3, **{**PEOPLE[who], **kw})
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, CATALOG, user, start=MONDAY)
    return repo, user, plan


def _ex(ex_id: str):
    ex = CATALOG.get(ex_id)
    assert ex is not None, ex_id
    return ex


def _day_with(plan, spot: ss.Spot):
    return next(s for s in plan.all_sessions()
                if any(ss.loads(_ex(p.exercise_id), spot) for p in s.prescriptions))


def _check_in(repo, user, day, *spots: ss.Spot, **kw):
    scores = {k: v for k, v in kw.items() if k != "adapting"}
    more = {k: v for k, v in kw.items() if k == "adapting"}
    return readiness_ease.ease_today(
        repo, CATALOG, user, ReadinessEntry(user_id=user.user_id, day=day, **scores), day, spots, **more)


def _session(plan, session_id):
    return next(s for s in plan.all_sessions() if s.id == session_id)


@pytest.mark.parametrize("spot", ss.SPOTS)
def test_what_comes_in_is_there_and_has_something_for_everyone(spot):
    moves = [_ex(i) for i in ss.KIND[spot]]
    assert not any(ss.loads(m, spot) for m in moves)
    for kw in PEOPLE.values():
        screen = Screen.for_user(UserModel(**kw), injuries=())
        assert sum(screen.why_not(m) is None for m in moves) >= 3, kw


@pytest.mark.parametrize("who", PEOPLE)
def test_every_workout_goes_around_every_spot(who):
    _repo, user, plan = _setup(who)
    for spot in ss.SPOTS:
        for session in plan.all_sessions()[:6]:
            done = ss.around(session, [spot], user, None, CATALOG)
            ids = [p.exercise_id for p in done.prescriptions]
            about = (who, spot, ids)
            kept = {p.id for p in done.kept}
            assert len(set(ids)) == len(ids), about
            assert not any(ss.loads(_ex(p.exercise_id), spot)
                           for p in done.prescriptions if p.id not in kept), about
            # The rest of the workout is untouched.
            same = [p for p in session.prescriptions if not ss.loads(_ex(p.exercise_id), spot)]
            assert all(p in done.prescriptions for p in same), about


def test_nobody_young_is_told_to_hold_a_chair():
    for who in ("gym", "strong", "dumbbells", "nothing"):
        _repo, user, plan = _setup(who, age=30)
        for spot in ss.SPOTS:
            for session in plan.all_sessions()[:3]:
                done = ss.around(session, [spot], user, None, CATALOG)
                assert not {new.id for new, _ in done.swapped} & ss._CHAIR, (who, spot)


def test_the_check_in_swaps_today_only_and_undo_puts_it_back():
    repo, user, plan = _setup()
    today = _day_with(plan, "shoulder")
    before = [p.exercise_id for p in today.prescriptions]
    later = {s.id: [p.exercise_id for p in s.prescriptions]
             for s in plan.all_sessions() if s.id != today.id}
    eased = _check_in(repo, user, today.date, "shoulder")
    assert eased is not None and eased.note.startswith("Easy on your shoulders today: ")
    now = _session(eased.plan, today.id)
    assert not any(ss.loads(_ex(p.exercise_id), "shoulder") for p in now.prescriptions)
    assert later == {s.id: [p.exercise_id for p in s.prescriptions]
                     for s in eased.plan.all_sessions() if s.id != today.id}
    assert "shoulder" in athlete_state.active_soreness(user, today.date)
    assert today.id not in user.readiness_eased
    change_commit.undo(repo, user.user_id, plan.id, version=eased.undo_version)
    stored = repo.get_plan(plan.id)
    assert stored is not None
    assert [p.exercise_id for p in _session(stored, today.id).prescriptions] == before


def test_what_comes_in_has_its_own_reps_and_no_old_weight():
    repo, user, plan = _setup("strong")
    today = _day_with(plan, "shoulder")
    old = {p.id: p for p in today.prescriptions}
    eased = _check_in(repo, user, today.date, "shoulder")
    assert eased is not None
    new = [p for p in _session(eased.plan, today.id).prescriptions
           if p.exercise_id != old[p.id].exercise_id]
    assert new and all(p.start_kg is None or p.start_kg != old[p.id].start_kg for p in new)
    assert all((p.rep_low or 8) >= 8 and p.sets <= 3 for p in new if not p.superset_group)


def test_sore_and_a_short_night_is_one_change():
    repo, user, plan = _setup()
    today = _day_with(plan, "knee")
    eased = _check_in(repo, user, today.date, "knee", sleep=1, soreness=5)
    assert eased is not None
    # The sore spot is gone around, so sore muscles don't also make it all lighter.
    assert "Easy on your knees today" in eased.note and "Short night" in eased.note
    assert "one set fewer" not in eased.note


def test_without_a_membership_the_swap_still_works_and_nothing_else():
    repo, user, plan = _setup()
    today = _day_with(plan, "knee")
    eased = _check_in(repo, user, today.date, "knee", sleep=1, adapting=False)
    assert eased is not None and "Short night" not in eased.note


def test_nothing_in_the_workout_is_hard_on_it():
    repo, user, plan = _setup()
    today = next(s for s in plan.all_sessions()
                 if not any(ss.loads(_ex(p.exercise_id), "hand") for p in s.prescriptions))
    eased = _check_in(repo, user, today.date, "hand")
    assert eased is not None and eased.undo_version is None and "stays as it is" in eased.note
    assert eased.plan.version == plan.version


def test_the_note_is_in_their_language():
    repo, user, plan = _setup(locale="fr")
    today = _day_with(plan, "shoulder")
    eased = _check_in(repo, user, today.date, "shoulder")
    assert eased is not None and "épaules" in eased.note and "instead" not in eased.note


def test_a_circuit_stays_a_circuit():
    _repo, user, plan = _setup("dumbbells")
    for session in plan.all_sessions():
        done = ss.around(session, ["knee"], user, None, CATALOG)
        for new, old in done.swapped:
            assert (new.category == "cardio") == (old.category == "cardio")
        was = {p.id: p for p in session.prescriptions}
        circuits = {p.superset_group for p in session.prescriptions if p.superset_group}
        assert circuits == {p.superset_group for p in done.prescriptions if p.superset_group}
        for b in done.prescriptions:
            a = was[b.id]
            assert a.superset_group == b.superset_group
            if a.superset_group:
                assert (a.sets, a.id) == (b.sets, b.id)


@pytest.mark.parametrize("spot", ss.SPOTS)
def test_it_hurts_offers_something_that_spares_it(spot):
    """Any exercise, also one the body part has little to do with."""
    repo, _user, plan = _setup()
    session = plan.all_sessions()[0]
    for p in session.prescriptions:
        found = exercise_swap.options(repo, CATALOG, plan, session.id, p.id, sore=spot)
        assert found and all(ss.spares(e, spot) for e in found), (spot, p.exercise_id)


def test_it_hurts_swaps_this_workout_and_remembers_where():
    repo, user, plan = _setup()
    session = _day_with(plan, "knee")
    slot = next(p for p in session.prescriptions if ss.loads(_ex(p.exercise_id), "knee"))
    new = exercise_swap.options(repo, CATALOG, plan, session.id, slot.id, sore="knee")[0]
    out = exercise_swap.swap(repo, CATALOG, plan, session.id, slot.id, new.id, "not_for_me",
                             today=session.date, sore="knee")
    now = _session(out.plan, session.id)
    assert next(p for p in now.prescriptions if p.id == slot.id).exercise_id == new.id
    others = [s for s in out.plan.all_sessions() if s.id != session.id]
    assert any(p.exercise_id == slot.exercise_id for s in others for p in s.prescriptions)
    stored = repo.get_user_model(user.user_id)
    assert "knee" in athlete_state.active_soreness(stored, session.date)
    assert not stored.dislikes
    assert not athlete_state.active_soreness(stored, session.date + timedelta(days=10))


@pytest.mark.parametrize("who", PEOPLE)
def test_the_plan_takes_the_swap_whatever_the_day(who):
    """The weekly checks count today as what was planned, so a sore day is never refused."""
    for spot in ss.SPOTS:
        repo, user, plan = _setup(who)
        for session in plan.all_sessions()[:6]:
            eased = _check_in(repo, user, session.date, spot)
            assert eased is not None and "couldn't be changed" not in eased.note, (spot, session.date)
