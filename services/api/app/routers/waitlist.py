"""The landing page's waiting list (DESIGN.md, ahead of invites).

* POST /waitlist — public: leave an email to hear when an invite is ready. Always answers
  the same way (whether or not the address was already there), so it can't be used to
  check who signed up. Limited per client address, and the list has a size cap, so a
  script can't fill the database.
  Past the hourly or overall cap it says the list is full (503) for every address, listed
  or not, so a full list doesn't tell who is on it either.
  Off in production (WAITLIST_SIGNUP): there the public page on Cloudflare, behind its
  bot check, takes sign-ups, and this route has none.
* GET /admin/waitlist, DELETE /admin/waitlist/{email}, POST /admin/waitlist/remove —
  admins only, shown in Admin (the last removes many at once, e.g. a flood of junk). The
  list's `X-Waitlist-Sync` header says whether the landing page's sign-ups came in
  (`ok`, `failed`, `off`), so Admin can say when they didn't.
* POST /admin/waitlist/invite — admins only: invite addresses from the list. Each gets an
  email (when email is set up), and their first sign-in with that address is let in past
  the join mode and caps (app.coach.access).

The public landing page (alpeak.ai, Cloudflare Pages) keeps its own sign-ups in Cloudflare
D1 because this server isn't public. Opening the list in Admin pulls those in (outbound
call only) and then removes them from Cloudflare, so this database stays the one list:
removing someone here or deleting their account leaves no copy behind there.

The list later feeds the invites waiting list (docs/invites-plan.md).
"""

from __future__ import annotations

import ipaddress
import logging
import re
import threading
import time
from collections import deque
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app import i18n
from app.auth import require_admin
from app.config import get_settings
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import WaitlistEntry

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])
logger = logging.getLogger("alpeak.waitlist")

# Plain addresses only: letters, digits and . _ % + - before the @, a dotted domain after.
# Nothing markup-shaped, and no leading = + - @ (how a spreadsheet formula starts), since
# "Copy all addresses" pastes these into other tools. Real proof comes with the invite.
# Kept in step with the public website's waitlist function.
_EMAIL = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$")
MAX_ENTRIES = 5000  # far above any beta; stops a script from filling the disk
PER_HOUR = 300  # new addresses an hour, from everyone together
PER_CLIENT = 5  # sign-ups per client address...
WINDOW_S = 3600.0  # ...per hour
FULL = "The waiting list is full right now. Please try again in a few days."
ELSEWHERE = "Please join the waiting list at alpeak.ai."


def signup_open() -> bool:
    """Whether this server takes sign-ups itself (see the module docstring)."""
    s = get_settings()
    choice = s.waitlist_signup.strip().lower()
    if choice in ("on", "off"):
        return choice == "on"
    return not s.is_production


def valid_email(email: str) -> bool:
    return len(email) <= 254 and bool(_EMAIL.match(email)) and email[0] not in "=+-@"

_lock = threading.Lock()
_recent: dict[str, deque[float]] = {}


def client_address(request: Request) -> str:
    # nginx sets X-Real-IP to the visitor's address (after its own trusted-proxy rules,
    # REAL_IP_FROM). Only a peer on a private or loopback address can be that nginx; a
    # caller reaching the API from anywhere else is counted by its own address, so it
    # can't pick a fresh X-Real-IP for every try. One person on IPv6 usually holds a
    # whole /64, so that's the unit counted.
    peer = request.client.host if request.client else "?"
    raw = peer
    header = request.headers.get("x-real-ip")
    if header and _is_internal(peer):
        raw = header
    try:
        ip = ipaddress.ip_address(raw.strip())
    except ValueError:
        return raw
    if ip.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def _is_internal(host: str) -> bool:
    if host == "testclient":  # Starlette's TestClient
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def _allow(client: str, now: float) -> bool:
    with _lock:
        hits = _recent.setdefault(client, deque())
        while hits and now - hits[0] > WINDOW_S:
            hits.popleft()
        if len(hits) >= PER_CLIENT:
            return False
        hits.append(now)
        # Forget idle clients so the map can't grow without bound.
        if len(_recent) > 10_000:
            for k in [k for k, v in _recent.items() if not v or now - v[-1] > WINDOW_S]:
                del _recent[k]
        return True


