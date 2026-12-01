"""The person who set the server up follows the same rules as everyone signed in: asked
for consent, listed in Admin, able to delete their account (once someone else can run
the server). Only a server without account sign-in, which has one user running it for
themselves, skips the member rules (app.tenancy.runs_own_server)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import roles
from app.models import SINGLE_USER_ID, Role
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


def _repo():
    from app.container import get_container

    return get_container().repo


def _agree(client: TestClient, h: dict[str, str]) -> None:
    version = client.get("/me/consent", headers=h).json()["version"]
    assert client.post("/me/consent", json={"version": version, "adult": True},
                       headers=h).status_code == 200


def test_the_set_up_account_is_asked_for_consent_like_anyone(client, issuer):
    from app.coach import consent

    consent.withdraw(_repo(), SINGLE_USER_ID)  # never agreed, as on a fresh server
    me = _h(issuer, OWNER_SUB)
    assert client.get("/plans", headers=me).json()["detail"]["reason"] == "consent_required"
    _agree(client, me)
    assert client.get("/plans", headers=me).status_code == 200


def test_the_set_up_account_is_listed_in_admin_as_an_admin_on_included(client, issuer):
    me = _h(issuer, OWNER_SUB)
    (row,) = client.get("/admin/members", headers=me).json()
    assert row["user_id"] == SINGLE_USER_ID
    assert row["role"] == "admin" and row["tier"] == "included"
    assert row["email"] == "alice@example.com"
    # Nobody pauses their own account.
    r = client.put(f"/admin/members/{SINGLE_USER_ID}/access", json={"blocked": True}, headers=me)
    assert r.status_code == 400


def test_the_set_up_account_can_be_deleted_once_another_admin_runs_the_server(client, issuer):
    me, kim = _h(issuer, OWNER_SUB), _h(issuer, "kim")
    _agree(client, kim)
    kim_id = client.get("/admin/members", headers=me).json()
    kim_id = next(m["user_id"] for m in kim_id if m["role"] == "member")

    r = client.delete("/me", headers=me)
    assert r.status_code == 400 and r.json()["detail"]["reason"] == "last_admin"

    assert client.put(f"/admin/members/{kim_id}/role", json={"role": "admin"},
                      headers=me).status_code == 200
    assert client.delete("/me", headers=me).status_code == 200
    assert roles.admins(_repo()) == [kim_id]
    assert roles.role_of(SINGLE_USER_ID, _repo()) is Role.member


def test_signed_in_nobody_uses_the_servers_garmin_login_until_an_admin_picks_them(issuer):
    gen = signed_in_client(issuer, extra_env={"GARMIN_UNOFFICIAL_ENABLED": "true"})
    client = next(gen)
    try:
        from app.container import get_container

        me, kim = _h(issuer, OWNER_SUB), _h(issuer, "kim")
        client.get("/auth/me", headers=kim)
        garmin = get_container().garmin
        assert not garmin.available_to(SINGLE_USER_ID)  # being admin isn't enough
        rows = client.get("/admin/members", headers=me).json()
        assert {r["server_garmin"] for r in rows} == {False}
        kim_id = next(r["user_id"] for r in rows if r["role"] == "member")

        r = client.put(f"/admin/members/{kim_id}/server-garmin", json={"on": True}, headers=me)
        assert r.status_code == 200 and r.json()["server_garmin"] is True
        assert garmin.available_to(kim_id) and not garmin.available_to(SINGLE_USER_ID)
        # It is one Garmin account: giving it to someone else takes it from Kim.
        client.put(f"/admin/members/{SINGLE_USER_ID}/server-garmin", json={"on": True}, headers=me)
        assert garmin.available_to(SINGLE_USER_ID) and not garmin.available_to(kim_id)
        assert client.put(f"/admin/members/{kim_id}/server-garmin", json={"on": True},
                          headers=kim).status_code == 403
    finally:
        next(gen, None)  # restores the environment


def test_a_server_without_garmin_offers_none_to_give(issuer):
    gen = signed_in_client(issuer, extra_env={"GARMIN_UNOFFICIAL_ENABLED": "false"})
    client = next(gen)
    try:
        me = _h(issuer, OWNER_SUB)
        (row,) = client.get("/admin/members", headers=me).json()
        assert row["server_garmin"] is None
        r = client.put(f"/admin/members/{SINGLE_USER_ID}/server-garmin", json={"on": True},
                       headers=me)
        assert r.status_code == 404
    finally:
        next(gen, None)  # restores the environment
