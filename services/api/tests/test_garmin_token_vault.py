"""Garmin tokens are encrypted at rest when GARMIN_TOKEN_KEY is set: what lands in the
database can't be used to reach the athlete's Garmin data."""

from __future__ import annotations

import json

import pytest
from cryptography.fernet import Fernet

from app.integrations.garmin import token_vault as vault

TOKENS = json.dumps({"access_token": "access-abc", "refresh_token": "refresh-secret-123"})


@pytest.fixture
def key() -> str:
    return Fernet.generate_key().decode()


def test_a_sealed_value_holds_no_token_and_opens_with_its_key(key):
    sealed = vault.seal(TOKENS, key)
    assert vault.is_sealed(sealed)
    assert "refresh-secret-123" not in sealed and "access-abc" not in sealed
    assert vault.unseal(sealed, key) == TOKENS


def test_a_plain_value_passes_through(key):
    assert vault.unseal(TOKENS, key) == TOKENS
    assert vault.unseal(TOKENS, "") == TOKENS


def test_wrong_or_missing_key_fails_with_the_setting_to_fix(key):
    sealed = vault.seal(TOKENS, key)
    with pytest.raises(vault.TokenVaultError, match="another GARMIN_TOKEN_KEY"):
        vault.unseal(sealed, Fernet.generate_key().decode())
    with pytest.raises(vault.TokenVaultError, match="GARMIN_TOKEN_KEY is not set"):
        vault.unseal(sealed, "")
    with pytest.raises(vault.TokenVaultError, match="not a valid Fernet key"):
        vault.unseal(sealed, "not-a-key")
