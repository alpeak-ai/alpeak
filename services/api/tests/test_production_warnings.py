"""A production server says at start which permissive settings it runs with (fourth
audit L3): a static owner token."""

from __future__ import annotations

from app.auth import production_warnings
from app.config import Settings


def test_an_owner_token_on_a_public_server_is_called_out():
    lines = production_warnings(Settings(ops_token="x" * 40))
    assert len(lines) == 1 and "OPS_TOKEN" in lines[0]


def test_nothing_to_say_when_it_is_off():
    assert production_warnings(Settings(ops_token="")) == []
