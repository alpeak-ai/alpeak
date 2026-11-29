"""In-app Garmin sign-in (DESIGN.md §9): the athlete connects Garmin from the
Integrations page instead of the server `.env`.

The server relays the login once: email + password go to Garmin, never to disk. When
Garmin asks for a verification code, the half-finished login state is held in process
memory for a few minutes until the athlete types the code. On success only Garmin's
OAuth tokens are written to the tokenstore (owner-only file, encrypted when
GARMIN_TOKEN_KEY is set, see token_vault.py); the library refreshes them from then on, so the password is not needed
again until Garmin revokes the tokens.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app import i18n

PENDING_CODE_TTL_SECONDS = 600

SignInOutcome = Literal["connected", "needs_code"]


class SignInError(Exception):
    """A sign-in that did not work, with a reason the athlete can act on."""


@dataclass
class _Pending:
    state: Any
    created: float


_pending: dict[str, _Pending] = {}
_lock = threading.Lock()


def token_file(tokenstore: str) -> Path:
    """The token file garminconnect reads/writes for a tokenstore setting (a directory or
    a `.json` path) — mirrored here so status checks don't need the library installed."""
    p = Path(tokenstore).expanduser()
    if p.is_dir() or p.suffix.casefold() != ".json":
        return p / "garmin_tokens.json"
    return p


def has_tokens(tokenstore: str) -> bool:
    return bool(tokenstore) and token_file(tokenstore).is_file()


def forget_tokens(tokenstore: str) -> None:
    if tokenstore:
        token_file(tokenstore).unlink(missing_ok=True)


def has_pending_code(user_id: str) -> bool:
    with _lock:
        p = _pending.get(user_id)
        return p is not None and time.monotonic() - p.created < PENDING_CODE_TTL_SECONDS


def clear_pending(user_id: str) -> None:
    with _lock:
        _pending.pop(user_id, None)


def _library():
    try:
        from garminconnect import Garmin
    except ImportError as exc:
        raise SignInError(i18n._("Garmin sign-in isn't available on this server yet.")) from exc
    return Garmin


def start(user_id: str, email: str, password: str, tokenstore: str) -> SignInOutcome:
    """Log in with email + password. Returns "needs_code" when Garmin sends a
    verification code (finish with `finish`), else writes the tokens and returns
    "connected"."""
    if not email.strip() or not password:
        raise SignInError(i18n._("Enter your Garmin email and password."))
    garmin_cls = _library()
    client = garmin_cls(email=email.strip(), password=password, return_on_mfa=True)
    _protect(client)
    try:
        status, state = client.login()
    except Exception as exc:
        raise SignInError(_reason(exc)) from exc
    if status == "needs_mfa":
        with _lock:
            _pending[user_id] = _Pending(state=state, created=time.monotonic())
        return "needs_code"
    _save(client, tokenstore)
    clear_pending(user_id)
    return "connected"


def finish(user_id: str, code: str, tokenstore: str) -> None:
    """Complete a login that is waiting for Garmin's verification code."""
    with _lock:
        pending = _pending.get(user_id)
    if pending is None or time.monotonic() - pending.created >= PENDING_CODE_TTL_SECONDS:
        clear_pending(user_id)
        raise SignInError(i18n._("That code request expired. Sign in again."))
    if not code.strip():
        raise SignInError(i18n._("Enter the code Garmin sent you."))
    garmin_cls = _library()
    client = garmin_cls(return_on_mfa=True)
    _protect(client)
    try:
        client.resume_login(pending.state, code.strip())
    except Exception as exc:
        raise SignInError(_reason(exc, code_step=True)) from exc
    _save(client, tokenstore)
    clear_pending(user_id)


def _protect(client: Any) -> None:
    """Encrypt the tokens at rest when GARMIN_TOKEN_KEY is set (token_vault.py)."""
    from .token_vault import protect

    protect(client.client)


def _save(client: Any, tokenstore: str) -> None:
    from .uploader import reset_login

    client.client.dump(tokenstore)
    reset_login()  # the next push/pull loads the fresh tokens


def _reason(exc: Exception, *, code_step: bool = False) -> str:
    low = str(exc).lower()
    if "429" in low or "too many" in low:
        return i18n._("Garmin is limiting sign-ins right now. Wait a few minutes and try again.")
    if code_step and ("mfa" in low or "code" in low or "401" in low or "invalid" in low):
        return i18n._("That code didn't work. Check it and try again.")
    if "401" in low or "403" in low or "credentials" in low or "password" in low or "authentication" in low:
        return i18n._("Garmin didn't accept that email and password.")
    return i18n._("Couldn't reach Garmin to sign in. Try again in a moment.")
