"""Feature switches (app.features, app/routers/features.py): a server default, what admins
set for everyone, and a member's own setting, in that order. The hosted service's Admin
screen sets the last two (alpeak-ops); a self-hosted server has FEATURE_<ID> only.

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
from tests.test_tenancy import AS_BOB, BOB, OWNER, SINGLE_USER_ID, two_user_client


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


def _everyone(fid: str, mode) -> None:
    features.set_everyone(get_container().repo, fid, mode)


def _own(fid: str, user: str, on) -> None:
    features.set_member(get_container().repo, fid, user, on)


def test_everything_registered_is_on_by_default_and_admins_see_it(client):
    built_in = ["phone_health", "feedback_ask", "comeback_email", "first_days_email", "push"]
    # (The hosted service's add-ons may add their own after these.)
    mine = _mine(client, AS_BOB)
    assert all(mine[f] is True for f in built_in)
    # Still being built: off until an admin turns it on.
    assert mine["calendar_feed"] is False
    listed = features.all_features()
    assert [f.id for f in listed][:6] == [*built_in, "calendar_feed"]
    assert all(features.server_default(f) == "on" for f in listed[:5])
    assert features.server_default(listed[5]) == "off"


@pytest.fixture
def self_hosted(monkeypatch):
    """No hosted add-ons, even in the hosted service's own test runs."""
    monkeypatch.setitem(sys.modules, "app.hosted", None)
    extensions.hosted.cache_clear()
    yield from two_user_client()
    extensions.hosted.cache_clear()


def test_a_self_hosted_server_has_no_admin_screen_for_them(self_hosted):
    """Admin > Features is the hosted service's (alpeak-ops): nothing here serves it."""
    client = self_hosted
    assert client.get("/admin/features", headers=OWNER).status_code == 404
    assert client.put("/admin/features/phone_health", json={"mode": "off"},
                      headers=OWNER).status_code in (404, 405)
    assert client.get(f"/admin/members/{BOB}/features", headers=OWNER).status_code == 404
    assert client.get("/admin/news", headers=OWNER).status_code == 404


def test_browser_tests_switch_them_through_debug_routes(client):
    r = client.put("/debug/features/phone_health", json={"mode": "off"}, headers=OWNER)
    assert r.status_code == 200
    assert _mine(client, AS_BOB)["phone_health"] is False
    assert client.put("/debug/features/phone_health", json={"mode": None},
                      headers=AS_BOB).status_code == 403
    assert client.put("/debug/features/nope", json={"mode": "on"}, headers=OWNER).status_code == 404
    client.put("/debug/features/phone_health", json={"mode": None}, headers=OWNER)
    assert _mine(client, AS_BOB)["phone_health"] is True


def test_member_setting_wins_over_everyone_which_wins_over_the_default(client):
    _bob_account()
    _everyone("phone_health", "off")
    assert _mine(client, AS_BOB)["phone_health"] is False
    assert _mine(client, OWNER)["phone_health"] is False

    _own("phone_health", BOB, True)
    assert _mine(client, AS_BOB)["phone_health"] is True
    assert get_container().repo.get_feature_switches().members == {"phone_health": {BOB: True}}

    # Back to defaults, one step at a time.
    _own("phone_health", BOB, None)
    assert _mine(client, AS_BOB)["phone_health"] is False
    _everyone("phone_health", None)
    assert _mine(client, AS_BOB)["phone_health"] is True
    assert get_container().repo.get_feature_switches().members == {}


def test_admins_only_reaches_admins(client):
    _everyone("feedback_ask", "admins")
    assert _mine(client, OWNER)["feedback_ask"] is True
    assert _mine(client, AS_BOB)["feedback_ask"] is False


def test_unknown_features_are_refused():
    with pytest.raises(KeyError):
        features.is_on("nope", BOB)


