"""Starting weights for upcoming workouts (DESIGN.md §9 calibration bridge, §7 first
workout; onboarding plan PR D).

Where a starting weight comes from, best evidence first:

1. **Your last workout.** A logged set is the newest real measurement: after the first
   logged workout, the next workouts start from it (and the next workout says so once:
   "Weights set from your last workout").
2. **What you told me** ("I know my weights": usual weight × reps on a main lift). Stored as
   a declared `known_weight:<lift>` trait; it wins over an estimate from older history
   (manual wins, §2.6), and gives way only to sets logged after it.
3. **Your history** (the profile's active `e1rm:<lift>` traits from Garmin or earlier logs).

Every source becomes the same number, an e1RM estimate per lift, and goes down the
existing path: `PlanningInputs.e1rm_estimates` → the planner's starting load (Epley
inverted at the bottom of the rep range plus the prescribed reps in reserve, 2.5 kg steps).
`refresh` re-derives the starting weights of the workouts still ahead without touching the
plan's structure: same exercises, sets, reps, effort and days.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app import i18n
from app.i18n import N_
from app.models import IntensityType, Plan, Prescription, SessionStatus, TraitSource
from app.models.effort import is_bodyweight
from app.models.plan import is_timed

#: A declared usual weight × reps on one lift: {"weight_kg", "reps", "exercise_id", "name"}.
KNOWN_PREFIX = "known_weight:"
#: Said once, on the next workout, after the first logged workout set its weights.
FROM_LAST_WORKOUT = N_("Weights set from your last workout")
#: Main lifts offered on "I know my weights".
MAX_LIFTS = 6
#: Reps a usual-weight entry may have (the e1RM estimate is poor past this).
MAX_REPS = 30


def norm(name: str) -> str:
    """The lift's key, as the planner matches e1RMs to exercises (same as planner._norm)."""
    from app.coach.planner import _norm

    return _norm(name)


def known_key(name: str) -> str:
    return KNOWN_PREFIX + norm(name)


def estimate_1rm(weight_kg: float, reps: int) -> float:
    """The same e1RM estimate the profile uses for logged sets (mean of Epley and Brzycki)."""
    from app.coach.extractors import E1RMExtractor

    return round(E1RMExtractor.estimate_1rm(reps, weight_kg), 2)


def load_for(e1rm: float, presc: Prescription) -> float | None:
    """The starting weight for `presc` at this e1RM, or None when it takes no chosen load
    (timed work, no rep range, an effort that isn't reps in reserve)."""
    if presc.rep_low is None or presc.intensity_type != IntensityType.rir or is_timed(presc):
        return None
    reps_to_failure = presc.rep_low + (presc.intensity_value or 0)
    load = round(e1rm / (1 + reps_to_failure / 30) / 2.5) * 2.5
    return load if load > 0 else None


def loadable(presc: Prescription) -> bool:
    """A weighted lift with reps: the kind that takes a starting weight."""
    return (presc.rep_low is not None and not is_timed(presc) and not is_bodyweight(presc)
            and presc.intensity_type == IntensityType.rir)


def _open(plan: Plan, today: date) -> list:
    return sorted(
        (s for s in plan.all_sessions()
         if s.date >= today and s.status in (SessionStatus.planned, SessionStatus.synced)),
        key=lambda s: s.date,
    )


