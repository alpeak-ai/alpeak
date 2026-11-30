"""A throwaway member for the owner to try the app as someone new (no sign-in needed).

On a PR preview (shared-token mode, where whoever opens it is the owner) the web app
asks for one at start (`GET /auth/config` says `new_member`): `start` makes an account
with no sign-in at the provider (subject "test|<id>"), active, on a fresh trial. The
browser then sends `X-Test-Member: <user id>` with every call and the API serves it as
that member: consent, setup, first plan, allowance and every member rule, exactly as a
new person meets them. "Start over" ends it, and the next load starts another.

Never on a production server: there the routes answer 404 and the header is refused.
Elsewhere:

* only a request the owner signed (`is_owner` after the normal sign-in check) may act as
  a test member, and only as an account `start` made: never as a real member;
* a test member lasts `LIFETIME` (a preview: `PREVIEW_LIFETIME`, the preview itself is
  deleted with its PR). Stopping, deleting it from its own Settings, starting
  more than `MAX_LIVE` (the oldest goes), or the scheduler's sweep (`sweep`) erase it like an account delete
  (app.coach.my_data.delete_account);
* it takes no place in the day's cap on new members, and Admin's member list leaves it
  out. What it spent on the coach stays in the month's spend: that money was spent.

A header for anything else (ended, expired, not a test member, or sent by someone who
isn't the owner) is refused with 403 `test_member_ended`, so the web app drops it.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request
from starlette.status import HTTP_403_FORBIDDEN

from app.models import Access, Account, new_id, utcnow
from app.tenancy import is_owner

logger = logging.getLogger("ai-gym-coach.test_member")

HEADER = "X-Test-Member"
SUBJECT_PREFIX = "test|"
LIFETIME = timedelta(hours=24)
PREVIEW_LIFETIME = timedelta(days=30)
# Live test members kept at once: each tab, device or tester has its own, and starting
# one more erases only the oldest beyond this (one at a time made two tabs erase each
# other's member in turn, so every call was refused).
MAX_LIVE = 5
ENDED = "test_member_ended"


def allowed(settings) -> bool:
    """PR previews, dev and tests: never production (`Settings.is_production`)."""
    return not settings.is_production


def check_allowed(settings) -> None:
    if not allowed(settings):
        raise HTTPException(status_code=404, detail="Not Found")


def is_test_account(account: Account) -> bool:
    return account.subject.startswith(SUBJECT_PREFIX)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def lifetime() -> timedelta:
    from app.config import get_settings

    return PREVIEW_LIFETIME if get_settings().env == "preview" else LIFETIME


def ends_at(account: Account) -> datetime:
    return _aware(account.created_at) + lifetime()


def _live(repo, now: datetime) -> list[Account]:
    return [a for a in repo.list_accounts()
            if is_test_account(a) and a.deleted_at is None and ends_at(a) > now]


def find(repo, user_id: str, now: datetime | None = None) -> Account | None:
    """The live test member `user_id`, or None."""
    now = now or datetime.now(UTC)
    return next((a for a in _live(repo, now) if a.user_id == user_id), None)


def is_test_member(repo, user_id: str) -> bool:
    return any(is_test_account(a) for a in repo.accounts_for_user(user_id))


def start(c, now: datetime | None = None) -> Account:
    """A new, empty test member. Others stay (another tab or tester may be using one);
    only the oldest beyond `MAX_LIVE` are erased."""
    from app.coach import access

    now = now or datetime.now(UTC)
    others = [a for a in c.repo.list_accounts() if is_test_account(a) and a.deleted_at is None]
    for old in others[:max(0, len(others) - (MAX_LIVE - 1))]:
        end(c, old.user_id)
    account = c.repo.add_account(Account(
        subject=f"{SUBJECT_PREFIX}{new_id()}", user_id=new_id(), created_at=now,
        last_seen_at=now, display_name="Test member", access=Access.active,
        # Left unset so it doesn't use up a place in the day's cap on new members.
        activated_at=None,
    ))
    access.start_membership(c.repo, c.settings, account.user_id, now)
    logger.info("test member started")
    return account


def end(c, user_id: str) -> bool:
    """Erase test member `user_id` and everything it made. False if it isn't one."""
    from app.coach import my_data

    if is_owner(user_id) or not is_test_member(c.repo, user_id):
        return False
    if any(a.deleted_at is None for a in c.repo.accounts_for_user(user_id)):
        my_data.delete_account(c, user_id)
        logger.info("test member ended")
    return True


def sweep(c, now: datetime | None = None) -> int:
    """Erase test members past their lifetime. Returns how many."""
    now = now or datetime.now(UTC)
    old = {a.user_id for a in c.repo.list_accounts()
           if is_test_account(a) and a.deleted_at is None and ends_at(a) <= now}
    for user_id in old:
        end(c, user_id)
    return len(old)


def acting_user(repo, request: Request | None, user_id: str) -> str:
    """The user this request is for: the test member its header names, when the owner
    signed it; else `user_id`."""
    wanted = request.headers.get(HEADER) if request is not None else None
    if not wanted:
        return user_id
    from app.config import get_settings

    ok = is_owner(user_id) and allowed(get_settings())
    account = find(repo, wanted.strip()) if ok else None
    if account is None:
        raise HTTPException(status_code=HTTP_403_FORBIDDEN, detail={"reason": ENDED})
    if (utcnow() - _aware(account.last_seen_at)).total_seconds() > 3600:
        account.last_seen_at = utcnow()
        repo.save_account(account)
    return account.user_id
