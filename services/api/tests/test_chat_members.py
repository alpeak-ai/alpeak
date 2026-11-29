"""Chat for members, not only the owner (first-user feedback 2026-11-29, F1 to F3).

A member's conversation is stored under `<user id>:main`; the owner's under `main`. The
web app used to take the conversation id from loaded history and send it back, and the
API refuses ids with the separator, so every member's chat broke after a reload ("invalid
conversation id") while the owner never saw it. A turn the model couldn't answer (a
timeout) left the athlete's message stored with no reply, and the client dropped its copy,
so the thread later showed it out of order.

Pinned here, through the real app as a member (two-token auth seam, no mocks):
- history and chat replies carry the public conversation id (`main`), never the stored key;
- a member can send after reading history, even with the stored key an older build sent;
- another user's conversation still can't be named;
- each reply carries the turn's stored messages, with ids, in server order;
- a turn the model can't answer gets a reply in the thread and keeps the message once.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.routers.chat import TURN_FAILED_ONBOARDING
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client


@pytest.fixture
def app_client() -> Iterator[TestClient]:
    yield from two_user_client()


def _tap(client: TestClient, conversation_id: str | None, step: str, value: str) -> dict:
    r = client.post("/chat", headers=AS_BOB, json={
        "message": value, "conversation_id": conversation_id,
        "onboarding": {"kind": "answer", "step": step, "values": [value]},
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_a_member_keeps_chatting_after_reading_history(app_client):
    first = _tap(app_client, None, "goal", "lose_fat")
    assert first["conversation_id"] == "main"

    history = app_client.get("/chat/messages", headers=AS_BOB).json()
    assert history and {m["conversation_id"] for m in history} == {"main"}

    # What the web app does after a reload: carry on in the conversation history names.
    nxt = _tap(app_client, history[0]["conversation_id"], "experience", "returning")
    assert nxt["conversation_id"] == "main"


def test_the_stored_key_an_older_build_sent_still_works_but_only_for_its_owner(app_client):
    _tap(app_client, None, "goal", "lose_fat")
    assert _tap(app_client, f"{BOB}:main", "experience", "returning")["question"]
    r = app_client.post("/chat", headers=AS_BOB, json={
        "message": "x", "conversation_id": "alice:main",
        "onboarding": {"kind": "answer", "step": "experience", "values": ["returning"]},
    })
    assert r.status_code == 400
    # The owner's history never names a member's conversation either.
    assert app_client.get("/chat/messages", headers=OWNER).json() == []


def test_each_reply_carries_what_the_turn_stored_in_server_order(app_client):
    body = _tap(app_client, None, "goal", "lose_fat")
    stored = body["messages"]
    assert [m["role"] for m in stored][-2:] == ["user", "assistant"]
    assert all(m["id"] and m["conversation_id"] == "main" for m in stored)
    assert stored[-1]["content"] == body["reply"]
    assert all(m["tokens_in"] is None for m in stored)  # a member sees no token counts

    history = app_client.get("/chat/messages", headers=AS_BOB).json()
    assert [m["id"] for m in history][-len(stored):] == [m["id"] for m in stored]


@pytest.fixture
def unreachable_model(monkeypatch) -> Iterator[TestClient]:
    """A model key is set, but every call leaves through a proxy port nothing listens on:
    the provider never answers, as when it stalls (no mock: a real failed request)."""
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    yield from two_user_client(env={
        "LLM_PROVIDER": "mistral", "MISTRAL_API_KEY": "set-but-never-reached",
        "LLM_TIMEOUT_SECONDS": "0.2",
    })


def test_a_typed_message_the_model_cannot_answer_gets_a_reply_and_is_kept_once(unreachable_model):
    client = unreachable_model
    _tap(client, None, "goal", "lose_fat")
    words = "I walk to work but don't do much apart from this"
    r = client.post("/chat", headers=AS_BOB, json={"message": words, "conversation_id": "main"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reply"] == TURN_FAILED_ONBOARDING
    assert body["question"], "the taps stay so setup can go on"
    assert [(m["role"], m["content"]) for m in body["messages"]] == [
        ("user", words), ("assistant", TURN_FAILED_ONBOARDING)]

    history = client.get("/chat/messages", headers=AS_BOB).json()
    assert [m["content"] for m in history].count(words) == 1
    assert history[-1]["content"] == TURN_FAILED_ONBOARDING
