"""Included: the full coach at no charge, a plan an admin gives (it replaced the old
"owner" tier). Whoever is on it is outside the allowance, the members' ceiling, the away
pause and the per-person rate limits; nothing about it depends on who runs the server."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.coach import allowance
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID, Account, Membership, Role, Tier, UserRole
from tests.test_allowance import SETTINGS, _spend
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client


@pytest.fixture
def app_client() -> Iterator[TestClient]:
    allowance.CEILING.clear()
    yield from two_user_client()
    allowance.CEILING.clear()


def test_an_admins_membership_starts_on_included_and_a_members_on_a_trial():
    repo = InMemoryRepository()
    repo.save_role(UserRole(user_id="ana", role=Role.admin))
    assert allowance.membership_for(repo, "ana", SETTINGS).tier is Tier.included
    assert allowance.membership_for(repo, BOB, SETTINGS).tier is Tier.trial


def test_an_old_owner_row_reads_as_included():
    repo = InMemoryRepository()
    repo.save_membership(Membership(user_id="old", tier=Tier.owner))
    assert allowance.membership_for(repo, "old", SETTINGS).tier is Tier.included
    assert allowance.is_included(repo, "old")


def test_an_admin_gives_a_member_included_and_takes_it_back(app_client):
    from app.container import get_container

    repo = get_container().repo
    repo.save_account(Account(subject="iss|bob", user_id=BOB))
    _spend(repo, BOB, 5.0)  # well past a member's allowance
    assert app_client.get("/chat/status", headers=AS_BOB).json()["allowance"]["state"] == "reached"

    r = app_client.put(f"/admin/members/{BOB}", json={"tier": "included"}, headers=OWNER)
    assert r.status_code == 200
    assert r.json()["effective_tier"] == "included" and r.json()["allowance_usd"] is None
    status = app_client.get("/chat/status", headers=AS_BOB).json()["allowance"]
    assert status["tier"] == "included" and status["state"] == "ok"
    assert app_client.get("/me/plan", headers=AS_BOB).json()["tier"] == "included"

    r = app_client.put(f"/admin/members/{BOB}", json={"tier": "coach"}, headers=OWNER)
    assert app_client.get("/chat/status", headers=AS_BOB).json()["allowance"]["state"] == "reached"


def test_the_old_owner_tier_can_not_be_given(app_client):
    from app.container import get_container

    get_container().repo.save_account(Account(subject="iss|bob", user_id=BOB))
    r = app_client.put(f"/admin/members/{BOB}", json={"tier": "owner"}, headers=OWNER)
    assert r.status_code == 422


def test_the_admin_running_the_server_is_on_included(app_client):
    status = app_client.get("/chat/status", headers=OWNER).json()["allowance"]
    assert status["tier"] == "included"
    from app.container import get_container

    assert get_container().repo.get_membership(SINGLE_USER_ID).tier is Tier.included
