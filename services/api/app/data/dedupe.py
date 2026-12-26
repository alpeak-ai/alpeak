"""One workout, one night, counted once (DESIGN.md §6, §9).

The phone health stores (Apple Health, Health Connect) collect what other apps write into
them: Garmin Connect copies every watch workout, night and HRV reading there. An athlete
who connects Garmin *and* their phone's store therefore sends the same session twice, once
with its sets (Garmin) and once as a bare "Strength training, 52 min" (the store). Both are
kept as stored facts (observations are append-only); this module decides which copy the
coach *reads*:

- **Workouts.** A store workout that overlaps in time with a workout from a direct provider
  (Garmin) is that workout: the direct copy wins, it carries the sets. A store *strength*
  workout on a day the athlete logged a strength workout by hand is that log (manual wins,
  DESIGN.md §2.6). Two store workouts that overlap (the watch's own record and the copy
  another app wrote) are one workout: the longer one stays.
- **Recovery.** One value per day per signal: a direct provider first, then Health Connect,
  then Apple Health. HRV is never mixed across sources at all (Apple Health reports SDNN,
  Garmin and Health Connect an overnight RMSSD: the numbers aren't comparable, and a
  baseline built from both would read every switch as a recovery change): one source is
  read, a direct provider if it has HRV in the window, else the store with the most days.

- **Deleted.** An imported workout the athlete deleted in Alpeak leaves a mark in its place
  (`deleted_mark`): it is never read, and its provider sending it again, or a phone store's
  copy of it, doesn't bring it back. Providers don't tell us about workouts deleted on
  their side, so the athlete deletes them here.

Works in either arrival order, so a Garmin pull that lands after the phone's upload is
covered, and it runs before plan matching too (`unique_activities`), so a duplicate can't
mark the next planned session done.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from app.models import ActivityKind, ActivitySummary, Observation, ObservationKind

if TYPE_CHECKING:
    from app.data.observation import ObservationQuery
    from app.data.repository import Repository

# The phone health stores: aggregators, never the original recorder of a workout.
PHONE_SOURCES: tuple[str, ...] = ("health_connect", "apple_health")
# Two records are one workout when their times overlap, give or take this much (clocks
# and auto-start/stop differ between a watch and the app that copied it).
_SLACK = timedelta(minutes=10)
# A record without a duration still lasts at least this long for the overlap check.
_MIN_SPAN = timedelta(minutes=10)

Key = tuple[str, str]  # (source, external_id)


def _key(o: Observation) -> Key:
    return (o.source, o.external_id)


def is_phone(source: str) -> bool:
    return source in PHONE_SOURCES


def deleted_mark(o: Observation) -> Observation:
    """What stays of an imported workout the athlete deleted: enough to know it, and its
    copies, when they arrive again."""
    keep = {k: o.payload[k] for k in ("kind", "duration_seconds") if k in o.payload}
    return o.model_copy(update={"payload": {**keep, "deleted": True}})


def is_deleted(o: Observation) -> bool:
    return o.payload.get("deleted") is True


def _span(start: datetime, duration_seconds: int | None) -> tuple[datetime, datetime]:
    length = timedelta(seconds=duration_seconds or 0)
    return start, start + max(length, _MIN_SPAN)


def _overlap(a: tuple[datetime, datetime], b: tuple[datetime, datetime]) -> bool:
    return a[0] - _SLACK < b[1] and b[0] - _SLACK < a[1]


def _aware(dt: datetime) -> datetime:
    from datetime import UTC

    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _is_strength(kind: object) -> bool:
    return str(getattr(kind, "value", kind)) == ActivityKind.strength.value


class _Workout:
    __slots__ = ("day", "key", "phone", "span", "strength")

    def __init__(self, key: Key, day: date, start: datetime, duration: int | None,
                 strength: bool) -> None:
        self.key = key
        self.day = day
        self.span = _span(_aware(start), duration)
        self.strength = strength
        self.phone = is_phone(key[0])


def _duplicate_workouts(
    workouts: list[_Workout], manual_strength_days: set[date]
) -> dict[Key, Key | None]:
    """Each phone-store workout that repeats another one -> the copy that stays (None when
    it is the athlete's own log of that day)."""
    direct = [w for w in workouts if not w.phone]
    phone = sorted((w for w in workouts if w.phone),
                   key=lambda w: (-(w.span[1] - w.span[0]), w.key))
    dropped: dict[Key, Key | None] = {}
    kept: list[_Workout] = []
    for w in phone:
        winner = next((d for d in direct if _overlap(w.span, d.span)), None) or next(
            (k for k in kept if _overlap(w.span, k.span)), None)
        if winner is not None:
            dropped[w.key] = winner.key
        elif w.strength and w.day in manual_strength_days:
            dropped[w.key] = None
        else:
            kept.append(w)
    return dropped


def _source_rank(source: str) -> int:
    return PHONE_SOURCES.index(source) + 1 if is_phone(source) else 0


def duplicate_keys(observations: Iterable[Observation]) -> set[Key]:
    """The (source, external id) of every stored observation that repeats another one."""
    obs = list(observations)
    workouts: list[_Workout] = []
    manual_strength_days: set[date] = set()
    for o in obs:
        if o.kind != ObservationKind.activity:
            continue
        if o.payload.get("type") == "set":
            if o.source == "manual":
                manual_strength_days.add(o.day)
            continue
        workouts.append(_Workout(_key(o), o.day, o.timestamp, o.payload.get("duration_seconds"),
                                 _is_strength(o.payload.get("kind"))))
    dropped: set[Key] = set(_duplicate_workouts(workouts, manual_strength_days)) if any(
        w.phone for w in workouts) else set()

    health = [o for o in obs if o.kind == ObservationKind.health and is_phone(o.source)]
    if health:
        all_health = [o for o in obs if o.kind == ObservationKind.health]
        hrv_days: Counter[str] = Counter()
        for o in all_health:
            if o.payload.get("metric") == "hrv":
                hrv_days[o.source] += 1
        hrv_source = max(hrv_days, key=lambda s: (not is_phone(s), hrv_days[s], -_source_rank(s))) if hrv_days else None
        best: dict[tuple[date, str], int] = defaultdict(lambda: 99)
        for o in all_health:
            metric = str(o.payload.get("metric"))
            best[(o.day, metric)] = min(best[(o.day, metric)], _source_rank(o.source))
        for o in health:
            metric = str(o.payload.get("metric"))
            if metric == "hrv":
                if o.source != hrv_source:
                    dropped.add(_key(o))
            elif _source_rank(o.source) > best[(o.day, metric)]:
                dropped.add(_key(o))
    return dropped


def without_duplicates(observations: list[Observation]) -> list[Observation]:
    """`observations` with every repeat of a workout / night / reading left out, and every
    workout the athlete deleted."""
    dropped = duplicate_keys(observations) | {_key(o) for o in observations if is_deleted(o)}
    if not dropped:
        return observations
    parents = {k[1] for k in dropped}
    return [
        o for o in observations
        if _key(o) not in dropped
        and not (is_phone(o.source) and o.payload.get("parent_external_id") in parents)
    ]


def effective_observations(repo: Repository, query: ObservationQuery) -> list[Observation]:
    """What the coach reads: the stored observations of `query`, each workout and each
    night once. The raw store (export, deletion) keeps every copy."""
    return without_duplicates(repo.query_observations(query))


def unique_activities(
    activities: list[ActivitySummary], repo: Repository | None = None, user_id: str | None = None,
) -> tuple[list[ActivitySummary], dict[str, str]]:
    """`activities` (just pulled, about to be matched into a plan) with the phone stores'
    copies of a workout another provider (or a manual log) already has left out: a copy in
    the same pull, or one stored earlier. Also returns `same_as`: a phone copy's id -> the id
    of the pulled activity that is the same workout, so a session the copy marked done
    earlier is handed to the richer record (with its sets) instead of a second session
    being marked done by it."""
    from app.data.observation import ObservationQuery

    if not activities:
        return activities, {}
    workouts = [
        _Workout((a.provider, a.external_id), a.day, a.start, a.duration_seconds,
                 a.kind == ActivityKind.strength)
        for a in activities
    ]
    seen = {w.key for w in workouts}
    manual_strength_days: set[date] = set()
    if repo is not None and user_id is not None:
        days = [a.day for a in activities]
        for o in repo.query_observations(ObservationQuery(
            user_id=user_id, start_day=min(days) - timedelta(days=1),
            end_day=max(days) + timedelta(days=1), kind=ObservationKind.activity,
        )):
            if o.payload.get("type") == "set":
                if o.source == "manual":
                    manual_strength_days.add(o.day)
            elif _key(o) not in seen:
                workouts.append(_Workout(_key(o), o.day, o.timestamp,
                                         o.payload.get("duration_seconds"),
                                         _is_strength(o.payload.get("kind"))))
                seen.add(_key(o))
    if not any(w.phone for w in workouts):
        return activities, {}
    dropped = _duplicate_workouts(workouts, manual_strength_days)
    pulled = {(a.provider, a.external_id) for a in activities}
    same_as = {loser[1]: winner[1] for loser, winner in dropped.items()
               if winner is not None and winner in pulled}
    return [a for a in activities if (a.provider, a.external_id) not in dropped], same_as
