"""When each athlete usually trains, learned from when their workouts really started.

The coach moves workouts, eases busy weeks and (soon) reads calendars. All of that needs
to know which hours are the athlete's training time, and most people never say it. So it
is learned, like the training days, from the record:

* workouts done with the live workout in the app, which send the time they started with
  the phone's or browser's UTC offset (`LogSessionRequest.started_at`, kept on each set
  observation as `local_start`);
* strength workouts from a watch or the phone's health app, whose start is already the
  local wall-clock time (app/integrations/phone_health.py, the Garmin provider).

Workouts logged after the fact carry no real time (they are dated midday), so they never
count. One start per day (the earliest), the last `WINDOW_DAYS` only, so a new job or a new
season moves the window within a few weeks.

Weekdays and weekends are learned apart (people often lift after work on weekdays and in
the morning at weekends). A part needs `MIN_DAYS` workouts before it says anything. The
window is the middle half of the start times (from the first to the third quartile),
rounded out to the quarter hour and at least `MIN_WIDTH` minutes wide (from the usual
start).

The value is the `preferred_training_time` trait, a small dict: {"weekdays": "18:00-19:30",
"weekend": "09:00-10:30"} (either part may be missing). What the athlete says (a slot word
such as "evening", from chat or Profile) is declared and always wins.

Why the usual time is kept rather than a "best" time pushed: for moderate to heavy lifting,
trained people perform the same in the morning and the evening (Chronobiology
International, 2025, PMID 40621663); what matters is a time that fits their life.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from app import clock
from app.models import Observation, ObservationKind

WINDOW_DAYS = 84
MIN_DAYS = 4
MIN_WIDTH = 30  # minutes
STEP = 15  # minutes

PARTS = ("weekdays", "weekend")
_RANGE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")


# ------------------------------------------------------------------ reading the record


def local_starts(observations: Iterable[Observation], as_of: datetime) -> list[datetime]:
    """The local wall-clock start of each training day in the window (earliest per day)."""
    first: dict[Any, datetime] = {}
    since = (as_of.replace(tzinfo=None) - timedelta(days=WINDOW_DAYS)).date()
    for o in observations:
        start = _start_of(o)
        if start is None or start.date() < since or start.date() > as_of.date() + timedelta(days=1):
            continue
        day = start.date()
        if day not in first or start < first[day]:
            first[day] = start
    return sorted(first.values())


def _start_of(o: Observation) -> datetime | None:
    if o.kind != ObservationKind.activity:
        return None
    p = o.payload or {}
    if o.source == "manual":
        raw = p.get("local_start")
        if not isinstance(raw, str):
            return None
        try:
            return datetime.fromisoformat(raw).replace(tzinfo=None)
        except ValueError:
            return None
    if p.get("type") == "set":
        return None
    kind = p.get("kind")
    if str(getattr(kind, "value", kind)) != "strength":
        return None
    return o.timestamp.replace(tzinfo=None)


# ------------------------------------------------------------------ the window


def window(starts: Iterable[datetime]) -> dict[str, str]:
    """{"weekdays": "HH:MM-HH:MM", "weekend": ...} for the parts with enough workouts."""
    minutes: dict[str, list[int]] = {p: [] for p in PARTS}
    for s in starts:
        part = "weekend" if s.weekday() >= 5 else "weekdays"
        minutes[part].append(s.hour * 60 + s.minute)
    out: dict[str, str] = {}
    for part, ms in minutes.items():
        if len(ms) < MIN_DAYS:
            continue
        ms.sort()
        lo, hi = _quantile(ms, 0.25), _quantile(ms, 0.75)
        lo, hi = (lo // STEP) * STEP, -(-hi // STEP) * STEP
        if hi - lo < MIN_WIDTH:  # very regular: from their usual start, half an hour
            lo = min(lo, 24 * 60 - MIN_WIDTH)
            hi = lo + MIN_WIDTH
        out[part] = f"{_hhmm(lo)}-{_hhmm(hi)}"
    return out


def counts(starts: Iterable[datetime]) -> dict[str, int]:
    n = {p: 0 for p in PARTS}
    for s in starts:
        n["weekend" if s.weekday() >= 5 else "weekdays"] += 1
    return n


def _quantile(sorted_ms: list[int], q: float) -> int:
    """Linear interpolation between the closest ranks."""
    pos = q * (len(sorted_ms) - 1)
    i = int(pos)
    frac = pos - i
    nxt = sorted_ms[min(i + 1, len(sorted_ms) - 1)]
    return round(sorted_ms[i] + (nxt - sorted_ms[i]) * frac)


def _hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


# ------------------------------------------------------------------ using it


def parse(value: Any) -> dict[str, tuple[int, int]]:
    """A stored window as minutes after midnight per part; {} for anything else (a
    declared slot word, or a value that doesn't read)."""
    if not isinstance(value, dict):
        return {}
    out: dict[str, tuple[int, int]] = {}
    for part in PARTS:
        raw = value.get(part)
        m = _RANGE.match(raw) if isinstance(raw, str) else None
        if not m:
            continue
        h1, m1, h2, m2 = (int(x) for x in m.groups())
        lo, hi = h1 * 60 + m1, h2 * 60 + m2
        if 0 <= lo < hi <= 24 * 60 and m1 < 60 and m2 < 60:
            out[part] = (lo, hi)
    return out


def clean(value: Any) -> dict[str, str] | None:
    """The stored form of a window, or None when nothing in it reads."""
    parts = parse(value)
    return {p: f"{_hhmm(lo)}-{_hhmm(hi)}" for p, (lo, hi) in parts.items()} or None


def slot(minute: int) -> str:
    """The time of day a start falls in, as the slot words chat and Profile use."""
    if minute < 7 * 60:
        return "early morning"
    if minute < 11 * 60 + 30:
        return "morning"
    if minute < 14 * 60:
        return "lunchtime"
    if minute < 17 * 60:
        return "afternoon"
    if minute < 21 * 60 + 30:
        return "evening"
    return "night"


def slots(value: Any) -> dict[str, str]:
    """Part -> slot word, from the middle of each part's window."""
    return {p: slot((lo + hi) // 2) for p, (lo, hi) in parse(value).items()}


def start_on(value: Any, day: datetime | Any) -> tuple[int, int] | None:
    """The usual window (minutes) on that day's part of the week, if learned."""
    parts = parse(value)
    return parts.get("weekend" if day.weekday() >= 5 else "weekdays")


def as_trait_value(observations: Iterable[Observation], as_of: datetime | None = None
                   ) -> tuple[dict[str, str], dict[str, int]]:
    """The window and how many training days each part rests on."""
    as_of = as_of or clock.now()
    starts = local_starts(observations, as_of)
    return window(starts), counts(starts)
