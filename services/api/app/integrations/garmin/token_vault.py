"""Garmin OAuth tokens encrypted at rest (security review M15).

garminconnect keeps its tokens (including the long-lived refresh token, which grants
lasting access to the athlete's Garmin account) in a plain JSON file on the API volume.
Anyone holding a copy of that volume (a backup, a snapshot, a stolen disk) could use it.

With `GARMIN_TOKEN_KEY` set, the token file holds a Fernet token instead (AES-128-CBC +
HMAC-SHA256, from `cryptography`, already installed through `pyjwt[crypto]`). The library
still does all the Garmin work: `protect()` swaps only the client's `dump` / `load`, the two
calls that touch the file, so every place that loads or refreshes tokens goes through here.

- A plain file left by an earlier version is read once and written back sealed, so turning
  the key on needs no new Garmin sign-in.
- Without a key, files are written plain as before (local dev, tests).
- A sealed file with a missing or wrong key fails loudly: the library then falls back to a
  credential login, and the message says which setting to fix.

Writes are atomic and owner-only (0600 file in a 0700 directory, no symlinks), like the
library's own `dump`.
"""

from __future__ import annotations

import contextlib
import logging
import os
import secrets
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.config import NON_PRODUCTION_ENVS

from .sign_in import token_file

logger = logging.getLogger(__name__)

SEALED_PREFIX = "alpeak-sealed:v1:"


class TokenVaultError(Exception):
    """The token file can't be opened with the configured key."""


def _fernet(key: str) -> Fernet:
    try:
        return Fernet(key.strip().encode())
    except (ValueError, TypeError) as exc:
        raise TokenVaultError(
            "GARMIN_TOKEN_KEY is not a valid Fernet key (32 url-safe base64 bytes)."
        ) from exc


def configured_key() -> str:
    """The key from Settings (GARMIN_TOKEN_KEY), empty when unset."""
    from app.config import get_settings

    return get_settings().garmin_token_key or ""


def is_sealed(text: str) -> bool:
    return text.startswith(SEALED_PREFIX)


def seal(plaintext: str, key: str) -> str:
    return SEALED_PREFIX + _fernet(key).encrypt(plaintext.encode()).decode()


def unseal(text: str, key: str) -> str:
    """The token JSON from a file's contents; plain JSON passes through unchanged."""
    if not is_sealed(text):
        return text
    if not key:
        raise TokenVaultError(
            "The Garmin tokens are encrypted but GARMIN_TOKEN_KEY is not set on this server."
        )
    try:
        return _fernet(key).decrypt(text[len(SEALED_PREFIX):].encode()).decode()
    except InvalidToken as exc:
        raise TokenVaultError(
            "The Garmin tokens were encrypted with another GARMIN_TOKEN_KEY."
        ) from exc


def _reject_symlinks(p: Path) -> None:
    for part in (p, *p.parents):
        if part.is_symlink():
            raise TokenVaultError(f"Refusing a symlinked tokenstore path: {part}")


def write_tokens(tokenstore: str, payload: str, key: str) -> Path:
    """Write the token JSON (sealed when `key` is set) atomically, owner-only."""
    p = token_file(tokenstore)
    _reject_symlinks(p)
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        p.parent.chmod(0o700)
    body = seal(payload, key) if key else payload
    if not key and os.environ.get("APP_ENV", "production").strip().lower() not in (
            NON_PRODUCTION_ENVS):
        logger.warning("Garmin tokens stored unencrypted: set GARMIN_TOKEN_KEY")
    tmp = p.with_name(f".{p.name}.{secrets.token_hex(8)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(tmp, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        tmp.replace(p)
    except Exception:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    return p


def read_tokens(tokenstore: str, key: str) -> str:
    """The token JSON from the file. A plain file is re-written sealed when a key is set."""
    p = token_file(tokenstore)
    _reject_symlinks(p)
    fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, encoding="utf-8") as fh:
        text = fh.read()
    payload = unseal(text, key)
    if key and not is_sealed(text):
        write_tokens(tokenstore, payload, key)
        logger.info("Garmin tokens encrypted at rest (migrated a plain token file)")
    return payload


def protect(client: Any, key: str | None = None) -> Any:
    """Route a garminconnect `Client`'s token file I/O through the vault.

    `client` is the library's low-level client (`Garmin(...).client`): it exposes `dumps()`
    / `loads()` for the token JSON and calls its own `dump(path)` / `load(path)` whenever
    it saves (login, refresh) or restores tokens. Returns the client.
    """
    use_key = configured_key() if key is None else key

    def dump(path: str) -> None:
        with client._token_lock:
            payload = client.dumps()
        write_tokens(path, payload, use_key)

    def load(path: str) -> None:
        client._tokenstore_path = path
        client.loads(read_tokens(path, use_key))

    client.dump = dump
    client.load = load
    return client
