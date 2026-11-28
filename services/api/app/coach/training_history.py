"""Raw training history for the coach, on demand (DESIGN.md §5, §8 tools).

The profile holds what planning needs as aggregates (sessions/week, weekly sets per
movement pattern, e1RM on key lifts). The per-exercise detail behind them (how often each
lift was done, the best recent set, when it was last trained) is raw data, not a trait:
the coach reads it through the `get_training_history` tool when a question needs it
("how is my bench going?", "when did I last deadlift?").
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from app.data.dedupe import effective_observations
from app.data.observation import ObservationQuery
from app.data.repository import Repository
from app.models import Observation, ObservationKind

from .extractors import E1RMExtractor, ExtractionContext, movement_pattern, weekly_sets_by_pattern

MAX_EXERCISES = 30
MAX_ACTIVITIES = 20


def training_history(
    observations: list[Observation],
    *,
    as_of: date,
    weeks: int = 12,
    exercise: str = "",
    user_id: str = "",
) -> dict[str, Any]:
    """Per-exercise stats, weekly sets per movement pattern and recent non-lifting activities
    over the last `weeks` weeks. `exercise` filters exercises by a case-insensitive substring."""
    start = as_of - timedelta(weeks=weeks)
    recent = [o for o in observations if start < o.day <= as_of]
    ctx = ExtractionContext(user_id=user_id, observations=recent)
    sets = [s for s in ctx.extracted_sets if s.exercise_name]

    needle = exercise.strip().lower()
    days: dict[str, set[date]] = defaultdict(set)
    count: dict[str, int] = defaultdict(int)
    best: dict[str, tuple[float, dict[str, Any]]] = {}
    for s in sets:
        name = s.exercise_name or ""
        if needle and needle not in name.lower():
            continue
        days[name].add(s.day)
        count[name] += 1
        if s.weight_kg and s.reps and 0 < s.reps <= 12:
            e1rm = E1RMExtractor.estimate_1rm(s.reps, s.weight_kg)
            if name not in best or e1rm > best[name][0]:
                best[name] = (e1rm, {
                    "date": s.day.isoformat(), "weight_kg": s.weight_kg, "reps": s.reps,
                    **({"rpe": s.rpe} if s.rpe is not None else {}),
                })

    ranked = sorted(days, key=lambda n: (len(days[n]), count[n]), reverse=True)
    exercises = [
        {
            "exercise": n,
            "pattern": movement_pattern(n) or "other",
            "sessions": len(days[n]),
            "sets": count[n],
            "last_done": max(days[n]).isoformat(),
            **({"best_set": best[n][1], "e1rm_kg": round(best[n][0], 1)} if n in best else {}),
        }
        for n in ranked[:MAX_EXERCISES]
    ]

    by_pattern, _ = weekly_sets_by_pattern(sets)
    activities = sorted(
        (
            o for o in recent
            if o.kind == ObservationKind.activity and o.payload.get("type") != "set"
            and str(getattr(o.payload.get("kind"), "value", o.payload.get("kind"))) != "strength"
        ),
        key=lambda o: o.timestamp, reverse=True,
    )
    return {
        "ok": True,
        "window": {"from": (start + timedelta(days=1)).isoformat(), "to": as_of.isoformat(), "weeks": weeks},
        "strength_sessions": len({s.day for s in sets}),
        "exercises": exercises,
        "exercises_total": len(ranked),
        "weekly_sets_by_pattern": by_pattern,
        "other_activities": [
            {
                "date": o.day.isoformat(),
                "name": o.payload.get("name"),
                "sport": o.payload.get("sport") or str(getattr(o.payload.get("kind"), "value", o.payload.get("kind"))),
                "minutes": round((o.payload.get("duration_seconds") or 0) / 60),
            }
            for o in activities[:MAX_ACTIVITIES]
        ],
    }


def training_history_for(
    repo: Repository, user_id: str, *, as_of: date, weeks: int = 12, exercise: str = ""
) -> dict[str, Any]:
    """`training_history` over the athlete's stored observations."""
    observations = effective_observations(repo, ObservationQuery(
        user_id=user_id, start_day=as_of - timedelta(weeks=weeks), end_day=as_of,
    ))
    return training_history(observations, as_of=as_of, weeks=weeks, exercise=exercise, user_id=user_id)
