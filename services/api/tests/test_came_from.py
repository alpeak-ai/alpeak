"""Where members came from (app.coach.came_from): the `?ref=` code of the link they
followed, kept once, in their first days, and shown to admins only as totals.

Real app with account sign-in against a small real issuer (tests/test_auth_oidc.py) on
the in-memory store, plus the SQLite store for the table itself.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.coach import came_from
from app.data.repository import InMemoryRepository
from app.data.repository_sql import SqliteRepository
from app.models import Account, CameFrom
from tests.test_auth_oidc import OWNER_SUB, Issuer, signed_in_client
from tests.test_feedback_and_use import _trained, _user_id
from tests.test_my_data import _member

NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    i = Issuer()
    yield i
    i.close()


@pytest.fixture
def client(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer)


def _owner(issuer) -> dict[str, str]:
    return {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}


def test_only_a_plain_short_code_is_kept():
    assert came_from.clean("IG-a") == "ig-a"
    assert came_from.clean(" show_hn ") == "show_hn"
    for bad in (None, "", "-x", "a b", "x" * 33, "<script>", "ig/a", "é"):
        assert came_from.clean(bad) is None


def _repo(joined: datetime) -> InMemoryRepository:
    repo = InMemoryRepository()
    repo.save_account(Account(subject="iss|ann", user_id="ann", created_at=joined))
    return repo


def test_recorded_once_and_only_for_a_new_account():
    repo = _repo(NOW - timedelta(hours=3))
    assert came_from.record(repo, "ann", "ig-a", "ios", NOW)
    # A later link doesn't change where they came from.
    assert not came_from.record(repo, "ann", "gs", "web", NOW)
    cf = repo.get_came_from("ann")
    assert cf is not None and (cf.ref, cf.platform) == ("ig-a", "ios")

    old = _repo(NOW - timedelta(days=30))
    assert not came_from.record(old, "ann", "ig-a", "web", NOW)
    assert old.get_came_from("ann") is None
    # No account (no sign-in on this server): nothing to record.
    assert not came_from.record(InMemoryRepository(), "ann", "ig-a", "web", NOW)


def test_odd_values_are_stored_as_no_code_and_web():
    repo = _repo(NOW)
    assert came_from.record(repo, "ann", "<b>hi</b>", "fridge", NOW)
    cf = repo.get_came_from("ann")
    assert cf is not None and (cf.ref, cf.platform) == (None, "web")


def test_the_table_on_the_database(tmp_path):
    repo = SqliteRepository(str(tmp_path / "db.sqlite"))
    assert repo.get_came_from("ann") is None
    repo.save_came_from(CameFrom(user_id="ann", ref="ig-a", platform="ios", at=NOW))
    repo.save_came_from(CameFrom(user_id="bob", platform="web", at=NOW))
    cf = repo.get_came_from("ann")
    assert cf is not None and cf.ref == "ig-a"
    assert sorted(c.user_id for c in repo.list_came_from()) == ["ann", "bob"]


def test_members_send_it_and_the_admin_sees_totals(client, issuer):
    from app.container import get_container

    repo = get_container().repo
    ann = _member(client, issuer, "ann")
    bob = _member(client, issuer, "bob")
    cid = _member(client, issuer, "cid")
    assert client.post("/me/came-from", json={"ref": "IG-A", "platform": "ios"},
                       headers=ann).status_code == 204
    assert client.post("/me/came-from", json={"ref": "ig-a"}, headers=bob).status_code == 204
    assert client.post("/me/came-from", json={}, headers=cid).status_code == 204
    _trained(repo, _user_id(repo, "bob"), done=1, joined_days_ago=1)

    rows = client.get("/admin/use", headers=_owner(issuer)).json()["came_from"]
    assert [{k: v for k, v in r.items() if k not in came_from.STEPS} for r in rows] == [
        {"ref": None, "platform": "web", "joined": 1, "with_plan": 0, "paying": 0},
        {"ref": "ig-a", "platform": "ios", "joined": 1, "with_plan": 0, "paying": 0},
        {"ref": "ig-a", "platform": "web", "joined": 1, "with_plan": 1, "paying": 0},
    ]
    # It's theirs: in their download, gone with their account.
    assert client.get("/me/export", headers=ann).json()["came_from"]["ref"] == "ig-a"
    assert client.delete("/me", headers=ann).status_code == 200
    rows = client.get("/admin/use", headers=_owner(issuer)).json()["came_from"]
    assert [r["platform"] for r in rows if r["ref"] == "ig-a"] == ["web"]


def test_steps_before_joining_are_totals_per_link(client, issuer):
    """Visitors of an ad are counted without an account: opened, answered, saw their week.
    Only totals per link and day are kept, apart from the parts of the app."""
    from app.container import get_container
    from app.routers.setup import reset_week_limit

    reset_week_limit()
    for ref, step in (("ig-fr-a", "opened"), ("IG-FR-A", "opened"), ("ig-fr-a", "answered"),
                      ("ig-fr-a", "saw_week"), ("ig-en-c", "opened"),
                      # Not counted: an unknown step, no plain code, a friend's invite.
                      ("ig-fr-a", "paid"), ("<b>", "opened"), ("i-abc", "opened")):
        assert client.post("/setup/step", json={"ref": ref, "step": step}).status_code == 204
    repo = get_container().repo
    assert {(c.name, c.count) for c in repo.list_use_counts("")} == {
        ("link:ig-fr-a:opened", 2), ("link:ig-fr-a:answered", 1),
        ("link:ig-fr-a:saw_week", 1), ("link:ig-en-c:opened", 1)}
    ann = _member(client, issuer, "ann")
    client.post("/me/came-from", json={"ref": "ig-fr-a", "platform": "web"}, headers=ann)
    use = client.get("/admin/use", headers=_owner(issuer)).json()
    assert [(r["ref"], r["opened"], r["answered"], r["saw_week"], r["joined"])
            for r in use["came_from"]] == [("ig-fr-a", 2, 1, 1, 1), ("ig-en-c", 1, 0, 0, 0)]
    assert not [t for t in use["totals"] if t["name"].startswith("link:")]


def test_made_up_codes_cannot_fill_the_table(client):
    from app.container import get_container
    from app.routers import setup

    repo = InMemoryRepository()
    for i in range(came_from.CODES_A_DAY + 5):
        came_from.count_step(repo, f"x{i}", "opened", NOW)
    assert len(repo.list_use_counts("")) == came_from.CODES_A_DAY
    assert came_from.count_step(repo, "x0", "opened", NOW)  # a known one still counts
    assert came_from.count_step(repo, "new", "opened", NOW + timedelta(days=1))

    setup.reset_week_limit()
    for _ in range(setup.STEPS_PER_CLIENT + 5):
        client.post("/setup/step", json={"ref": "ig-a", "step": "opened"})
    assert [c.count for c in get_container().repo.list_use_counts("")] == [setup.STEPS_PER_CLIENT]
    setup.reset_week_limit()


def test_store_reviewers_and_test_sign_ins_are_not_members(issuer):
    """An Admin test account (a store's reviewer, ourselves on a phone) and a
    REVIEW_LOGIN_EMAIL address use the app like anyone, but they aren't members: no
    usage total and no "where members come from" row counts them."""
    from app.container import get_container

    env = {"PUBLIC_URL": "https://app.alpeak.test",
           "REVIEW_LOGIN_EMAIL": "appreview@alpeak.test", "REVIEW_LOGIN_CODE": "123456"}
    for client in signed_in_client(issuer, extra_env=env):
        owner = _owner(issuer)
        issuer.email = "owner@example.com"
        client.get("/auth/me", headers=owner)
        made = client.post("/admin/test-accounts", json={"label": "Google review"},
                           headers=owner).json()
        before = client.get("/admin/use", headers=owner).json()["members"]

        for sub, email, platform in (("google", made["email"], "android"),
                                     ("apple", "AppReview@alpeak.test", "ios"),
                                     ("ann", "ann@example.com", "web")):
            issuer.email = email
            h = _member(client, issuer, sub)
            assert client.post("/me/came-from", json={"platform": platform},
                               headers=h).status_code == 204

        use = client.get("/admin/use", headers=owner).json()
        assert use["members"] == before + 1
        assert [(r["ref"], r["platform"], r["joined"]) for r in use["came_from"]] == [
            (None, "web", 1)]
        repo = get_container().repo
        assert len(repo.list_came_from()) == 3  # still kept: it's only left out of totals
