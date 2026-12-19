"""The coach works around the athlete's phone calendar (app/coach/calendar_read.py).

Pins: only plain blocks come in (no titles); a block over the usual training time on a
workout day moves the week, saved with Undo, said in one line in their language; a day
travelling does too; a trip (two days or more) is never acted on, only returned so the coach
can ask; a meeting outside the usual time, or on a rest day, changes nothing; each clash
is acted on once, so Undo sticks; the switch off answers 404; stopping drops the blocks.
No mocks: real API, real repository, real planner and rescheduler.
"""

from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.models import SINGLE_USER_ID, ProfileTrait, SessionStatus, TraitSource, UserModel
from app.models.user import ExperienceLevel

BASE_ENV = {
    "DATABASE_URL": "memory://", "APP_TOKEN": "test-token", "LLM_PROVIDER": "anthropic",
    "ANTHROPIC_API_KEY": "", "GOOGLE_API_KEY": "", "MISTRAL_API_KEY": "",
}


@pytest.fixture
def client():
    os.environ.update(BASE_ENV)
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from app.main import create_app

    c = TestClient(create_app())
    c.headers["Authorization"] = f"Bearer {os.environ['APP_TOKEN']}"
    from app import features

    features.set_everyone(get_container().repo, "calendar_feed", "on")
    yield c
    for k in BASE_ENV:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def _plan(locale: str | None = None, window: dict | None = None):
    from app.coach.planner import generate_plan
    from app.container import get_container

    cont = get_container()
    user = UserModel(user_id=SINGLE_USER_ID, goals=["build muscle"],
                     experience_level=ExperienceLevel.intermediate, days_per_week=3,
                     session_minutes=45, equipment=["barbell", "dumbbell"],
                     constraints_asked=True, locale=locale)
    cont.repo.save_user_model(user)
    # Start tomorrow so every workout is ahead and can move.
    plan = generate_plan(user, cont.catalog, weeks=4, start=clock.today() + timedelta(days=1))
    cont.repo.save_plan(plan)
    if window is not None:
        cont.repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="preferred_training_time", value=window,
            source=TraitSource.inferred_activity, confidence=0.8))
    return cont, plan


EVENING = {"weekdays": "18:00-19:30", "weekend": "18:00-19:30"}


def _at(day: date, hh: int, mm: int = 0) -> str:
    return datetime.combine(day, time(hh, mm)).isoformat()


def _first_workout(plan):
    return min(plan.all_sessions(), key=lambda s: s.date)


def _put(client, blocks):
    return client.put("/me/calendar/blocks", json={"blocks": blocks})


def test_a_busy_evening_on_a_workout_day_moves_the_week_with_undo(client):
    cont, plan = _plan(window=EVENING)
    first = _first_workout(plan)
    r = _put(client, [{"start": _at(first.date, 17, 30), "end": _at(first.date, 21), "kind": "busy"}])
    assert r.status_code == 200, r.text
    out = r.json()
    assert "Your calendar is full on" in out["note"] and out["undo_version"]
    assert out["plan_id"] == plan.id

    after = cont.repo.get_plan(plan.id)
    moved = next(s for s in after.all_sessions() if s.id == first.id)
    assert moved.date != first.date or moved.status != SessionStatus.planned
    assert any(e.date == first.date and e.unavailable for e in after.events)

    # The same calendar again changes nothing more (acted on once).
    again = _put(client, [{"start": _at(first.date, 17, 30), "end": _at(first.date, 21), "kind": "busy"}])
    assert again.json()["note"] == ""

    # Undo puts the week back, and the next refresh doesn't redo it.
    from app.coach import change_commit

    change_commit.undo(cont.repo, SINGLE_USER_ID, plan.id, out["undo_version"])
    _put(client, [{"start": _at(first.date, 17, 30), "end": _at(first.date, 21), "kind": "busy"}])
    back = next(s for s in cont.repo.get_plan(plan.id).all_sessions() if s.id == first.id)
    assert back.date == first.date


