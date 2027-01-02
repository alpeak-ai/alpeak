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

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from statistics import median
from typing import Any, NamedTuple

from app import clock, i18n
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
    day = today or clock.today()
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


#: The athlete a plan is being built for (`planning_for`): while the planner builds, the
#: guesses it reads to fit workouts in their time (lighter sets before a lift) are theirs.
_PLANNING_FOR: ContextVar[Any] = ContextVar("planning_for", default=None)


@contextmanager
def planning_for(user: Any) -> Iterator[None]:
    """Inside, a first guess with no athlete given is `user`'s (load.first_guess.v2)."""
    token = _PLANNING_FOR.set(user)
    try:
        yield
    finally:
        _PLANNING_FOR.reset(token)


#: Primary muscles that make a single-joint lift a lower-body one (load.first_guess.v2).
_LOWER_MUSCLES = {"quadriceps", "hamstrings", "glutes", "calves", "adductors", "abductors"}
#: Small single-joint upper-body work: raises for the shoulders, wrists, neck.
_SMALL_MUSCLES = {"shoulders", "forearms", "neck"}
#: Half press, half elbow extension: the extension limits the weight.
_PART_EXTENSION = {"jm_press", "decline_close_grip_bench_to_skull_crusher"}


def _kind(ex) -> str:
    """The rule's kind of lift: the movement pattern for multi-joint lifts, else which body
    part a single-joint lift works (load.first_guess.v2). A press led by the triceps (close
    grip, floor press) is filed under pattern `isolation`, the muscle it is picked for, but
    it is lifted like a press, not like a curl."""
    pattern = ex.movement_pattern.value if ex.movement_pattern else "other"
    muscles = set(ex.primary_muscles)
    if (ex.mechanic == "compound" and pattern == "isolation" and "triceps" in muscles
            and "chest" in ex.secondary_muscles and ex.id not in _PART_EXTENSION):
        return "triceps_press"
    if ex.mechanic == "isolation" or pattern in ("isolation", "other"):
        if pattern in ("core", "rotation"):
            return "core"
        if "calves" in muscles:
            return "calves"
        if "traps" in muscles:
            return "traps"
        if muscles & _LOWER_MUSCLES:
            return "isolation_lower"
        if muscles & _SMALL_MUSCLES:
            return "isolation_small"
        return "isolation_upper"
    if pattern == "rotation":
        return "core"
    return pattern


def _lower(ex, kind: str) -> bool:
    """Lower-body work, where the gap between women and men is smaller."""
    return kind in ("squat", "hinge", "lunge", "calves", "isolation_lower") or (
        kind not in ("core", "carry") and bool(set(ex.primary_muscles) & _LOWER_MUSCLES))


def guess_e1rm(ex, user=None) -> float | None:
    """An estimate of this athlete's best single on `ex` with nothing measured
    (load.first_guess.v2): a share of body weight for an adult starting out by kind of lift,
    adjusted for the equipment (one dumbbell, a leg-press sled, one arm), scaled to body
    size by mass^(2/3), then for sex, training level and age. Missing answers fall back to
    the rule's defaults. None when the rule has no share for this lift."""
    from app import rulebook

    then = rulebook.get().rule("load.first_guess.v2").then
    kind = _kind(ex)
    share = then["share_of_body_weight"].get(kind)
    eq = then["equipment"].get(ex.equipment)
    if share is None or eq is None:
        return None
    lower = _lower(ex, kind)
    factor = float(eq["lower"] if lower and kind != "isolation_lower" and "lower" in eq
                   else eq["factor"])
    if ex.unilateral and not eq.get("per_implement"):
        factor *= float(then["one_side"])
    sex = getattr(user, "sex", None) if user is not None else None
    sex = sex if sex in ("male", "female") else "unknown"
    body = getattr(user, "body_mass_kg", None) if user is not None else None
    body = float(body or then["default_body_mass_kg"][sex])
    ref = float(then["reference_body_mass_kg"])
    size = ref * (body / ref) ** float(then["size_exponent"])
    by_sex = then["sex"][sex]["lower" if lower else "upper"]
    level = getattr(getattr(user, "experience_level", None), "value", None) or "beginner"
    by_level = then["level"].get(level, 1.0)
    band = user.age_group() if user is not None else None
    by_age = then["age"].get(band or "", 1.0)
    low = 1.0
    if user is not None and level in ("beginner",):
        from app.coach.planner import starts_low

        if starts_low(user, level) and band not in then["age"]:
            low = float(then["starts_low"])
    return float(share) * factor * size * float(by_sex) * float(by_level) * float(by_age) * low


def snap(kg: float, equipment: str | None, kind: str = "compound", *,
         cap: float | None = None) -> float:
    """`kg` as a weight the equipment comes in (load.first_guess.v2 `steps`): the nearest
    step, never under the lightest (an empty bar, the lightest dumbbell or stack plate),
    never over `cap` (the heaviest dumbbell they have)."""
    from app import rulebook

    steps = rulebook.get().rule("load.first_guess.v2").then["steps"].get(equipment or "")
    if steps is None:
        return round(kg / 2.5) * 2.5
    if "sizes" in steps:  # kettlebells: the sizes they are made in
        sizes = [float(x) for x in steps["sizes"] if cap is None or x <= cap] or [
            float(steps["sizes"][0])]
        return min(sizes, key=lambda x: (abs(x - kg), x))
    lightest = float(steps["min"].get(kind, steps["min"]["compound"]))
    step = float(steps["step"])
    if "fine_below" in steps and kg < float(steps["fine_below"]):
        step = float(steps["fine_step"])
    out = max(lightest, round(kg / step) * step)
    if cap is not None and out > cap:
        out = max(lightest, cap)
    return float(out)


