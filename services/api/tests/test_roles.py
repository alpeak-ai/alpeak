"""Roles (app.roles): every user is a member; admins also run the server. Who is an
admin is stored per user, never "is this the one hard-coded id"."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import roles
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID, Account, Role
from tests.test_auth import TOK, env_app  # noqa: F401  (fixture)
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client


@pytest.fixture
def app_client() -> Iterator[TestClient]:
    yield from two_user_client()


def _member(user_id: str) -> None:
    from app.container import get_container

    get_container().repo.save_account(Account(subject=f"iss|{user_id}", user_id=user_id))


def test_nobody_is_an_admin_until_a_role_says_so():
    repo = InMemoryRepository()
    assert not roles.is_admin(SINGLE_USER_ID, repo)
    assert roles.role_of("anyone", repo) is Role.member


def test_the_first_admin_is_made_once_and_only_while_there_is_none():
    repo = InMemoryRepository()
    assert roles.make_first_admin(repo, "ana") is True
    assert roles.make_first_admin(repo, "bob") is False
    assert roles.admins(repo) == ["ana"]


def test_a_server_without_sign_in_makes_its_one_user_the_admin(env_app):  # noqa: F811
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK))
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {TOK}"}).json()
    assert me["admin"] is True and me["owner"] is True  # `owner` for older web builds


def test_an_admin_makes_a_member_an_admin_who_then_runs_the_server(app_client):
    _member(BOB)
    assert app_client.get("/admin/members", headers=AS_BOB).status_code == 403
    assert app_client.get("/auth/me", headers=AS_BOB).json()["admin"] is False

    r = app_client.put(f"/admin/members/{BOB}/role", json={"role": "admin"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["role"] == "admin"

    assert app_client.get("/admin/members", headers=AS_BOB).status_code == 200
    assert app_client.get("/knowledge/curation", headers=AS_BOB).status_code != 403
    assert app_client.get("/auth/me", headers=AS_BOB).json()["admin"] is True

    # Back to member: the admin pages close again.
    r = app_client.put(f"/admin/members/{BOB}/role", json={"role": "member"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["role"] == "member"
    assert app_client.get("/admin/members", headers=AS_BOB).status_code == 403


def test_a_member_can_not_make_themselves_an_admin(app_client):
    _member(BOB)
    r = app_client.put(f"/admin/members/{BOB}/role", json={"role": "admin"}, headers=AS_BOB)
    assert r.status_code == 403
    assert not roles.is_admin(BOB)


def test_the_server_always_keeps_an_admin():
    repo = InMemoryRepository()
    roles.set_role(repo, "ana", Role.admin, by="setup")
    with pytest.raises(roles.RoleChangeError):
        roles.set_role(repo, "ana", Role.member, by="ana")  # not your own role
    with pytest.raises(roles.RoleChangeError):
        roles.set_role(repo, "ana", Role.member, by="someone")  # not the last admin
    roles.set_role(repo, "bob", Role.admin, by="ana")
    roles.set_role(repo, "ana", Role.member, by="bob")
    assert roles.admins(repo) == ["bob"]


def test_role_changes_leave_a_trail(app_client):
    from app.container import get_container

    _member(BOB)
    app_client.put(f"/admin/members/{BOB}/role", json={"role": "admin"}, headers=OWNER)
    actions = get_container().repo.list_admin_actions()
    assert any(a.action == "role_changed" and a.target == BOB and a.detail == "admin"
               for a in actions)


def test_the_servers_garmin_login_goes_to_one_person_an_admin_picks():
    repo = InMemoryRepository()
    roles.set_server_garmin(repo, "ana", True)
    assert roles.uses_server_garmin("ana", repo)
    roles.set_server_garmin(repo, "bob", True)  # one Garmin account: it moves
    assert roles.uses_server_garmin("bob", repo) and not roles.uses_server_garmin("ana", repo)
    roles.set_server_garmin(repo, "bob", False)
    assert not roles.uses_server_garmin("bob", repo)
    # A role change keeps it.
    roles.set_server_garmin(repo, "bob", True)
    roles.set_role(repo, "bob", Role.admin, by="setup")
    assert roles.uses_server_garmin("bob", repo)


def test_no_code_checks_for_a_hard_coded_owner():
    """Rights come from the role, coaching from the plan (app.roles, app.coach.allowance).
    A new "if this is the owner" check would bring back the special case these replaced."""
    from pathlib import Path

    app_dir = Path(__file__).resolve().parents[1] / "app"
    hits = [f"{p.relative_to(app_dir)}:{n}" for p in app_dir.rglob("*.py")
            for n, line in enumerate(p.read_text().splitlines(), 1)
            if "is_owner(" in line or "OWNER_USER_ID" in line]
    assert hits == []
