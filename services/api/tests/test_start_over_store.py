"""Start over (`wipe_user_data(keep_account=True)`) on every store: the training data
goes, what belongs to the account stays (when they last used the app, the feedback they
sent us, this month's spend), and another person's data is never touched."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.data.observation import ObservationQuery
from app.data.repository import InMemoryRepository
from app.data.repository_sql import SqliteRepository
from app.models import (
    ChatMessage,
    ChatRole,
    ConversationSummary,
    Feedback,
    LastUse,
    UsageEvent,
    UserModel,
)
from app.models.usage import Feature
from app.tenancy import conversation_key

ME, OTHER = "user-me", "user-other"


@pytest.fixture(params=["memory", "sqlite"])
def repo(request, tmp_path):
    return InMemoryRepository() if request.param == "memory" else SqliteRepository(str(tmp_path / "s.db"))


def _fill(repo, user_id: str) -> str:
    convo = conversation_key(user_id, "main")
    repo.save_user_model(UserModel(user_id=user_id, goals=["get stronger"]))
    repo.append_message(ChatMessage(conversation_id=convo, role=ChatRole.user, content="I love rowing"))
    repo.save_summary(ConversationSummary(conversation_id=convo, summary="Loves rowing"))
    repo.add_feedback(Feedback(user_id=user_id, rating=5))
    repo.save_last_use(LastUse(user_id=user_id, at=datetime.now(UTC)))
    repo.record_usage(UsageEvent(user_id=user_id, feature=Feature.chat, model="m", cost_usd=0.5))
    return convo


def test_start_over_keeps_the_account_and_only_touches_its_owner(repo):
    mine, theirs = _fill(repo, ME), _fill(repo, OTHER)

    repo.wipe_user_data(ME, keep_account=True)

    assert repo.get_user_model(ME).goals == []
    assert repo.get_messages(mine) == [] and repo.get_summary(mine) is None
    assert repo.query_observations(ObservationQuery(user_id=ME)) == []
    # The account's own records stay.
    assert [f.rating for f in repo.list_feedback(ME)] == [5]
    assert repo.get_last_use(ME) is not None
    assert sum(u.cost_usd for u in repo.list_usage(ME)) == 0.5
    # Someone else keeps everything.
    assert repo.get_user_model(OTHER).goals == ["get stronger"]
    assert len(repo.get_messages(theirs)) == 1 and repo.get_summary(theirs) is not None

    # An account delete takes those too.
    repo.wipe_user_data(ME)
    assert repo.list_feedback(ME) == [] and repo.get_last_use(ME) is None
