"""One bad request must never take the store down for everyone (security re-audit
2026-11-28: H1, L2, I3).

Pinned:

1. a statement Postgres refuses is rolled back, so the next query on the shared
   connection works (it used to fail for every user until the API was restarted);
2. a lost Postgres connection is replaced on the next query;
3. a NUL character, which Postgres text and jsonb can't hold, is dropped at the store;
4. query bounds and dates are checked at the door (422, never a database error);
5. `/healthz` answers 503 when the store doesn't, so the container check sees it;
6. what one member can store is bounded: sizes, counts and a write rate (owner exempt).

The Postgres tests run when `TEST_POSTGRES_URL` points at a throwaway database (CI's
test job starts one); without it they skip, like the live tests without keys.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.coach.schemas import MAX_TRAITS_PER_USER, TRAIT_VALUE_MAX_CHARS
from app.coach.turn_limits import TurnRefusedError, WriteLimiter
from app.config import Settings
from app.container import get_container
from app.data.repository_sql import _no_nul
from app.models import SINGLE_USER_ID
from app.models.readiness import ReadinessEntry
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL", "")
needs_postgres = pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL not set")
# CI runs the suite in parallel (pytest-xdist, --dist loadgroup): the Postgres tests share
# one database, so they stay together on one worker instead of racing on its schema.
pytestmark = pytest.mark.xdist_group("postgres")


@pytest.fixture
def app_client() -> Iterator[TestClient]:
    yield from two_user_client()


@pytest.fixture
def pg():
    from app.data.repository_sql import PostgresRepository

    repo = PostgresRepository(POSTGRES_URL)
    yield repo
    repo._conn.close()


# --- 1-3: the shared Postgres connection survives ---------------------------------


@needs_postgres
def test_a_refused_statement_does_not_break_the_next_query(pg):
    with pytest.raises(Exception, match="LIMIT must not be negative"):
        pg.list_readiness("mallory", limit=-1)
    # Every request starts with this lookup: it must still work, for everyone.
    assert pg.get_account("issuer|someone-else") is None
    saved = pg.save_readiness(ReadinessEntry(user_id="ann", day=date(2026, 1, 2), energy=4))
    assert pg.get_readiness("ann", "2026-01-02") == saved


@needs_postgres
def test_a_failed_write_leaves_nothing_half_done(pg):
    pg.save_readiness(ReadinessEntry(user_id="ann", day=date(2026, 1, 3), energy=2))
    with pytest.raises(Exception, match="LIMIT must not be negative"):
        pg.list_readiness("ann", limit=-1)
    assert pg.get_readiness("ann", "2026-01-03").energy == 2


@needs_postgres
def test_a_lost_connection_is_replaced(pg):
    pg._conn.close()  # what a database restart looks like from here
    assert pg.get_account("issuer|anyone") is None
    pg.ping()


@needs_postgres
def test_a_nul_character_is_dropped_not_fatal(pg):
    entry = ReadinessEntry(user_id="mallory", day=date(2026, 1, 4), note="a\x00b")
    pg.save_readiness(entry)
    assert pg.get_readiness("mallory", "2026-01-04").note == "ab"
    assert pg.get_account("issuer|someone-else") is None


def test_nul_is_removed_from_plain_and_json_parameters():
    assert _no_nul("a\x00b") == "ab"
    assert _no_nul('{"note": "a\\u0000b"}') == '{"note": "ab"}'
    # The athlete typed a backslash followed by u0000: that is their text, kept as is.
    assert _no_nul('{"note": "a\\\\u0000b"}') == '{"note": "a\\\\u0000b"}'
    assert _no_nul('{"note": "a\\\\\\u0000b"}') == '{"note": "a\\\\b"}'
    assert _no_nul(7) == 7 and _no_nul(None) is None


def test_sqlite_drops_a_half_done_write_when_a_statement_fails(tmp_path):
    from app.data.repository_sql import SqliteRepository

    repo = SqliteRepository(str(tmp_path / "coach.db"))
    with repo._lock:
        repo._execute("INSERT INTO app_config (pk, doc) VALUES ('half', '{}')")
        with pytest.raises(Exception, match="no such table"):
            repo._execute("INSERT INTO not_a_table VALUES (1)")
        repo._commit()
        assert repo._execute("SELECT 1 FROM app_config WHERE pk = 'half'").fetchone() is None
    repo.ping()


# --- 4: bounds at the door ----------------------------------------------------------


@pytest.mark.parametrize("limit", ["-1", "0", "100000", "abc"])
def test_readiness_history_refuses_a_limit_out_of_range(app_client, limit):
    assert app_client.get(f"/readiness/history?limit={limit}", headers=OWNER).status_code == 422


def test_readiness_takes_a_real_date_and_a_short_note(app_client):
    ok = app_client.post("/readiness", json={"day": "2026-01-05", "energy": 3}, headers=OWNER)
    assert ok.status_code == 200 and ok.json()["day"] == "2026-01-05"
    assert app_client.post("/readiness", json={"day": "soon"}, headers=OWNER).status_code == 422
    long_note = {"day": "2026-01-05", "note": "x" * 1001}
    assert app_client.post("/readiness", json=long_note, headers=OWNER).status_code == 422


@pytest.mark.parametrize("path", [
    "/exercises?q=squat&limit=-1",
    "/exercises?q=squat&limit=1000",
    "/sync/garmin/ingest?days=-5",
    "/sync/jobs?days=100000",
])
def test_other_numeric_query_bounds(app_client, path):
    method = app_client.get if path.startswith("/exercises") else app_client.post
    assert method(path, headers=OWNER).status_code == 422


# --- 5: the health check tells the truth --------------------------------------------


def test_healthz_is_503_when_the_store_does_not_answer(tmp_path, monkeypatch):
    from app.routers import health

    for client in two_user_client(f"sqlite:///{tmp_path / 'coach.db'}"):
        assert client.get("/healthz").status_code == 200
        get_container().repo._conn.close()
        # The public answer may be a moment old (below); past that it tells the truth.
        monkeypatch.setattr(health, "_checked", None)
        down = client.get("/healthz")
        assert down.status_code == 503
        assert down.json()["ok"] is False and down.json()["database"] == "unhealthy"
        # Still nothing about the setup or the error for strangers.
        assert set(down.json()) == {"ok", "version", "database"}


def test_healthz_asks_the_store_at_most_every_few_seconds(tmp_path, monkeypatch):
    """/healthz needs no sign-in and its check takes the store's lock: a stranger asking
    in a loop must not keep that lock busy (fifth audit L2). The owner's detailed view
    always asks."""
    from app.routers import health

    for client in two_user_client(f"sqlite:///{tmp_path / 'coach.db'}"):
        repo = get_container().repo
        asked: list[int] = []

        def ping(asked=asked, real=repo.ping) -> None:
            asked.append(1)
            real()

        monkeypatch.setattr(repo, "ping", ping)
        monkeypatch.setattr(health, "_checked", None)
        for _ in range(20):
            assert client.get("/healthz").status_code == 200
        assert len(asked) == 1
        assert client.get("/healthz/details", headers=OWNER).json()["ok"] is True
        assert len(asked) == 2
        # Once the answer is older than the limit, the store is asked again.
        monkeypatch.setattr(health, "PUBLIC_CHECK_SECONDS", 0.0)
        assert client.get("/healthz").status_code == 200
        assert len(asked) == 3


# --- 6: what one member can store is bounded ----------------------------------------


def test_a_profile_fact_has_a_bounded_key_and_value(app_client):
    big = {"key": "notes", "value": "x" * (TRAIT_VALUE_MAX_CHARS + 1)}
    assert app_client.post("/profile/traits", json=big, headers=AS_BOB).status_code == 422
    nested = {"key": "notes", "value": [["x" * 50] * 100]}
    assert app_client.post("/profile/traits", json=nested, headers=AS_BOB).status_code == 422
    long_key = {"key": "k" * 81, "value": 1}
    assert app_client.post("/profile/traits", json=long_key, headers=AS_BOB).status_code == 422
    fix = app_client.post("/profile/traits/notes/correct", json={"value": "x" * 5000}, headers=AS_BOB)
    assert fix.status_code == 422


def test_a_profile_holds_a_bounded_number_of_facts(app_client):
    from app.models.profile import ProfileTrait

    repo = get_container().repo
    for i in range(MAX_TRAITS_PER_USER):
        repo.save_trait(ProfileTrait(user_id=BOB, key=f"k{i}", value=i, source="declared"))
    more = app_client.post("/profile/traits", json={"key": "one_more", "value": 1}, headers=AS_BOB)
    assert more.status_code == 422 and "full" in more.json()["detail"]
    # Changing a fact that exists still works.
    same = app_client.post("/profile/traits", json={"key": "k1", "value": 2}, headers=AS_BOB)
    assert same.status_code == 200


def test_chat_and_log_requests_are_bounded(app_client):
    long_id = {"message": "hi", "conversation_id": "c" * 65}
    assert app_client.post("/chat", json=long_id, headers=AS_BOB).status_code == 422
    entries = [{"prescription_id": f"p{i}", "sets": 1} for i in range(101)]
    resp = app_client.post("/plans/any/sessions/any/log", json={"entries": entries}, headers=AS_BOB)
    assert resp.status_code == 422


def test_a_member_has_a_write_rate_and_the_owner_does_not():
    limiter = WriteLimiter(Settings(write_rate_limit_requests=3, write_rate_limit_window_seconds=600))
    for _ in range(3):
        limiter.check(BOB)
    with pytest.raises(TurnRefusedError) as refused:
        limiter.check(BOB)
    assert refused.value.status_code == 429 and refused.value.retry_after_seconds > 0
    limiter.check("someone-else")  # one member's burst doesn't slow another
    for _ in range(10):
        limiter.check(SINGLE_USER_ID)


def test_too_many_changes_is_a_429_and_reads_still_work(app_client, monkeypatch):
    c = get_container()
    monkeypatch.setattr(c.settings, "write_rate_limit_requests", 2)
    body = {"day": "2026-01-06", "energy": 3}
    assert app_client.post("/readiness", json=body, headers=AS_BOB).status_code == 200
    assert app_client.post("/readiness", json=body, headers=AS_BOB).status_code == 200
    third = app_client.post("/readiness", json=body, headers=AS_BOB)
    assert third.status_code == 429 and third.json()["detail"]["reason"] == "slow_down"
    assert "retry-after" in third.headers
    assert app_client.get("/readiness/history", headers=AS_BOB).status_code == 200
    assert app_client.post("/readiness", json=body, headers=OWNER).status_code == 200
