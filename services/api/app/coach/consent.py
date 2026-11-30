"""Consent to process training and health data (DESIGN.md §14; GDPR art. 9(2)(a)).

Workouts, heart rate, sleep and injuries are health data: a member must say OK, to the
current privacy notice, before the app stores or uses any of it. Until then every API
route answers 403 `consent_required`, except signing in, the consent itself and the
person's own data routes (download, delete). The owner runs the server and is exempt.

A member can take their OK back at any time (Settings, Your data, `DELETE /me/consent`;
Garmin's developer agreement §15.4 and §15.10 ask for this, for AI use above all). From
then on the app does nothing with their data: every route answers 403 again and the
scheduler's daily work (syncs, AI reviews) skips them. Their data stays until they delete
it or agree again.

Changing the privacy notice in a way people must agree to again = bump `CURRENT_VERSION`.
"""

from __future__ import annotations

from app import i18n
from app.data.repository import Repository
from app.models import Consent, utcnow
from app.models.user import MIN_AGE
from app.tenancy import is_owner

# 2026-11-27.2: how AI uses your data, Garmin, taking your OK back.
# 2026-11-27.3: for adults only (MIN_AGE), confirmed on the consent screen.
# 2026-11-28.1: the first plan's automatic AI adjustments; hosting, network protection
# and backup storage named as helpers (fourth audit M2).
CURRENT_VERSION = "2026-11-28.1"
WITHDRAWN = "withdrawn"

# Reachable before consenting (exact paths, or prefixes ending in "/").
OPEN_PATHS = ("/auth/", "/me/consent", "/me/export", "/me")


def is_open(path: str) -> bool:
    return any(path == p or (p.endswith("/") and path.startswith(p)) for p in OPEN_PATHS)


def has_consented(repo: Repository, user_id: str) -> bool:
    if is_owner(user_id):
        return True
    c = repo.get_consent(user_id)
    return c is not None and c.version == CURRENT_VERSION


class UnderageError(ValueError):
    """The person didn't confirm they're an adult (MIN_AGE or older)."""


def accept(repo: Repository, user_id: str, version: str, *, adult: bool = False) -> Consent:
    if version != CURRENT_VERSION:
        raise ValueError(i18n._("That privacy notice has changed. Please read the current one."))
    if not adult:
        raise UnderageError(i18n._("Alpeak is for adults ({min_age} and over).", min_age=MIN_AGE))
    return repo.save_consent(Consent(user_id=user_id, version=version, accepted_at=utcnow()))


class OwnerWithdrawalError(ValueError):
    """The owner runs the server; there is no OK of theirs to take back."""


def withdraw(repo: Repository, user_id: str) -> None:
    """Take the OK back (the person asked, or deleted their account): the app stops using
    their data, and signing in again asks for consent again."""
    if is_owner(user_id):
        raise OwnerWithdrawalError("The owner runs the server and isn't asked for consent.")
    repo.save_consent(Consent(user_id=user_id, version=WITHDRAWN, accepted_at=utcnow()))
