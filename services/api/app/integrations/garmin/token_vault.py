"""Garmin tokens encrypted at rest.

Each member's Garmin tokens (the official program) include a long-lived refresh token, which grants
lasting access to their Garmin data. Anyone holding a copy of the database (a backup, a
snapshot, a stolen disk) could use it, so with `GARMIN_TOKEN_KEY` set they are stored as a
Fernet token (AES-128-CBC + HMAC-SHA256, from `cryptography`, already installed through
`pyjwt[crypto]`).

- Without a key, tokens are stored plain (local dev, tests).
- A sealed value with a missing or wrong key fails loudly, and the message says which
  setting to fix.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

SEALED_PREFIX = "alpeak-sealed:v1:"


class TokenVaultError(Exception):
    """The tokens can't be opened with the configured key."""


def _fernet(key: str) -> Fernet:
    try:
        return Fernet(key.strip().encode())
    except (ValueError, TypeError) as exc:
        raise TokenVaultError(
            "GARMIN_TOKEN_KEY is not a valid Fernet key (32 url-safe base64 bytes)."
        ) from exc


def is_sealed(text: str) -> bool:
    return text.startswith(SEALED_PREFIX)


def seal(plaintext: str, key: str) -> str:
    return SEALED_PREFIX + _fernet(key).encrypt(plaintext.encode()).decode()


def unseal(text: str, key: str) -> str:
    """The token JSON from a stored value; plain JSON passes through unchanged."""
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
