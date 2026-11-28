"""Who may use the app: the join gate (security re-audit M1, docs/invites-plan.md).

Every sign-in maps to an account (app.auth_oidc), but only an **active** account is a
member. A new sign-in is active straight away only when the owner's join mode is "anyone"
and today's cap on new members isn't used up; otherwise it **waits**: every API route
answers 403 `access_pending` (except signing in, and downloading or deleting the
account), the scheduler does nothing for it and no model is ever called, so a wave of
sign-ups costs nothing but a few rows. The owner lets people in from Admin.

The trial starts when the person is let in, not at their first sign-in. Someone who
deleted their account and came back keeps their old membership (no new trial).

Daily upkeep (the scheduler): in "anyone" mode the oldest waiting people are let in up to
the day's cap; anyone still waiting after `WAITING_DAYS` is removed like an account
delete (their sign-in at the provider too).

Users without any account row (the owner, token and local modes, older tests) are active.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.data.repository import Repository
from app.models import Access, Account, JoinConfig, JoinMode, Membership, Tier
from app.tenancy import is_owner

logger = logging.getLogger("ai-gym-coach.access")

PENDING = "access_pending"
WAITING_DAYS = 30

# Reachable while waiting (exact paths, or prefixes ending in "/"): signing in, and
# deleting or downloading what little is stored.
OPEN_PATHS = ("/auth/", "/me", "/me/export")


def is_open(path: str) -> bool:
    return any(path == p or (p.endswith("/") and path.startswith(p)) for p in OPEN_PATHS)


def join_config(repo: Repository) -> JoinConfig:
    return repo.get_join_config() or JoinConfig()


def _live(repo: Repository, user_id: str) -> list[Account]:
    return [a for a in repo.accounts_for_user(user_id) if a.deleted_at is None]


def is_active(repo: Repository, user_id: str) -> bool:
    """May this user use the app? (Blocking is separate: app.auth_oidc.)"""
    if is_owner(user_id):
        return True
    accounts = repo.accounts_for_user(user_id)
    if not accounts:
        return True
    return any(a.access is Access.active for a in accounts if a.deleted_at is None)


def is_paused(repo: Repository, user_id: str) -> bool:
    """The owner paused this person in Admin: nothing runs for them, in the foreground
    or the background (third audit L2)."""
    if is_owner(user_id):
        return False
    return any(a.blocked_at is not None for a in _live(repo, user_id))


def _today(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def _let_in_today(repo: Repository, now: datetime) -> int:
    start = _today(now)
    users = {a.user_id for a in repo.list_accounts()
             if a.activated_at is not None and _aware(a.activated_at) >= start
             and not is_owner(a.user_id)}
    return len(users)


def initial_access(repo: Repository, now: datetime | None = None) -> Access:
    """A brand-new sign-in: active in "anyone" mode while today's cap lasts, else waiting.
    Called with the provider's account lock held, so parallel sign-ins count right."""
    now = now or datetime.now(UTC)
    cfg = join_config(repo)
    if cfg.mode is JoinMode.anyone and _let_in_today(repo, now) < cfg.daily_new_members:
        return Access.active
    return Access.waiting


def start_membership(repo: Repository, settings: Settings, user_id: str,
                     now: datetime | None = None) -> Membership:
    """The trial clock starts here, on activation. A returning person keeps theirs."""
    from app.coach import allowance

    now = now or datetime.now(UTC)
    m = repo.get_membership(user_id)
    if m is not None:
        return m
    return repo.save_membership(Membership(
        user_id=user_id, tier=Tier.trial,
        trial_ends_at=now + timedelta(days=allowance.config(repo, settings).trial_days),
        updated_at=now,
    ))


def activate(repo: Repository, settings: Settings, user_id: str,
             now: datetime | None = None) -> bool:
    """Let `user_id` in (every live sign-in of theirs) and start their trial. False when
    there is no such waiting or active account."""
    now = now or datetime.now(UTC)
    accounts = _live(repo, user_id)
    if not accounts:
        return False
    for a in accounts:
        if a.access is not Access.active:
            a.access = Access.active
            a.activated_at = now
            repo.save_account(a)
    start_membership(repo, settings, user_id, now)
    logger.info("an account was let in")
    return True


def waiting_users(repo: Repository) -> list[Account]:
    """One live waiting account per user, oldest first."""
    seen: set[str] = set()
    out = []
    for a in repo.list_accounts():
        if (a.deleted_at is None and a.access is Access.waiting and a.user_id not in seen
                and not is_owner(a.user_id)):
            seen.add(a.user_id)
            out.append(a)
    return [a for a in out if not is_active(repo, a.user_id)]


def daily_upkeep(c, now: datetime | None = None) -> tuple[int, int]:
    """Let waiting people in while "anyone" mode's cap allows; remove those who waited
    longer than WAITING_DAYS. Returns (let in, removed)."""
    from app.coach import my_data

    now = now or datetime.now(UTC)
    repo = c.repo
    cfg = join_config(repo)
    let_in = removed = 0
    for a in waiting_users(repo):
        if cfg.mode is JoinMode.anyone and _let_in_today(repo, now) < cfg.daily_new_members:
            activate(repo, c.settings, a.user_id, now)
            let_in += 1
        elif now - _aware(a.created_at) > timedelta(days=WAITING_DAYS):
            my_data.delete_account(c, a.user_id)
            removed += 1
    if let_in or removed:
        logger.info("join upkeep: %d let in, %d waiting too long removed", let_in, removed)
    return let_in, removed


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