def test_switched_off_phone_stores_are_hidden_and_refuse_uploads(client):
    _everyone("phone_health", "off")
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
        _everyone("try_it", "on")
        assert _mine(c, AS_BOB)["try_it"] is True


def test_a_deleted_account_takes_its_settings_with_it(client):
    _bob_account()
    _own("feedback_ask", BOB, False)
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


# Every feature, every way of setting it (Thib, 2026-12-11: a member switched on in Admin
# must get the feature whatever everyone gets, and the reverse). The server default comes
# from FEATURE_<ID>; "everyone" from Admin; the member's own setting last.
DEFAULTS = ("on", "off", "admins")
EVERYONE = (None, "on", "off", "admins")
OWN = (None, True, False)


def _expected(default: str, everyone: str | None, own: bool | None, admin: bool) -> bool:
    if own is not None:
        return own
    mode = everyone or default
    return admin if mode == "admins" else mode == "on"


def test_a_members_own_setting_wins_for_every_feature_whatever_everyone_gets(monkeypatch, hosted):
    from app.models import Account

    for c in two_user_client():
        _bob_account()
        get_container().repo.save_account(Account(subject="iss|owner", user_id=SINGLE_USER_ID))
        ids = [f.id for f in features.all_features()]
        assert "try_it" in ids  # the hosted service's own features go the same way
        repo = get_container().repo
        for fid in ids:
            for default in DEFAULTS:
                monkeypatch.setenv(f"FEATURE_{fid.upper()}", default)
                for everyone in EVERYONE:
                    features.set_everyone(repo, fid, everyone)  # type: ignore[arg-type]
                    for own in OWN:
                        features.set_member(repo, fid, BOB, own)
                        features.set_member(repo, fid, SINGLE_USER_ID, own)
                        case = f"{fid}: default={default} everyone={everyone} own={own}"
                        for user, headers, admin in ((BOB, AS_BOB, False),
                                                     (SINGLE_USER_ID, OWNER, True)):
                            want = _expected(default, everyone, own, admin)
                            assert features.is_on(fid, user) is want, case
                            assert _mine(c, headers)[fid] is want, case
            features.set_everyone(repo, fid, None)
            features.set_member(repo, fid, BOB, None)
            features.set_member(repo, fid, SINGLE_USER_ID, None)


def test_switching_phone_stores_on_for_one_member_lists_them_for_that_member_only(client):
    """The same path Garmin takes on the hosted service: a provider's available_to."""
    _bob_account()
    _everyone("phone_health", "off")

    def listed(headers) -> set[str]:
        return {p["id"] for p in client.get("/integrations", headers=headers).json()["providers"]}

    assert "apple_health" not in listed(AS_BOB)
    _own("phone_health", BOB, True)
    assert {"apple_health", "health_connect"} <= listed(AS_BOB)
    assert "apple_health" not in listed(OWNER)  # nobody else
    assert client.post("/integrations/apple_health/connect", headers=AS_BOB).status_code == 200


def test_no_code_reads_a_features_switch_by_itself():
    """A feature is decided by features.is_on only: code reading FEATURE_<ID> or a
    feature's older variable directly would skip what the hosted Admin sets for everyone or
    one member."""
    import pathlib
    import re

    root = pathlib.Path(features.__file__).parent
    names = {f"FEATURE_{f.id.upper()}" for f in features.FEATURES}
    names |= {n for f in features.FEATURES for n in f.env}
    found = []
    for path in root.rglob("*.py"):
        if path.name == "features.py" and path.parent == root:
            continue
        text = path.read_text()
        found += [f"{path.relative_to(root)}: {n}" for n in names
                  if re.search(rf"environ[^\n]*['\"]{n}['\"]|getenv\(['\"]{n}['\"]", text)]
    found += [f"{p.relative_to(root)}" for p in root.rglob("*.py")
              if p.name != "features.py" and re.search(r"['\"]FEATURE_\{?", p.read_text())]
    assert found == []
