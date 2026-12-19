"""What went wrong for a member is kept on their account (app.problems): every error
logged while the app works for them, a crash in their phone app included, with when and
the request id, never what they wrote. Admin shows it on the member, their export holds
it, deleting the account removes it."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app import clock, problems
from app.data.repository import InMemoryRepository
from app.models import Account
from app.tenancy import _current_user
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield from two_user_client()


def _bob_has_an_account() -> None:
    from app.container import get_container

    get_container().repo.save_account(Account(subject="iss|bob", user_id=BOB,
                                              email="bob@example.com",
                                              created_at=datetime(2026, 11, 2, tzinfo=UTC)))


def test_an_app_crash_shows_on_the_member_in_admin_and_in_their_export(client):
    from app.container import get_container

    _bob_has_an_account()
    res = client.post("/app-errors", headers=AS_BOB, json={
        "message": "TypeError: plan is undefined (bob@example.com)", "where": "/today"})
    assert res.status_code == 204
    problems.flush(get_container().repo)

    row = next(r for r in client.get("/admin/members", headers=OWNER).json()
               if r["user_id"] == BOB)
    # Only this crash's note: the suite's other tests run work for "bob" too, and an
    # error from a thread of theirs still finishing is noted for bob as well.
    [p] = [x for x in row["problems"] if x["what"].startswith("app crashed")]
    assert p["what"] == "app crashed on /today: TypeError: plan is undefined ([email])"
    assert p["request_id"]
    exported = client.get("/me/export", headers=AS_BOB).json()["problems"]
    assert p["what"] in [x["what"] for x in exported]


def test_one_note_per_request_newest_kept_and_none_after_deletion():
    repo = InMemoryRepository()
    repo.save_account(Account(subject="iss|sam", user_id="sam", email="sam@example.test",
                              created_at=datetime(2026, 11, 2, tzinfo=UTC)))
    handler = problems.ProblemHandler()
    log = logging.getLogger("alpeak.test")
    log.addHandler(handler)
    token = _current_user.set("sam")
    try:
        # A failed request logs the error, then its request line: one note.
        log.error("planner failed", extra={"request_id": "r1"})
        log.error("POST /plans/p/log 500 12ms", extra={"request_id": "r1"})
        for i in range(problems.KEPT + 5):
            log.error("sync failed %d", i, extra={"request_id": f"s{i}"})
        log.warning("a warning is not a problem")
        problems.flush(repo)
        kept = repo.get_problems("sam")
        assert kept is not None and len(kept.items) == problems.KEPT
        assert kept.items[-1].what == f"sync failed {problems.KEPT + 4}"

        # Deleting the account removes them, and an error still on its way adds none.
        repo.wipe_user_data("sam")
        assert repo.get_problems("sam") is None
        account = repo.get_account("iss|sam")
        assert account is not None
        repo.save_account(account.model_copy(update={"deleted_at": clock.now()}))
        log.error("late error for a deleted account")
        problems.flush(repo)
        assert repo.get_problems("sam") is None
    finally:
        _current_user.reset(token)
        log.removeHandler(handler)


def test_notes_older_than_30_days_are_dropped():
    """The privacy notice says technical notes are deleted after 30 days."""
    from datetime import timedelta

    from app.models import Problem, Problems

    now = datetime(2026, 12, 19, tzinfo=UTC)
    kept = Problems(user_id="sam", items=[
        Problem(at=now - timedelta(days=31), what="old"),
        Problem(at=now - timedelta(days=29), what="recent"),
    ])
    assert [p.what for p in problems.recent(kept, now)] == ["recent"]
