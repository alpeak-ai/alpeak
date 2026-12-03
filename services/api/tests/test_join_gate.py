"""The join gate and the account rules around it.

Real app, real OIDC provider against a local issuer (tests/test_auth_oidc.py). Pinned:

1. invite only (the default): a new sign-in waits. Every route but signing in and
   downloading or deleting the account answers 403 access_pending, before consent; no
   trial starts and the scheduler skips them;
2. the owner lets them in from Admin: the trial starts then, and the consent screen
   comes next;
3. "anyone": straight in up to the day's cap; past it they wait, and the daily upkeep lets
   them in when the cap allows; anyone waiting 30 days is removed;
4. accounts from before the gate (no `access` stored) stay active;
5. only a verified email is kept (a provider that stops calling it verified loses it),
   and a +tag address counts as the same person when they come back;
6. work still running when an account is deleted is swept up when it ends.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.models import Access, Account, JoinConfig, JoinMode, Plan, Tier
from tests.test_auth_oidc import OWNER_SUB, Issuer, signed_in_client


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def gated_app(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token, join=JoinMode.invite_only)


def _h(issuer: Issuer, sub: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {issuer.token(sub)}"}


def _agree(client: TestClient, h: dict[str, str]) -> None:
    version = client.get("/me/consent", headers=h).json()["version"]
    assert client.post("/me/consent", json={"version": version, "adult": True},
                       headers=h).status_code == 200


def _repo():
    from app.container import get_container

    return get_container().repo


def _pending(res) -> bool:
    return res.status_code == 403 and res.json()["detail"]["reason"] == "access_pending"


# --- 1, 2. invite only -------------------------------------------------------------------


def test_a_new_sign_in_waits_until_the_owner_lets_them_in(gated_app, issuer):
    kim = _h(issuer, "kim")
    owner = _h(issuer, OWNER_SUB)
    assert gated_app.get("/auth/me", headers=kim).json() == {"signed_in": True, "admin": False, "owner": False}
    for path in ("/me/consent", "/plans", "/chat/messages", "/onboarding", "/usage"):
        assert _pending(gated_app.get(path, headers=kim)), path
    assert _pending(gated_app.post("/chat", json={"message": "hi"}, headers=kim))
    assert gated_app.get("/me/export", headers=kim).status_code == 200
    (acct,) = _repo().list_accounts()
    assert acct.access is Access.waiting and acct.activated_at is None
    assert _repo().get_membership(acct.user_id) is None  # no trial clock yet

    # The owner sees them waiting (listing them starts nothing) and lets them in.
    (row,) = [m for m in gated_app.get("/admin/members", headers=owner).json()
              if m["role"] == "member"]
    assert row["access"] == "waiting" and row["effective_tier"] == "free"
    assert _repo().get_membership(acct.user_id) is None
    join = gated_app.get("/admin/join", headers=owner).json()
    assert (join["mode"], join["daily_new_members"], join["waiting"]) == ("invite_only", 1000, 1)
    assert gated_app.post(f"/admin/members/{acct.user_id}/let-in", headers=kim).status_code == 403
    out = gated_app.post(f"/admin/members/{acct.user_id}/let-in", headers=owner).json()
    assert out["access"] == "active" and out["tier"] == "trial" and out["trial_ends_on"]

    # Now the privacy OK, then the app.
    assert gated_app.get("/plans", headers=kim).json()["detail"]["reason"] == "consent_required"
    _agree(gated_app, kim)
    assert gated_app.get("/plans", headers=kim).status_code == 200


def test_a_waiting_person_can_delete_their_sign_in(gated_app, issuer):
    lou = _h(issuer, "lou")
    gated_app.get("/auth/me", headers=lou)
    assert gated_app.delete("/me", headers=lou).json()["sign_in_deleted"] is True
    assert issuer.deleted == ["lou"]


def test_the_scheduler_does_nothing_for_someone_waiting(gated_app, issuer):
    from app.coach import consent
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    gated_app.get("/auth/me", headers=_h(issuer, "max"))
    (acct,) = _repo().list_accounts()
    # Even with an OK on file (say, from before a pause), waiting means nothing runs.
    consent.accept(_repo(), acct.user_id, consent.CURRENT_VERSION, adult=True)
    ran: list[str] = []
    BackgroundScheduler(get_container())._for_each_user(ran.append, acct.user_id)
    assert ran == []


def test_only_the_owner_changes_who_can_join(gated_app, issuer):
    owner, nia = _h(issuer, OWNER_SUB), _h(issuer, "nia")
    body = {"mode": "anyone", "daily_new_members": 3}
    assert gated_app.put("/admin/join", json=body, headers=nia).status_code == 403
    assert gated_app.put("/admin/join", json=body, headers=owner).json()["mode"] == "anyone"
    assert gated_app.put("/admin/join", json={"mode": "anyone", "daily_new_members": -1},
                         headers=owner).status_code == 422
    assert gated_app.put("/admin/join", json={"mode": "everyone", "daily_new_members": 1},
                         headers=owner).status_code == 422


# --- 3. anyone, with a daily cap ---------------------------------------------------------


def test_anyone_mode_lets_people_in_up_to_the_daily_cap(gated_app, issuer):
    from app.coach import access
    from app.container import get_container

    _repo().save_join_config(JoinConfig(mode=JoinMode.anyone, daily_new_members=2))
    for sub in ("a1", "a2", "a3"):
        gated_app.get("/auth/me", headers=_h(issuer, sub))
    states = [a.access for a in _repo().list_accounts()]
    assert states == [Access.active, Access.active, Access.waiting]
    third = _repo().list_accounts()[2]
    assert _pending(gated_app.get("/plans", headers=_h(issuer, "a3")))

    # Tomorrow's upkeep lets the third in; the first two each started a trial at sign-in.
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    assert access.daily_upkeep(get_container(), tomorrow) == (1, 0)
    assert access.is_active(_repo(), third.user_id)
    assert all(_repo().get_membership(a.user_id).tier is Tier.trial  # type: ignore[union-attr]
               for a in _repo().list_accounts())


def test_waiting_30_days_without_being_let_in_removes_the_account(gated_app, issuer):
    from app.coach import access
    from app.container import get_container

    gated_app.get("/auth/me", headers=_h(issuer, "old"))
    soon = datetime.now(UTC) + timedelta(days=10)
    assert access.daily_upkeep(get_container(), soon) == (0, 0)
    later = datetime.now(UTC) + timedelta(days=31)
    assert access.daily_upkeep(get_container(), later) == (0, 1)
    (gone,) = _repo().list_accounts()
    assert gone.deleted_at is not None and gone.email is None
    assert issuer.deleted == ["old"]


# --- 4. accounts from before the gate ----------------------------------------------------


def test_accounts_stored_before_the_gate_stay_active():
    doc = ('{"subject": "iss|x", "user_id": "u-old", "created_at": "2026-11-01T00:00:00Z", '
           '"last_seen_at": "2026-11-01T00:00:00Z"}')
    assert Account.model_validate_json(doc).access is Access.active


def test_a_user_without_any_sign_in_is_not_gated():
    """Token and local mode (the owner), and stores without accounts."""
    from app.coach import access
    from app.data.repository import InMemoryRepository

    assert access.is_active(InMemoryRepository(), "someone")


# --- 5. verified emails only -------------------------------------------------------------


def test_an_email_the_provider_stops_calling_verified_is_dropped(signed_in_app, issuer):
    from app.models import utcnow

    signed_in_app.get("/auth/me", headers=_h(issuer, "pia"))
    (acct,) = _repo().list_accounts()
    assert acct.email == "alice@example.com"
    acct.last_seen_at = utcnow() - timedelta(hours=2)  # due for a profile refresh
    _repo().save_account(acct)
    issuer.email_verified = False
    signed_in_app.get("/auth/me", headers=_h(issuer, "pia"))
    assert _repo().list_accounts()[0].email is None


def test_a_plus_tag_address_is_the_same_person_coming_back(issuer):
    from app.auth_oidc import canonical_email, email_fingerprint

    assert canonical_email(" Alice+Gym2@Example.com ") == "alice@example.com"
    assert canonical_email("+x@example.com") == "+x@example.com"
    assert email_fingerprint("alice+2@example.com", "k") == email_fingerprint("alice@example.com", "k")

    for client in signed_in_client(issuer, admin_token=issuer.admin_token,
                                   extra_env={"ACCOUNT_HASH_KEY": "k" * 32}):
        quinn = _h(issuer, "quinn")
        _agree(client, quinn)
        (old,) = _repo().list_accounts()
        client.delete("/me", headers=quinn)
        issuer.email = "alice+again@example.com"
        client.get("/auth/me", headers=_h(issuer, "quinn-2"))
        new = next(a for a in _repo().list_accounts() if a.deleted_at is None)
        assert new.user_id == old.user_id  # same person: no new trial


# --- 6. work running across a delete -------------------------------------------------------


def test_work_that_ends_after_the_delete_is_wiped_again(signed_in_app, issuer):
    from app.coach import my_data
    from app.container import get_container

    rae = _h(issuer, "rae")
    _agree(signed_in_app, rae)
    (acct,) = _repo().list_accounts()
    assert signed_in_app.delete("/me", headers=rae).status_code == 200
    # A sync that was already running writes its plan after the wipe...
    _repo().save_plan(Plan(user_id=acct.user_id, title="late"))
    assert _repo().list_plans(acct.user_id)
    # ...and is swept up when it ends.
    assert my_data.sweep_after_work(get_container(), acct.user_id) is True
    assert _repo().list_plans(acct.user_id) == []
    # Someone never deleted is left alone.
    assert my_data.sweep_after_work(get_container(), "someone-else") is False


@pytest.fixture
def signed_in_app(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token)
