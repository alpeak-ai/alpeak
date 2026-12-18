"""Throwaway test accounts made in Admin (app.coach.throwaway, /admin/test-accounts).

Pinned: an admin makes one (address on the server's domain, a 6-digit code they can read
again); members can't; its first sign-in gets in at once even when everyone else waits,
starts on the free trial and gets no welcome email; deleting it stops the address and deletes
the account. Signing in with its fixed code: tests/test_own_login.py.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.models import Access, JoinMode, Tier
from tests.smtp_server import SmtpServer
from tests.smtp_server import smtp_env as _env
from tests.test_auth_oidc import OWNER_SUB, Issuer, signed_in_client


@pytest.fixture
def smtp() -> Iterator[SmtpServer]:
    s = SmtpServer()
    yield s
    s.close()


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def app_client(issuer, smtp) -> Iterator[TestClient]:
    env = {**_env(smtp), "PUBLIC_URL": "https://app.alpeak.test"}
    yield from signed_in_client(issuer, admin_token=issuer.admin_token,
                                join=JoinMode.invite_only, extra_env=env)


def _repo():
    from app.container import get_container

    return get_container().repo


def _h(issuer: Issuer, sub: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {issuer.token(sub)}"}


def _sign_in(client: TestClient, issuer: Issuer, sub: str, email: str) -> str:
    issuer.email = email
    client.get("/auth/me", headers=_h(issuer, sub))
    (acct,) = [a for a in _repo().list_accounts() if a.subject.endswith(f"|{sub}")]
    return acct.user_id


def test_an_admin_makes_a_test_account_that_gets_straight_in_on_the_free_trial(app_client, issuer, smtp):
    owner = _h(issuer, OWNER_SUB)
    issuer.email = "owner@example.com"
    app_client.get("/auth/me", headers=owner)
    made = app_client.post("/admin/test-accounts", json={"label": "Google review"}, headers=owner)
    assert made.status_code == 200, made.text
    acct = made.json()
    assert re.fullmatch(r"test-google-review-[0-9a-f]{4}@alpeak\.test", acct["email"])
    assert re.fullmatch(r"\d{6}", acct["code"]) and not acct["signed_in"]
    listed = app_client.get("/admin/test-accounts", headers=owner).json()
    assert [(a["email"], a["code"]) for a in listed] == [(acct["email"], acct["code"])]

    # Invite-only: anyone else waits, the test account doesn't.
    other = _sign_in(app_client, issuer, "someone", "someone@example.com")
    tester = _sign_in(app_client, issuer, "tester", acct["email"].upper())
    states = {a.user_id: a.access for a in _repo().list_accounts()}
    assert states[other] is Access.waiting and states[tester] is Access.active
    m = _repo().get_membership(tester)
    # Like anyone new: the membership screen shows, so a store's reviewer can buy.
    assert m is not None and m.tier is Tier.trial and m.trial_ends_at is not None
    time.sleep(0.3)  # a welcome would go out off the request
    assert all(acct["email"] not in str(msg["To"]) for msg in smtp.messages)
    assert app_client.get("/admin/test-accounts", headers=owner).json()[0]["signed_in"]

    # Members can't see or make them.
    assert app_client.get("/admin/test-accounts", headers=_h(issuer, "tester")).status_code == 403

    gone = app_client.delete(f"/admin/test-accounts/{acct['email']}", headers=owner)
    assert gone.status_code == 200, gone.text
    assert app_client.get("/admin/test-accounts", headers=owner).json() == []
    assert all(a.deleted_at is not None for a in _repo().accounts_for_user(tester))
    assert app_client.delete(f"/admin/test-accounts/{acct['email']}", headers=owner).status_code == 404
