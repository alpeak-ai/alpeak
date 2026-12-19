"""Alpeak's own sign-in screen (app.own_login, app.routers.login), against a ZITADEL that
speaks the real v2 APIs over HTTP (tests/fake_zitadel.py) and real SMTP.

Pinned:
1. an address gets a 6-digit code in an Alpeak email, in the reader's language;
2. the right code finishes the sign-in: a new address becomes a verified ZITADEL user with
   the email-code method; an existing one keeps its user (the method added when missing);
   a user who only claims the address (email not verified) is never signed in to; a wrong
   code says how many tries are left, then stops;
3. a code works once, only for the sign-in it was sent for, and only for 10 minutes;
4. codes are limited per address; answers never tell whether an address has an account;
5. Google: a linked account signs in; an unlinked one with a verified email is linked to
   the user with that verified email, or makes one; an unverified email is refused;
6. store review: one set address signs in with its fixed code and gets no email; anyone
   else, or a half-set code, still gets the emailed one; so does a test account an admin
   made (app.coach.throwaway);
7. the screen learns the address and the provider the app asked for; an unknown sign-in is
   "expired"; ZITADEL down is "unavailable".
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import own_login
from tests.fake_zitadel import TOKEN, FakeZitadel
from tests.smtp_server import SmtpServer
from tests.smtp_server import smtp_env as _env
from tests.test_auth_oidc import Issuer, signed_in_client

GOOGLE = "google-idp"


@pytest.fixture
def zitadel() -> Iterator[FakeZitadel]:
    z = FakeZitadel()
    yield z
    z.close()


@pytest.fixture
def smtp() -> Iterator[SmtpServer]:
    s = SmtpServer()
    yield s
    s.close()


@pytest.fixture
def client(zitadel, smtp) -> Iterator[TestClient]:
    own_login.reset_limits()
    iss = Issuer()
    env = {**_env(smtp), "OIDC_ISSUER": zitadel.url, "OIDC_GOOGLE_IDP_ID": GOOGLE}
    yield from signed_in_client(iss, admin_token=TOKEN, extra_env=env)
    iss.close()


def _code(smtp: SmtpServer) -> str:
    found = re.search(r"\b(\d{6})\b", smtp.messages[-1]["Subject"])
    assert found
    return found.group(1)


def _send(client, rid: str, email: str, lang: str = "en"):
    return client.post(f"/auth/login/{rid}/code", json={"email": email},
                       headers={"Accept-Language": lang})


# --- 1, 2. codes and finishing -------------------------------------------------------------


def test_a_new_address_signs_up_with_a_code(client, zitadel, smtp):
    rid = zitadel.new_request()
    state = _send(client, rid, "New@Example.com", "fr").json()["state"]
    (msg,) = smtp.messages
    assert msg["To"] == "new@example.com"
    assert re.fullmatch(r"\d{6} est ton code Alpeak", msg["Subject"])
    page = msg.get_body(("html",)).get_content()
    assert "Voici ton code" in page and 'lang="fr"' in page
    code = _code(smtp)
    # One unbroken run of digits, so a copy-paste brings the whole code (spaced-out
    # digits came through cut short in the code field).
    assert f">{code}</div>" in page

    out = client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": code}).json()
    assert out == {"callback_url": f"https://app.test/auth/callback?code=c-{rid}"}
    uid, user = zitadel.user_by_email("new@example.com")
    assert user["verified"] and user["otp"] and zitadel.finished[rid] == uid


def test_an_existing_user_keeps_their_account(client, zitadel, smtp):
    uid = zitadel.add_user("old@example.com", otp=False)
    rid = zitadel.new_request()
    state = _send(client, rid, "old@example.com").json()["state"]
    assert re.fullmatch(r"\d{6} is your Alpeak code", smtp.messages[0]["Subject"])
    client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": _code(smtp)})
    assert len(zitadel.users) == 1 and zitadel.finished[rid] == uid
    assert zitadel.users[uid]["otp"]
    # Again later: the method is already there; still fine.
    rid2 = zitadel.new_request()
    state = _send(client, rid2, "old@example.com").json()["state"]
    assert client.post(f"/auth/login/{rid2}/verify",
                       json={"state": state, "code": _code(smtp)}).status_code == 200


def test_a_wrong_code_counts_down_then_stops(client, zitadel, smtp):
    rid = zitadel.new_request()
    state = _send(client, rid, "a@example.com").json()["state"]
    good = _code(smtp)
    bad = f"{(int(good) + 1) % 10**6:06d}"
    lefts = []
    for _ in range(4):
        res = client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": bad})
        assert res.status_code == 400 and res.json()["detail"] == "wrong_code"
        lefts.append(res.json()["left"])
    assert lefts == [4, 3, 2, 1]
    res = client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": bad})
    assert res.status_code == 429
    # Even the right code is no good now.
    res = client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": good})
    assert res.status_code == 429 and rid not in zitadel.finished


def test_a_blocked_user_is_refused(client, zitadel, smtp):
    zitadel.add_user("x@example.com", state="USER_STATE_LOCKED")
    rid = zitadel.new_request()
    state = _send(client, rid, "x@example.com").json()["state"]
    res = client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": _code(smtp)})
    assert res.status_code == 403 and rid not in zitadel.finished


# --- 3. once, for that sign-in, for 10 minutes ---------------------------------------------


def test_a_code_works_once_and_only_for_its_sign_in(client, zitadel, smtp):
    rid, other = zitadel.new_request(), zitadel.new_request()
    state = _send(client, rid, "b@example.com").json()["state"]
    code = _code(smtp)
    res = client.post(f"/auth/login/{other}/verify", json={"state": state, "code": code})
    assert res.status_code == 410
    assert client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": code}).status_code == 200
    again = client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": code})
    assert again.status_code == 429
    tampered = client.post(f"/auth/login/{rid}/verify", json={"state": state[:-4] + "AAAA", "code": code})
    assert tampered.status_code == 410


def test_a_code_expires_after_ten_minutes():
    from app.config import Settings

    s = Settings(oidc_admin_token="t" * 32, account_hash_key="k" * 32)
    own_login.reset_limits()
    now = time.time()
    state, code = own_login.send_code(s, "R", "c@example.com", "1.2.3.4", now=now)
    assert code
    with pytest.raises(own_login.LoginError) as err:
        own_login.check_code(s, "R", state, code, now=now + own_login.CODE_TTL_S + 1)
    assert err.value.kind == "expired"
    assert own_login.check_code(s, "R", state, code, now=now + 60) == "c@example.com"


# --- 4. limits, and no telling who has an account -------------------------------------------


def test_codes_are_limited_per_address(client, zitadel, smtp):
    rid = zitadel.new_request()
    for _ in range(own_login.CODES_PER_ADDRESS_HOUR):
        assert _send(client, rid, "d@example.com").status_code == 200
    assert _send(client, rid, "d@example.com").status_code == 429
    assert _send(client, rid, "e@example.com").status_code == 200  # someone else is fine


def test_known_and_unknown_addresses_look_the_same(client, zitadel, smtp):
    zitadel.add_user("known@example.com", otp=True)
    rid = zitadel.new_request()
    a = _send(client, rid, "known@example.com")
    b = _send(client, rid, "nobody@example.com")
    assert a.status_code == b.status_code == 200 and set(a.json()) == set(b.json()) == {"state"}
    # Nothing reached ZITADEL yet: the address is looked up only after the code.
    assert not [c for c in zitadel.calls if c[1] == "/v2/users"]


def test_a_bad_address_is_refused(client, zitadel):
    rid = zitadel.new_request()
    assert _send(client, rid, "not an address").status_code == 422


# --- 5. Google ------------------------------------------------------------------------------


def test_google_start_goes_to_google_and_back_to_the_screen(client, zitadel):
    rid = zitadel.new_request()
    out = client.post(f"/auth/login/{rid}/idp", json={"idp_id": GOOGLE}).json()
    assert out["auth_url"].startswith("https://accounts.google.test/")
    urls = zitadel.last_intent_urls
    assert urls["successUrl"] == f"https://app.alpeak.test/auth/login?authRequest={rid}&idp=done"
    assert urls["failureUrl"].endswith("&idp=failed")
    # Only the providers this server offers.
    assert client.post(f"/auth/login/{rid}/idp", json={"idp_id": "other"}).status_code == 403


def _sign_in(client, zitadel, smtp, email: str) -> str:
    """The ZITADEL user an email-code sign-in for `email` ends in."""
    rid = zitadel.new_request()
    state = _send(client, rid, email).json()["state"]
    out = client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": _code(smtp)})
    assert out.status_code == 200
    return zitadel.finished[rid]


def test_claiming_someones_address_never_gets_their_sign_in(client, zitadel, smtp):
    """Anyone can set their own ZITADEL email to any address, unverified. Proving the
    address must never sign its owner in to that user: not before they have an account
    (they'd fill a stranger's account with their data), not after, and not when the
    stranger took the address as a username too."""
    squatter = zitadel.add_user("squatter@example.com")
    zitadel.users[squatter].update(email="ana@example.com", verified=False)
    ana = _sign_in(client, zitadel, smtp, "ana@example.com")
    assert ana != squatter and zitadel.users[ana]["verified"]
    assert not zitadel.users[squatter]["verified"]
    # Later too, with both users holding the address.
    assert _sign_in(client, zitadel, smtp, "ana@example.com") == ana

    zitadel.users[squatter].update(email="ben@example.com", username="ben@example.com")
    ben = _sign_in(client, zitadel, smtp, "ben@example.com")
    assert ben not in (squatter, ana) and zitadel.users[ben]["verified"]

    # Google: the same rule.
    zitadel.users[squatter].update(email="cleo@example.com", username="cleo@example.com")
    iid, tok = zitadel.add_intent("google-9", "cleo@example.com")
    rid = zitadel.new_request()
    out = client.post(f"/auth/login/{rid}/idp/done", json={"intent_id": iid, "intent_token": tok})
    assert out.status_code == 200 and zitadel.finished[rid] != squatter
    assert not zitadel.users[squatter]["links"]


def test_a_linked_google_account_signs_in(client, zitadel):
    uid = zitadel.add_user("g@example.com", otp=False)
    iid, tok = zitadel.add_intent("google-1", "g@example.com", linked_to=uid)
    rid = zitadel.new_request()
    out = client.post(f"/auth/login/{rid}/idp/done", json={"intent_id": iid, "intent_token": tok})
    assert out.status_code == 200 and zitadel.finished[rid] == uid


def test_an_unlinked_google_account_joins_the_user_with_its_email(client, zitadel):
    uid = zitadel.add_user("h@example.com")
    iid, tok = zitadel.add_intent("google-2", "h@example.com")
    rid = zitadel.new_request()
    out = client.post(f"/auth/login/{rid}/idp/done", json={"intent_id": iid, "intent_token": tok})
    assert out.status_code == 200 and zitadel.finished[rid] == uid
    user = zitadel.users[uid]
    assert user["verified"] and user["links"][0]["userId"] == "google-2"
    assert len(zitadel.users) == 1


def test_a_new_google_account_makes_its_user(client, zitadel):
    iid, tok = zitadel.add_intent("google-3", "fresh@example.com")
    rid = zitadel.new_request()
    out = client.post(f"/auth/login/{rid}/idp/done", json={"intent_id": iid, "intent_token": tok})
    assert out.status_code == 200
    uid, user = zitadel.user_by_email("fresh@example.com")
    assert user["verified"] and zitadel.finished[rid] == uid


@pytest.mark.parametrize(("given", "family", "expect"), [
    ("Ana", "", ("Ana", "Ana")),        # a Google account with no last name
    ("", "", ("noname", "noname")),     # no names at all: the address stands in
    ("  Jo  ", "  Le   Gall ", ("Jo", "Le Gall")),
])
def test_a_new_google_account_with_missing_names_still_makes_its_user(client, zitadel, given,
                                                                      family, expect):
    iid, tok = zitadel.add_intent("google-5", "noname@example.com", given=given, family=family)
    rid = zitadel.new_request()
    out = client.post(f"/auth/login/{rid}/idp/done", json={"intent_id": iid, "intent_token": tok})
    assert out.status_code == 200, out.json()
    uid, user = zitadel.user_by_email("noname@example.com")
    assert zitadel.finished[rid] == uid and user["links"][0]["userId"] == "google-5"
    assert (zitadel.last_profile["givenName"], zitadel.last_profile["familyName"]) == expect


def test_a_refused_step_is_a_failure_to_retry_not_an_expired_page(client, zitadel):
    # ZITADEL refuses the session (here: the linked user is gone): the person can try
    # again on the same screen; "expired" would send them back to the start for nothing.
    iid, tok = zitadel.add_intent("google-6", "x@example.com", linked_to="9999")
    rid = zitadel.new_request()
    out = client.post(f"/auth/login/{rid}/idp/done", json={"intent_id": iid, "intent_token": tok})
    assert out.status_code == 502 and out.json()["detail"] == "failed"
    assert client.get(f"/auth/login/{rid}").status_code == 200  # still there to retry


def test_a_sign_in_used_already_is_expired(client, zitadel):
    uid = zitadel.add_user("again@example.com")
    iid, tok = zitadel.add_intent("google-7", "again@example.com", linked_to=uid)
    rid = zitadel.new_request()
    body = {"intent_id": iid, "intent_token": tok}
    assert client.post(f"/auth/login/{rid}/idp/done", json=body).status_code == 200
    again = client.post(f"/auth/login/{rid}/idp/done", json=body)  # a reload of the page
    assert again.status_code == 410 and again.json()["detail"] == "expired"


def test_a_google_account_without_a_verified_email_is_refused(client, zitadel):
    iid, tok = zitadel.add_intent("google-4", "unv@example.com", verified=False)
    rid = zitadel.new_request()
    out = client.post(f"/auth/login/{rid}/idp/done", json={"intent_id": iid, "intent_token": tok})
    assert out.status_code == 403 and not zitadel.users


# --- 7. what the screen learns; failures ----------------------------------------------------


def test_the_screen_learns_the_address_and_the_provider_asked_for(client, zitadel):
    rid = zitadel.new_request(scope=["openid", f"urn:zitadel:iam:org:idp:id:{GOOGLE}"],
                              login_hint="z@example.com")
    out = client.get(f"/auth/login/{rid}").json()
    assert out == {"login_hint": "z@example.com", "idp_id": GOOGLE, "google_idp_id": GOOGLE,
                   "apple_idp_id": "", "ui_locale": ""}
    res = client.get("/auth/login/V2_unknown")
    assert res.status_code == 410 and res.json()["detail"] == "expired"


def test_the_screen_learns_the_apps_language(client, zitadel):
    # The phone app's sign-in sheet is a browser that never saw the app: the app sends its
    # language (ui_locales) so the screen isn't in the phone's language instead.
    rid = zitadel.new_request(ui_locales=["en"])
    assert client.get(f"/auth/login/{rid}").json()["ui_locale"] == "en"
    odd = zitadel.new_request(ui_locales=["<script>", "fr-CH"])
    assert client.get(f"/auth/login/{odd}").json()["ui_locale"] == "fr-CH"


def test_zitadel_down_is_unavailable(client, zitadel, smtp):
    rid = zitadel.new_request()
    state = _send(client, rid, "f@example.com").json()["state"]
    zitadel.down = True
    res = client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": _code(smtp)})
    assert res.status_code == 503 and res.json()["detail"] == "unavailable"
    assert client.get(f"/auth/login/{rid}").status_code == 503


# --- 6. store review ------------------------------------------------------------------------


@pytest.fixture
def review_client(zitadel, smtp) -> Iterator[TestClient]:
    own_login.reset_limits()
    iss = Issuer()
    env = {**_env(smtp), "OIDC_ISSUER": zitadel.url,
           "REVIEW_LOGIN_EMAIL": "Review@Alpeak.test", "REVIEW_LOGIN_CODE": "482913"}
    yield from signed_in_client(iss, admin_token=TOKEN, extra_env=env)
    iss.close()


def test_the_review_address_signs_in_with_its_fixed_code(review_client, zitadel, smtp):
    rid = zitadel.new_request()
    state = _send(review_client, rid, "review@alpeak.test").json()["state"]
    assert smtp.messages == []
    wrong = review_client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": "000000"})
    assert wrong.status_code != 200
    out = review_client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": "482913"})
    assert out.status_code == 200
    uid, _ = zitadel.user_by_email("review@alpeak.test")
    assert zitadel.finished[rid] == uid


def test_a_test_account_signs_in_with_its_own_code_and_no_email(client, zitadel, smtp):
    from app.coach import throwaway
    from app.config import get_settings
    from app.container import get_container

    acct, code = throwaway.make(get_container().repo, get_settings(), "store")
    rid = zitadel.new_request()
    state = _send(client, rid, acct.email).json()["state"]
    assert smtp.messages == []
    out = client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": code})
    assert out.status_code == 200, out.text
    uid, _ = zitadel.user_by_email(acct.email)
    assert zitadel.finished[rid] == uid


def test_other_addresses_still_get_an_emailed_code(review_client, zitadel, smtp):
    rid = zitadel.new_request()
    state = _send(review_client, rid, "someone@example.com").json()["state"]
    assert len(smtp.messages) == 1
    out = review_client.post(f"/auth/login/{rid}/verify", json={"state": state, "code": "482913"})
    assert out.status_code != 200 or _code(smtp) == "482913"


def test_a_half_set_review_code_stays_off():
    from app.config import Settings

    for code in ("", "12345", "abcdef", "1234567"):
        s = Settings(review_login_email="r@alpeak.test", review_login_code=code)
        assert own_login.review_code(s, "r@alpeak.test") == ""
    s = Settings(review_login_email="r@alpeak.test", review_login_code="482913")
    assert own_login.review_code(s, "r@alpeak.test") == "482913"
    assert own_login.review_code(s, "x@alpeak.test") == ""


def test_each_store_can_have_its_own_review_address():
    from app.config import Settings

    s = Settings(review_login_email=" Apple@alpeak.test, google@alpeak.test ,",
                 review_login_code="482913")
    assert own_login.review_code(s, "apple@alpeak.test") == "482913"
    assert own_login.review_code(s, "google@alpeak.test") == "482913"
    assert own_login.review_code(s, "x@alpeak.test") == ""
    assert own_login.review_code(s, "") == ""
