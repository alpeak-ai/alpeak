"""Garmin OAuth tokens are encrypted at rest when GARMIN_TOKEN_KEY is set (security review
M15): what lands on the API volume can't be used to reach the athlete's Garmin account."""

from __future__ import annotations

import json
import os
import stat

import pytest
from cryptography.fernet import Fernet

from app.integrations.garmin import token_vault as vault
from app.integrations.garmin.sign_in import has_tokens, token_file

TOKENS = json.dumps(
    {"di_token": "access-abc", "di_refresh_token": "refresh-secret-123", "di_client_id": "cid"}
)


@pytest.fixture
def key() -> str:
    return Fernet.generate_key().decode()


def test_sealed_file_holds_no_token_and_is_owner_only(tmp_path, key):
    store = str(tmp_path / "garminconnect")
    path = vault.write_tokens(store, TOKENS, key)
    raw = path.read_text()
    assert vault.is_sealed(raw)
    assert "refresh-secret-123" not in raw and "access-abc" not in raw
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert has_tokens(store)  # the status check still sees a connected Garmin
    assert vault.read_tokens(store, key) == TOKENS


def test_plain_file_is_migrated_on_first_read(tmp_path, key):
    store = str(tmp_path / "garminconnect")
    vault.write_tokens(store, TOKENS, "")  # left by a version without the key
    assert token_file(store).read_text() == TOKENS
    assert vault.read_tokens(store, key) == TOKENS
    assert vault.is_sealed(token_file(store).read_text())


def test_without_a_key_tokens_stay_plain(tmp_path):
    store = str(tmp_path / "garminconnect")
    vault.write_tokens(store, TOKENS, "")
    assert vault.read_tokens(store, "") == TOKENS
    assert token_file(store).read_text() == TOKENS


def test_wrong_or_missing_key_fails_with_the_setting_to_fix(tmp_path, key):
    store = str(tmp_path / "garminconnect")
    vault.write_tokens(store, TOKENS, key)
    with pytest.raises(vault.TokenVaultError, match="another GARMIN_TOKEN_KEY"):
        vault.read_tokens(store, Fernet.generate_key().decode())
    with pytest.raises(vault.TokenVaultError, match="GARMIN_TOKEN_KEY is not set"):
        vault.read_tokens(store, "")
    with pytest.raises(vault.TokenVaultError, match="not a valid Fernet key"):
        vault.read_tokens(store, "not-a-key")


def test_symlinked_tokenstore_is_refused(tmp_path, key):
    real = tmp_path / "elsewhere"
    real.mkdir()
    link = tmp_path / "garminconnect"
    os.symlink(real, link)
    with pytest.raises(vault.TokenVaultError, match="symlink"):
        vault.write_tokens(str(link), TOKENS, key)


def test_the_real_garmin_client_saves_and_restores_through_the_vault(tmp_path, key):
    client_mod = pytest.importorskip("garminconnect.client")
    store = str(tmp_path / "garminconnect")

    saver = vault.protect(client_mod.Client(), key)
    saver.loads(TOKENS)
    saver.dump(store)  # what login and every token refresh call
    assert "refresh-secret-123" not in token_file(store).read_text()

    loader = vault.protect(client_mod.Client(), key)
    loader.load(store)  # what Garmin.login(tokenstore=...) calls
    assert loader.di_refresh_token == "refresh-secret-123"
    assert loader.di_token == "access-abc"
    assert loader._tokenstore_path == store
