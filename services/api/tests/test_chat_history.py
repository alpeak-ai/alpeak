"""Chat history paging + retention (DESIGN.md §8).

Pinned here: the transcript can be read a page at a time from the newest message backwards
(the chat UI opens at the latest message and loads older ones on scroll), and messages past
the retention window are deleted only once the rolling summary covers them, never the
summary's own cutoff, never the newest `chat_min_kept_messages`. Pruning the onboarding
Garmin announcement doesn't make the coach announce it again.

No mocks: real InMemoryRepository / SqliteRepository, real Settings, real TestClient.
"""

from __future__ import annotations

import os
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.coach.feed import MAIN_CONVERSATION_ID, analysis_done_message
from app.coach.memory.store import DefaultMemoryStore
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.data.repository_sql import SqliteRepository
from app.models import SINGLE_USER_ID, ChatMessage, ChatRole, ConversationSummary, utcnow

CONVO = "c-history"
REPOS = [InMemoryRepository, lambda: SqliteRepository(":memory:")]


def _settings(**over) -> Settings:
    base = {
        "database_url": "memory://",
        "llm_provider": "anthropic",
        "anthropic_api_key": "", "google_api_key": "", "mistral_api_key": "",
        "chat_retention_days": 90,
        "chat_min_kept_messages": 4,
    }
    base.update(over)
    return Settings(**base)


def _seed(repo, n: int, *, days_ago_first: int = 0, convo: str = CONVO) -> list[ChatMessage]:
    """n alternating messages, one day apart, the first `days_ago_first` days ago."""
    now = utcnow()
    out = []
    for i in range(n):
        m = ChatMessage(
            conversation_id=convo,
            role=ChatRole.user if i % 2 == 0 else ChatRole.assistant,
            content=f"msg {i}",
            created_at=now - timedelta(days=days_ago_first - i),
        )
        out.append(repo.append_message(m))
    return out


@pytest.mark.parametrize("make_repo", REPOS)
class TestPaging:
    def test_latest_page_then_older(self, make_repo):
        repo = make_repo()
        msgs = _seed(repo, 7)
        page = repo.get_messages_page(CONVO, 3)
        assert [m.content for m in page] == ["msg 4", "msg 5", "msg 6"]
        older = repo.get_messages_page(CONVO, 3, before_id=page[0].id)
        assert [m.content for m in older] == ["msg 1", "msg 2", "msg 3"]
        first = repo.get_messages_page(CONVO, 3, before_id=older[0].id)
        assert [m.content for m in first] == ["msg 0"]  # short page: start reached
        assert repo.get_messages_page(CONVO, 3, before_id=msgs[0].id) == []

    def test_unknown_cursor_returns_nothing(self, make_repo):
        repo = make_repo()
        _seed(repo, 3)
        assert repo.get_messages_page(CONVO, 3, before_id="gone") == []

    def test_delete_messages(self, make_repo):
        repo = make_repo()
        msgs = _seed(repo, 4)
        assert repo.delete_messages(CONVO, [msgs[0].id, msgs[2].id]) == 2
        assert [m.content for m in repo.get_messages(CONVO)] == ["msg 1", "msg 3"]
        assert repo.delete_messages(CONVO, []) == 0


