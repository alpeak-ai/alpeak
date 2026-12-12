"""The first sync that brings strength history sets the starting weights ahead from it,
and Today says so once (app/coach/history_note.py, GET/POST /me/history-note). Behind the
feature switch `recovery_data`. No mocks: the real container, plan and profile."""

from __future__ import annotations

from datetime import date

from app import features
from app.coach import history_note, start_loads
from app.container import get_container
from app.models import ProfileTrait, TraitSource, TraitStatus

from .sources import client  # noqa: F401 (fixture)
from .test_phone_health import U, _plan

HISTORY = "I've been through your Garmin history: 24 strength sessions. Here's what I see."


def _history_lift(cont, plan) -> str:
    """An e1RM from the history for the plan's first main lift, as the profile keeps it."""
    lift = start_loads.main_lifts(plan, date.today())[0]
    cont.repo.save_trait(ProfileTrait(
        user_id=U, key=f"e1rm:{start_loads.norm(lift.display_name)}", value=140.0,
        source=TraitSource.derived, confidence=0.9, status=TraitStatus.active))
    return lift.exercise_id


def test_history_sets_starting_weights_and_today_says_so_once(client):  # noqa: F811
    cont = get_container()
    features.set_everyone(cont.repo, history_note.FEATURE, "on")
    plan = _plan(cont, days_ago=0)
    _history_lift(cont, plan)

    assert client.get("/me/history-note").json() == {"sessions": None, "workouts_changed": None}
    changed = history_note.after_history(cont.repo, U, HISTORY)
    assert changed > 0
    note = client.get("/me/history-note").json()
    assert note["workouts_changed"] == changed and note["sessions"] is not None
    # Once: a later history message changes nothing more, and closing it hides it.
    assert history_note.after_history(cont.repo, U, HISTORY) == 0
    client.post("/me/history-note/seen")
    assert client.get("/me/history-note").json() == {"sessions": None, "workouts_changed": None}


def test_other_messages_or_the_switch_off_do_nothing(client):  # noqa: F811
    cont = get_container()
    plan = _plan(cont, days_ago=0)
    _history_lift(cont, plan)
    features.set_everyone(cont.repo, history_note.FEATURE, "off")
    assert history_note.after_history(cont.repo, U, HISTORY) == 0
    features.set_everyone(cont.repo, history_note.FEATURE, "on")
    assert history_note.after_history(cont.repo, U, "Garmin is connected. I'll learn from your workouts as they come in.") == 0
    assert history_note.after_history(cont.repo, U, None) == 0
    assert cont.repo.get_user_model(U).history_note is None
