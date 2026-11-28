"""The intake turn schema takes the loose shapes models really send.

Coach evals (2026-11-26): onboarding turns sometimes came back as "unusable intake output"
and the athlete got an error, mostly with a Claude coach. One loosely typed field
("3-4", "45 min", a string for a list, null) failed the whole turn. apply_updates still
validates every value; this only fixes the shape.
"""

from __future__ import annotations

from app.coach.intake import IntakeTurn, apply_updates
from app.models import UserModel


def test_loose_slot_shapes_are_coerced():
    turn = IntakeTurn.model_validate({
        "reply": "Got it!",
        "updates": {"goals": "build muscle, get stronger", "days_per_week": "3-4",
                    "session_minutes": "45 min", "plan_weeks": 8.0, "equipment": "dumbbells",
                    "injuries": None, "dislikes": ["burpees", None]},
        "quick_replies": [{"label": "3 days"}, "4 days"],
    })
    u = turn.updates
    assert u.goals == ["build muscle", "get stronger"]
    assert (u.days_per_week, u.session_minutes, u.plan_weeks) == (3, 45, 8)
    assert u.equipment == ["dumbbells"] and u.injuries == [] and u.dislikes == ["burpees"]
    assert turn.quick_replies == ["3 days", "4 days"]


def test_nulls_and_unreadable_numbers_mean_unknown():
    turn = IntakeTurn.model_validate({"reply": None, "updates": None, "quick_replies": None})
    assert turn.reply == "" and turn.quick_replies == []
    assert IntakeTurn.model_validate(
        {"updates": {"days_per_week": "a few", "session_minutes": True}}
    ).updates.days_per_week is None


def test_coerced_slots_still_go_through_validation():
    user = UserModel(user_id="u")
    apply_updates(user, IntakeTurn.model_validate(
        {"updates": {"days_per_week": "3-4", "equipment": "dumbbells"}}).updates)
    assert user.days_per_week == 3 and user.equipment == ["dumbbell"]
