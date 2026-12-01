"""Fair pricing's clock: when a person last used the app (app/coach/use_clock.py).

Real app, real OIDC sign-in against a local issuer (tests/test_auth_oidc.py), real
scheduler and phone-health provider. Pinned:

1. a request from the person moves the clock, at most once an hour; the calls the phone
   makes on its own (health upload, the sync after it) don't;
2. a month without use makes the person idle; the owner never is, and someone from before
   the clock counts from their last visit;
3. while idle, the daily sync skips them; their next visit brings it back;
4. deleting the account removes the clock; the download includes it; Admin shows it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.coach import use_clock
from app.data.repository import InMemoryRepository
from app.models import Account, JoinMode, LastUse, Membership, Tier
from tests.test_auth_oidc import OWNER_SUB, Issuer, signed_in_client


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def app_client(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token, join=JoinMode.anyone)


def _h(issuer: Issuer, sub: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {issuer.token(sub)}"}


def _repo():
    from app.container import get_container

    return get_container().repo


def _member(client: TestClient, issuer: Issuer, sub: str) -> tuple[str, dict[str, str]]:
    """A member who is in and agreed to the privacy notice; their user id and headers."""
    h = _h(issuer, sub)
    client.get("/auth/me", headers=h)
    version = client.get("/me/consent", headers=h).json()["version"]
    assert client.post("/me/consent", json={"version": version, "adult": True},
                       headers=h).status_code == 200
    (acct,) = [a for a in _repo().list_accounts() if a.subject.endswith(f"|{sub}")]
    return acct.user_id, h


def _upload_body() -> dict:
    day = date.today() - timedelta(days=1)
    return {"workouts": [], "days": [{"day": day.isoformat(), "resting_hr": 55}]}


# --- 1. what moves the clock -------------------------------------------------------------


def test_only_the_persons_own_requests_count():
    assert use_clock.counts_as_use("/plans")
    assert use_clock.counts_as_use("/chat")
    assert use_clock.counts_as_use("/log/sessions")
    assert not use_clock.counts_as_use("/sync/jobs")
    assert not use_clock.counts_as_use("/integrations/apple_health/upload")
    assert use_clock.counts_as_use("/integrations")


def test_a_visit_moves_the_clock_and_a_phone_upload_does_not(app_client, issuer):
    uid, h = _member(app_client, issuer, "ana")
    repo = _repo()
    # Agreeing to the notice was a visit.
    first = repo.get_last_use(uid)
    assert first is not None

    # The phone handing over health data on its own is not a visit.
    repo.save_last_use(LastUse(user_id=uid, at=datetime.now(UTC) - timedelta(days=3)))
    assert app_client.post("/integrations/apple_health/upload", json=_upload_body(),
                           headers=h).status_code == 200
    app_client.post("/sync/jobs", headers=h)
    assert datetime.now(UTC) - _aware(repo.get_last_use(uid).at) > timedelta(days=2)

    # Opening the app is.
    assert app_client.get("/plans", headers=h).status_code == 200
    assert datetime.now(UTC) - _aware(repo.get_last_use(uid).at) < timedelta(minutes=1)


def test_the_clock_is_written_at_most_once_an_hour():
    repo = InMemoryRepository()
    t0 = datetime(2026, 11, 30, 10, tzinfo=UTC)
    use_clock.touch(repo, "u1", "/plans", now=t0)
    use_clock.touch(repo, "u1", "/plans", now=t0 + timedelta(minutes=50))
    assert repo.get_last_use("u1").at == t0
    use_clock.touch(repo, "u1", "/plans", now=t0 + timedelta(minutes=61))
    assert repo.get_last_use("u1").at == t0 + timedelta(minutes=61)


# --- 2. idle ------------------------------------------------------------------------------


def test_a_month_without_use_is_idle():
    repo = InMemoryRepository()
    now = datetime(2026, 11, 30, tzinfo=UTC)
    repo.save_last_use(LastUse(user_id="u1", at=now - timedelta(days=29)))
    assert not use_clock.is_idle(repo, "u1", now)
    repo.save_last_use(LastUse(user_id="u1", at=now - timedelta(days=30)))
    assert use_clock.is_idle(repo, "u1", now)
    # Included is never idle; someone with nothing to go on isn't either.
    repo.save_membership(Membership(user_id="ana", tier=Tier.included))
    repo.save_last_use(LastUse(user_id="ana", at=now - timedelta(days=300)))
    assert not use_clock.is_idle(repo, "ana", now)
    assert not use_clock.is_idle(repo, "nobody", now)


def test_someone_from_before_the_clock_counts_from_their_last_visit():
    repo = InMemoryRepository()
    now = datetime(2026, 11, 30, tzinfo=UTC)
    repo.save_account(Account(subject="iss|old", user_id="old",
                              last_seen_at=now - timedelta(days=45)))
    assert use_clock.is_idle(repo, "old", now)
    repo.save_account(Account(subject="iss|recent", user_id="recent",
                              last_seen_at=now - timedelta(days=5)))
    assert not use_clock.is_idle(repo, "recent", now)


# --- 3. syncing stops while away ----------------------------------------------------------


def test_the_daily_sync_skips_someone_away_a_month(app_client, issuer):
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    uid, h = _member(app_client, issuer, "ben")
    assert app_client.post("/integrations/apple_health/upload", json=_upload_body(),
                           headers=h).status_code == 200
    cont = get_container()
    repo = cont.repo

    repo.save_last_use(LastUse(user_id=uid, at=datetime.now(UTC) - timedelta(days=31)))
    BackgroundScheduler(cont)._run_daily_pull(uid)
    assert cont.sync_jobs.latest(uid) is None

    # Back in the app: the next daily sync runs for them again.
    app_client.get("/plans", headers=h)
    BackgroundScheduler(cont)._run_daily_pull(uid)
    job = cont.sync_jobs.latest(uid)
    assert job is not None and job.trigger == "scheduled"


# --- 4. delete, download, Admin -----------------------------------------------------------


def test_the_clock_goes_with_the_account_and_shows_in_the_download(app_client, issuer):
    uid, h = _member(app_client, issuer, "cai")
    export = app_client.get("/me/export", headers=h).json()
    assert export["last_used_at"]
    (row,) = [m for m in app_client.get("/admin/members", headers=_h(issuer, OWNER_SUB)).json()
              if m["user_id"] == uid]
    assert row["last_used_at"]

    assert app_client.delete("/me", headers=h).status_code == 200
    assert _repo().get_last_use(uid) is None


def test_sql_repository_keeps_and_wipes_the_clock(tmp_path):
    from app.data.repository_sql import SqliteRepository

    repo = SqliteRepository(str(tmp_path / "c.db"))
    at = datetime(2026, 11, 30, 9, tzinfo=UTC)
    repo.save_last_use(LastUse(user_id="u1", at=at))
    assert repo.get_last_use("u1").at == at
    repo.wipe_user_data("u1")
    assert repo.get_last_use("u1") is None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
