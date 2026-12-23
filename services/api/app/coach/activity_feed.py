"""The workouts that came in from a watch or phone, as the athlete sees them on the plan.

Not a copy of the provider's own app: one line per workout (what, when, how long, from
where) and what it meant for the programme, so someone who just synced can see what came
in. Each workout is listed once (`dedupe.without_duplicates`: the phone stores repeat
Garmin's), in-app logs are left out (they're already the plan's own sessions), and so are
the per-set records under a workout.

What it meant for the programme, from the plan itself:

- `session_id`: the plan workout it counted as (the sync marked it done; a workout done a
  day or two off its planned day keeps its planned date, the app shows both).
- `moving`: its minutes add to the week's walking minutes (app/coach/walks.py); the ones that
  filled a walk or a workout in are counted there already.
- `overlap`: a workout outside the plan that worked muscles the next open plan workout
  (that day or the day after, not yet past) trains too: the coach keeps ~48 h between them when it
  plans or changes a workout.
- `eased`: the plan workout it made lighter on arrival (app/coach/sport_ease.py), what the
  workout's Why says about it, and the version Undo needs.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app import clock
from app.coach.athlete_state import gets_moving, sport_muscles
from app.coach.chat_traits import clean_text
from app.data.dedupe import without_duplicates
from app.data.observation import ObservationQuery
from app.models import ObservationKind, SessionStatus

if TYPE_CHECKING:
    from app.data.exercise_db import ExerciseCatalog
    from app.data.repository import Repository
    from app.models import Observation, Plan, Session

MAX_DAYS = 120  # one request covers at most this many days (a plan's weeks fit)
_IN_APP = ("manual",)  # logged in Alpeak itself: already the plan's own sessions


def _kind(payload: dict) -> str:
    k = payload.get("kind")
    return str(getattr(k, "value", k) or "other")


def _session_muscles(session: Session, catalog: ExerciseCatalog) -> set[str]:
    out: set[str] = set()
    for p in session.prescriptions:
        ex = catalog.get(p.exercise_id)
        if ex is not None:
            out.update(ex.primary_muscles or [])
    return out


def _overlap(day: date, loaded: frozenset[str], plan: Plan | None,
             catalog: ExerciseCatalog) -> dict[str, Any] | None:
    """The next open plan workout, on the workout's day or the day after, that trains
    muscles it loaded."""
    if plan is None or not loaded:
        return None
    today = clock.today()
    for s in sorted(plan.all_sessions(), key=lambda s: s.date):
        if not max(day, today) <= s.date <= day + timedelta(days=1) or s.status != SessionStatus.planned:
            continue
        hit = sorted(loaded & _session_muscles(s, catalog))
        if hit:
            return {"session_id": s.id, "muscles": hit}
    return None


def _eased(plan: Plan | None, external_id: str) -> dict[str, Any] | None:
    """The plan workout this one made lighter (rule events.ease_after_sport.v1), with the
    plan version that change left (Undo applies while the plan is still at it)."""
    from app.coach.sport_ease import RULE

    for s in plan.all_sessions() if plan is not None else []:
        for w in s.why:
            if w.rule == RULE and w.facts.get("activity_id") == external_id:
                v = w.facts.get("version")
                return {"session_id": s.id, "text": w.text, "undo_version": v if isinstance(v, int) else None}
    return None


def activities(repo: Repository, user_id: str, start: date, end: date, *,
               plan: Plan | None, catalog: ExerciseCatalog,
               provider_names: dict[str, str]) -> list[dict[str, Any]]:
    """The imported workouts from `start` to `end`, newest first."""
    end = min(end, start + timedelta(days=MAX_DAYS))
    stored = repo.query_observations(ObservationQuery(
        user_id=user_id, start_day=start, end_day=end, kind=ObservationKind.activity))
    workouts: list[Observation] = [
        o for o in without_duplicates(stored)
        if o.payload.get("type") != "set" and o.source not in _IN_APP
    ]
    counted: dict[str, str] = {}
    if plan is not None:
        counted = {s.activity_id: s.id for s in plan.all_sessions() if s.activity_id}
        # A walk un-ticked leaves its recording to count on its own.
        counted |= {s.activity_id: s.id for s in plan.walk_sessions()
                    if s.activity_id and s.status == SessionStatus.done}
    out = []
    for o in sorted(workouts, key=lambda o: o.timestamp, reverse=True):
        p = o.payload
        kind = _kind(p)
        minutes = round((p.get("duration_seconds") or 0) / 60) or None
        session_id = counted.get(o.external_id)
        loaded = frozenset() if kind == "strength" or session_id else sport_muscles(
            p.get("sport"), p.get("name"), minutes or 0)
        out.append({
            "id": f"{o.source}:{o.external_id}",
            "source": o.source,
            "source_name": provider_names.get(o.source) or o.source.replace("_", " ").title(),
            "device": clean_text(p.get("device") or "", 60) or None,
            "day": o.day.isoformat(),
            "start": o.timestamp.isoformat(),
            # Typed on a device: one short plain line.
            "name": clean_text(p.get("name") or "", 80) or None,
            "sport": clean_text(p.get("sport") or "", 40) or None,
            "kind": kind,
            "minutes": minutes,
            "session_id": session_id,
            "moving": session_id is None and gets_moving(kind, p.get("sport"), p.get("name")),
            "overlap": None if session_id else _overlap(o.day, loaded, plan, catalog),
            "eased": None if session_id else _eased(plan, o.external_id),
        })
    return out
