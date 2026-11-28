"""A production server says at start which permissive settings it runs with (fourth
audit L3): the unofficial Garmin sign-in, and a static owner token."""

from __future__ import annotations

from app.auth import production_warnings
from app.config import Settings


def test_a_hosted_server_left_on_the_defaults_is_told_about_garmin():
    (line,) = production_warnings(Settings(garmin_unofficial_enabled=True, ops_token=""))
    assert "GARMIN_UNOFFICIAL_ENABLED" in line


def test_an_owner_token_on_a_public_server_is_called_out():
    lines = production_warnings(Settings(garmin_unofficial_enabled=False, ops_token="x" * 40))
    assert len(lines) == 1 and "OPS_TOKEN" in lines[0]


def test_nothing_to_say_when_both_are_off():
    assert production_warnings(Settings(garmin_unofficial_enabled=False, ops_token="")) == []
