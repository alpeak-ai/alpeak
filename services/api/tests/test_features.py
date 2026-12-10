"""Feature switches (app.features, app/routers/features.py): a server default, what admins
set for everyone, and a member's own setting, in that order; changed in Admin without a
redeploy.

The real app behind the two-token seam (tests/test_tenancy.py) on the in-memory store,
plus the SQLite store for the stored settings.
"""

from __future__ import annotations

import sys
import types

import pytest

from app import extensions, features
from app.container import get_container
from app.data.repository_sql import SqliteRepository
from app.features import Feature
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client


@pytest.fixture
def client():
    yield from two_user_client()


@pytest.fixture
def hosted(monkeypatch):
    """A hosted add-on with a feature of its own, off unless TRY_IT says otherwise."""
    mod = types.ModuleType("app.hosted")
    mod.features = [Feature("try_it", "Try it", "Something new.", default="off", env=("TRY_IT",))]
    monkeypatch.setitem(sys.modules, "app.hosted", mod)
    extensions.hosted.cache_clear()
    yield
    extensions.hosted.cache_clear()


def _bob_account():
    from app.models import Account

    get_container().repo.save_account(Account(subject="iss|bob", user_id=BOB))


def _mine(c, headers) -> dict[str, bool]:
    return c.get("/me/features", headers=headers).json()["features"]


def test_everything_registered_is_on_by_default_and_admins_see_it(client):
    built_in = ["phone_health", "feedback_ask", "comeback_email", "push", "calendar_feed"]
    # (The hosted service's add-ons may add their own after these.)
    mine = _mine(client, AS_BOB)
    assert all(mine[f] is True for f in built_in)
    listed = client.get("/admin/features", headers=OWNER).json()
    assert [f["id"] for f in listed][:5] == built_in
    assert all(f["server_default"] == "on" and f["everyone"] is None for f in listed[:5])
    assert client.get("/admin/features", headers=AS_BOB).status_code == 403


def test_member_setting_wins_over_everyone_which_wins_over_the_default(client):
    _bob_account()
    r = client.put("/admin/features/phone_health", json={"mode": "off"}, headers=OWNER)
    assert r.json()["everyone"] == "off" and r.json()["everyone_gets"] == "off"
    assert _mine(client, AS_BOB)["phone_health"] is False
    assert _mine(client, OWNER)["phone_health"] is False

    rows = client.put(f"/admin/members/{BOB}/features/phone_health", json={"on": True},
                      headers=OWNER).json()
    row = next(x for x in rows if x["id"] == "phone_health")
    assert row == {**row, "own": True, "everyone_gets": False, "on": True}
    assert _mine(client, AS_BOB)["phone_health"] is True
    listed = {f["id"]: f for f in client.get("/admin/features", headers=OWNER).json()}
    assert listed["phone_health"]["members"] == [{"user_id": BOB, "on": True}]

    # Back to defaults, one step at a time.
    client.put(f"/admin/members/{BOB}/features/phone_health", json={"on": None}, headers=OWNER)
    assert _mine(client, AS_BOB)["phone_health"] is False
    client.put("/admin/features/phone_health", json={"mode": None}, headers=OWNER)
    assert _mine(client, AS_BOB)["phone_health"] is True
    assert get_container().repo.get_feature_switches().members == {}


def test_admins_only_reaches_admins(client):
    client.put("/admin/features/feedback_ask", json={"mode": "admins"}, headers=OWNER)
    assert _mine(client, OWNER)["feedback_ask"] is True
    assert _mine(client, AS_BOB)["feedback_ask"] is False


def test_unknown_features_and_members_are_refused(client):
    assert client.put("/admin/features/nope", json={"mode": "on"}, headers=OWNER).status_code == 404
    assert client.put("/admin/features/phone_health", json={"mode": "maybe"},
                      headers=OWNER).status_code == 422
    assert client.get("/admin/members/nobody/features", headers=OWNER).status_code == 404
    with pytest.raises(KeyError):
        features.is_on("nope", BOB)


def test_switched_off_phone_stores_are_hidden_and_refuse_uploads(client):
    client.put("/admin/features/phone_health", json={"mode": "off"}, headers=OWNER)
    ids = [p["id"] for p in client.get("/integrations", headers=AS_BOB).json()["providers"]]
    assert "apple_health" not in ids and "health_connect" not in ids
    assert client.post("/integrations/apple_health/connect", headers=AS_BOB).status_code == 404
    up = client.post("/integrations/apple_health/upload", json={"workouts": [], "days": []},
                     headers=AS_BOB)
    assert up.status_code == 404


def test_the_server_default_comes_from_the_environment(monkeypatch, hosted):
    f = features.get("try_it")
    assert f is not None and features.server_default(f) == "off"
    monkeypatch.setenv("TRY_IT", "admins")
    assert features.server_default(f) == "admins"
    monkeypatch.setenv("TRY_IT", "")  # an empty older variable is off
    assert features.server_default(f) == "off"
    monkeypatch.setenv("FEATURE_TRY_IT", "true")  # FEATURE_<ID> comes first
    assert features.server_default(f) == "on"
    monkeypatch.setenv("FEATURE_PHONE_HEALTH", "off")
    assert features.server_default(features.get("phone_health")) == "off"  # type: ignore[arg-type]


def test_hosted_features_are_listed_and_switchable(hosted):
    for c in two_user_client():
        assert _mine(c, AS_BOB)["try_it"] is False
        c.put("/admin/features/try_it", json={"mode": "on"}, headers=OWNER)
        assert _mine(c, AS_BOB)["try_it"] is True


def test_a_deleted_account_takes_its_settings_with_it(client):
    _bob_account()
    client.put(f"/admin/members/{BOB}/features/feedback_ask", json={"on": False}, headers=OWNER)
    assert client.delete(f"/admin/members/{BOB}", headers=OWNER).status_code == 200
    assert get_container().repo.get_feature_switches().members == {}


def test_settings_are_kept_in_the_database(tmp_path):
    repo = SqliteRepository(f"sqlite:///{tmp_path}/f.db")
    assert repo.get_feature_switches() is None
    features.set_everyone(repo, "phone_health", "admins")
    features.set_member(repo, "phone_health", "ann", True)
    again = SqliteRepository(f"sqlite:///{tmp_path}/f.db")
    assert features.is_on("phone_health", "ann", again)
    assert not features.is_on("phone_health", "zoe", again)


def test_switched_off_feedback_ask_and_comeback_email_stay_quiet():
    from datetime import timedelta

    from app.coach import comeback_mail, feedback
    from tests.test_feedback_and_use import NOW, _repo_with

    repo = _repo_with(done=5)
    assert feedback.should_ask(repo, "ann", NOW)
    features.set_member(repo, "feedback_ask", "ann", False)
    assert not feedback.should_ask(repo, "ann", NOW)

    from app.coach import use_clock

    use_clock.touch(repo, "ann", "/plans/current", NOW - timedelta(days=12))
    user = repo.get_user_model("ann")
    assert comeback_mail.due(repo, user, NOW) == 12
    features.set_everyone(repo, "comeback_email", "off")
    assert comeback_mail.due(repo, user, NOW) is None
