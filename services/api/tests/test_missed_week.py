"""A missed workout is moved, not lost (app/coach/missed_week.py): the morning after, the
coach puts it on the next day that works, says so in one line, and Undo puts it back."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import change_commit, missed_week, plan_service
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import SessionStatus, UserModel
from app.tenancy import conversation_key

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
    return repo, user, plan


def _sessions(plan):
    return sorted(plan.all_sessions(), key=lambda s: s.date)


def _done(repo, plan, *indexes: int):
    ss = _sessions(plan)
    for i in indexes:
        ss[i].status = SessionStatus.done
    repo.save_plan(plan)
    return repo.get_plan(plan.id), _sessions(repo.get_plan(plan.id))


def _last_message(repo, user):
    return repo.get_messages(conversation_key(user.user_id, "main"))[-1]


def test_a_missed_workout_moves_to_the_next_day_that_works_and_undo_puts_it_back(catalog):
    repo, user, plan = _setup(catalog)
    plan, ss = _done(repo, plan, 0)
    missed = ss[1]
    today = missed.date + timedelta(days=1)
    moved = missed_week.rearrange(repo, catalog, user, plan, today)
    assert moved is not None and moved.session_id == missed.id and moved.to_day >= today
    after = repo.get_plan(plan.id)
    assert next(s for s in after.all_sessions() if s.id == missed.id).date == moved.to_day
    # Nothing lost: as many workouts as before, and no two on the same day.
    dates = [s.date for s in after.all_sessions()]
    assert len(dates) == len(ss) and len(set(dates)) == len(dates)

    msg = _last_message(repo, user)
    assert msg.content.startswith(f"You missed {missed.date.strftime('%A')}'s workout. "
                                  "No worries, life happens: I moved it to ")
    assert msg.quick_replies == [{"label": "Undo", "action": "undo", "plan_id": plan.id,
                                  "version": str(after.version)}]
    back = change_commit.undo(repo, user.user_id, plan.id, int(msg.quick_replies[0]["version"]))
    assert [s.date for s in _sessions(back)] == [s.date for s in ss]


def test_the_message_is_in_the_athletes_language(catalog):
    repo, user, plan = _setup(catalog, locale="fr")
    plan, ss = _done(repo, plan, 0)
    today = ss[1].date + timedelta(days=1)
    assert missed_week.rearrange(repo, catalog, user, plan, today) is not None
    text = _last_message(repo, user).content
    assert text.startswith("Pas de séance mercredi ? Pas grave, ça arrive : je l’ai décalée à ")
    assert _last_message(repo, user).quick_replies[0]["label"] == "Annuler"


def test_two_misses_in_a_row_are_left_to_the_days_check_in(catalog):
    repo, user, plan = _setup(catalog)
    plan, ss = _done(repo, plan, 0)
    today = ss[2].date + timedelta(days=1)
    assert missed_week.rearrange(repo, catalog, user, plan, today) is None
    assert repo.get_plan(plan.id).version == plan.version


def test_a_workout_is_moved_once_not_chased_through_the_week(catalog):
    repo, user, plan = _setup(catalog)
    plan, ss = _done(repo, plan, 0)
    moved = missed_week.rearrange(repo, catalog, user, plan, ss[1].date + timedelta(days=1))
    assert moved is not None
    # Missed again on its new day: it stays put.
    again = moved.to_day + timedelta(days=1)
    assert missed_week.rearrange(repo, catalog, repo.get_user_model(user.user_id),
                                 repo.get_plan(plan.id), again) is None


def test_old_misses_and_misses_followed_by_a_workout_stay_history(catalog):
    repo, user, plan = _setup(catalog)
    plan, ss = _done(repo, plan, 0)
    assert missed_week.rearrange(repo, catalog, user, plan,
                                 ss[1].date + timedelta(days=missed_week.RECENT_DAYS + 1)) is None
    plan, ss = _done(repo, plan, 2)
    assert missed_week.missed(plan, ss[2].date + timedelta(days=1)) is None


def test_nothing_moves_while_the_plan_is_on_hold(catalog):
    repo, user, plan = _setup(catalog)
    plan, ss = _done(repo, plan, 0)
    user.safety_flags = {"medical": "2026-11-04"}
    assert missed_week.rearrange(repo, catalog, user, plan, ss[1].date + timedelta(days=1)) is None