def first_guess(presc: Prescription, user=None,
                strength: dict[str, float] | None = None) -> float | None:
    """A first guess at the weight for a lift with nothing known yet: no history, no weight
    given, nothing logged (load.first_guess.v2). The estimated best single for this athlete
    (`guess_e1rm`), moved by how strong they are on similar lifts (`strength`, from
    `known_strength`), at the prescription's reps and reps in reserve, a little under it, in a
    weight the equipment comes in. None when the lift has a starting weight already, takes
    no chosen load (timed, bodyweight) or the catalog doesn't know it. Shown as a guess,
    never stored as a starting weight: the first set corrects it, and the logged sets set
    the next workouts' weights."""
    from app import rulebook
    from app.data.exercise_db import get_catalog

    if presc.start_kg is not None or not loadable(presc):
        return None
    ex = get_catalog().get(presc.exercise_id)
    if ex is None or not ex.equipment:
        return None
    if user is None:
        user = _PLANNING_FOR.get()
    e1rm = guess_e1rm(ex, user)
    if e1rm is None:
        return None
    then = rulebook.get().rule("load.first_guess.v2").then
    e1rm *= (strength or {}).get(_family(ex, then), 1.0)
    reps_to_failure = (presc.rep_low or 0) + (presc.intensity_value or 0)
    kg = e1rm / (1 + reps_to_failure / 30) * float(then["under_by"])
    cap = getattr(user, "dumbbell_max_kg", None) if ex.equipment in ("dumbbell", "kettlebell") else None
    return snap(kg, ex.equipment, "isolation" if ex.mechanic == "isolation" else "compound",
                cap=float(cap) if cap else None)


def _family(ex, then: dict) -> str:
    """The kind of lift whose known weights say something about `ex`: its own, or the one it
    is a version of (a close-grip press is a press)."""
    kind = _kind(ex)
    return then["similar"]["counts_as"].get(kind, kind)


def known_strength(plan: Plan, user) -> dict[str, float]:
    """kind of lift -> how this athlete's known weights in the plan compare with the first
    guess for the same exercises (1.5 = half as strong again as guessed), the middle one when
    there are several (load.first_guess.v2 `similar`): someone pressing 24 kg dumbbells on an
    incline doesn't start a close-grip press from their body weight and level alone."""
    from app import rulebook
    from app.data.exercise_db import get_catalog

    then = rulebook.get().rule("load.first_guess.v2").then
    similar = then["similar"]
    latest: dict[str, Prescription] = {}
    for s in sorted(plan.all_sessions(), key=lambda s: s.date):
        latest.update({p.exercise_id: p for p in s.prescriptions if p.start_kg and loadable(p)})
    ratios: dict[str, list[float]] = {}
    for p in latest.values():
        ex = get_catalog().get(p.exercise_id)
        if ex is None or ex.equipment in similar["not_from"] or _family(ex, then) not in similar["kinds"]:
            continue
        guess = guess_e1rm(ex, user)
        if guess:
            known = (p.start_kg or 0) * (1 + ((p.rep_low or 0) + (p.intensity_value or 0)) / 30)
            ratios.setdefault(_family(ex, then), []).append(known / guess)
    return {kind: min(max(median(r), similar["min"]), similar["max"]) for kind, r in ratios.items()}


def last_lifted(plan: Plan) -> dict[str, list[tuple[date, float]]]:
    """display name -> the weights logged for it in this plan, as (workout's day, kg)."""
    out: dict[str, list[tuple[date, float]]] = {}
    for s in plan.all_sessions():
        for p in s.prescriptions:
            if p.actuals and p.actuals[-1].weight_kg is not None:
                out.setdefault(p.display_name, []).append((s.date, p.actuals[-1].weight_kg))
    return out


class Known(NamedTuple):
    """What a plan already says about the weights its athlete uses."""

    lifted: dict[str, list[tuple[date, float]]]
    strength: dict[str, float]


def known_weights(plan: Plan, user) -> Known:
    return Known(last_lifted(plan), known_strength(plan, user))


def weight_to_try(presc: Prescription, user, known: Known, day: date) -> float | None:
    """The weight to try for a lift with no starting weight, on `day`: what they lifted last
    time in this plan (`last_lifted`), else a first guess. The app fills in the same weight
    (loadToLift in apps/web/src/lib/plan.ts), so what it says and what it fills in agree."""
    guess = first_guess(presc, user, known.strength)
    if presc.start_kg is not None or not loadable(presc):
        return guess
    before = [x for x in known.lifted.get(presc.display_name, ()) if x[0] < day]
    return max(before, key=lambda x: x[0])[1] if before else guess


def stamp_guesses(plan: Plan, user) -> Plan:
    """Work out the weight to try for every prescription with no starting weight, for this
    athlete (what they lifted last, else a first guess from their body weight, sex, level, age
    and known weights on similar lifts; `user` None = the rule's defaults) and keep it on the
    prescription, where `Prescription.guess_kg` reads it. Called whenever a plan is built,
    read or saved, so it follows the log and the profile. Returns the plan."""
    known = known_weights(plan, user)
    for s in plan.all_sessions():
        for p in s.prescriptions:
            p.first_guess_kg = weight_to_try(p, user, known, s.date)
    return plan
