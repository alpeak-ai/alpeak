"""The slim coach experiment (app/coach/slim_chat.py): the code around its one model call.

The model's own turns are only checked live; here: the research findings it reads are the
whole rule book, and what it chooses to keep lands in the profile the planner and the
safety checks read.
"""

from __future__ import annotations

import json
from pathlib import Path

import app.rulebook as rb
from app.coach import slim_chat
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID, UserModel


def _repo(**kw) -> InMemoryRepository:
    repo = InMemoryRepository()
    repo.save_user_model(UserModel(**kw))
    return repo


def test_the_findings_text_carries_every_reviewed_claim_and_the_limits():
    claims = json.loads((Path(rb.__file__).parent / "claims.json").read_text())["claims"]
    text = slim_chat.findings()
    assert all(c["statement"] in text for c in claims)
    assert "22 hard sets" in text


def test_an_injury_said_in_chat_is_kept_and_cleared_when_it_heals():
    repo = _repo(equipment=["dumbbell"])
    out = slim_chat.save_to_profile(repo, SINGLE_USER_ID, {"injuries_add": ["left wrist"]})
    assert out["ok"]
    assert repo.get_user_model(SINGLE_USER_ID).injuries == ["left wrist"]
    slim_chat.save_to_profile(repo, SINGLE_USER_ID, {"injuries_clear": ["wrist"]})
    assert repo.get_user_model(SINGLE_USER_ID).injuries == []


def test_equipment_time_likes_and_notes_are_kept():
    repo = _repo(equipment=["dumbbell"], days_per_week=3)
    slim_chat.save_to_profile(repo, SINGLE_USER_ID, {
        "equipment_add": ["barbell"], "equipment_remove": ["dumbbell"],
        "days_per_week": 2, "session_minutes": 40, "dislikes_add": ["burpees"],
        "likes_add": ["deadlift"], "note": "Ski season starts in February",
    })
    user = repo.get_user_model(SINGLE_USER_ID)
    assert user.equipment == ["barbell"]
    assert (user.days_per_week, user.session_minutes) == (2, 40)
    assert user.dislikes == ["burpees"] and user.preferred_exercises == ["deadlift"]
    assert [n.text for n in user.coach_notes] == ["Ski season starts in February"]


def test_nonsense_values_are_ignored():
    repo = _repo(days_per_week=3)
    out = slim_chat.save_to_profile(repo, SINGLE_USER_ID, {"days_per_week": 12, "note": " "})
    assert out["saved"] == ["nothing new"]
    assert repo.get_user_model(SINGLE_USER_ID).days_per_week == 3


def test_the_slim_coach_drops_only_the_research_lookup():
    from app.coach import tools

    names = {t["name"] for t in tools.tool_dicts(can_send=True)}
    assert set(slim_chat.DROPPED_TOOLS) == {"search_knowledge"} and "search_knowledge" in names


def test_check_in_tool_offers_the_answer_values():
    from app.coach.check_ins import ANSWER_VALUES

    props = slim_chat.CHECK_IN_TOOL["input_schema"]["properties"]
    assert set(props) == set(ANSWER_VALUES)
