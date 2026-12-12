"""Alpeak workouts in the athlete's own calendar: a private link they subscribe to once.

Nothing is read from their calendar: Alpeak publishes, their calendar app (Google, Apple,
Outlook...) fetches. Their week then shows the workouts next to everything else, and moves
the coach makes show up there on the calendar's next refresh.

* The link holds a random secret (`secrets.token_urlsafe`), kept as the athlete's
  ("calendar", "feed") sync cursor so it is found without a new table. Making a new link
  ends the old one; stopping clears it (an empty value matches no link).
* The feed is the latest programme's workouts from four weeks back on, skipped ones left
  out. Each sits at the athlete's usual start time for that part of the week when it is
  known (app/coach/training_time.py), as a floating local time ("18:00" wherever they
  are, X-WR-TIMEZONE naming their phone's zone for Google, which needs one), for as long
  as the workout takes; otherwise it is an all-day event.
* Text is in the athlete's language. Only what a calendar needs: the workout's name and
  its exercises, no health details, no notes.
* A deleted or blocked account, or the feature switched off, has no feed.

RFC 5545: CRLF line ends, lines folded at 75 octets, text escaped.
"""

from __future__ import annotations

import secrets
from datetime import UTC, date, datetime, timedelta

from app import features, i18n, i18n_content, push
from app.coach import training_time
from app.config import get_settings
from app.data.repository import Repository
from app.models import Plan, Session, SessionStatus, SyncCursor

SOURCE = "calendar"
STREAM = "feed"
FEATURE = "calendar_feed"
PAST_DAYS = 28


# ------------------------------------------------------------------ the link


def token_of(repo: Repository, user_id: str) -> str | None:
    c = repo.get_sync_cursor(user_id, SOURCE, STREAM)
    return c.cursor_value if c is not None and c.cursor_value else None


def new_token(repo: Repository, user_id: str) -> str:
    """A fresh link (the old one stops working)."""
    token = secrets.token_urlsafe(24)
    repo.set_sync_cursor(SyncCursor(user_id=user_id, source=SOURCE, stream=STREAM,
                                    cursor_value=token, last_sync=datetime.now(UTC)))
    return token


def stop(repo: Repository, user_id: str) -> None:
    if repo.get_sync_cursor(user_id, SOURCE, STREAM) is not None:
        repo.set_sync_cursor(SyncCursor(user_id=user_id, source=SOURCE, stream=STREAM,
                                        cursor_value="", last_sync=datetime.now(UTC)))


def owner_of(repo: Repository, token: str) -> str | None:
    """Whose link this is, when it is a live link of an account in good standing."""
    if not token or len(token) < 20:
        return None
    found = repo.find_sync_cursors(SOURCE, STREAM, token)
    if len(found) != 1:
        return None
    user_id = found[0].user_id
    accounts = repo.accounts_for_user(user_id)
    if any(a.deleted_at is not None or a.blocked_at is not None for a in accounts):
        return None
    if not features.is_on(FEATURE, user_id, repo):
        return None
    return user_id


# ------------------------------------------------------------------ the feed


def feed(repo: Repository, user_id: str, today: date | None = None,
         now: datetime | None = None) -> str:
    today = today or date.today()
    now = now or datetime.now(UTC)
    user = repo.get_user_model(user_id)
    plans = repo.list_plans(user_id)
    plan = plans[-1] if plans else None
    window = _usual_window(repo, user_id)
    with i18n.use(user.locale):
        name = i18n._("Alpeak workouts")
        events = [] if plan is None else [
            _event(plan, s, window, now) for s in plan.all_sessions()
            if s.status != SessionStatus.skipped and s.date >= today - timedelta(days=PAST_DAYS)
        ]
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Alpeak//Workouts//EN",
        "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        # The calendar's name: NAME (RFC 7986) and the older X-WR-CALNAME most apps read.
        f"NAME:{_text(name)}", f"X-WR-CALNAME:{_text(name)}",
        # Floating times ("18:00") are read in this zone: their phone's, else the server's.
        f"X-WR-TIMEZONE:{push.zone_of(user, get_settings().tz).key}",
        # Ask calendar apps to come back every few hours (Apple and Outlook listen).
        "REFRESH-INTERVAL;VALUE=DURATION:PT4H", "X-PUBLISHED-TTL:PT4H",
    ]
    for e in events:
        lines += e
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)


def _usual_window(repo: Repository, user_id: str) -> object:
    t = next((t for t in repo.list_traits(user_id) if t.key == "preferred_training_time"), None)
    return t.value if t is not None else None


def _event(plan: Plan, s: Session, window: object, now: datetime) -> list[str]:
    title = i18n_content.focus_name(s.focus)
    title = title[:1].upper() + title[1:]
    if s.status == SessionStatus.done:
        title = i18n._("{workout} (done)", workout=title)
    names = list(dict.fromkeys(p.display_name for p in s.prescriptions if p.display_name))
    out = [
        "BEGIN:VEVENT", f"UID:{s.id}@alpeak", f"DTSTAMP:{now.strftime('%Y%m%dT%H%M%SZ')}",
        f"SUMMARY:{_text(i18n._('Alpeak: {workout}', workout=title))}",
    ]
    at = training_time.start_on(window, s.date)
    if at is not None:
        start = datetime(s.date.year, s.date.month, s.date.day) + timedelta(minutes=at[0])
        end = start + timedelta(minutes=max(15, s.estimated_minutes or 45))
        out += [f"DTSTART:{start.strftime('%Y%m%dT%H%M%S')}",
                f"DTEND:{end.strftime('%Y%m%dT%H%M%S')}"]
    else:
        out += [f"DTSTART;VALUE=DATE:{s.date.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{(s.date + timedelta(days=1)).strftime('%Y%m%d')}"]
    if names:
        out.append(f"DESCRIPTION:{_text(chr(10).join(names))}")
    out += ["TRANSP:OPAQUE", "END:VEVENT"]
    return out


def _text(value: str) -> str:
    return (value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Lines longer than 75 octets go on, each next part starting with a space."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts: list[str] = []
    cur = b""
    limit = 75
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > limit:
            parts.append(cur.decode("utf-8"))
            cur = b""
            limit = 74  # the leading space counts
        cur += b
    parts.append(cur.decode("utf-8"))
    return "\r\n ".join(parts)
