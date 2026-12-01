"""The owner's throwaway test member (app/coach/test_member.py).

Real app, real OIDC provider against a local issuer (tests/test_auth_oidc.py). Pinned:

1. the owner starts one and, sending its id in X-Test-Member, is served as a brand-new
   member: not the owner, consent first, an empty plan list, a fresh trial;
2. it can never act as a real member: the header is refused for anyone but the owner, for
   a real member's id, and once the test member ended;
3. stopping it, starting more than MAX_LIVE (the oldest goes), or its day running out (the scheduler's sweep) erases it
   and what it made; a real member can't be erased through it;
4. it stays out of Admin's member list and takes no place in the day's cap on new members;
5. never on a production server: the routes are not there and the header is refused;
6. PR previews (shared-token mode) tell the web app to open as one, and keep it while
   the preview lives.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.models import JoinConfig, JoinMode
from tests.test_auth_oidc import OWNER_SUB, Issuer, signed_in_client


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def client(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token)


def _h(issuer: Issuer, sub: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {issuer.token(sub)}"}


def _c():
    from app.container import get_container

    return get_container()


def _start(client: TestClient, owner: dict[str, str]) -> tuple[str, dict[str, str]]:
    res = client.post("/admin/test-member", headers=owner)
    assert res.status_code == 200, res.text
    user_id = res.json()["user_id"]
    return user_id, {**owner, "X-Test-Member": user_id}


def _ended(res) -> bool:
    return res.status_code == 403 and res.json()["detail"]["reason"] == "test_member_ended"


def _agree(client: TestClient, h: dict[str, str]) -> None:
    version = client.get("/me/consent", headers=h).json()["version"]
    assert client.post("/me/consent", json={"version": version, "adult": True},
                       headers=h).status_code == 200


# --- 1. a new member, as they meet the app --------------------------------------------


def test_the_owner_tries_the_app_as_a_new_member(client, issuer):
    assert client.get("/auth/config").json()["new_member"] is False  # only previews
    owner = _h(issuer, OWNER_SUB)
    user_id, as_test = _start(client, owner)

    assert client.get("/auth/me", headers=as_test).json() == {"signed_in": True, "admin": False, "owner": False}
    assert client.get("/plans", headers=as_test).json()["detail"]["reason"] == "consent_required"
    _agree(client, as_test)
    assert client.get("/plans", headers=as_test).json() == []
    assert client.get("/onboarding", headers=as_test).status_code == 200
    membership = _c().repo.get_membership(user_id)
    assert membership is not None and membership.tier.value == "trial"

    # Owner tools are out of reach while acting as the test member; the owner is still
    # the owner without the header.
    assert client.get("/admin/members", headers=as_test).status_code == 403
    assert client.get("/auth/me", headers=owner).json() == {"signed_in": True, "admin": True, "owner": True}


# --- 2. never a real member -------------------------------------------------------------


def test_the_header_never_reaches_a_real_member(client, issuer):
    owner, kim = _h(issuer, OWNER_SUB), _h(issuer, "kim")
    assert client.get("/auth/me", headers=kim).status_code == 200
    (kim_acct,) = _c().repo.list_accounts()
    user_id, _ = _start(client, owner)

    # A real member can't use it, nor start one.
    assert _ended(client.get("/plans", headers={**kim, "X-Test-Member": user_id}))
    assert client.post("/admin/test-member", headers=kim).status_code == 403
    # The owner can't use it to act as a real member, nor erase one through it.
    assert _ended(client.get("/plans", headers={**owner, "X-Test-Member": kim_acct.user_id}))
    assert client.delete(f"/admin/test-member/{kim_acct.user_id}", headers=owner).status_code == 404
    assert _c().repo.get_account(kim_acct.subject).deleted_at is None
    assert _ended(client.get("/plans", headers={**owner, "X-Test-Member": "nobody"}))


# --- 3. erased when it ends ---------------------------------------------------------------


def test_stopping_erases_it_and_what_it_made(client, issuer):
    from app.coach import consent

    owner = _h(issuer, OWNER_SUB)
    user_id, as_test = _start(client, owner)
    _agree(client, as_test)
    tap = client.post("/chat", headers=as_test, json={
        "message": "lose_fat", "conversation_id": None,
        "onboarding": {"kind": "answer", "step": "goal", "values": ["lose_fat"]},
    })
    assert tap.status_code == 200, tap.text
    assert user_id in _c().repo.list_user_ids()
    assert client.get("/chat/messages", headers=as_test).json()

    assert client.delete(f"/admin/test-member/{user_id}", headers=owner).status_code == 204
    assert _ended(client.get("/plans", headers=as_test))
    assert user_id not in _c().repo.list_user_ids()
    assert _c().repo.get_consent(user_id).version == consent.WITHDRAWN
    # The owner's own conversation never had any of it.
    assert client.get("/chat/messages", headers=owner).json() == []
    actions = [a["action"] for a in client.get("/admin/audit", headers=owner).json()]
    assert actions[:2] == ["test_member_ended", "test_member_started"]


def test_another_tab_starting_one_leaves_the_first_alone(client, issuer):
    from app.coach import test_member

    owner = _h(issuer, OWNER_SUB)
    first, as_first = _start(client, owner)
    second, as_second = _start(client, owner)
    assert first != second
    assert not _ended(client.get("/plans", headers=as_first))
    assert client.get("/auth/me", headers=as_second).json()["owner"] is False
    # Past MAX_LIVE, only the oldest goes.
    for _ in range(test_member.MAX_LIVE - 1):
        _start(client, owner)
    assert _ended(client.get("/plans", headers=as_first))
    assert not _ended(client.get("/plans", headers=as_second))


def test_it_is_erased_after_a_day(client, issuer):
    from app.coach import test_member
    from app.scheduler import BackgroundScheduler

    owner = _h(issuer, OWNER_SUB)
    user_id, as_test = _start(client, owner)
    later = datetime.now(UTC) + timedelta(hours=23)
    assert test_member.find(_c().repo, user_id, later) is not None
    BackgroundScheduler(_c())._run_test_member_sweep(later)
    assert client.get("/auth/me", headers=as_test).status_code == 200

    past = datetime.now(UTC) + test_member.LIFETIME + timedelta(minutes=1)
    assert test_member.find(_c().repo, user_id, past) is None
    BackgroundScheduler(_c())._run_test_member_sweep(past)
    assert _ended(client.get("/auth/me", headers=as_test))
    (acct,) = _c().repo.accounts_for_user(user_id)
    assert acct.deleted_at is not None


def test_deleting_it_from_its_own_settings_ends_it(client, issuer):
    owner = _h(issuer, OWNER_SUB)
    _, as_test = _start(client, owner)
    assert client.delete("/me", headers=as_test).status_code == 200
    assert _ended(client.get("/auth/me", headers=as_test))
    assert client.get("/auth/me", headers=owner).json()["owner"] is True


# --- 4. not a member in Admin, no place in the day's cap ------------------------------


def test_it_stays_out_of_the_member_list_and_the_days_cap(client, issuer):
    owner = _h(issuer, OWNER_SUB)
    _c().repo.save_join_config(JoinConfig(mode=JoinMode.anyone, daily_new_members=1))
    _start(client, owner)
    # Only the admin running the server is listed.
    assert [m["role"] for m in client.get("/admin/members", headers=owner).json()] == ["admin"]
    # The one place today still goes to a real person.
    client.get("/auth/me", headers=_h(issuer, "lou"))
    (row,) = [m for m in client.get("/admin/members", headers=owner).json()
              if m["role"] == "member"]
    assert row["access"] == "active"


# --- 5. never production ----------------------------------------------------------------


def test_production_has_none(issuer):
    from app.coach import test_member
    from app.models import Account

    gen = signed_in_client(issuer, admin_token=issuer.admin_token)
    client = next(gen)
    try:
        owner = _h(issuer, OWNER_SUB)
        # Made by hand, as if left over: production still won't act as it.
        acct = _c().repo.add_account(Account(subject="test|left-over", user_id="left-over"))
        assert test_member.find(_c().repo, acct.user_id) is not None
        _c().settings.app_env = "production"
        assert client.post("/admin/test-member", headers=owner).status_code == 404
        assert client.delete("/admin/test-member/left-over", headers=owner).status_code == 404
        assert _ended(client.get("/plans", headers={**owner, "X-Test-Member": "left-over"}))
    finally:
        next(gen, None)


# --- 6. shared-token mode (PR previews) -------------------------------------------------


TOK = "a" * 40


def test_a_preview_opens_as_a_new_member(monkeypatch):
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container
    from app.main import create_app

    for k, v in {"DATABASE_URL": "memory://", "APP_TOKEN": TOK, "OIDC_ISSUER": "",
                 "OIDC_CLIENT_ID": "", "OIDC_OWNER_SUBJECT": "", "AUTH_MODE": "",
                 "APP_ENV": "preview", "OPS_TOKEN": "", "OIDC_ADMIN_TOKEN": ""}.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    try:
        client = TestClient(create_app())
        from app.coach import test_member

        assert client.get("/auth/config").json()["new_member"] is True
        owner = {"Authorization": f"Bearer {TOK}"}
        user_id, as_test = _start(client, owner)
        a_week = datetime.now(UTC) + timedelta(days=7)
        assert test_member.find(_c().repo, user_id, a_week) is not None
        assert client.get("/auth/me", headers=as_test).json()["owner"] is False
        assert client.get("/plans", headers=as_test).json()["detail"]["reason"] == "consent_required"
        assert client.delete(f"/admin/test-member/{user_id}", headers=owner).status_code == 204
        assert _ended(client.get("/plans", headers=as_test))
    finally:
        auth_mod._auth_provider = None
        get_settings.cache_clear()
        get_container.cache_clear()
