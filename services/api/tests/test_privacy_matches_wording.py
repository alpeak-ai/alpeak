"""Third security audit, PR 6 (privacy matches the wording): M10, L5, L10, L23 (site
tests), L24, L27, L34.

Real app and repository; the landing page's list and the sign-in provider are small real
HTTP servers (tests/test_waitlist_import.py, tests/test_auth_oidc.py).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.error_tracking import OUTSIDE_ERROR_TEXT, scrub_event
from app.models import WaitlistEntry
from app.routers import waitlist
from tests.test_auth_oidc import Issuer, signed_in_client
from tests.test_my_data import _member
from tests.test_tenancy import AS_BOB, OWNER
from tests.test_waitlist_import import _client, _Landing, landing  # noqa: F401

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    i = Issuer()
    yield i
    i.close()


@pytest.fixture
def deleting_app(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token)


# ------------------------------------------------------------------ M10
def test_an_account_deleted_after_the_backup_is_erased_again_on_restore(deleting_app, issuer):
    from app.coach import my_data
    from app.container import get_container

    c = get_container()
    _member(deleting_app, issuer, "hana")
    ivo = _member(deleting_app, issuer, "ivo")
    deleting_app.get("/plans", headers=ivo)
    before = c.repo.list_accounts()
    hana_id = next(a.user_id for a in before if a.subject.endswith("|hana"))
    user = c.repo.get_user_model(hana_id)
    user.goals = ["get stronger"]
    c.repo.save_user_model(user)
    # The state a restore brings back: Hana's data and account are here, not marked
    # deleted, but she deleted her account after the backup, so her sign-in is gone.
    issuer.deleted.append("hana")

    assert my_data.replay_deletions(c) == [hana_id]  # listed, nothing changed
    assert c.repo.get_user_model(hana_id).goals == ["get stronger"]
    assert my_data.replay_deletions(c, apply=True) == [hana_id]
    assert c.repo.get_user_model(hana_id).goals == []
    hana_acct = next(a for a in c.repo.list_accounts() if a.user_id == hana_id)
    assert hana_acct.deleted_at is not None and hana_acct.email is None
    # Ivo, whose sign-in is still there, is untouched; a second run finds nobody.
    assert next(a for a in c.repo.list_accounts()
                if a.subject.endswith("|ivo")).deleted_at is None
    assert my_data.replay_deletions(c, apply=True) == []
    assert deleting_app.get("/plans", headers=ivo).status_code == 200


def test_a_provider_that_cant_answer_erases_nobody(deleting_app, issuer):
    from app.coach import my_data
    from app.container import get_container

    _member(deleting_app, issuer, "jon")
    issuer.failing.add("jon")
    assert my_data.replay_deletions(get_container(), apply=True) == []


def test_replay_needs_the_provider_token(issuer):
    from app.coach import my_data
    from app.container import get_container

    for client in signed_in_client(issuer):
        _member(client, issuer, "kim")
        with pytest.raises(RuntimeError):
            my_data.replay_deletions(get_container(), apply=True)


def test_no_backup_copy_is_kept_past_the_six_months_the_notice_gives():
    script = (REPO / "deploy/backup/backup.sh").read_text()
    months = [int(n) for n in re.findall(r"KEEP_MONTHLY:-(\d+)", script)]
    assert months and max(months) <= 6
    consent = (REPO / "apps/web/src/components/Consent.tsx").read_text()
    assert "backup copies are kept for up to six months" in consent
    assert "python -m app.replay_deletions" in (REPO / "docs/backups.md").read_text()


# ------------------------------------------------------------------ L5
def test_removing_someone_from_the_list_keeps_their_address_out_of_the_log(
        landing, capsys):  # noqa: F811
    for client in _client(landing):
        client.post("/waitlist", json={"email": "lea@example.com"})
        capsys.readouterr()
        assert client.delete("/admin/waitlist/lea@example.com",
                             headers=OWNER).status_code == 204
        client.delete("/admin/waitlist/gone@example.com", headers=AS_BOB)
        err = capsys.readouterr().err
        assert "lea@example.com" not in err and "gone@example.com" not in err
        assert "/admin/waitlist/{email:path}" in err


def test_admin_changes_leave_a_trail_without_addresses(landing):  # noqa: F811
    for client in _client(landing):
        client.post("/waitlist", json={"email": "mia@example.com"})
        client.delete("/admin/waitlist/mia@example.com", headers=OWNER)
        client.put("/admin/join", json={"mode": "invite_only", "daily_new_members": 5},
                   headers=OWNER)
        trail = client.get("/admin/audit", headers=OWNER)
        assert trail.status_code == 200
        actions = [row["action"] for row in trail.json()]
        assert "waitlist_removed" in actions and "join_changed" in actions
        assert "mia@example.com" not in trail.text
        assert client.get("/admin/audit", headers=AS_BOB).status_code == 403


# ------------------------------------------------------------------ L24
def test_deleting_an_account_removes_a_signup_still_waiting_on_the_landing_page(
        landing, issuer):  # noqa: F811
    import os

    from app.config import get_settings

    _Landing.rows = [{"email": "alice@example.com", "created_at": "2026-11-20T08:00:00Z"},
                     {"email": "other@example.com", "created_at": "2026-11-20T08:00:00Z"}]
    env = {"WAITLIST_REMOTE_URL": landing, "WAITLIST_SYNC_TOKEN": "t" * 40}
    for client in signed_in_client(issuer, admin_token=issuer.admin_token, extra_env=env):
        nora = _member(client, issuer, "nora")  # the issuer says her email is alice@
        assert client.delete("/me", headers=nora).status_code == 200
    assert [r["email"] for r in _Landing.rows] == ["other@example.com"]
    for key in env:
        os.environ.pop(key, None)
    get_settings.cache_clear()


def test_a_signup_nobody_acted_on_is_not_kept_for_ever():
    from app.data.repository import InMemoryRepository

    repo = InMemoryRepository()
    now = datetime.now(UTC)
    repo.add_waitlist_entry(WaitlistEntry(email="old@example.com",
                                          created_at=now - timedelta(days=400)))
    repo.add_waitlist_entry(WaitlistEntry(email="new@example.com",
                                          created_at=now - timedelta(days=30)))
    assert waitlist.prune_old(repo, now) == 1
    assert [e.email for e in repo.list_waitlist()] == ["new@example.com"]


# ------------------------------------------------------------------ L27
def test_the_landing_page_says_what_it_loads():
    page = (REPO / "apps/web/public/welcome/index.html").read_text()
    assert "loads no trackers" not in page
    assert "The one outside script is the check that keeps bots off" in page


# ------------------------------------------------------------------ L34
def test_error_reports_keep_only_the_type_of_an_outside_error():
    event = {"exception": {"values": [
        {"type": "HTTPStatusError", "module": "httpx",
         "value": 'Client error 401 for url https://connect.garmin.com/x body={"name": "Ann"}'},
        {"type": "SDKError", "module": "mistralai.models", "value": "prompt: my knee hurts"},
        {"type": "LogError", "module": "app.coach.session_log", "value": "session not found"},
        {"type": "ValueError", "module": "builtins", "value": "bad day"},
    ]}}
    values = scrub_event(event)["exception"]["values"]
    assert [v["value"] for v in values] == [
        OUTSIDE_ERROR_TEXT, OUTSIDE_ERROR_TEXT, "session not found", "bad day"]
    assert "Ann" not in json.dumps(values) and "knee" not in json.dumps(values)
    assert [v["type"] for v in values][:2] == ["HTTPStatusError", "SDKError"]
