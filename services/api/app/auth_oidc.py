"""Account sign-in behind the `AuthProvider` seam (DESIGN.md §14).

The web app signs in at the OpenID Connect provider (ZITADEL Cloud, Swiss region) with
PKCE and sends the provider's access token (a JWT) as `Authorization: Bearer`. This
provider checks it offline against the issuer's published keys (signature, issuer,
audience = our web or store-app client id, expiry) and maps the identity to our own `user_id`:

- the owner's identity (`OIDC_OWNER_SUBJECT`) is the existing single-user data;
- any other identity gets its own user the first time it signs in (an `Account` row),
  only with an email the provider says is verified. Whether that account may use the app
  is the join gate's call (app.coach.access): it starts active or waiting.

Hardening:

- `APP_TOKEN` is ignored here; `OPS_TOKEN` (32+ characters, every use logged) is the one
  static operator credential, for scripts (it acts as the first admin).
- Signing keys: an unknown key id refetches the provider's key set at most once a minute,
  and a failed discovery is retried at most once a minute, so random tokens can't make
  the server hammer the provider.
- Only access tokens are accepted (an ID token carries `at_hash` or `nonce`).
- A deleted account opens again only for a token whose `auth_time` (when the person
  actually signed in) is after the delete: a silent refresh on another device doesn't
  count, and a token without `auth_time` never reopens it (in production the sign-in is
  deleted at the provider with the account anyway). A blocked account (an admin's
  switch) is refused whatever the token.
- Only a verified email is stored, shown to admins or fingerprinted. A returning
  person is matched to their deleted account by email only when their old sign-in is
  gone; the stored email fingerprint is an HMAC with ACCOUNT_HASH_KEY over the address
  without its "+tag", so alice+2@ counts as alice@.
- The first sign-in of a new identity creates exactly one user, however many requests
  arrive at once.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import jwt
from fastapi import HTTPException, Request
from starlette.status import HTTP_401_UNAUTHORIZED, HTTP_403_FORBIDDEN

from app import i18n, roles
from app.data.repository import Repository
from app.models import SINGLE_USER_ID, Access, Account, new_id, utcnow

logger = logging.getLogger("alpeak.auth")

# Sent with every call to the provider. Some proxies in front of a provider (Cloudflare's
# browser check) refuse Python's default "Python-urllib/x.y".
USER_AGENT = "alpeak-api"


def _req(url: str, *, method: str | None = None, headers: dict[str, str] | None = None,
         data: bytes | None = None) -> urllib.request.Request:
    return urllib.request.Request(url, data=data, method=method,
                                  headers={"User-Agent": USER_AGENT, **(headers or {})})


ALGORITHMS = ["RS256", "ES256"]
LEEWAY_SECONDS = 30
# The provider's key set: kept this long, and refetched at most this often (an unknown
# key id, a failed fetch, a failed discovery).
KEYS_LIFESPAN_SECONDS = 3600
REFRESH_MIN_INTERVAL_SECONDS = 60
FETCH_TIMEOUT_SECONDS = 5
# Claims only ID tokens carry: an ID token is not an API credential. The provider signs
# both kinds with the same keys for the same audience, so these (and the token type in the
# header, below) are what tell them apart.
ID_TOKEN_CLAIMS = ("at_hash", "c_hash", "s_hash", "nonce")
# The header `typ` an access token may carry: none, plain JWT (ZITADEL), or RFC 9068's.
ACCESS_TOKEN_TYPES = (None, "jwt", "at+jwt", "application/at+jwt")


def _unauthorized(detail: str = "Sign in again") -> HTTPException:
    return HTTPException(
        status_code=HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def _blocked() -> HTTPException:
    return HTTPException(status_code=HTTP_403_FORBIDDEN, detail={"reason": "account_blocked"})


def _unverified() -> HTTPException:
    return HTTPException(status_code=HTTP_403_FORBIDDEN, detail={"reason": "email_unverified"})


def canonical_email(email: str) -> str:
    """The address as one person: lower case, without a "+tag" in the local part."""
    local, at, domain = email.strip().lower().rpartition("@")
    if not at:
        return email.strip().lower()
    return f"{local.split('+', 1)[0] or local}@{domain}"


def email_fingerprint(email: str, key: str = "") -> str:
    """What a deleted account keeps of its email: an HMAC with the server's key over the
    canonical address. Without a key, the legacy bare sha256 of the address as given."""
    if key:
        return hmac.new(key.encode(), canonical_email(email).encode(), hashlib.sha256).hexdigest()
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


def _legacy_keyed_fingerprint(email: str, key: str) -> str:
    """Before +tags were folded: the HMAC of the whole address."""
    return hmac.new(key.encode(), email.strip().lower().encode(), hashlib.sha256).hexdigest()


def _verified(info: dict[str, Any]) -> bool:
    v = info.get("email_verified")
    return v is True or (isinstance(v, str) and v.lower() == "true")


def verified_email(info: dict[str, Any]) -> str | None:
    """The email, only when the provider says it is verified."""
    email = info.get("email")
    return str(email) if email and _verified(info) else None


class _LookupFailed(Exception):
    """The provider's userinfo endpoint couldn't be reached."""


class OidcAuthProvider:
    def __init__(self, settings, repo: Repository) -> None:
        self.issuer = settings.oidc_issuer.rstrip("/")
        self.client_id = settings.oidc_client_id
        # Tokens for the web app or the store app (its own native client at the provider).
        self.audiences = [c for c in (settings.oidc_client_id, settings.oidc_native_client_id) if c]
        self.owner_subject = settings.oidc_owner_subject
        self.ops_token = settings.ops_token
        self.admin_token = settings.oidc_admin_token
        self.hash_key = settings.account_hash_key
        self.repo = repo
        self._keys: dict[str, jwt.PyJWK] = {}
        self._keys_fetched_at = 0.0  # last attempt, monotonic; 0 = never
        self._keys_lock = threading.Lock()
        self._discovery: dict[str, Any] | None = None
        self._discovery_failed_at = 0.0
        self._lock = threading.Lock()
        self._accounts_lock = threading.Lock()

    # ------------------------------------------------------------------ keys
    def _refresh_keys(self) -> None:
        """Refetch the key set, at most once per REFRESH_MIN_INTERVAL_SECONDS (also when
        it fails). Called with `_keys_lock` held."""
        now = time.monotonic()
        if self._keys_fetched_at and now - self._keys_fetched_at < REFRESH_MIN_INTERVAL_SECONDS:
            return
        self._keys_fetched_at = now
        url = self._jwks_uri()
        try:
            with urllib.request.urlopen(_req(url), timeout=FETCH_TIMEOUT_SECONDS) as resp:
                data = json.load(resp)
            keys = jwt.PyJWKSet.from_dict(data).keys
        except (OSError, ValueError, jwt.PyJWKSetError, jwt.InvalidKeyError) as exc:
            logger.warning("OIDC signing keys fetch failed: %s", exc)
            return
        self._keys = {str(k.key_id): k for k in keys if k.key_id}

    def _signing_key(self, token: str) -> jwt.PyJWK:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except jwt.InvalidTokenError:
            raise _unauthorized() from None
        if not isinstance(kid, str) or not kid:
            raise _unauthorized()
        with self._keys_lock:
            stale = time.monotonic() - self._keys_fetched_at > KEYS_LIFESPAN_SECONDS
            if kid not in self._keys or stale:
                self._refresh_keys()
            key = self._keys.get(kid)
        if key is None:
            logger.info("rejected access token: unknown signing key")
            raise _unauthorized()
        return key

    def _discover(self) -> dict[str, Any]:
        with self._lock:
            if self._discovery is not None:
                return self._discovery
            # 0 = never failed (monotonic can be under a minute right after a machine boots)
            if (self._discovery_failed_at
                    and time.monotonic() - self._discovery_failed_at < REFRESH_MIN_INTERVAL_SECONDS):
                return {}
            url = f"{self.issuer}/.well-known/openid-configuration"
            try:
                with urllib.request.urlopen(_req(url), timeout=FETCH_TIMEOUT_SECONDS) as resp:
                    self._discovery = dict(json.load(resp))
            except (OSError, ValueError):
                self._discovery_failed_at = time.monotonic()
                logger.warning("OIDC discovery failed at %s; using the ZITADEL defaults", url)
                return {}
            return self._discovery

    def _jwks_uri(self) -> str:
        return str(self._discover().get("jwks_uri") or f"{self.issuer}/oauth/v2/keys")

    def _userinfo(self, claims: dict[str, Any], token: str, *, strict: bool = False) -> dict[str, Any]:
        """The token's claims, completed by the userinfo endpoint when they lack the
        email. Best effort, unless `strict`: then a failed lookup raises _LookupFailed."""
        info: dict[str, Any] = claims
        if not info.get("email") and token:
            url = str(self._discover().get("userinfo_endpoint") or f"{self.issuer}/oidc/v1/userinfo")
            req = _req(url, headers={"Authorization": f"Bearer {token}"})
            try:
                with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_SECONDS) as resp:
                    info = {**claims, **dict(json.load(resp))}
            except (OSError, ValueError):
                logger.warning("OIDC userinfo lookup failed")
                if strict:
                    raise _LookupFailed() from None
        return info

    @staticmethod
    def _name_email(info: dict[str, Any]) -> tuple[str | None, str | None]:
        """(verified email, display name); None when the provider doesn't say."""
        name = info.get("name") or info.get("given_name") or info.get("preferred_username")
        return (verified_email(info), str(name) if name else None)

    def _refresh_profile(self, account: Account, claims: dict[str, Any], token: str) -> None:
        """Take the provider's current name and email. An email it no longer calls
        verified is dropped; a failed lookup keeps what we have."""
        info = self._userinfo(claims, token)
        email, name = self._name_email(info)
        if info.get("email"):
            account.email = email
        account.display_name = name or account.display_name

    # ------------------------------------------------------------------ delete
    def owns(self, subject: str) -> bool:
        return subject.startswith(f"{self.issuer}|")

    def delete_identity(self, subject: str) -> bool:
        """Delete the sign-in `subject` at the provider (ZITADEL user service v2). True
        when it is gone (also when it was already). Needs OIDC_ADMIN_TOKEN."""
        if not self.admin_token or not self.owns(subject):
            return False
        sub = subject.split("|", 1)[1]
        url = f"{self.issuer}/v2/users/{urllib.parse.quote(sub, safe='')}"
        req = _req(url, method="DELETE", headers={"Authorization": f"Bearer {self.admin_token}"})
        try:
            with urllib.request.urlopen(req, timeout=10):
                pass
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return True  # already gone
            logger.warning("deleting a sign-in at the provider failed: HTTP %s", exc.code)
            return False
        except OSError as exc:
            logger.warning("deleting a sign-in at the provider failed: %s", exc)
            return False
        logger.info("deleted a sign-in at the provider")
        return True

    def identity_exists(self, subject: str) -> bool | None:
        """Is the sign-in `subject` still there at the provider? False only on a clear
        "no such user"; None when it can't be told (no token, not ours, any failure)."""
        if not self.admin_token or not self.owns(subject):
            return None
        sub = subject.split("|", 1)[1]
        req = _req(
            f"{self.issuer}/v2/users/{urllib.parse.quote(sub, safe='')}",
            headers={"Authorization": f"Bearer {self.admin_token}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10):
                return True
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return False
            logger.warning("asking the provider about a sign-in failed: HTTP %s", exc.code)
            return None
        except OSError as exc:
            logger.warning("asking the provider about a sign-in failed: %s", exc)
            return None

    def fingerprint(self, email: str) -> str:
        return email_fingerprint(email, self.hash_key)

    def _returning_user(self, email: str | None) -> Account | None:
        """A deleted account with this email's fingerprint, whose sign-in at the provider
        is gone: its user continues. (Fingerprints from before ACCOUNT_HASH_KEY was set
        are bare hashes and still match.)"""
        if not email:
            return None
        fps = {self.fingerprint(email), email_fingerprint(email)}
        if self.hash_key:
            fps.add(_legacy_keyed_fingerprint(email, self.hash_key))
        for a in self.repo.list_accounts():
            if (a.deleted_at is not None and a.identity_deleted and a.blocked_at is None
                    and a.email_fingerprint in fps):
                return a
        return None

    def _paused_before(self, email: str | None) -> bool:
        """Is there an account an admin paused with this email (also with another
        "+tag", also one deleted since)?"""
        if not email:
            return False
        fps = {self.fingerprint(email), email_fingerprint(email)}
        if self.hash_key:
            fps.add(_legacy_keyed_fingerprint(email, self.hash_key))
        mine = canonical_email(email)
        for a in self.repo.list_accounts():
            if a.blocked_at is None:
                continue
            if (a.email and canonical_email(a.email) == mine) or a.email_fingerprint in fps:
                return True
        return False

    # ------------------------------------------------------------------ verify
    def claims(self, token: str) -> dict[str, Any]:
        """The verified claims of access token `token`, or 401."""
        key = self._signing_key(token)
        try:
            claims = jwt.decode(
                token, key.key, algorithms=ALGORITHMS, issuer=self.issuer,
                audience=self.audiences, leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "iss", "sub", "aud"], "verify_aud": True},
            )
        except (jwt.InvalidTokenError, TypeError, ValueError) as exc:
            # TypeError / ValueError: a header naming one key type with another key's id
            # (ES256 over the RSA key) fails while the key is prepared, not as an
            # invalid token; it was an unauthenticated 500.
            logger.info("rejected access token: %s", exc)
            raise _unauthorized() from None
        typ = jwt.get_unverified_header(token).get("typ")
        if (any(c in claims for c in ID_TOKEN_CLAIMS)
                or (typ.lower() if isinstance(typ, str) else typ) not in ACCESS_TOKEN_TYPES):
            logger.info("rejected a token that is not an access token (an ID token, say)")
            raise _unauthorized()
        return claims

    @staticmethod
    def _signed_in_after(claims: dict[str, Any], moment) -> bool:
        """Did the person sign in (not just refresh a token) after `moment`? Only the
        token's `auth_time` says; without it, no."""
        at = claims.get("auth_time")
        if isinstance(at, bool) or not isinstance(at, (int, float)):
            return False
        return at > moment.timestamp()

    def _setup_account(self, subject: str, claims: dict[str, Any], token: str) -> Account:
        """The account of the person who set the server up (`OIDC_OWNER_SUBJECT`): it
        keeps the data from before sign-in, so it is let in at once, past the join gate.
        Their name and email are read like anyone's, best-effort."""
        account = Account(subject=subject, user_id=SINGLE_USER_ID, access=Access.active)
        if token:
            self._refresh_profile(account, claims, token)
        else:
            account.email, account.display_name = self._name_email(dict(claims))
        logger.info("the set-up account signed in for the first time")
        return self.repo.add_account(account)

    def _new_account(self, subject: str, claims: dict[str, Any], token: str) -> Account:
        """A first sign-in: needs a verified email, else nothing is stored.
        The join gate decides whether it starts active or waiting."""
        from app.coach import access
        from app.config import get_settings

        try:
            info = self._userinfo(claims, token, strict=True) if token else dict(claims)
        except _LookupFailed:
            raise HTTPException(status_code=503, detail=i18n._("Sign-in is busy. Try again in a moment.")) from None
        email, name = self._name_email(info)
        if email is None:
            logger.info("refused a first sign-in without a verified email")
            raise _unverified()
        # Deleted earlier (sign-in removed at the provider too) and back with the same
        # email: the same user, so no new trial; the old record stops matching.
        old = self._returning_user(email)
        now = utcnow()
        from app.coach import throwaway

        test_account = throwaway.is_throwaway(self.repo, email)
        state = access.initial_access(self.repo, now, email)
        if test_account:  # an admin made it: in at once, whatever the join mode
            state = access.Access.active
        if self._paused_before(email):
            # Paused by an admin under another sign-in with the same address: this one
            # waits for an admin too, whatever the join mode.
            state = access.Access.waiting
        account = self.repo.add_account(Account(
            subject=subject, user_id=old.user_id if old else new_id(),
            email=email, display_name=name, access=state,
            activated_at=now if state is access.Access.active else None,
        ))
        if old is not None and account.user_id == old.user_id:
            old.email_fingerprint = None
            self.repo.save_account(old)
            # The same user continues, so no new trial. A plan an admin granted does
            # not come back with them: they return on what is left of their trial
            #.
            from app.models import Tier

            m = self.repo.get_membership(old.user_id)
            if m is not None and m.tier in (Tier.coach, Tier.included):
                m.tier = Tier.trial
                m.trial_ends_at = m.trial_ends_at or now
                m.updated_at = now
                self.repo.save_membership(m)
            if old.adults_only_since:
                account.adults_only_since = old.adults_only_since
                self.repo.save_account(account)
                self._keep_adults_only(account)
        if account.access is access.Access.active:
            m = access.start_membership(self.repo, get_settings(), account.user_id, now)
            if test_account and old is None:
                from app.models import Tier

                m.tier = Tier.included
                m.updated_at = now
                self.repo.save_membership(m)
        # The app's language at sign-up (its Accept-Language): someone told to wait can't
        # reach Settings, so without this their "you're in" email could only be English.
        user = self.repo.get_user_model(account.user_id)
        if not user.locale:
            user.locale = i18n.current()
            self.repo.save_user_model(user)
        # On the landing page's waiting list too: they are an account now, one list is
        # enough (an invite is used up here).
        was_invited = access.invited(self.repo, email)
        self.repo.delete_waitlist_entry(email)
        logger.info("%s account signed in (%s)", "returning" if old else "new", account.access.value)
        # Open sign-ups: in straight away, so the welcome comes now (someone let in
        # later gets "you're in"; someone invited already got their invitation).
        if old is None and not was_invited and not test_account \
                and account.access is access.Access.active:
            from app.coach import join_mail

            join_mail.send_open_welcome_soon(get_settings(), self.repo, account.user_id)
        return account

    def _keep_adults_only(self, account: Account) -> None:
        """Back after a delete: the adults-only hold comes back with them."""
        if not account.adults_only_since:
            return
        user = self.repo.get_user_model(account.user_id)
        user.safety_flags = {**user.safety_flags, "minor": account.adults_only_since}
        self.repo.save_user_model(user)

    def user_for(self, sub: str, claims: dict[str, Any] | None = None, token: str = "") -> str:
        """Our user for the provider identity `sub` (created on first sign-in). The email
        and name are read on the first sign-in and refreshed at most hourly."""
        claims = claims or {}
        subject = f"{self.issuer}|{sub}"
        # The person who set the server up: their sign-in opens the single-user data from
        # before sign-in, and makes them its first admin (app.roles). Otherwise an
        # account like any other: same rules, listed in Admin, can be deleted.
        setup = bool(self.owner_subject) and hmac.compare_digest(
            sub.encode(), self.owner_subject.encode())
        account = self.repo.get_account(subject)
        if account is None:
            # One at a time, so parallel first requests agree on one user.
            with self._accounts_lock:
                account = self.repo.get_account(subject) or (
                    self._setup_account(subject, claims, token) if setup
                    else self._new_account(subject, claims, token))
        if setup:
            roles.make_first_admin(self.repo, SINGLE_USER_ID)
        if account.blocked_at is not None:
            raise _blocked()
        if account.deleted_at is not None:
            if not self._signed_in_after(claims, account.deleted_at):
                # A token from before the delete, or a silent refresh of a session that
                # was open then (another device): the account stays deleted.
                raise _unauthorized()
            # Back after deleting the account: a fresh, empty start under the same user.
            account.deleted_at = None
            account.last_seen_at = utcnow()
            account.email = account.display_name = None
            if token:
                self._refresh_profile(account, claims, token)
            self.repo.save_account(account)
            self._keep_adults_only(account)
        elif (utcnow() - account.last_seen_at).total_seconds() > 3600:
            account.last_seen_at = utcnow()
            if token:
                self._refresh_profile(account, claims or {}, token)
            self.repo.save_account(account)
        return account.user_id

    def verify(self, request: Request, authorization: str | None = None) -> str:
        if not authorization:
            raise _unauthorized("Missing Authorization header")
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise _unauthorized("Invalid Authorization header: expected Bearer scheme")
        token = token.strip()
        if self.ops_token and hmac.compare_digest(
            token.encode("utf-8", "surrogatepass"), self.ops_token.encode()
        ):
            where = f" {request.method} {request.url.path}" if request is not None else ""
            logger.info("operator token used%s", where)
            roles.make_first_admin(self.repo, SINGLE_USER_ID)
            return SINGLE_USER_ID
        claims = self.claims(token)
        return self.user_for(str(claims["sub"]), claims, token)
