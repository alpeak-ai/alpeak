"""The landing page's waiting list.

1. Anyone can leave an email: stored once in lower case, the same answer every time (no
   way to check who's on the list), a bad address is refused.
2. A script can't fill it: per-client limit, hidden-field bots are dropped.
3. Only the owner sees and edits the list (Admin), newest first.
4. Both stores behave the same (in memory and SQLite).
5. A full list says so instead of quietly dropping people, and says it to everyone (listed
   or not, so it can't be used to check who signed up); nothing pasted from "Copy all"
   can run as a formula; any stored address can be removed, many at once too.
7. In production this server takes no sign-ups itself (the public page does, behind its
   bot check), unless WAITLIST_SIGNUP=on.
6. Deleting an account also takes its address off the list (covered in
   test_deletion_leaves_nothing).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.data.repository import InMemoryRepository
from app.data.repository_sql import SqliteRepository
from app.models import WaitlistEntry
from app.routers import waitlist
from tests.test_tenancy import AS_BOB, OWNER, two_user_client


@pytest.fixture
def app_client() -> Iterator[TestClient]:
    waitlist.reset_rate_limit()
    yield from two_user_client()
    waitlist.reset_rate_limit()


def test_anyone_can_join_once_and_the_answer_never_tells(app_client):
    first = app_client.post("/waitlist", json={"email": "  Ana@Example.com "})
    again = app_client.post("/waitlist", json={"email": "ana@example.com"})
    assert first.status_code == again.status_code == 202
    assert first.json() == again.json() == {"status": "on_list"}
    rows = app_client.get("/admin/waitlist", headers=OWNER).json()
    assert [r["email"] for r in rows] == ["ana@example.com"]


@pytest.mark.parametrize("bad", [
    "", "ana", "ana@", "ana@example", "a b@example.com", "x" * 250 + "@ex.com",
    "=HYPERLINK(1)@a.bc", "+cmd@a.bc", "-x@a.bc", "<svg/onload=alert(1)>@a.bc", "a/b@ex.com",
    "ana@ex..com", "ana@-.com x",
])
def test_a_bad_address_is_refused(app_client, bad):
    assert app_client.post("/waitlist", json={"email": bad}).status_code == 422


def test_one_client_cannot_flood_the_list(app_client):
    codes = [
        app_client.post("/waitlist", json={"email": f"p{i}@example.com"},
                        headers={"X-Real-IP": "203.0.113.9"}).status_code
        for i in range(waitlist.PER_CLIENT + 2)
    ]
    assert codes[: waitlist.PER_CLIENT] == [202] * waitlist.PER_CLIENT
    assert codes[waitlist.PER_CLIENT:] == [429, 429]
    # Someone else is not affected.
    other = app_client.post("/waitlist", json={"email": "q@example.com"},
                            headers={"X-Real-IP": "198.51.100.4"})
    assert other.status_code == 202
    assert len(app_client.get("/admin/waitlist", headers=OWNER).json()) == waitlist.PER_CLIENT + 1


def test_hidden_field_bots_get_the_normal_answer_and_are_not_stored(app_client):
    res = app_client.post("/waitlist", json={"email": "bot@example.com", "website": "http://spam"})
    assert res.status_code == 202
    assert app_client.get("/admin/waitlist", headers=OWNER).json() == []


def test_only_the_owner_sees_and_edits_the_list(app_client):
    app_client.post("/waitlist", json={"email": "old@example.com"})
    app_client.post("/waitlist", json={"email": "new@example.com"})
    assert app_client.get("/admin/waitlist", headers=AS_BOB).status_code == 403
    assert app_client.delete("/admin/waitlist/old@example.com", headers=AS_BOB).status_code == 403
    rows = app_client.get("/admin/waitlist", headers=OWNER).json()
    assert [r["email"] for r in rows] == ["new@example.com", "old@example.com"]  # newest first
    assert app_client.delete("/admin/waitlist/Old@Example.com", headers=OWNER).status_code == 204
    assert app_client.delete("/admin/waitlist/old@example.com", headers=OWNER).status_code == 404
    assert [r["email"] for r in app_client.get("/admin/waitlist", headers=OWNER).json()] == ["new@example.com"]


@pytest.mark.parametrize("make", [InMemoryRepository, "sqlite"])
def test_both_stores_keep_one_entry_per_address(make, tmp_path):
    repo = SqliteRepository(str(tmp_path / "w.db")) if make == "sqlite" else make()
    assert repo.add_waitlist_entry(WaitlistEntry(email="a@example.com")) is True
    assert repo.add_waitlist_entry(WaitlistEntry(email="a@example.com")) is False
    repo.add_waitlist_entry(WaitlistEntry(email="b@example.com"))
    assert [e.email for e in repo.list_waitlist()] == ["a@example.com", "b@example.com"]
    assert repo.delete_waitlist_entry("A@example.com") is True
    assert repo.delete_waitlist_entry("a@example.com") is False
    assert [e.email for e in repo.list_waitlist()] == ["b@example.com"]


@pytest.mark.parametrize("good", ["ana.b+gym@example.co.uk", "o_k%x@mail-host.ch", "a-b@x.io"])
def test_ordinary_addresses_are_accepted(app_client, good):
    assert app_client.post("/waitlist", json={"email": good}).status_code == 202


def test_one_ipv6_household_is_one_client(app_client):
    codes = [
        app_client.post("/waitlist", json={"email": f"v{i}@example.com"},
                        headers={"X-Real-IP": f"2001:db8:1:2::{i + 1:x}"}).status_code
        for i in range(waitlist.PER_CLIENT + 1)
    ]
    assert codes[-1] == 429
    other = app_client.post("/waitlist", json={"email": "w@example.com"}, headers={"X-Real-IP": "2001:db8:1:3::1"})
    assert other.status_code == 202


def _fill(n: int, *, old: bool) -> None:
    from datetime import timedelta

    from app.container import get_container

    at = clock.now() - timedelta(days=2 if old else 0)
    repo = get_container().repo
    for i in range(n):
        repo.add_waitlist_entry(WaitlistEntry(email=f"f{i}@example.com", created_at=at))


@pytest.mark.parametrize("why", ["full", "busy_hour"])
def test_a_full_list_says_so_to_everyone_listed_or_not(app_client, why):
    n = waitlist.MAX_ENTRIES if why == "full" else waitlist.PER_HOUR
    _fill(n, old=why == "full")
    res = app_client.post("/waitlist", json={"email": "late@example.com"})
    assert res.status_code == 503
    assert "full" in res.json()["detail"]
    listed = app_client.post("/waitlist", json={"email": "f1@example.com"})
    assert (listed.status_code, listed.json()) == (res.status_code, res.json())
    assert len(app_client.get("/admin/waitlist", headers=OWNER).json()) == n


def test_an_address_with_a_slash_can_be_removed(app_client):
    from app.container import get_container

    get_container().repo.add_waitlist_entry(WaitlistEntry(email="old/style@example.com"))
    res = app_client.delete("/admin/waitlist/" + "old%2Fstyle@example.com", headers=OWNER)
    assert res.status_code == 204
    assert app_client.get("/admin/waitlist", headers=OWNER).json() == []


def test_the_owner_removes_many_at_once_and_nobody_else_can(app_client):
    _fill(5, old=False)
    gone = ["f0@example.com", "F1@example.com", "f1@example.com", "nobody@example.com"]
    assert app_client.post("/admin/waitlist/remove", json={"emails": gone}, headers=AS_BOB).status_code == 403
    res = app_client.post("/admin/waitlist/remove", json={"emails": gone}, headers=OWNER)
    assert res.status_code == 200 and res.json() == {"removed": 2}
    left = sorted(r["email"] for r in app_client.get("/admin/waitlist", headers=OWNER).json())
    assert left == ["f2@example.com", "f3@example.com", "f4@example.com"]
    too_many = {"emails": ["x@example.com"] * (waitlist.MAX_ENTRIES + 1)}
    assert app_client.post("/admin/waitlist/remove", json=too_many, headers=OWNER).status_code == 422


@pytest.mark.parametrize(("app_env", "choice", "open_"), [
    ("production", "", False), ("production", "on", True), ("dev", "", True), ("dev", "off", False),
])
def test_production_takes_no_sign_ups_itself(app_client, monkeypatch, app_env, choice, open_):
    from app.config import get_settings

    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("WAITLIST_SIGNUP", choice)
    get_settings.cache_clear()
    try:
        res = app_client.post("/waitlist", json={"email": "ana@example.com"})
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    if open_:
        assert res.status_code == 202
    else:
        assert res.status_code == 503 and "alpeak.ai" in res.json()["detail"]
        assert app_client.get("/admin/waitlist", headers=OWNER).json() == []


def test_an_outside_caller_cannot_pick_its_own_address():
    from starlette.requests import Request

    def req(peer: str, real_ip: str) -> Request:
        return Request({"type": "http", "client": (peer, 1234), "headers": [(b"x-real-ip", real_ip.encode())]})

    assert waitlist.client_address(req("172.18.0.5", "203.0.113.9")) == "203.0.113.9"  # nginx
    assert waitlist.client_address(req("9.9.9.9", "203.0.113.9")) == "9.9.9.9"  # anyone else
