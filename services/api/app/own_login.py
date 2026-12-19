"""Alpeak's own sign-in screen in front of ZITADEL (docs/auth.md, "Our own sign-in screen").

ZITADEL keeps every account, checks Google, and issues the tokens the API checks
(app.auth_oidc). Only the screens and the emails are ours: the Alpeak web app is set as
the application's login page in ZITADEL ("Login V2" with a custom base URL), so a sign-in
started by the app (or the phone app) lands on `/auth/login?authRequest=…` in the web
app, which calls the routes in app.routers.login. Those finish the sign-in here, through
ZITADEL's v2 APIs with the service user's token (`OIDC_ADMIN_TOKEN`, which needs the
Org User Manager role and the instance role Login Client).

**Email.** The person types their email; we send a 6-digit code in an Alpeak email. The
code is ours: random, kept only as an HMAC inside a short-lived state the browser holds
(encrypted, so nothing is stored server-side), 10 minutes, 5 tries. Once it matches, the
email is proven, so the ZITADEL user with that verified email is found or made, the
email one-time-code method is added if missing, and a ZITADEL session is checked with an
email code ZITADEL returns to us instead of mailing it. The session then finishes the
auth request and the browser goes on to the app's usual callback.

**Google.** We start an identity-provider intent at ZITADEL and send the browser to
Google; back from Google, the intent is read: a linked user signs in; an unknown Google
account with a verified email is linked to the user with that verified email, or a new
user is made from what Google said.

An address belongs to the user whose email is verified, never to one who only claims it:
at ZITADEL anyone can change their own email to any address, unverified.

Guards: codes per address and per client per hour, tries per code, and the state is
bound to the auth request it was made for. Answers never say whether an address has an
account (a code goes out either way).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.auth_oidc import USER_AGENT
from app.config import Settings

logger = logging.getLogger("alpeak.own_login")

CODE_DIGITS = 6
CODE_TTL_S = 10 * 60
CODE_TRIES = 5
CODES_PER_ADDRESS_HOUR = 5
CODES_PER_CLIENT_HOUR = 20
TIMEOUT_S = 10
IDP_SCOPE = "urn:zitadel:iam:org:idp:id:"


class LoginError(Exception):
    """A sign-in step that can't go on. `kind` is what the screen shows:
    "expired" (start again), "failed" (try again), "wrong_code", "too_many", "unavailable",
    "refused"."""

    def __init__(self, kind: str, left: int | None = None) -> None:
        super().__init__(kind)
        self.kind = kind
        self.left = left


class ZitadelError(Exception):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"ZITADEL answered {status}: {body[:300]}")
        self.status = status
        self.body = body


# ------------------------------------------------------------------------------ ZITADEL


class Zitadel:
    """The few ZITADEL v2 calls the sign-in needs, as the service user."""

    def __init__(self, issuer: str, token: str) -> None:
        self.base = issuer.rstrip("/")
        self.token = token

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json",
                     "User-Agent": USER_AGENT,
                     **({"Content-Type": "application/json"} if data is not None else {})})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as res:
                raw = res.read()
        except urllib.error.HTTPError as exc:
            raise ZitadelError(exc.code, exc.read().decode(errors="replace")) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ZitadelError(0, str(exc)) from None
        return json.loads(raw) if raw else {}

    # --- auth requests
    def auth_request(self, request_id: str) -> dict[str, Any]:
        out = self.call("GET", f"/v2/oidc/auth_requests/{_seg(request_id)}")
        return out.get("authRequest", {})

    def finish(self, request_id: str, session_id: str, session_token: str) -> str:
        out = self.call("POST", f"/v2/oidc/auth_requests/{_seg(request_id)}",
                        {"session": {"sessionId": session_id, "sessionToken": session_token}})
        url = out.get("callbackUrl")
        if not url:
            raise ZitadelError(200, "no callbackUrl")
        return str(url)

    # --- users
    def find_by_email(self, email: str) -> dict[str, Any] | None:
        """The user this address belongs to: one whose email is verified. A user who only
        claims the address (anyone can set their own email to any address, unverified) is
        not its owner and is never signed in to by proving it."""
        out = self.call("POST", "/v2/users", {"queries": [{"emailQuery": {
            "emailAddress": email, "method": "TEXT_QUERY_METHOD_EQUALS_IGNORE_CASE"}}]})
        mails = [(u, u["human"].get("email", {})) for u in out.get("result", []) if u.get("human")]
        same = [u for u, m in mails
                if str(m.get("email", "")).lower() == email.lower() and m.get("isVerified")]
        return same[0] if same else None

    def add_human(self, body: dict[str, Any]) -> str:
        """A new user. Its username is its email; when someone else holds that username,
        a unique one (nobody signs in by username here)."""
        try:
            out = self.call("POST", "/v2/users/human", body)
        except ZitadelError as exc:
            if exc.status != 409:
                raise
            out = self.call("POST", "/v2/users/human", {
                **body, "username": f"{body['username']}#{secrets.token_hex(4)}"})
        return str(out["userId"])

    def add_user(self, email: str) -> str:
        local = email.split("@", 1)[0][:200] or "member"
        return self.add_human({
            "username": email,
            "profile": {"givenName": local, "familyName": local, "displayName": local},
            "email": {"email": email, "isVerified": True},
        })

    def ensure_otp_email(self, user_id: str) -> None:
        try:
            self.call("POST", f"/v2/users/{_seg(user_id)}/otp_email", {})
        except ZitadelError as exc:
            if exc.status != 409 and "already" not in exc.body.lower():
                raise

    def link_idp(self, user_id: str, link: dict[str, Any]) -> None:
        try:
            self.call("POST", f"/v2/users/{_seg(user_id)}/links", {"idpLink": link})
        except ZitadelError as exc:
            if exc.status != 409 and "already" not in exc.body.lower():
                raise

    # --- sessions
    def session_by_email_code(self, user_id: str) -> tuple[str, str]:
        """A session for `user_id`, checked with an email code ZITADEL hands us (we
        proved the address ourselves). (session id, session token)."""
        out = self.call("POST", "/v2/sessions", {
            "checks": {"user": {"userId": user_id}},
            "challenges": {"otpEmail": {"returnCode": {}}},
        })
        sid = str(out["sessionId"])
        code = (out.get("challenges") or {}).get("otpEmail")
        if not code:
            raise ZitadelError(200, "no email code returned")
        done = self.call("PATCH", f"/v2/sessions/{_seg(sid)}",
                         {"checks": {"otpEmail": {"code": code}}})
        return sid, str(done["sessionToken"])

    def session_by_intent(self, user_id: str, intent_id: str, intent_token: str) -> tuple[str, str]:
        out = self.call("POST", "/v2/sessions", {"checks": {
            "user": {"userId": user_id},
            "idpIntent": {"idpIntentId": intent_id, "idpIntentToken": intent_token},
        }})
        return str(out["sessionId"]), str(out["sessionToken"])

    # --- Google (identity provider intents)
    def start_intent(self, idp_id: str, success_url: str, failure_url: str) -> str:
        out = self.call("POST", "/v2/idp_intents", {
            "idpId": idp_id, "urls": {"successUrl": success_url, "failureUrl": failure_url}})
        url = out.get("authUrl")
        if not url:
            raise ZitadelError(200, "no authUrl")
        return str(url)

    def read_intent(self, intent_id: str, intent_token: str) -> dict[str, Any]:
        return self.call("POST", f"/v2/idp_intents/{_seg(intent_id)}",
                         {"idpIntentToken": intent_token})


def _seg(value: str) -> str:
    return urllib.parse.quote(value, safe="")


# -------------------------------------------------------------------------------- state


def _key(settings: Settings) -> bytes:
    secret = (settings.account_hash_key or settings.oidc_admin_token).encode()
    return hashlib.sha256(b"alpeak-own-login-v1|" + secret).digest()


def _fernet(settings: Settings) -> Fernet:
    return Fernet(base64.urlsafe_b64encode(_key(settings)))


def _code_mac(settings: Settings, nonce: str, code: str) -> str:
    return hmac.new(_key(settings), f"{nonce}|{code}".encode(), hashlib.sha256).hexdigest()


@dataclass
class CodeState:
    nonce: str
    email: str
    request: str
    mac: str
    expires: float


def seal(settings: Settings, st: CodeState) -> str:
    raw = json.dumps({"n": st.nonce, "e": st.email, "r": st.request, "m": st.mac,
                      "x": st.expires}).encode()
    return _fernet(settings).encrypt(raw).decode()


def open_state(settings: Settings, token: str) -> CodeState:
    try:
        d = json.loads(_fernet(settings).decrypt(token.encode(), ttl=CODE_TTL_S + 60))
        return CodeState(nonce=d["n"], email=d["e"], request=d["r"], mac=d["m"], expires=d["x"])
    except (InvalidToken, ValueError, KeyError, TypeError):
        raise LoginError("expired") from None


# ------------------------------------------------------------------------------- limits


_lock = threading.Lock()
_sent: dict[str, deque[float]] = {}
_tries: dict[str, int] = {}


def _within(key: str, limit: int, now: float, window: float = 3600) -> bool:
    with _lock:
        hits = _sent.setdefault(key, deque())
        while hits and now - hits[0] > window:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        if len(_sent) > 20_000:
            for k in [k for k, v in _sent.items() if not v or now - v[-1] > window]:
                del _sent[k]
        return True


def _try(nonce: str) -> int:
    """Count one try at this code; the number of tries left after it."""
    with _lock:
        n = _tries.get(nonce, 0) + 1
        _tries[nonce] = n
        if len(_tries) > 50_000:
            _tries.clear()
        return CODE_TRIES - n


def reset_limits() -> None:
    """Tests: start from a clean slate."""
    with _lock:
        _sent.clear()
        _tries.clear()


# -------------------------------------------------------------------------------- steps


def client(settings: Settings) -> Zitadel:
    if not settings.oidc_issuer or not settings.oidc_admin_token:
        raise LoginError("unavailable")
    return Zitadel(settings.oidc_issuer, settings.oidc_admin_token)


_LOCALE_TAG = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?")


def describe(settings: Settings, request_id: str) -> dict[str, Any]:
    """What the screen needs about the sign-in it is finishing: the address the app
    suggested, and a provider the app asked for (a "Continue with Google" tap)."""
    z = client(settings)
    try:
        req = z.auth_request(request_id)
    except ZitadelError as exc:
        if exc.status in (400, 404):
            raise LoginError("expired") from None
        logger.warning("could not read a sign-in request: %s", exc)
        raise LoginError("unavailable") from None
    wanted = ""
    for s in req.get("scope", []) or []:
        if str(s).startswith(IDP_SCOPE):
            wanted = str(s).removeprefix(IDP_SCOPE)
    # The app's language, sent as ui_locales: the screen opens in it, also in a browser
    # that has never seen the app (the phone app's sign-in sheet).
    tags = [str(t) for t in req.get("uiLocales", []) or [] if _LOCALE_TAG.fullmatch(str(t))]
    return {"login_hint": req.get("loginHint") or "", "idp_id": wanted,
            "ui_locale": tags[0] if tags else ""}


def send_code(settings: Settings, request_id: str, email: str, client_key: str,
              now: float | None = None, repo: Any = None) -> tuple[str, str | None]:
    """(sealed state, the code). The code goes out by email (app.login_mail) unless the
    limits say no, in which case LoginError("too_many")."""
    now = now or time.time()
    email = email.strip().lower()
    if not _within(f"c|{client_key}", CODES_PER_CLIENT_HOUR, now) or \
            not _within(f"e|{email}", CODES_PER_ADDRESS_HOUR, now):
        raise LoginError("too_many")
    fixed = review_code(settings, email)
    if not fixed and repo is not None:  # a test account an admin made (app.coach.throwaway)
        from app.coach import throwaway

        fixed = throwaway.code_for(repo, settings, email)
    code = fixed or f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"
    nonce = secrets.token_urlsafe(16)
    st = CodeState(nonce=nonce, email=email, request=request_id,
                   mac=_code_mac(settings, nonce, code), expires=now + CODE_TTL_S)
    return seal(settings, st), (None if fixed else code)


def review_code(settings: Settings, email: str) -> str:
    """The fixed code of a store-review address, or "" (no such address set, or this
    isn't one). REVIEW_LOGIN_EMAIL may list several addresses, comma-separated (one per
    store, so one store's reviewer deleting its account can't empty the other's). Only a
    full 6-digit code turns it on, so a half-filled setting stays off."""
    addresses = {a.strip().lower() for a in settings.review_login_email.split(",") if a.strip()}
    code = settings.review_login_code.strip()
    if email in addresses and len(code) == CODE_DIGITS and code.isdigit():
        return code
    return ""


def check_code(settings: Settings, request_id: str, state: str, code: str,
               now: float | None = None) -> str:
    """The email the code proves, or LoginError (wrong_code with tries left, too_many,
    expired)."""
    now = now or time.time()
    st = open_state(settings, state)
    if st.request != request_id or now > st.expires:
        raise LoginError("expired")
    left = _try(st.nonce)
    if left < 0:
        raise LoginError("too_many")
    digits = "".join(ch for ch in code if ch.isdigit())
    if not hmac.compare_digest(_code_mac(settings, st.nonce, digits), st.mac):
        raise LoginError("too_many" if left == 0 else "wrong_code", left=left)
    with _lock:
        _tries[st.nonce] = CODE_TRIES  # used: no second sign-in with the same code
    return st.email


def _usable(user: dict[str, Any]) -> bool:
    return user.get("state") in (None, "USER_STATE_ACTIVE", "USER_STATE_INITIAL")


def finish_with_email(settings: Settings, request_id: str, email: str) -> str:
    """The proven `email` signs in (its user made if new). The app's callback URL."""
    z = client(settings)
    try:
        user = z.find_by_email(email)
        if user is None:
            user_id = z.add_user(email)
        else:
            if not _usable(user):
                raise LoginError("refused")
            user_id = str(user["userId"])
        z.ensure_otp_email(user_id)
        sid, token = z.session_by_email_code(user_id)
    except ZitadelError as exc:
        return _failed(exc)
    return _finish(z, request_id, sid, token)


def start_google(settings: Settings, request_id: str, idp_id: str) -> str:
    """Where to send the browser to sign in with that provider."""
    allowed = {i.strip() for i in (settings.oidc_google_idp_id, settings.oidc_apple_idp_id) if i.strip()}
    if idp_id not in allowed:
        raise LoginError("refused")
    base = settings.public_url.rstrip("/")
    q = urllib.parse.urlencode({"authRequest": request_id})
    try:
        return client(settings).start_intent(
            idp_id, f"{base}/auth/login?{q}&idp=done", f"{base}/auth/login?{q}&idp=failed")
    except ZitadelError as exc:
        logger.warning("could not start a provider sign-in: %s", exc)
        raise LoginError("unavailable") from None


def finish_with_intent(settings: Settings, request_id: str, intent_id: str,
                       intent_token: str) -> str:
    """Back from the provider: sign the person in (linking or making their user)."""
    z = client(settings)
    try:
        intent = z.read_intent(intent_id, intent_token)
    except ZitadelError as exc:
        # The provider's answer is gone or was used already (a reload, a second tab).
        return _gone(exc)
    try:
        user_id = str(intent.get("userId") or "")
        if not user_id:
            user_id = _user_for_intent(z, intent)
        sid, token = z.session_by_intent(user_id, intent_id, intent_token)
    except ZitadelError as exc:
        return _failed(exc)
    return _finish(z, request_id, sid, token)


def _user_for_intent(z: Zitadel, intent: dict[str, Any]) -> str:
    """An unlinked provider account: link it to the user with its (verified) email,
    else make that user."""
    info = intent.get("idpInformation") or {}
    add = intent.get("addHumanUser") or {}
    mail = add.get("email") or {}
    email = str(mail.get("email") or "").strip()
    if not email or not mail.get("isVerified"):
        raise LoginError("refused")  # the account mapping needs a verified address
    link = {"idpId": info.get("idpId", ""), "userId": info.get("userId", ""),
            "userName": info.get("userName", "") or email}
    user = z.find_by_email(email)
    if user is not None:
        if not _usable(user):
            raise LoginError("refused")
        user_id = str(user["userId"])
        z.link_idp(user_id, link)
        return user_id
    return z.add_human(_new_user(email, add, link))


def _new_user(email: str, add: dict[str, Any], link: dict[str, Any]) -> dict[str, Any]:
    """The user to make for a new provider account, built from what the provider sent
    rather than passed on as ZITADEL filled it: providers leave names out (a Google
    account with no last name), and ZITADEL refuses a user without both."""
    prof = add.get("profile") or {}

    def name(value: Any) -> str:
        return " ".join(str(value or "").split())[:200]

    display = name(prof.get("displayName"))
    given = name(prof.get("givenName")) or display or name(email.split("@", 1)[0]) or "member"
    family = name(prof.get("familyName")) or given
    profile: dict[str, Any] = {"givenName": given, "familyName": family,
                               "displayName": display or name(f"{given} {name(prof.get('familyName'))}")}
    lang = str(prof.get("preferredLanguage") or "")
    if lang and lang != "und" and len(lang) <= 10:
        profile["preferredLanguage"] = lang
    return {"username": email, "profile": profile,
            "email": {"email": email, "isVerified": True}, "idpLinks": [link]}


def _finish(z: Zitadel, request_id: str, session_id: str, session_token: str) -> str:
    """Hand the checked session to the app's sign-in. A sign-in ZITADEL no longer has (or
    finished already) is "expired": the screen starts a new one."""
    try:
        return z.finish(request_id, session_id, session_token)
    except ZitadelError as exc:
        return _gone(exc)


def _gone(exc: ZitadelError) -> str:
    if exc.status in (400, 404, 410, 412):
        logger.info("a sign-in request is gone: %s", exc)
        raise LoginError("expired") from None
    logger.warning("a sign-in could not finish: %s", exc)
    raise LoginError("unavailable") from None


def _failed(exc: ZitadelError) -> str:
    """Making or checking the user went wrong: not the person's doing, and not an
    expired page. Logged as an error (it reaches error tracking) and shown as "failed",
    where the screen offers to try again."""
    if exc.status == 0 or exc.status >= 500:
        logger.warning("a sign-in could not finish: %s", exc)
        raise LoginError("unavailable") from None
    logger.error("a sign-in step was refused by ZITADEL: %s", exc)
    raise LoginError("failed") from None
