"""When a person last used the app themselves (fair pricing, docs: payments plan).

"Using Alpeak" means opening the app, logging a workout or talking to the coach. A watch
or fitness app syncing in the background doesn't count, so a month away really is a month
away. Every signed-in request from the person moves the clock (`touch`), except the calls
the phone app makes on its own to hand over health data (`BACKGROUND_PATHS`). The
scheduler's own work never goes through a request, so it never counts.

A month without use (`IDLE_DAYS`) makes a person **idle**: background syncing stops for
them (app.scheduler), and nothing is pulled until they come back. Their first request after
that moves the clock again and the next daily pull picks up as usual. A monthly
membership pauses on the same clock, and starts again on that first request
(app.billing.fair).

The clock is written at most once an hour per person (`_WRITE_EVERY`), so it adds no
write to most requests. Included (app.coach.allowance) is never idle. Someone with no clock yet (from before it
existed) counts from their sign-in's last visit, else from when they were let in, else not
idle: nobody is cut off by the release that adds the clock.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.data.repository import Repository
from app.models import LastUse
from app.tenancy import runs_own_server

IDLE_DAYS = 30
_WRITE_EVERY = timedelta(hours=1)

# Requests a client can make without the person in front of it: the phone app handing
# over what Apple Health / Health Connect recorded, and the sync it starts after.
# (Prefix match; "/integrations/<provider>/upload" is matched by its ending.)
BACKGROUND_PATHS = ("/sync/",)
BACKGROUND_SUFFIXES = ("/upload",)


def counts_as_use(path: str) -> bool:
    """Does a request to `path` mean the person used the app?"""
    if any(path.startswith(p) for p in BACKGROUND_PATHS):
        return False
    return not (path.startswith("/integrations/") and path.endswith(BACKGROUND_SUFFIXES))


def touch(repo: Repository, user_id: str, path: str, now: datetime | None = None) -> bool:
    """Record a request from the person (at most one write an hour). True when it is
    their first after a month or more away (app.billing.fair resumes their membership)."""
    if not counts_as_use(path):
        return False
    now = now or datetime.now(UTC)
    last = repo.get_last_use(user_id)
    if last is not None and now - _aware(last.at) < _WRITE_EVERY:
        return False
    repo.save_last_use(LastUse(user_id=user_id, at=now))
    return last is not None and now - _aware(last.at) >= timedelta(days=IDLE_DAYS)


def last_used(repo: Repository, user_id: str) -> datetime | None:
    """When the person last used the app; None when there is nothing to go on."""
    last = repo.get_last_use(user_id)
    if last is not None:
        return _aware(last.at)
    live = [a for a in repo.accounts_for_user(user_id) if a.deleted_at is None]
    seen = [_aware(a.last_seen_at) for a in live]
    seen += [_aware(a.activated_at) for a in live if a.activated_at is not None]
    return max(seen) if seen else None


def is_idle(repo: Repository, user_id: str, now: datetime | None = None) -> bool:
    """A month or more since the person last used the app."""
    from app.coach import allowance

    if runs_own_server(user_id) or allowance.is_included(repo, user_id):
        return False
    last = last_used(repo, user_id)
    if last is None:
        return False
    now = now or datetime.now(UTC)
    return now - last >= timedelta(days=IDLE_DAYS)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