def refresh(plan: Plan, e1rm: dict[str, float], sources: dict[str, str], *, today: date,
            logged: dict[str, float] | None = None, tell: bool = False) -> int:
    """Re-derive the starting weight of every exercise in the workouts still ahead from
    `e1rm` (normalized lift name -> kg; `sources` says "declared" or "measured") and
    `logged` (name -> e1RM of the latest logged sets in this plan, `plan_estimates`), which
    wins. A weight set from a log that no longer exists (the log was deleted) falls back to
    the profile's estimate, or goes. With `tell` (a workout was just logged), the first time
    a log sets weights the next workout carries FROM_LAST_WORKOUT. Exercises with no
    estimate keep whatever they had. Returns how many workouts changed. Pure."""
    logged = dict(logged or {})
    e1rm = {**e1rm, **logged}
    sources = {**sources, **dict.fromkeys(logged, "last_workout")}
    changed: list = []
    for s in _open(plan, today):
        touched = False
        for p in s.prescriptions:
            key = norm(p.display_name)
            kg = e1rm.get(key)
            load = load_for(kg, p) if kg and loadable(p) else None
            if load is None:
                if p.start_from == "last_workout":  # its log is gone
                    p.start_kg = p.start_from = None
                    p.why[:] = [w for w in p.why if w.rule != "load.e1rm_start.v1"]
                    touched = True
                continue
            source = sources.get(key, "measured")
            if p.start_kg != load or p.start_from != source:
                p.start_kg = load
                p.start_from = source
                _set_load_why(p, load, source)
                touched = True
        if touched:
            changed.append(s)
    for s in plan.all_sessions():  # a note whose weights went with a deleted log
        if s.load_note and not any(p.start_from == "last_workout" for p in s.prescriptions):
            s.load_note = None
            if s not in changed:
                changed.append(s)
    if tell and logged and not plan.load_note_told:
        nxt = next((s for s in changed
                    if any(p.start_from == "last_workout" for p in s.prescriptions)), None)
        if nxt is not None:
            for s in plan.all_sessions():
                s.load_note = None
            nxt.load_note = i18n._(FROM_LAST_WORKOUT)
            plan.load_note_told = True
    return len(changed)


def _set_load_why(p: Prescription, load: float, source: str) -> None:
    """The decision trace says where the weight came from (rule load.e1rm_start.v1),
    replacing the earlier entry in place."""
    from app.coach.planner import BOOK, in_reserve

    variant = {"declared": "declared", "last_workout": "logged"}.get(source)
    entry = BOOK.rule("load.e1rm_start.v1").trace(
        variant, kind="load", kg=float(load), reps=p.rep_low or 0,
        in_reserve=in_reserve(p.intensity_value),
    )
    at = next((i for i, w in enumerate(p.why) if w.rule == entry.rule), None)
    if at is None:
        p.why.append(entry)
    else:
        p.why[at] = entry


def main_lifts(plan: Plan, today: date, *, limit: int = MAX_LIFTS) -> list[Prescription]:
    """The plan's main weighted lifts, one per exercise, in the order they first come up in
    the workouts ahead (each workout's first exercises are its main lifts)."""
    sessions = _open(plan, today) or sorted(plan.all_sessions(), key=lambda s: s.date)
    seen: dict[str, tuple[int, int, Prescription]] = {}
    for si, s in enumerate(sessions):
        for pi, p in enumerate(s.prescriptions):
            if loadable(p) and norm(p.display_name) not in seen:
                seen[norm(p.display_name)] = (pi, si, p)
    ranked = sorted(seen.values(), key=lambda t: (t[0], t[1]))
    return [p for _, _, p in ranked[:limit]]


def known_value(trait_value: Any) -> tuple[float, int] | None:
    """(weight_kg, reps) from a stored known_weight trait value, or None if unusable."""
    if not isinstance(trait_value, dict):
        return None
    try:
        kg = float(trait_value.get("weight_kg"))
        reps = int(trait_value.get("reps"))
    except (TypeError, ValueError):
        return None
    if kg <= 0 or not 0 < reps <= MAX_REPS:
        return None
    return kg, reps


