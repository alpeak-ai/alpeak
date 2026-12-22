"""A rough check-in eases today's workout on the spot (app/coach/readiness_ease.py, rule
readiness.ease_today.v1): one rough answer adds a rep in the tank on each lift, two or more
also take a set off, once per workout, and Undo puts it back."""

from __future__ import annotations

from datetime import date

import pytest

from app.coach import change_commit, plan_service, readiness_ease
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import IntensityType, Plan, SessionStatus, UserModel
from app.models.readiness import ReadinessEntry

MONDAY = date(2026, 11, 2)
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _setup(catalog, locale: str | None = None):
    repo = InMemoryRepository()
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR, locale=locale)
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, catalog, user, start=MONDAY)
    first = min(plan.all_sessions(), key=lambda s: s.date)
    return repo, user, plan, first


def _check_in(user, day, **scores) -> ReadinessEntry:
    return ReadinessEntry(user_id=user.user_id, day=day, **scores)


def _plan(repo, plan_id) -> Plan:
    plan = repo.get_plan(plan_id)
    assert plan is not None
    return plan


def _session(repo, plan_id, session_id):
    return next(s for s in _plan(repo, plan_id).all_sessions() if s.id == session_id)


def test_a_short_night_adds_a_rep_in_the_tank_and_undo_puts_it_back(catalog):
    repo, user, plan, today = _setup(catalog)
    before = {p.id: p for p in today.prescriptions}
    eased = readiness_ease.ease_today(repo, catalog, user, _check_in(user, today.date, sleep=2,
                                                                      energy=4), today.date)
    assert eased is not None and eased.note.startswith("Short night")
    after = _session(repo, plan.id, today.id)
    rir = [p for p in after.prescriptions if p.intensity_type == IntensityType.rir]
    assert rir and all(p.intensity_value == before[p.id].intensity_value + 1 for p in rir)
    assert all(p.sets == before[p.id].sets for p in after.prescriptions), "one sign: same sets"
    back = change_commit.undo(repo, user.user_id, plan.id, eased.undo_version)
    restored = next(s for s in back.all_sessions() if s.id == today.id)
    assert [(p.sets, p.intensity_value) for p in restored.prescriptions] == [
        (p.sets, p.intensity_value) for p in today.prescriptions]


def test_a_rough_day_also_takes_a_set_off_and_happens_once(catalog):
    repo, user, plan, today = _setup(catalog)
    before = {p.id: p.sets for p in today.prescriptions}
    entry = _check_in(user, today.date, sleep=3, energy=2, soreness=4, stress=5)
    eased = readiness_ease.ease_today(repo, catalog, user, entry, today.date)
    assert eased is not None and "one set fewer" in eased.note
    after = _session(repo, plan.id, today.id)
    assert any(p.sets == before[p.id] - 1 for p in after.prescriptions)
    assert all(p.sets >= min(2, before[p.id]) for p in after.prescriptions)
    # Editing the check-in again doesn't ease the same workout twice.
    user = repo.get_user_model(user.user_id)
    assert readiness_ease.ease_today(repo, catalog, user, entry, today.date) is None


def test_a_good_day_or_no_workout_today_changes_nothing(catalog):
    repo, user, plan, today = _setup(catalog)
    good = _check_in(user, today.date, sleep=4, energy=4, soreness=2, stress=1)
    assert readiness_ease.ease_today(repo, catalog, user, good, today.date) is None
    rest_day = date(2026, 11, 1)
    assert readiness_ease.ease_today(repo, catalog, user, _check_in(user, rest_day, sleep=1),
                                     rest_day) is None
    # Done already: nothing to ease.
    stored = _plan(repo, plan.id)
    next(s for s in stored.all_sessions() if s.id == today.id).status = SessionStatus.done
    repo.save_plan(stored)
    version = _plan(repo, plan.id).version
    assert readiness_ease.ease_today(repo, catalog, user, _check_in(user, today.date, sleep=1),
                                     today.date) is None
    assert _plan(repo, plan.id).version == version


def test_the_note_is_in_french_for_a_french_member(catalog):
    repo, user, _plan, today = _setup(catalog, locale="fr")
    eased = readiness_ease.ease_today(repo, catalog, user, _check_in(user, today.date, sleep=1,
                                                                      energy=1), today.date)
    assert eased is not None and "séance" in eased.note
    assert "allégée\u00a0: " in eased.note  # French spacing before the colon


def test_keeping_the_usual_workout_can_be_taken_back_once(catalog):
    """The toast after "Keep my usual workout" has its own Undo (change_commit.redo): the
    lighter version comes back, with its own Undo again; a stale redo is refused."""
    repo, user, plan, today = _setup(catalog)
    eased = readiness_ease.ease_today(repo, catalog, user, _check_in(user, today.date, sleep=2,
                                                                      energy=4), today.date)
    assert eased is not None
    lighter = [(p.sets, p.intensity_value) for p in _session(repo, plan.id, today.id).prescriptions]
    usual = [(p.sets, p.intensity_value) for p in today.prescriptions]
    change_commit.undo(repo, user.user_id, plan.id, eased.undo_version)
    again = change_commit.redo(repo, user.user_id, plan.id)
    assert [(p.sets, p.intensity_value) for p in next(
        s for s in again.all_sessions() if s.id == today.id).prescriptions] == lighter
    with pytest.raises(change_commit.UndoError):
        change_commit.redo(repo, user.user_id, plan.id)  # nothing undone any more
    back = change_commit.undo(repo, user.user_id, plan.id, again.version)
    assert [(p.sets, p.intensity_value) for p in next(
        s for s in back.all_sessions() if s.id == today.id).prescriptions] == usual
