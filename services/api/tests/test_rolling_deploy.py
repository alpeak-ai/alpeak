"""Two API copies can share one database (zero-downtime deploys, plan 2026-11-29, PR 1).

A rolling deploy starts the new copy before the old one stops, so for a few seconds both
serve requests against the same Postgres. Pinned:

1. chat messages and usage rows keep a strict order whichever copy writes them (the order
   used to come from a counter in each process, so two copies handed out the same numbers);
2. rows written before the shared sequence existed keep their place before new ones;
3. only one copy runs the background scheduler, and the other takes over once it stops;
4. the day each daily job last ran is stored, so a restart (every deploy) doesn't run the
   day's pull, watch top-up or reviews again.

The Postgres tests run when `TEST_POSTGRES_URL` points at a throwaway database (CI's test
job starts one); without it they skip.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import pytest

from app.container import get_container
from app.models import ChatMessage, ChatRole, SchedulerState
from app.scheduler import BackgroundScheduler

from .sources import client, nights, upload  # noqa: F401 (fixture)

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "")
needs_postgres = pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL not set")
pytestmark = pytest.mark.xdist_group("postgres")


@pytest.fixture
def two_copies():
    from app.data.repository_sql import PostgresRepository

    old, new = PostgresRepository(POSTGRES_URL), PostgresRepository(POSTGRES_URL)
    # Other tests share this database from parallel workers, and an API under test there
    # may hold the real scheduler lock: these two copies elect on a key of their own.
    key = uuid.uuid4().int >> 65
    old.scheduler_lock_key = new.scheduler_lock_key = key
    yield old, new
    for repo in (old, new):
        repo.release_scheduler_lease()
        repo._conn.close()


def _message(conversation_id: str, n: int) -> ChatMessage:
    return ChatMessage(conversation_id=conversation_id, role=ChatRole.user, content=f"m{n}")


# --- 1-2: one order across copies --------------------------------------------------


@needs_postgres
def test_messages_keep_their_order_whichever_copy_writes_them(two_copies):
    old, new = two_copies
    convo = f"rolling-{uuid.uuid4().hex}"
    for n in range(10):
        (old if n % 2 == 0 else new).append_message(_message(convo, n))

    for repo in (old, new):
        assert [m.content for m in repo.get_messages(convo)] == [f"m{n}" for n in range(10)]


@needs_postgres
def test_rows_from_before_the_sequence_stay_first(two_copies):
    """A database written by the old in-process counter: its highest number is past the
    sequence. A copy starting on it moves the sequence forward, never back."""
    old, _ = two_copies
    convo = f"rolling-{uuid.uuid4().hex}"
    early = _message(convo, 0)
    with old._lock:
        top = old._execute("SELECT COALESCE(MAX(seq), 0) FROM messages").fetchone()[0]
        old._execute(
            "INSERT INTO messages (pk, conversation_id, seq, doc) VALUES (%s, %s, %s, %s::jsonb)",
            (early.id, convo, int(top) + 1000, early.model_dump_json()),
        )
        old._commit()

    from app.data.repository_sql import PostgresRepository

    started_after = PostgresRepository(POSTGRES_URL)
    try:
        started_after.append_message(_message(convo, 1))
        old.append_message(_message(convo, 2))
        assert [m.content for m in started_after.get_messages(convo)] == ["m0", "m1", "m2"]
    finally:
        started_after._conn.close()


# --- 3: one scheduler ----------------------------------------------------------------


@needs_postgres
def test_only_one_copy_runs_the_scheduler_and_the_other_takes_over(two_copies):
    old, new = two_copies
    assert old.hold_scheduler_lease()
    assert old.hold_scheduler_lease()  # still held, not taken twice
    assert not new.hold_scheduler_lease()

    old.release_scheduler_lease()  # the old copy stops
    assert new.hold_scheduler_lease()
    assert not old.hold_scheduler_lease()


@needs_postgres
def test_a_copy_that_dies_frees_the_scheduler(two_copies):
    old, new = two_copies
    assert old.hold_scheduler_lease()
    old._lease_conn.close()  # the process is gone: Postgres drops its session locks
    assert new.hold_scheduler_lease()


# --- 4: the day's work runs once, across restarts ------------------------------------


def test_a_restart_does_not_run_the_days_pull_again(client):  # noqa: F811
    from app.integrations.phone_health import PhoneHealthProvider

    cont = get_container()
    upload(client, days=nights(2))
    pulled: list[tuple] = []

    class CountedStore(PhoneHealthProvider):
        """The real store, noting each time the sync reads it."""

        def pull_and_store_observations(self, user_id, start, end, **kw):
            pulled.append((start, end))
            return super().pull_and_store_observations(user_id, start, end, **kw)

    cont.phone_health = [CountedStore("health_connect", "Health Connect", "android",
                                      hrv_method="rmssd", repo=lambda: cont.repo)]
    morning = datetime(2026, 11, 29, 7, 0, tzinfo=UTC)

    BackgroundScheduler(cont)._run_due(morning)
    assert pulled
    state = cont.repo.get_scheduler_state()
    assert state is not None
    assert state.last_pull_day == morning.date()
    assert state.last_synthesis_check_day == morning.date()

    pulled.clear()
    BackgroundScheduler(cont)._run_due(morning.replace(hour=9))  # the deploy's new copy
    assert pulled == []

    BackgroundScheduler(cont)._run_due(morning.replace(day=30))  # the next morning
    assert pulled


def test_marking_one_job_keeps_the_other(client):  # noqa: F811
    cont = get_container()
    day = datetime(2026, 11, 29, tzinfo=UTC).date()
    cont.repo.save_scheduler_state(SchedulerState(last_pull_day=day))
    BackgroundScheduler(cont)._mark(last_synthesis_check_day=day)
    state = cont.repo.get_scheduler_state()
    assert state is not None
    assert (state.last_pull_day, state.last_synthesis_check_day) == (day, day)


@needs_postgres
def test_postgres_stores_the_scheduler_state(two_copies):
    old, new = two_copies
    day = datetime(2026, 11, 29, tzinfo=UTC).date()
    old.save_scheduler_state(SchedulerState(last_pull_day=day))
    state = new.get_scheduler_state()
    assert state is not None
    assert state.last_pull_day == day