def refresh_latest(repo, user_id: str, *, today: date | None = None,
                   tell: bool = False) -> int:
    """Re-derive the starting weights of the athlete's latest plan from their current
    profile and the sets logged in that plan (I/O wrapper around `refresh`,
    version-checked). `tell`: a workout was just logged. Returns workouts changed."""
    from app.coach import plan_service
    from app.coach.profile import ProfileService

    plans = repo.list_plans(user_id)
    if not plans:
        return 0
    plan = max(plans, key=lambda p: p.created_at)
    profile = ProfileService(repo)
    inputs = profile.get_planning_inputs(user_id)
    e1rm = {norm(k.split(":", 1)[-1]): float(v)
            for k, v in inputs.e1rm_estimates.items() if v and v > 0}
    sources = dict(inputs.e1rm_sources)
    declared_at = {t.key[len(KNOWN_PREFIX):]: t.last_seen
                   for t in profile.get_all_traits(user_id)
                   if t.key.startswith(KNOWN_PREFIX) and t.source == TraitSource.declared}
    day = today or date.today()
    # Nothing to change: no write, so the plan's version only moves when weights do.
    trial = plan.model_copy(deep=True)
    logged = plan_estimates(trial, declared_at)
    if not refresh(trial, e1rm, sources, today=day, logged=logged, tell=tell):
        return 0
    count = 0

    def _mut(p: Plan) -> None:
        nonlocal count
        count = refresh(p, e1rm, sources, today=day, logged=plan_estimates(p, declared_at),
                        tell=tell)

    plan_service.update_plan(repo, plan.id, _mut)
    return count


def plan_estimates(plan: Plan, declared_at: dict | None = None) -> dict[str, float]:
    """name -> e1RM of the latest logged sets with a weight on each lift in this plan:
    Epley over the reps done plus the reps left in the tank (the logged RPE, else the
    prescription's target), so at the next prescription it gives back the same weight for
    the same effort, a little more when the athlete beat the bottom of the range. Any rep
    count up to MAX_REPS counts (the profile's e1RM only takes sets of 10 or fewer). A lift
    whose usual weight was declared after its latest log keeps the declared one."""
    declared_at = declared_at or {}
    latest: dict[str, tuple] = {}
    for s in plan.all_sessions():
        for p in s.prescriptions:
            for a in p.actuals:
                kg, reps = a.weight_kg, a.reps
                if not kg or not reps or kg <= 0 or not 0 < reps <= MAX_REPS:
                    continue
                left = (10 - a.rpe) if a.rpe is not None else (
                    p.intensity_value if p.intensity_type == IntensityType.rir else 0)
                e1rm = kg * (1 + (reps + max(0.0, float(left or 0))) / 30)
                when = a.performed_at or plan.updated_at
                key = norm(p.display_name)
                if key not in latest or when >= latest[key][0]:
                    latest[key] = (when, round(e1rm, 2))
    out = {}
    for key, (when, e1rm) in latest.items():
        said = declared_at.get(key)
        if said is not None and said > when:
            continue
        out[key] = e1rm
    return out


def first_guess(presc: Prescription) -> float | None:
    """A light first guess at the weight for a lift with nothing known yet: no history, no
    weight given, nothing logged (load.first_guess.v1). By equipment and by lower body,
    other multi-joint or single-joint lift. None when the lift has a starting weight already,
    takes no chosen load (timed, bodyweight) or the catalog doesn't know it. Shown as a guess, never stored as a starting weight: the first set
    corrects it, and the logged sets set the next workouts' weights."""
    from app import rulebook
    from app.data.exercise_db import get_catalog

    if presc.start_kg is not None or not loadable(presc):
        return None
    ex = get_catalog().get(presc.exercise_id)
    if ex is None or not ex.equipment:
        return None
    then = rulebook.get().rule("load.first_guess.v1").then
    table = then["kg"].get(ex.equipment)
    if table is None:
        return None
    pattern = ex.movement_pattern.value if ex.movement_pattern else None
    if ex.mechanic == "isolation" or pattern == "isolation":
        kind = "isolation"
    elif pattern in then["lower_patterns"] and "lower" in table:
        kind = "lower"
    else:
        kind = "compound"
    return float(table[kind])
