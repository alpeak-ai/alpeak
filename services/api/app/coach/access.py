"""Who may use the app: the join gate (docs/invites-plan.md).

Every sign-in maps to an account (app.auth_oidc), but only an **active** account is a
member. A new sign-in is active straight away only when the join mode is "anyone"
and today's cap on new members isn't used up; otherwise it **waits**: every API route
answers 403 `access_pending` (except signing in, and downloading or deleting the
account), the scheduler does nothing for it and no model is ever called, so a wave of
sign-ups costs nothing but a few rows. An admin lets people in from Admin.

The trial starts when the person is let in, not at their first sign-in. Someone who
deleted their account and came back keeps their old membership (no new trial).

"Anyone" mode has two caps against a surge (bots, or a sudden crowd): new members a day,
and members in total (`JoinConfig.max_members`). Past either, new sign-ins wait. People an
admin chose get in past both: "Let in" on a waiting account, or an invite sent to a
landing-page waiting-list address (their first sign-in with that address is let in).

Daily upkeep (the scheduler): in "anyone" mode the oldest waiting people are let in while
both caps leave room; anyone still waiting after `WAITING_DAYS` is removed like an account
delete (their sign-in at the provider too). Everyone let in gets a "you're in" email
(app.coach.join_mail) when email is set up.

Users without any account row (token and local modes, older tests) are active.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from app import clock
from app.config import Settings
from app.data.repository import Repository
from app.models import Access, Account, JoinConfig, JoinMode, Membership

logger = logging.getLogger("alpeak.access")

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


def latest_sign_in(repo: Repository, user_id: str) -> Account | None:
    """The sign-in this person uses now. One person can have several: a server that moves
    to another sign-in provider keeps the old one's row, with the email it had then."""
    return max(_live(repo, user_id), key=lambda a: _aware(a.last_seen_at), default=None)


def is_active(repo: Repository, user_id: str) -> bool:
    """May this user use the app? (Blocking is separate: app.auth_oidc.)"""
    accounts = repo.accounts_for_user(user_id)
    if not accounts:
        return True
    return any(a.access is Access.active for a in accounts if a.deleted_at is None)


def is_paused(repo: Repository, user_id: str) -> bool:
    """An admin paused this person in Admin: nothing runs for them, in the foreground
    or the background."""
    return any(a.blocked_at is not None for a in _live(repo, user_id))


def _today(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def let_in_today(repo: Repository, now: datetime) -> int:
    start = _today(now)
    users = {a.user_id for a in repo.list_accounts()
             if a.activated_at is not None and _aware(a.activated_at) >= start}
    return len(users)


def member_count(repo: Repository) -> int:
    """People let in so far (live accounts; preview test members left out)."""
    from app.coach import test_member

    return len({a.user_id for a in repo.list_accounts()
                if a.deleted_at is None and a.access is Access.active
                and not test_member.is_test_account(a)})


def has_room(repo: Repository, now: datetime, cfg: JoinConfig | None = None) -> bool:
    """Whether "anyone" mode may let one more person in now (both caps)."""
    cfg = cfg or join_config(repo)
    if cfg.mode is not JoinMode.anyone:
        return False
    if let_in_today(repo, now) >= cfg.daily_new_members:
        return False
    return cfg.max_members == 0 or member_count(repo) < cfg.max_members


def invited(repo: Repository, email: str | None) -> bool:
    """An admin invited this address from the waiting list."""
    if not email:
        return False
    email = email.strip().lower()
    return any(e.email == email and e.invited_at is not None for e in repo.list_waitlist())


def initial_access(repo: Repository, now: datetime | None = None,
                   email: str | None = None) -> Access:
    """A brand-new sign-in: active when an admin invited its (verified) address, or in
    "anyone" mode while both caps leave room; else waiting. Called with the provider's
    account lock held, so parallel sign-ins count right."""
    now = now or clock.now()
    if invited(repo, email) or has_room(repo, now):
        return Access.active
    return Access.waiting


def start_membership(repo: Repository, settings: Settings, user_id: str,
                     now: datetime | None = None) -> Membership:
    """The trial clock starts here, on activation. A returning person keeps theirs."""
    from app.coach import allowance

    now = now or clock.now()
    m = repo.get_membership(user_id)
    if m is not None:
        return m
    return repo.save_membership(allowance.first_membership(repo, settings, user_id, now))


def activate(repo: Repository, settings: Settings, user_id: str,
             now: datetime | None = None) -> bool:
    """Let `user_id` in (every live sign-in of theirs), start their trial and tell them
    by email. False when there is no such waiting or active account."""
    from app.coach import join_mail

    now = now or clock.now()
    accounts = _live(repo, user_id)
    if not accounts:
        return False
    was_waiting = False
    for a in accounts:
        if a.access is not Access.active:
            a.access = Access.active
            a.activated_at = now
            repo.save_account(a)
            was_waiting = True
    start_membership(repo, settings, user_id, now)
    logger.info("an account was let in")
    if was_waiting:
        join_mail.send_welcome(settings, repo, user_id)
    return True


def waiting_users(repo: Repository) -> list[Account]:
    """One live waiting account per user, oldest first."""
    seen: set[str] = set()
    out = []
    for a in repo.list_accounts():
        if a.deleted_at is None and a.access is Access.waiting and a.user_id not in seen:
            seen.add(a.user_id)
            out.append(a)
    return [a for a in out if not is_active(repo, a.user_id)]


def daily_upkeep(c, now: datetime | None = None) -> tuple[int, int]:
    """Let waiting people in while "anyone" mode's cap allows; remove those who waited
    longer than WAITING_DAYS. Returns (let in, removed)."""
    from app.coach import my_data

    now = now or clock.now()
    repo = c.repo
    cfg = join_config(repo)
    let_in = removed = 0
    for a in waiting_users(repo):
        if has_room(repo, now, cfg):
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