@pytest.mark.parametrize("make_repo", REPOS)
class TestRetention:
    def test_prunes_only_old_covered_messages(self, make_repo):
        repo = make_repo()
        # 20 messages: msg 0 is 200 days old, msg 19 is 181 days old... make the last
        # ones recent by seeding two runs.
        old = _seed(repo, 10, days_ago_first=200)  # 200..191 days ago
        recent = _seed(repo, 6, days_ago_first=5)  # 5..0 days ago
        repo.save_summary(ConversationSummary(
            conversation_id=CONVO, summary="older turns", covers_through_message_id=old[7].id,
        ))
        store = DefaultMemoryStore(repo, _settings())
        assert store.prune(CONVO) == 7  # msgs 0..6: covered, old, not the cutoff itself
        left = repo.get_messages(CONVO)
        assert left[0].id == old[7].id  # cutoff kept so compaction resumes from it
        assert [m.id for m in left[-6:]] == [m.id for m in recent]
        s = repo.get_summary(CONVO)
        assert s is not None and s.pruned_count == 7 and s.summary == "older turns"
        assert store.prune(CONVO) == 0  # idempotent

    def test_nothing_without_summary_or_when_disabled(self, make_repo):
        repo = make_repo()
        old = _seed(repo, 10, days_ago_first=200)
        assert DefaultMemoryStore(repo, _settings()).prune(CONVO) == 0  # no summary yet
        repo.save_summary(ConversationSummary(
            conversation_id=CONVO, summary="x", covers_through_message_id=old[8].id,
        ))
        assert DefaultMemoryStore(repo, _settings(chat_retention_days=0)).prune(CONVO) == 0
        assert len(repo.get_messages(CONVO)) == 10

    def test_keeps_newest_messages_even_when_old(self, make_repo):
        repo = make_repo()
        old = _seed(repo, 10, days_ago_first=300)  # all ancient (athlete left for months)
        repo.save_summary(ConversationSummary(
            conversation_id=CONVO, summary="x", covers_through_message_id=old[9].id,
        ))
        store = DefaultMemoryStore(repo, _settings(chat_min_kept_messages=4))
        assert store.prune(CONVO) == 6
        assert [m.content for m in repo.get_messages(CONVO)] == ["msg 6", "msg 7", "msg 8", "msg 9"]

    def test_pruned_history_announcement_is_not_repeated(self, make_repo):
        repo = make_repo()
        repo.append_message(ChatMessage(
            conversation_id=MAIN_CONVERSATION_ID, role=ChatRole.assistant,
            content="I've been through your Garmin history: 12 strength sessions. Here's what I see.",
            created_at=utcnow() - timedelta(days=400),
        ))
        rest = _seed(repo, 8, days_ago_first=300, convo=MAIN_CONVERSATION_ID)
        repo.save_summary(ConversationSummary(
            conversation_id=MAIN_CONVERSATION_ID, summary="x", covers_through_message_id=rest[3].id,
        ))
        store = DefaultMemoryStore(repo, _settings())
        assert store.prune(MAIN_CONVERSATION_ID) == 4
        assert not any("Garmin history" in m.content for m in repo.get_messages(MAIN_CONVERSATION_ID))
        assert analysis_done_message(repo, SINGLE_USER_ID, observations_ingested=5) is None


BASE_ENV = {
    "DATABASE_URL": "memory://",
    "APP_TOKEN": "test-token",
    "LLM_PROVIDER": "anthropic",
    "ANTHROPIC_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "MISTRAL_API_KEY": "",
}


@pytest.fixture
def client():
    for k, v in BASE_ENV.items():
        os.environ[k] = v
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from app.main import create_app

    c = TestClient(create_app())
    c.headers.update({"Authorization": "Bearer test-token"})
    yield c
    for k in BASE_ENV:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()


def test_messages_endpoint_pages(client):
    from app.container import get_container

    repo = get_container().repo
    _seed(repo, 5, convo=MAIN_CONVERSATION_ID)
    full = client.get("/chat/messages").json()
    assert len(full) == 5  # no limit: whole transcript (older clients)
    page = client.get("/chat/messages", params={"limit": 2}).json()
    assert [m["content"] for m in page] == ["msg 3", "msg 4"]
    older = client.get("/chat/messages", params={"limit": 2, "before": page[0]["id"]}).json()
    assert [m["content"] for m in older] == ["msg 1", "msg 2"]
    assert client.get("/chat/messages", params={"limit": 0}).status_code == 422


# --- change cards kept with their reply -------------------------------------------------

def _preview(**over):
    from app.coach.schemas import AdaptPreviewOut

    base = {"plan_id": "p1", "loop": "short", "scope": "session", "rationale": "",
            "ops": [{"op": "set_exercises", "card": {"day": "Thu 10 Dec", "rows": [
                {"kind": "swap", "from": "Reverse Lunge", "to": "Step-Up", "dose": "3 × 10"}]}}],
            "expected_version": 4, "applied": True}
    base.update(over)
    return AdaptPreviewOut(**base)


def test_only_a_card_the_chat_shows_is_kept():
    from app.coach.orchestrator import _stored_card

    assert _stored_card(None) is None
    assert _stored_card(_preview(applicable=False, blocked_why="no")) is None
    assert _stored_card(_preview(ops=[])) is None
    kept = _stored_card(_preview())
    assert kept is not None and kept["expected_version"] == 4
    assert kept["ops"][0]["card"]["rows"][0]["to"] == "Step-Up"


@pytest.mark.parametrize("make_repo", REPOS)
def test_a_reply_card_survives_a_reload(make_repo):
    """The chat reloads the transcript after a restart: the card and its Undo come back."""
    from app.coach.orchestrator import _stored_card

    repo = make_repo()
    repo.append_message(ChatMessage(conversation_id=CONVO, role=ChatRole.user, content="knee"))
    repo.append_message(ChatMessage(conversation_id=CONVO, role=ChatRole.assistant,
                                    content="Swapped", card=_stored_card(_preview())))
    user, reply = repo.get_messages_page(CONVO, 10)
    assert user.card is None
    assert reply.card is not None and reply.card["plan_id"] == "p1"
    assert reply.card["ops"][0]["card"]["day"] == "Thu 10 Dec"