def reset_rate_limit() -> None:
    """Tests: start from a clean slate."""
    with _lock:
        _recent.clear()


class WaitlistIn(BaseModel):
    email: str = Field(max_length=254)
    # Hidden field on the page: people never fill it, form-filling bots do.
    website: str = ""


class WaitlistOut(BaseModel):
    status: str = "on_list"


_join_lock = threading.Lock()


def _has_room(entries: list[WaitlistEntry], now: datetime) -> bool:
    if len(entries) >= MAX_ENTRIES:
        return False
    def age(e: WaitlistEntry) -> float:
        at = e.created_at if e.created_at.tzinfo else e.created_at.replace(tzinfo=UTC)
        return (now - at).total_seconds()

    recent = sum(1 for e in entries if age(e) < WINDOW_S)
    return recent < PER_HOUR


@router.post("/waitlist", response_model=WaitlistOut, status_code=202)
def join(body: WaitlistIn, request: Request) -> WaitlistOut:
    if not signup_open():
        raise HTTPException(status_code=503, detail=ELSEWHERE)
    email = body.email.strip().lower()
    if not valid_email(email):
        raise HTTPException(status_code=422, detail=i18n._("That doesn't look like an email address."))
    if not _allow(client_address(request), time.monotonic()):
        raise HTTPException(status_code=429, detail=i18n._("Too many tries. Please try again later."))
    if body.website:
        return WaitlistOut()
    repo = get_container().repo
    with _join_lock:  # check and add together, so a parallel burst can't pass the cap
        entries = repo.list_waitlist()
        # Room first: at a cap everyone gets the same 503, so it can't tell who's listed.
        if not _has_room(entries, datetime.now(UTC)):
            logger.warning("waitlist: refusing sign-ups, the list is at its limit")
            raise HTTPException(status_code=503, detail=FULL)
        if any(e.email == email for e in entries):
            return WaitlistOut()
        repo.add_waitlist_entry(WaitlistEntry(email=email))
    return WaitlistOut()


class WaitlistEntryOut(BaseModel):
    email: str
    created_at: datetime
    invited_at: datetime | None = None


def import_remote() -> str:
    """Move the landing page's new sign-ups from Cloudflare into this database.

    Returns "off" (not configured), "ok" or "failed". A failure leaves both lists as they
    were (the next open tries again); entries are only removed there once they're stored
    here, and never past this list's own cap.
    """
    settings = get_settings()
    url, token = settings.waitlist_remote_url, settings.waitlist_sync_token
    if not url or not token:
        return "off"
    headers = {"Authorization": f"Bearer {token}"}
    stored: list[str] = []  # addresses to remove there: brought in, or not worth keeping
    try:
        with httpx.Client(timeout=10.0) as http:
            res = http.get(url, headers=headers)
            res.raise_for_status()
            rows = res.json()
            if not isinstance(rows, list):
                raise TypeError(f"expected a list, got {type(rows).__name__}")
            repo = get_container().repo
            known = {e.email for e in repo.list_waitlist()}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                raw = row.get("email")
                if not isinstance(raw, str):
                    continue
                email = raw.strip().lower()
                if not valid_email(email):
                    stored.append(raw)  # junk: dropped there too, never brought in
                    continue
                if email not in known:
                    if len(known) >= MAX_ENTRIES:
                        logger.warning("waitlist: this list is full; left the rest on the landing page")
                        break
                    created = row.get("created_at")
                    try:
                        entry = WaitlistEntry(email=email, created_at=created) if created else WaitlistEntry(email=email)
                    except ValueError:
                        entry = WaitlistEntry(email=email)
                    repo.add_waitlist_entry(entry)
                    known.add(email)
                stored.append(raw)  # as stored there, so the removal matches
            if stored:
                http.request("DELETE", url, headers=headers, json={"emails": stored}).raise_for_status()
    except Exception as e:  # noqa: BLE001 - the local list must always show
        logger.warning("waitlist import from %s failed: %s", url, e)
        return "failed"
    if stored:
        logger.info("waitlist: took %d sign-up(s) off the landing page", len(stored))
    return "ok"


@router.get("/admin/waitlist", response_model=list[WaitlistEntryOut])
def list_waitlist(response: Response, _: str = Depends(require_admin)) -> list[WaitlistEntryOut]:
    response.headers["X-Waitlist-Sync"] = import_remote()
    prune_old(get_container().repo)
    entries = get_container().repo.list_waitlist()
    return [WaitlistEntryOut(email=e.email, created_at=e.created_at, invited_at=e.invited_at)
            for e in reversed(entries)]


