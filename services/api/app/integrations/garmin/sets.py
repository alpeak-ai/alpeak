"""Garmin exercise sets → `PerformedSet`s, shared by both pull paths (Connect and the
Personal API return the same `exerciseSets` shape).

A strength activity's sets alternate ACTIVE and REST entries in the order they happened.
Each REST entry's duration is the rest the athlete actually took after the preceding
ACTIVE set (between sets, or before the next exercise after an exercise's last set), so it
is folded onto that set as `rest_seconds`. Consecutive REST entries add up.
"""

from __future__ import annotations

from app.models import PerformedSet


def _as_int(value):
    try:
        return round(float(value))
    except (TypeError, ValueError):
        return None


def _grams_to_kg(value):
    g = _as_int(value)
    return round(g / 1000.0, 1) if g else None


def parse_exercise_sets(raw_sets: list[dict] | None) -> list[PerformedSet]:
    out: list[PerformedSet] = []
    for s in raw_sets or []:
        kind = (s.get("setType") or "").upper()
        if kind == "REST":
            secs = _as_int(s.get("duration"))
            if out and secs:
                prev = out[-1]
                prev.rest_seconds = (prev.rest_seconds or 0) + secs
            continue
        if kind not in ("ACTIVE", ""):
            continue
        name = None
        exercises = s.get("exercises") or []
        if exercises:
            name = (exercises[0].get("name") or exercises[0].get("category") or "").lower() or None
        out.append(
            PerformedSet(
                exercise_name=name,
                reps=_as_int(s.get("repetitionCount")),
                weight_kg=_grams_to_kg(s.get("weight")),
                duration_seconds=_as_int(s.get("duration")),
            )
        )
    return out
