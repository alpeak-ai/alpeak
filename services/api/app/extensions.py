"""Optional add-ons that only the hosted Alpeak service has.

Some integrations come under a provider's terms that keep them out of a public repo, such
as the hosted service's Garmin connection. They live in a private package that the
hosted image adds as `app.hosted`. This module loads it when it is there. A
self-hosted server has no `app.hosted` and runs without those integrations.

`app.hosted` may provide:
- `providers(container)`: integration providers, added to `container.other_providers`;
- `routers`: API routers, mounted with the app's own;
- `PUBLIC_ROUTES`: the (method, path) pairs among them served without signing in;
- `features`: feature switches of its own (app.features.Feature), shown in Admin.
"""

from __future__ import annotations

import importlib
from functools import cache
from types import ModuleType
from typing import Any


@cache
def hosted() -> ModuleType | None:
    try:
        return importlib.import_module("app.hosted")
    except ModuleNotFoundError as exc:
        if exc.name != "app.hosted":
            raise  # the package is there but broken: fail loudly
        return None


def providers(container: Any) -> list[Any]:
    mod = hosted()
    return list(mod.providers(container)) if mod is not None and hasattr(mod, "providers") else []


def routers() -> list[Any]:
    mod = hosted()
    return list(getattr(mod, "routers", ())) if mod is not None else []


def public_routes() -> set[tuple[str, str]]:
    mod = hosted()
    return set(getattr(mod, "PUBLIC_ROUTES", ())) if mod is not None else set()


def features() -> list[Any]:
    mod = hosted()
    return list(getattr(mod, "features", ())) if mod is not None else []
