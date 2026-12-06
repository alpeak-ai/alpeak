"""Opening the doors safely: the total cap, invites from the waiting list, and the
joining emails (app.coach.access, app.coach.join_mail).

Real app, real OIDC sign-in (tests/test_auth_oidc.py), real SMTP to a small local server
(tests/smtp_server.py). Pinned:

1. "anyone" mode stops at the total cap as well as the daily one; past either, people wait
   and the daily upkeep lets them in (and emails them) once there is room;
2. "Let in" emails the person, in their language; email off never stops it;
3. inviting a waiting-list address emails it (English and French) and its first sign-in
   gets in past the caps; the entry goes once they're an account;
4. a failed invitation email leaves the address uninvited, so trying again sends it;
5. an older web app saving the join settings without the total cap keeps the stored one.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.models import Access, JoinConfig, JoinMode, WaitlistEntry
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
    yield from signed_in_client(issuer, admin_token=issuer.admin_token,
                                join=JoinMode.invite_only, extra_env=_env(smtp))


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


def _text(msg) -> str:
    return msg.get_body(("plain",)).get_content()


def _html(msg) -> str:
    return msg.get_body(("html",)).get_content()


def _state(uid: str) -> Access:
    (acct,) = _repo().accounts_for_user(uid)
    return acct.access


# --- 1. the total cap ---------------------------------------------------------------------


def test_anyone_mode_stops_at_the_total_cap_and_upkeep_fills_freed_room(app_client, issuer, smtp):
    from app.coach import access
    from app.container import get_container

    owner = _h(issuer, OWNER_SUB)
    app_client.get("/auth/me", headers=owner)  # the admin is a member too
    _repo().save_join_config(JoinConfig(mode=JoinMode.anyone, daily_new_members=100,
                                        max_members=3))
    a = _sign_in(app_client, issuer, "a", "a@example.com")
    b = _sign_in(app_client, issuer, "b", "b@example.com")
    c = _sign_in(app_client, issuer, "c", "c@example.com")
    assert [_state(u) for u in (a, b, c)] == [Access.active, Access.active, Access.waiting]
    join = app_client.get("/admin/join", headers=owner).json()
    assert join["members"] == 3 and join["max_members"] == 3 and join["waiting"] == 1
    assert join["mail"] is True

    # Still full tomorrow: nobody let in.
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    assert access.daily_upkeep(get_container(), tomorrow) == (0, 0)
    # Someone leaves; the next upkeep lets the waiting person in and tells them.
    assert app_client.delete("/me", headers=_h(issuer, "a")).status_code == 200
    assert access.daily_upkeep(get_container(), tomorrow) == (1, 0)
    assert _state(c) is Access.active
    (msg,) = smtp.messages
    assert msg["To"] == "c@example.com" and "You're in" in msg["Subject"]
    assert "https://app.alpeak.test/" in _text(msg)
    page = _html(msg)
    assert "https://app.alpeak.test/email/hero-en.jpg" in page and 'lang="en"' in page
    assert re.search(r"Your first 3[01] days are free", page)  # the trial they just started


def test_zero_means_no_total_cap(app_client, issuer):
    _repo().save_join_config(JoinConfig(mode=JoinMode.anyone, daily_new_members=100,
                                        max_members=0))
    uids = [_sign_in(app_client, issuer, f"p{i}", f"p{i}@example.com") for i in range(4)]
    assert all(_state(u) is Access.active for u in uids)


# --- 2. let in -----------------------------------------------------------------------------


def test_let_in_emails_the_person_in_their_language(app_client, issuer, smtp):
    uid = _sign_in(app_client, issuer, "zoe", "zoe@example.com")
    user = _repo().get_user_model(uid)
    user.locale = "fr"
    _repo().save_user_model(user)
    out = app_client.post(f"/admin/members/{uid}/let-in", headers=_h(issuer, OWNER_SUB))
    assert out.json()["access"] == "active"
    (msg,) = smtp.messages
    assert msg["To"] == "zoe@example.com"
    assert "Construisons ton programme d’entraînement" in _text(msg)  # French, not the English source
    assert "/email/hero-fr.jpg" in _html(msg)
    # Letting someone in who is already in sends nothing more.
    app_client.post(f"/admin/members/{uid}/let-in", headers=_h(issuer, OWNER_SUB))
    assert len(smtp.messages) == 1


def test_let_in_works_with_email_off(issuer):
    for client in signed_in_client(issuer, join=JoinMode.invite_only):
        uid = _sign_in(client, issuer, "ivy", "ivy@example.com")
        out = client.post(f"/admin/members/{uid}/let-in", headers=_h(issuer, OWNER_SUB))
        assert out.json()["access"] == "active"
        assert client.get("/admin/join", headers=_h(issuer, OWNER_SUB)).json()["mail"] is False


# --- 3, 4. invites from the waiting list ---------------------------------------------------


def test_an_invited_address_gets_in_past_the_caps_and_leaves_the_list(app_client, issuer, smtp):
    owner = _h(issuer, OWNER_SUB)
    _repo().add_waitlist_entry(WaitlistEntry(email="sam@example.com"))
    _repo().add_waitlist_entry(WaitlistEntry(email="other@example.com"))
    out = app_client.post("/admin/waitlist/invite", json={"emails": ["Sam@example.com"]},
                          headers=owner).json()
    assert out == {"invited": 1, "emailed": 1, "failed": 0, "mail": True}
    (msg,) = smtp.messages
    assert msg["To"] == "sam@example.com"
    body = _text(msg)
    assert "sign up with this email address" in body and "https://app.alpeak.test/" in body
    assert "inscris-toi avec cette adresse" in body  # the French half follows
    page = _html(msg)
    assert "Version française plus bas" in page and "hero-en.jpg" in page
    listed = {w["email"]: w["invited_at"] for w in
              app_client.get("/admin/waitlist", headers=owner).json()}
    assert listed["sam@example.com"] and listed["other@example.com"] is None
    # Inviting again sends nothing.
    again = app_client.post("/admin/waitlist/invite", json={"emails": ["sam@example.com"]},
                            headers=owner).json()
    assert again["invited"] == 0 and len(smtp.messages) == 1

    # Invite only, yet Sam's first sign-in with that address is in; a stranger waits.
    sam = _sign_in(app_client, issuer, "sam", "sam@example.com")
    stranger = _sign_in(app_client, issuer, "x", "x@example.com")
    assert _state(sam) is Access.active and _state(stranger) is Access.waiting
    assert [e.email for e in _repo().list_waitlist()] == ["other@example.com"]


def test_signing_up_takes_you_off_the_waiting_list(app_client, issuer):
    _repo().add_waitlist_entry(WaitlistEntry(email="kai@example.com"))
    _sign_in(app_client, issuer, "kai", "kai@example.com")
    assert _repo().list_waitlist() == []


def test_a_failed_invitation_stays_uninvited(app_client, issuer, smtp):
    owner = _h(issuer, OWNER_SUB)
    _repo().add_waitlist_entry(WaitlistEntry(email="lee@example.com"))
    smtp.refuse = True
    out = app_client.post("/admin/waitlist/invite", json={"emails": ["lee@example.com"]},
                          headers=owner).json()
    assert out == {"invited": 0, "emailed": 0, "failed": 1, "mail": True}
    assert _repo().list_waitlist()[0].invited_at is None
    smtp.refuse = False
    out = app_client.post("/admin/waitlist/invite", json={"emails": ["lee@example.com"]},
                          headers=owner).json()
    assert out["emailed"] == 1


def test_only_admins_invite(app_client, issuer):
    _repo().add_waitlist_entry(WaitlistEntry(email="mo@example.com"))
    res = app_client.post("/admin/waitlist/invite", json={"emails": ["mo@example.com"]},
                          headers=_h(issuer, "someone"))
    assert res.status_code == 403


# --- 5. older web apps ---------------------------------------------------------------------


def test_saving_without_the_total_cap_keeps_the_stored_one(app_client, issuer):
    owner = _h(issuer, OWNER_SUB)
    _repo().save_join_config(JoinConfig(mode=JoinMode.invite_only, max_members=40))
    out = app_client.put("/admin/join", json={"mode": "anyone", "daily_new_members": 7},
                         headers=owner).json()
    assert out["max_members"] == 40 and out["daily_new_members"] == 7
    out = app_client.put("/admin/join", json={"mode": "anyone", "daily_new_members": 7,
                                              "max_members": 0}, headers=owner).json()
    assert out["max_members"] == 0


def test_the_sign_in_setup_says_whether_emails_go_out(app_client, issuer):
    # The waiting screen promises a "you're in" email only when one will come.
    # (Off without SMTP: tests/test_auth_oidc.py's sign-in setup.)
    assert app_client.get("/auth/config").json()["emails"] is True


def test_the_you_re_in_email_uses_the_language_of_the_sign_up(app_client, issuer, smtp):
    # Waiting people can't reach Settings: the app's language when they signed up counts.
    issuer.email = "eve@example.com"
    app_client.get("/auth/me", headers={**_h(issuer, "eve"), "Accept-Language": "fr"})
    (acct,) = [a for a in _repo().list_accounts() if a.subject.endswith("|eve")]
    assert _repo().get_user_model(acct.user_id).locale == "fr"
    app_client.post(f"/admin/members/{acct.user_id}/let-in", headers=_h(issuer, OWNER_SUB))
    (msg,) = smtp.messages
    assert "ton coach est prêt" in msg["Subject"]
    assert "/email/hero-fr.jpg" in _html(msg)


def test_in_december_the_joining_emails_suggest_the_new_year_monday():
    from datetime import date

    from app.coach import join_mail
    from app.i18n import use

    assert join_mail.new_year_monday(date(2026, 12, 6)) == date(2027, 1, 4)
    assert join_mail.new_year_monday(date(2027, 12, 1)) == date(2028, 1, 3)
    assert join_mail.new_year_monday(date(2026, 11, 30)) is None
    lead = join_mail.welcome_content(30, date(2026, 12, 20)).lead
    assert "Pick the day you want to start: Monday 4 January works." in lead
    assert "Pick the day" not in join_mail.invite_content(30, date(2027, 2, 1)).lead
    with use("fr"):
        assert "le lundi 4 janvier par exemple." in join_mail.invite_content(
            30, date(2026, 12, 20)).lead


def test_the_joining_emails_tell_the_new_year_offer_until_31_january():
    from datetime import date

    from app.coach import join_mail
    from app.i18n import use

    assert join_mail.welcome_content(30, date(2027, 1, 31)).lead.endswith(
        "your first 3 months after the free trial cost CHF 5 or €5 a month instead of 8.")
    assert "sign up by 31 January" in join_mail.invite_content(30, date(2026, 12, 6)).lead
    for day in (date(2026, 11, 30), date(2027, 2, 1)):
        assert "New Year offer" not in join_mail.welcome_content(30, day).lead
        assert "New Year offer" not in join_mail.invite_content(30, day).lead
    with use("fr"):
        assert "inscris-toi d’ici le 31 janvier" in join_mail.invite_content(
            30, date(2027, 1, 10)).lead