def test_meetings_outside_the_usual_time_or_on_rest_days_change_nothing(client):
    cont, plan = _plan(window=EVENING)
    first = _first_workout(plan)
    days = {s.date for s in plan.all_sessions()}
    rest = next(first.date + timedelta(days=i) for i in range(1, 7)
                if first.date + timedelta(days=i) not in days)
    r = _put(client, [
        {"start": _at(first.date, 9), "end": _at(first.date, 12), "kind": "busy"},
        {"start": _at(rest, 18), "end": _at(rest, 20), "kind": "busy"},
    ])
    assert r.json()["note"] == ""
    assert cont.repo.get_plan(plan.id).version == plan.version


def test_without_a_usual_time_only_a_full_day_counts(client):
    _cont, plan = _plan()
    first = _first_workout(plan)
    assert _put(client, [{"start": _at(first.date, 18), "end": _at(first.date, 20), "kind": "busy"}]
                ).json()["note"] == ""
    r = _put(client, [{"start": _at(first.date, 8), "end": _at(first.date, 19), "kind": "busy"}])
    assert "Your calendar is full on" in r.json()["note"]


def test_a_day_travelling_moves_the_week_in_french(client):
    _cont, plan = _plan(locale="fr")
    first = _first_workout(plan)
    r = _put(client, [{"start": _at(first.date, 7), "end": _at(first.date, 11), "kind": "travel"}])
    assert "Tu voyages" in r.json()["note"]


def test_a_trip_is_asked_about_never_acted_on(client):
    cont, plan = _plan(window=EVENING)
    first = _first_workout(plan)
    end = first.date + timedelta(days=3)
    r = _put(client, [
        {"start": _at(first.date, 7), "end": _at(first.date, 9), "kind": "travel"},
        {"start": _at(first.date, 0), "end": _at(end + timedelta(days=1), 0), "kind": "travel",
         "all_day": True},
    ])
    out = r.json()
    assert out["note"] == ""
    assert out["trips"] == [{"start": first.date.isoformat(), "end": end.isoformat()}]
    # No workout moved; the coach asks, with the days filled in for Away.
    after = cont.repo.get_plan(plan.id)
    assert [s.date for s in after.all_sessions()] == [s.date for s in plan.all_sessions()]
    msgs = _messages(cont)
    assert "Your calendar shows you away from" in msgs[-1].content
    taps = msgs[-1].quick_replies
    assert [t["label"] for t in taps] == ["Yes, I'll train there", "No training while away",
                                          "I'm not going"]
    assert taps[0]["action"] == "open_away"
    assert (taps[0]["from"], taps[0]["until"]) == (first.date.isoformat(), end.isoformat())
    # Asked once per trip.
    _put(client, [{"start": _at(first.date, 0), "end": _at(end + timedelta(days=1), 0),
                   "kind": "travel", "all_day": True}])
    assert len(_messages(cont)) == len(msgs)


def _messages(cont):
    from app.coach.feed import MAIN_CONVERSATION_ID, conversation_key

    return cont.repo.get_messages(conversation_key(SINGLE_USER_ID, MAIN_CONVERSATION_ID))


def test_only_three_weeks_kept_and_stopping_drops_them(client):
    from app.container import get_container

    _plan()
    today = clock.today()
    _put(client, [
        {"start": _at(today + timedelta(days=2), 9), "end": _at(today + timedelta(days=2), 10)},
        {"start": _at(today + timedelta(days=40), 9), "end": _at(today + timedelta(days=40), 10)},
        {"start": _at(today - timedelta(days=5), 9), "end": _at(today - timedelta(days=5), 10)},
    ])
    repo = get_container().repo
    assert len(repo.get_user_model(SINGLE_USER_ID).calendar_blocks) == 1
    assert client.delete("/me/calendar/blocks").status_code == 204
    assert repo.get_user_model(SINGLE_USER_ID).calendar_blocks == []


def test_titles_are_refused_and_the_switch_off_answers_404(client):
    from app import features
    from app.container import get_container

    _plan()
    day = clock.today() + timedelta(days=2)
    blocks = [{"start": _at(day, 9), "end": _at(day, 10), "kind": "busy"}]
    titled = [{**blocks[0], "title": "Doctor"}]
    assert _put(client, titled).status_code == 422
    features.set_everyone(get_container().repo, "calendar_feed", "off")
    assert _put(client, blocks).status_code == 404
