"""Where members came from (Admin, "Where members come from").

A link or an ad to Alpeak can carry a short code, `?ref=ig-a`. The web app keeps it for
the visit (session storage, gone when the tab closes) and, once the person has an
account, sends it here with the app they joined in (web, ios, android). It is recorded
once per person, only in their first days, and never changed afterwards.

Admins see totals per code: how many joined, made a plan and pay now. No device id,
address, ad-platform id or tracker is involved; the code is only what was in the link.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app import clock
from app.data.repository import Repository
from app.models import CameFrom

_REF = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
PLATFORMS = frozenset({"web", "ios", "android"})
# Only a new account takes a code: someone who joined months ago and later follows an
# ad link didn't come from that ad.
NEW_FOR = timedelta(days=2)


def clean(ref: str | None) -> str | None:
    """The code as stored (lower case), or None when it isn't a plain short code."""
    if not ref:
        return None
    ref = ref.strip().lower()
    return ref if _REF.match(ref) else None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _joined_at(repo: Repository, user_id: str) -> datetime | None:
    times = [_aware(a.created_at) for a in repo.list_accounts()
             if a.user_id == user_id and a.deleted_at is None]
    return min(times) if times else None


def record(repo: Repository, user_id: str, ref: str | None, platform: str,
           now: datetime | None = None) -> bool:
    """Note where this person came from, once. True when it was recorded.

    Without accounts (a server with no sign-in) there is nobody new to count."""
    now = now or clock.now()
    if repo.get_came_from(user_id) is not None:
        return False
    joined = _joined_at(repo, user_id)
    if joined is None or now - joined > NEW_FOR:
        return False
    repo.save_came_from(CameFrom(
        user_id=user_id, ref=clean(ref),
        platform=platform if platform in PLATFORMS else "web", at=now,
    ))
    return True


@dataclass(frozen=True)
class SourceTotal:
    ref: str | None  # None: no code (came straight to the app or the store)
    platform: str
    joined: int
    with_plan: int
    paying: int


def totals(repo: Repository, now: datetime | None = None) -> list[SourceTotal]:
    """Per code and app: joined, made a plan, pay now. Biggest first.

    Admins, test members and people who haven't agreed to the privacy notice are left
    out, as in the other usage totals (app.coach.app_use)."""
    from app import billing
    from app.billing import invites
    from app.coach import app_use

    now = now or clock.now()
    live = {a.user_id for a in repo.list_accounts() if a.deleted_at is None}
    rows: dict[tuple[str | None, str], list[int]] = {}
    for cf in repo.list_came_from():
        if cf.user_id not in live or not app_use.counted(repo, cf.user_id):
            continue
        # Friends' links are one source together: nobody's own link is listed.
        ref = "invite" if (cf.ref or "").startswith(invites.PREFIX) else cf.ref
        r = rows.setdefault((ref, cf.platform), [0, 0, 0])
        r[0] += 1
        r[1] += bool(repo.list_plans(cf.user_id))
        r[2] += billing.pays(repo, cf.user_id, now)
    out = [SourceTotal(ref=k[0], platform=k[1], joined=v[0], with_plan=v[1], paying=v[2])
           for k, v in rows.items()]
    return sorted(out, key=lambda t: (-t.joined, t.ref or "", t.platform))
