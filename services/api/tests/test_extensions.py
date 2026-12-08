"""The hosted service's private add-ons load through app.extensions; a server without
them (every self-hosted one) runs as before."""

from __future__ import annotations

import sys
import types

import pytest

from app import extensions


@pytest.fixture(autouse=True)
def _fresh():
    extensions.hosted.cache_clear()
    yield
    extensions.hosted.cache_clear()


def test_without_the_hosted_package_nothing_is_added():
    if "app.hosted" in sys.modules or extensions.hosted() is not None:
        pytest.skip("this checkout carries the hosted add-ons")
    assert extensions.providers(object()) == []
    assert extensions.routers() == []
    assert extensions.public_routes() == set()


def test_a_hosted_package_adds_its_providers_routes_and_open_routes(monkeypatch):
    mod = types.ModuleType("app.hosted")
    mod.providers = lambda container: ["provider-for-" + container]
    mod.routers = ["router"]
    mod.PUBLIC_ROUTES = {("GET", "/hosted/open")}
    monkeypatch.setitem(sys.modules, "app.hosted", mod)
    assert extensions.providers("c") == ["provider-for-c"]
    assert extensions.routers() == ["router"]
    assert extensions.public_routes() == {("GET", "/hosted/open")}
