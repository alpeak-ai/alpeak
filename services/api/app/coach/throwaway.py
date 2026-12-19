"""Throwaway test accounts an admin makes in Admin, with no server setting to change.

Each one is an address that signs in with its own fixed 6-digit code and gets no email,
because whoever uses it (an app store's reviewer, a tester, ourselves on a phone) can't
read that mailbox. Its first sign-in is let in at once, whatever the join mode, and starts
on the free trial like anyone new, so the membership screen shows and a store's reviewer
can buy. No welcome email goes to it.

Made with `make` (Admin > Test accounts), removed with `remove`, which also deletes the
account and its data when it has signed in. Stored in app_config "throwaway_accounts", the
code encrypted with the sign-in key (app.own_login), so admins can read it again to paste
into a store's form.

The older REVIEW_LOGIN_EMAIL / REVIEW_LOGIN_CODE settings still work (app.own_login).
"""

from __future__ import annotations

import re
import secrets
from urllib.parse import urlparse

from cryptography.fernet import InvalidToken

from app.config import Settings
from app.data.repository import Repository
from app.models import ThrowawayAccount, ThrowawayAccounts, utcnow

MAX_ACCOUNTS = 20
CODE_DIGITS = 6


def _all(repo: Repository) -> ThrowawayAccounts:
    return repo.get_throwaway_accounts() or ThrowawayAccounts()


def _domain(settings: Settings) -> str:
    """The server's own domain, without an app. prefix: app.alpeak.ai -> alpeak.ai."""
    host = (urlparse(settings.public_url.strip()).hostname or "").lower()
    host = host.removeprefix("app.")
    return host if "." in host else "example.com"


def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:20]


def _seal(settings: Settings, code: str) -> str:
    from app.own_login import _fernet

    return _fernet(settings).encrypt(code.encode()).decode()


def _open(settings: Settings, sealed: str) -> str:
    from app.own_login import _fernet

    try:
        return _fernet(settings).decrypt(sealed.encode()).decode()
    except InvalidToken:  # the sign-in key changed: this code can't be read any more
        return ""


def listed(repo: Repository, settings: Settings) -> list[tuple[ThrowawayAccount, str]]:
    """Every test account with its code, newest first."""
    accounts = sorted(_all(repo).accounts, key=lambda a: a.created_at, reverse=True)
    return [(a, _open(settings, a.code)) for a in accounts]


def make(repo: Repository, settings: Settings, label: str = "") -> tuple[ThrowawayAccount, str]:
    """A new test account and its code. ValueError past MAX_ACCOUNTS."""
    store = _all(repo)
    if len(store.accounts) >= MAX_ACCOUNTS:
        raise ValueError("too_many")
    taken = {a.email for a in store.accounts}
    slug = _slug(label)
    while True:
        email = f"test-{slug + '-' if slug else ''}{secrets.token_hex(2)}@{_domain(settings)}"
        if email not in taken and not any((a.email or "").lower() == email for a in repo.list_accounts()):
            break
    code = f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"
    account = ThrowawayAccount(email=email, code=_seal(settings, code), label=label.strip()[:40])
    store.accounts.append(account)
    store.updated_at = utcnow()
    repo.save_throwaway_accounts(store)
    return account, code


def remove(repo: Repository, email: str) -> bool:
    store = _all(repo)
    kept = [a for a in store.accounts if a.email != email.strip().lower()]
    if len(kept) == len(store.accounts):
        return False
    store.accounts = kept
    store.updated_at = utcnow()
    repo.save_throwaway_accounts(store)
    return True


def is_throwaway(repo: Repository, email: str | None) -> bool:
    if not email:
        return False
    email = email.strip().lower()
    return any(a.email == email for a in _all(repo).accounts)


def is_review_account(repo: Repository, user_id: str, settings: Settings | None = None) -> bool:
    """Does this person sign in with a test address (Admin > Test accounts, or a
    REVIEW_LOGIN_EMAIL address)? Those are store reviewers, testers and ourselves on a
    phone, never members, so usage totals leave them out (app.coach.app_use.counted)."""
    if settings is None:
        from app.config import get_settings

        settings = get_settings()
    review = {a.strip().lower() for a in settings.review_login_email.split(",") if a.strip()}
    made = {a.email for a in _all(repo).accounts}
    return any((a.email or "").strip().lower() in review | made
               for a in repo.accounts_for_user(user_id))


def code_for(repo: Repository, settings: Settings, email: str) -> str:
    """The fixed code of a test account, or "" (not one, or unreadable)."""
    email = email.strip().lower()
    for a in _all(repo).accounts:
        if a.email == email:
            code = _open(settings, a.code)
            return code if len(code) == CODE_DIGITS and code.isdigit() else ""
    return ""
