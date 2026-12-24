"""Consent to process training and health data (DESIGN.md §14; GDPR art. 9(2)(a)).

Workouts, heart rate, sleep and injuries are health data: a member must say OK, to the
current privacy notice, before the app stores or uses any of it. Until then every API
route answers 403 `consent_required`, except signing in, the consent itself and the
person's own data routes (download, delete). Everyone signed in is asked, admins too; only the one user of a server without
sign-in never is (app.tenancy.runs_own_server).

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

# 2026-11-27.2: how AI uses your data, Garmin, taking your OK back.
# 2026-11-27.3: for adults only (MIN_AGE), confirmed on the consent screen.
# 2026-11-28.1: the first plan's automatic AI adjustments; hosting, network protection
# and backup storage named as helpers.
# 2026-12-03.1: payments (Paddle) and the email service as helpers; deletion after three
# months away (since removed).
# 2026-12-05.1: the coach makes the changes you ask for (no approve step), each one undoable.
# 2026-12-05.2: no more deletion after three months away; data stays until you delete it.
# 2026-12-05.3: paying in the phone app (Apple or Google sell it, RevenueCat checks it).
# 2026-12-05.4: on the website, Stripe (through Link) sells the membership instead of Paddle.
# 2026-12-06.1: answers to "How do you like Alpeak?" are kept; parts of the app used are
# counted as daily totals that say nobody's name.
# 2026-12-08.1: Garmin (official program): it sends workouts, sleep and heart rate once
# connected on its own consent page.
# 2026-12-09.1: notifications in the phone app, delivered by Apple or Google.
# 2026-12-19.1: technical notes when something goes wrong (never what you wrote), deleted
# after 30 days. Someone who agreed to an earlier version sees only what changed
# (apps/web/src/components/Consent.tsx NOTICE_CHANGES).
# 2026-12-24.1: the AI writes the programme, and reads the setup answers to pick the first
# week before there is an account, once they agree.
CURRENT_VERSION = "2026-12-24.1"
WITHDRAWN = "withdrawn"
#: Whoever sets up without an account yet. The one route that calls a model for them
#: (app/routers/setup.py) takes their OK with the request and stores nothing about them.
GUEST = "setup-preview"

# Reachable before consenting (exact paths, or prefixes ending in "/").
OPEN_PATHS = ("/auth/", "/me/consent", "/me/export", "/me")


def is_open(path: str) -> bool:
    return any(path == p or (p.endswith("/") and path.startswith(p)) for p in OPEN_PATHS)


def has_consented(repo: Repository, user_id: str) -> bool:
    if user_id == GUEST:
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


def withdraw(repo: Repository, user_id: str) -> None:
    """Take the OK back (the person asked, or deleted their account): the app stops using
    their data, and signing in again asks for consent again."""
    repo.save_consent(Consent(user_id=user_id, version=WITHDRAWN, accepted_at=utcnow()))
