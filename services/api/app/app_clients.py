"""Which app each person runs, as their app says on every request (Admin > Versions).

The web app sends `X-Alpeak-Client` with every API call (src/api.ts):

    platform=android; app=2.4.0; bundle=2.4.1; shell=0123456789abcdef; watch=1.19.0

`platform` is web, ios or android; `app` the store app's own version (phone app only);
`bundle` the screens it runs, which a live update can make newer than the store app;
`shell` the phone app's native parts (scripts/native-inputs.mjs), which decide whether a
live update fits it; `watch` the watch app that follows it, once one has spoken to it. Old
apps send nothing and are simply not counted.

One record per person and kind of device, written when something changed or once a day at
most (`_WRITE_EVERY`), so most requests add no write. Deleted with the account.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from app import clock
from app.data.repository import Repository
from app.models import AppClient

HEADER = "X-Alpeak-Client"
PLATFORMS = ("web", "ios", "android")
_WRITE_EVERY = timedelta(days=1)
_VERSION = re.compile(r"^\d{1,4}(\.\d{1,4}){0,3}$")
_SHELL = re.compile(r"^[0-9a-f]{6,64}$")


def parse(value: str | None) -> dict[str, str] | None:
    """The header's fields, or None when it is missing or not well formed."""
    if not value or len(value) > 200:
        return None
    fields: dict[str, str] = {}
    for part in value.split(";"):
        key, sep, val = part.strip().partition("=")
        if sep:
            fields[key.strip()] = val.strip()
    if fields.get("platform") not in PLATFORMS or not _VERSION.match(fields.get("bundle", "")):
        return None
    if fields["platform"] == "web":
        return {"platform": "web", "bundle": fields["bundle"]}
    if not _VERSION.match(fields.get("app", "")):
        return None
    out = {"platform": fields["platform"], "bundle": fields["bundle"], "app": fields["app"]}
    if _SHELL.match(fields.get("shell", "")):
        out["shell"] = fields["shell"]
    if _VERSION.match(fields.get("watch", "")):
        out["watch"] = fields["watch"]
    return out


def seen(repo: Repository, user_id: str, header: str | None,
         now: datetime | None = None) -> None:
    """Record the app behind a signed-in request (at most one write a day per device kind,
    unless the app changed)."""
    fields = parse(header)
    if fields is None:
        return
    now = now or clock.now()
    client = AppClient(user_id=user_id, platform=fields["platform"],
                       app_version=fields.get("app"), bundle_version=fields["bundle"],
                       shell=fields.get("shell"), watch_version=fields.get("watch"), seen_at=now)
    last = repo.get_app_client(user_id, client.platform)
    if last is not None and _same(last, client) and now - _aware(last.seen_at) < _WRITE_EVERY:
        return
    repo.save_app_client(client)


def _same(a: AppClient, b: AppClient) -> bool:
    return a.model_dump(exclude={"seen_at"}) == b.model_dump(exclude={"seen_at"})


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