class WaitlistInviteIn(BaseModel):
    emails: list[str] = Field(max_length=MAX_ENTRIES)


class WaitlistInviteOut(BaseModel):
    invited: int  # newly marked invited
    emailed: int  # of those, emails that went out
    failed: int  # emails that didn't go out (left uninvited, try again)
    mail: bool  # email is set up at all


@router.post("/admin/waitlist/invite", response_model=WaitlistInviteOut)
def invite(body: WaitlistInviteIn, admin: str = Depends(require_admin)) -> WaitlistInviteOut:
    """Invite addresses from the list. With email set up, an address whose email fails
    stays uninvited, so trying again sends it; with email off they're marked invited
    anyway (their sign-in gets in) and Admin says nobody was told."""
    from app import mail
    from app.coach import allowance, join_mail
    from app.routers.admin import record

    c = get_container()
    mail_on = mail.enabled(c.settings)
    days = allowance.config(c.repo, c.settings).trial_days
    wanted = {e.strip().lower() for e in body.emails}
    invited = emailed = failed = 0
    for entry in c.repo.list_waitlist():
        if entry.email not in wanted or entry.invited_at is not None:
            continue
        if mail_on:
            if not join_mail.send_invite(c.settings, entry.email, days, c.repo):
                failed += 1
                continue
            emailed += 1
        entry.invited_at = datetime.now(UTC)
        c.repo.save_waitlist_entry(entry)
        invited += 1
    record(c, admin, "waitlist_invited", str(invited))
    return WaitlistInviteOut(invited=invited, emailed=emailed, failed=failed, mail=mail_on)


class WaitlistRemoveIn(BaseModel):
    emails: list[str] = Field(max_length=MAX_ENTRIES)


class WaitlistRemoveOut(BaseModel):
    removed: int


@router.post("/admin/waitlist/remove", response_model=WaitlistRemoveOut)
def remove_many(body: WaitlistRemoveIn,
                admin: str = Depends(require_admin)) -> WaitlistRemoveOut:
    """Take many addresses off at once (Admin's "Remove all shown"), e.g. a junk flood."""
    from app.routers.admin import record

    c = get_container()
    removed = sum(1 for email in dict.fromkeys(body.emails)
                  if c.repo.delete_waitlist_entry(email))
    record(c, admin, "waitlist_removed", str(removed))
    return WaitlistRemoveOut(removed=removed)


# `:path` so an address that holds a "/" (older, looser entries) can still be removed.
@router.delete("/admin/waitlist/{email:path}", status_code=204)
def remove(email: str, admin: str = Depends(require_admin)) -> None:
    from app.routers.admin import record

    c = get_container()
    if not c.repo.delete_waitlist_entry(email):
        raise HTTPException(status_code=404, detail="not on the list")
    record(c, admin, "waitlist_removed", "1")


#: A sign-up nobody acted on is not kept for ever.
MAX_AGE = timedelta(days=365)


def forget_remote(email: str) -> bool:
    """Remove `email` from the landing page's own list on Cloudflare, where a sign-up
    waits until it is brought in here (deleting an account left it
    there). True when it is gone or there is no such list; False when the call failed."""
    settings = get_settings()
    url, token = settings.waitlist_remote_url, settings.waitlist_sync_token
    if not url or not token:
        return True
    try:
        with httpx.Client(timeout=10.0) as http:
            http.request("DELETE", url, headers={"Authorization": f"Bearer {token}"},
                         json={"emails": [email.strip().lower()]}).raise_for_status()
    except Exception as e:  # noqa: BLE001 - the account delete itself must go through
        logger.warning("waitlist: removing a sign-up from the landing page failed: %s",
                       type(e).__name__)
        return False
    return True


def prune_old(repo, now: datetime | None = None) -> int:
    """Drop sign-ups older than `MAX_AGE`. Returns how many went."""
    now = now or datetime.now(UTC)
    old = [e for e in repo.list_waitlist() if now - _aware(e.created_at) > MAX_AGE]
    return sum(1 for e in old if repo.delete_waitlist_entry(e.email))


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
