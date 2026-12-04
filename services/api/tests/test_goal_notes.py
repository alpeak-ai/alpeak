"""The fat-loss background is in the coach's prompt only for fat-loss athletes (coach eval
FITS_PERSON, 2026-11-27: with it in every prompt, a build-muscle athlete was told his arm
work would grow "while the fat comes off")."""

from __future__ import annotations

from app.coach.orchestrator import FAT_LOSS_NOTE, SCIENCE_CORE, goal_notes
from app.models import SINGLE_USER_ID, UserModel


def _user(*goals: str) -> UserModel:
    return UserModel(user_id=SINGLE_USER_ID, goals=list(goals))


def test_fat_loss_background_only_for_fat_loss_goals():
    assert goal_notes(_user("lose fat")) == FAT_LOSS_NOTE
    assert goal_notes(_user("get lean")) == FAT_LOSS_NOTE
    for goals in (("build muscle",), ("get stronger",), ()):
        assert goal_notes(_user(*goals)) == "", goals
    # Any other goal gets its own reasons, never a muscle or strength pitch (heard_posture).
    for goal in ("general fitness", "fix my posture", "stay independent"):
        note = goal_notes(_user(goal))
        assert goal in note and "never sell" in note and "fat comes off" not in note, goal
    assert "fat comes off" not in SCIENCE_CORE


def test_core_prompt_bans_jargon_and_app_labels():
    for word in ("'RIR'", "'RM'", "'e1RM'", "'hypertrophy'"):
        assert word in SCIENCE_CORE
    assert "Never quote the app's notes, labels or field names" in SCIENCE_CORE
