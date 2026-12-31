"""Planner — deterministic program generation.

The LLM gathers intake and *proposes* parameters; this module *assembles and validates*
the actual plan (exercise selection, sets/reps/intensity, progression, deloads, dates).
Keeping the numbers here is what makes plans coherent, safe, and reproducible.
"""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import cache, lru_cache

from app import clock, i18n, rulebook
from app.coach import capability, hard_efforts, mobility, novelty, plan_length, rest, safety
from app.coach.plan_brief import FOCUS_PICKS, SEATED_NOTE, PlanBrief
from app.data.exercise_db import ExerciseCatalog, current_name, fits
from app.models import (
    Block,
    Discipline,
    Exercise,
    ExerciseOption,
    IntensityType,
    MovementPattern,
    NewExercise,
    Plan,
    PlanningInputs,
    Prescription,
    ProgressionRule,
    Session,
    UserModel,
    Week,
    Why,
)
from app.models.body import ActivityLevel, LifeStage, bmi
from app.models.goal import GoalKind
from app.models.plan import HOLD_SECONDS, WarmUpStyle, drop_why, estimate_session_seconds
from app.models.profile import WEEKDAYS
from app.models.structured_profile import exercise_phrase, never_match

logger = logging.getLogger("alpeak.planner")

MP = MovementPattern
BOOK = rulebook.get()


@dataclass(frozen=True)
class PlanParams:
    """Fixed program parameters for the science-based full-body default — the planner's
    only methodology (no user-selectable variants)."""

    rep_low: int = 6
    rep_high: int = 12
    sets: int = 3
    rir: float = 1.0
    exercises_per_session: int = 5
    include_power: bool = False
    tempo: str | None = None
    # Goal-specific: isolation rep range (None = derived from the compound range), sets on
    # each session's first (main) lift.
    isolation_rep_low: int | None = None
    isolation_rep_high: int | None = None
    main_sets: int | None = None
    # Cap from the athlete's session window (fit_count): the session stops at this many.
    max_exercises: int | None = None
    # The goal band the dose rules were picked for (rest.goal_band).
    band: str = "hypertrophy"


_COUNT = BOOK.rule("time.exercise_count.v1")
#: Accessories that fill a window the day's patterns leave short, by day type: each group
#: is one muscle's staples, the first the athlete's kit allows taken.
_FILL: dict[str, list[list[str]]] = {k: [list(g) for g in v]
                                     for k, v in dict(_COUNT["fill"]).items()}


def _band_params(band: str) -> PlanParams:
    """A goal band's dose from the rule book (DESIGN.md §9-10): heavier, lower-rep main
    lifts with more in reserve for strength; 6-12 near failure for hypertrophy; higher reps
    for conditioning / general fitness / fat loss; each with its own accessory range."""
    main = BOOK.pick("dose", goal_band=band, lift="compound")
    iso = BOOK.pick("dose", goal_band=band, lift="isolation")
    extra = [r for r in BOOK.rules if r.domain == "volume" and r.when.get("goal_band") == band]
    return PlanParams(
        rep_low=int(main["rep_low"]), rep_high=int(main["rep_high"]), sets=int(main["sets"]),
        rir=float(main["rir"]), exercises_per_session=int(_COUNT["default"]),
        isolation_rep_low=int(iso["rep_low"]), isolation_rep_high=int(iso["rep_high"]),
        main_sets=int(extra[0]["main_sets"]) if extra else None, band=band,
    )


#: What each goal band trains, from the dose rules (dose.<band>.<lift>.v1).
GOAL_PARAMS: dict[str, PlanParams] = {band: _band_params(band) for band in rest.BANDS}
DEFAULT_PARAMS = GOAL_PARAMS[rest.HYPERTROPHY]

#: Exercises per session before trimming to the athlete's session length.
MAX_EXERCISES_PER_SESSION = int(_COUNT["long"])
MIN_EXERCISES_PER_SESSION = int(_COUNT["min"])


def params_for(goal: str | None, session_minutes: int | None = None) -> PlanParams:
    """The program parameters for the athlete's goal; a long session window allows more
    exercises (the planner then trims each session to fit the window)."""
    params = GOAL_PARAMS[rest.goal_band(goal)]
    if session_minutes:
        n = MAX_EXERCISES_PER_SESSION if session_minutes >= _COUNT["long_minutes"] else (
            int(_COUNT["medium"]) if session_minutes >= _COUNT["medium_minutes"]
            else params.exercises_per_session
        )
        params = replace(params, exercises_per_session=n)
    return params


# The profile's undertrained main patterns ("squat", "hinge", "push", "pull") as movement
# patterns the planner puts first in every session that can take them.
_UNDERTRAINED_PATTERNS: dict[str, list[MovementPattern]] = {
    "squat": [MovementPattern.squat],
    "hinge": [MovementPattern.hinge],
    "push": [MovementPattern.horizontal_push],
    "pull": [MovementPattern.horizontal_pull],
}

_ORDER = BOOK.rule("selection.pattern_order.v1")
#: Each whole-body workout's movements in order, one list per workout of the week.
FULL_DAYS: list[list[MovementPattern]] = [[MP(p) for p in day] for day in _ORDER["full"]]

#: Default weekday spread per sessions-a-week (schedule.spread.v1).
_WEEKDAYS: dict[int, list[int]] = {
    int(n): list(days) for n, days in BOOK.rule("schedule.spread.v1").then.items()
}
_DAYS = BOOK.rule("frequency.default_days.v1")


def default_weekdays(days: int) -> list[int]:
    """The standard weekday spread (0 = Monday) for `days` sessions a week."""
    return list(_WEEKDAYS.get(days, _WEEKDAYS[int(_DAYS["days"])]))


def splits_upper_lower(days: int) -> bool:
    """True when `days` a week is trained as split days rather than whole-body."""
    return days >= int(BOOK.rule("split.upper_lower.v1")["from_days"])


#: The setup's split choices from 4 days a week: the coach's pick (upper/lower), upper/lower,
#: or push/pull/legs (split.push_pull_legs.v1). Whole body every day can't keep a muscle
#: from being trained two days running, so it isn't one of them.
SPLIT_CHOICES = ("auto", "upper_lower", "ppl")


def wants_ppl(days: int, choice: str | None) -> bool:
    """Push/pull/legs days: asked for, and enough days a week for a split."""
    return choice == "ppl" and days >= int(BOOK.rule("split.push_pull_legs.v1")["from_days"])


def day_kinds(days: int, choice: str | None = None) -> list[str]:
    """What each workout of the week trains, slot by slot: "full" up to 3 days a week
    (split.full_body.v1), else upper and lower days in turn (split.upper_lower.v1), or push,
    pull and legs days when the athlete asked for them (split.push_pull_legs.v1)."""
    if not splits_upper_lower(days):
        return ["full"] * days
    if wants_ppl(days, choice):
        table = BOOK.rule("split.push_pull_legs.v1")["days"]
        kinds = table.get(str(days))
        if kinds is None:
            top = table[max(table, key=int)]
            kinds = [top[i % len(top)] for i in range(days)]
        return [str(k) for k in kinds]
    return ["upper" if slot % 2 == 0 else "lower" for slot in range(days)]


_LOWER_MAIN = BOOK.rule("selection.lower_main_every_full_day.v1")
_LOWER_KEEP = frozenset({MP.squat, MP.hinge})


_TRUNK = BOOK.rule("selection.trunk_every_full_day.v1")


def _full_day_order(
    day: int, constraints: _Constraints, workable: Callable[[MovementPattern], bool],
) -> list[MovementPattern]:
    """A whole-body workout's movements in order, only those with something to pick: legs, a
    push and a pull first, so a workout of three exercises still trains all three
    (selection.pattern_order.v1), and one trunk exercise in reach of any longer one
    (selection.trunk_every_full_day.v1)."""
    order = [p for p in _lead_first(FULL_DAYS[day % len(FULL_DAYS)], constraints) if workable(p)]
    # A sore knee keeps the hinge as every day's main leg lift; its knee-friendly squats
    # (safety.spares_knee) come as extra leg work, not in the hinge's place.
    order = _legs_push_pull_first(order, lambda p: p not in constraints.knee_only_patterns)
    trunk = next((MP(p) for p in _TRUNK["patterns"] if workable(MP(p))), None)
    if trunk is not None:
        order.insert(int(_TRUNK["min_exercises"]) - 1, trunk)
    return order


def _lead_first(order: list[MovementPattern], constraints: _Constraints) -> list[MovementPattern]:
    """Undertrained patterns lead every session that can take them (a full-body day 3
    that rotated squat and hinge out would otherwise skip them all week)."""
    lead = [p for p in constraints.lead_patterns if p in order]
    return lead + [p for p in order if p not in lead]


# Category preference for main-slot selection: plain strength staples first, then
# powerlifting/olympic compounds, with plyometric/strongman novelties last. Stable sort
# keeps the catalog's curated-first order within a tier.
_STAPLES = BOOK.rule("selection.staples_first.v1")
_CATEGORY_RANK: dict[str, int] = dict(_STAPLES["rank"])
_NEVER_STAPLES = frozenset({"plyometrics", "strongman"})
_WEEK_MIX = BOOK.rule("novelty.week_mix.v1")


def _staples(pattern: MovementPattern, band: str) -> list[list[str]]:
    """The well-known exercises for a movement, in order (selection.staples_first.v1): the
    goal's own first, then everyone's."""
    lists = [_STAPLES["strength_picks"]] if band == rest.STRENGTH else []
    return [list(by_pattern.get(pattern.value, [])) for by_pattern in [*lists, _STAPLES["picks"]]]


def _with_weights(candidates: list[Exercise]) -> list[Exercise]:
    """With weights at hand, not the version without any (selection.staples_first.v1)."""
    return [c for c in candidates if c.equipment != "body only"] or candidates


def _same_every_day(pattern: MovementPattern, band: str, constraints: _Constraints) -> bool:
    """Is the same exercise for this movement what they need each time it comes round? For
    getting stronger the main lifts are the practice; and some want few changes."""
    return (constraints.appetite == "low"
            or (band == rest.STRENGTH and pattern.value in _STAPLES["strength_picks"]))


def _liked_first(liked: list[Exercise], others: list[Exercise], *, mix: bool) -> list[Exercise]:
    """The exercises for one movement, one after the other over the week: the ones they like,
    then the others (selection.liked_first.v1). `mix`: these are the well-known ones, so each
    time the equipment used least so far; else the catalog's order, best known first."""
    out = list(liked)
    left = [c for c in dict.fromkeys(c.id for c in others) if c not in {x.id for x in out}]
    by_id = {c.id: c for c in others}
    used = Counter(c.equipment for c in out)
    while left:
        ex = by_id[min(left, key=lambda i: used[by_id[i].equipment]) if mix else left[0]]
        left.remove(ex.id)
        used[ex.equipment] += 1
        out.append(ex)
    return out


def for_strength(goal: str | None) -> bool:
    return params_for(goal).band == rest.STRENGTH


def _repeats_too_often(ex: Exercise, slot: int, pattern: MovementPattern,
                       constraints: _Constraints) -> bool:
    """Did last programme give `ex` for this movement on more days than their taste for new
    exercises allows (novelty.week_mix.v1)? It keeps the first of them."""
    history, most = constraints.history, most_a_week(constraints.appetite)
    if history is None:
        return False
    days = [d for d in range(slot)
            if history.slots.get(novelty.slot_key(d, pattern.value)) == ex.id]
    return len(days) >= most


def most_a_week(appetite: str | None) -> int:
    """How often exercises that look alike (`looks_like`) may come up in a week."""
    most = _WEEK_MIX["most"]
    return int(most.get(appetite or "moderate", most["moderate"]))


def looks_like(ex: Exercise) -> tuple[str, str]:
    """What makes two exercises feel the same to the person doing them: the same movement (or
    muscle, for a small exercise) with the same equipment. Two dumbbell rows look alike, a
    dumbbell row and a cable row don't, nor a deadlift and a hip thrust, which work other
    leg muscles. Without equipment, each is its own."""
    muscle = ex.primary_muscles[0] if ex.primary_muscles else ""
    does = ex.movement_pattern.value if ex.movement_pattern else ex.id
    if ex.movement_pattern not in _TRUNK_REGION and _named_by_muscle(ex):
        does = muscle
    elif ex.movement_pattern in _LOWER_REGION:
        does = f"{does} {muscle}"
    return does, ex.id if ex.equipment in (None, "body only") else str(ex.equipment)


def _selection_rank(ex: Exercise) -> int:
    return _CATEGORY_RANK.get(ex.category, int(_STAPLES["default_rank"]))


#: Exercise id -> its place among the well-known ones for its movement or muscle.
_STAPLE_PLACE = {i: n for ids in [*(g for groups in _FILL.values() for g in groups),
                                  *_STAPLES["picks"].values()] for n, i in enumerate(ids)}


def staple_rank(ex: Exercise) -> int:
    """How well known `ex` is (selection.staples_first.v1, time.exercise_count.v1), 0
    first; the exercises on neither list, and the versions with bands, come after all that are."""
    last = len(_STAPLE_PLACE)
    return last if "bands" in ex.needs else _STAPLE_PLACE.get(ex.id, last)


def _next_monday(today: date) -> date:
    return today + timedelta(days=(0 - today.weekday()) % 7)


def needs_ramp(user: UserModel, inputs: PlanningInputs | None) -> bool:
    """Coming back after a break (said, or seen in their history): the plan opens with a
    ramp-up week (ramp.return.v1)."""
    return user.experience_level == "returning" or bool(
        inputs is not None and (inputs.detraining_flag or (inputs.ramp or 1.0) < 1.0)
    )


def plan_weeks(length: plan_length.Length, user: UserModel,
               inputs: PlanningInputs | None) -> int:
    """How many weeks a plan of `length` has, a ramp-up week included."""
    ramped = length.can_ramp and needs_ramp(user, inputs)
    return length.weeks + (int(_RAMP_WEEKS["extra_weeks"]) if ramped else 0)


def block_start_for(start: date | None, from_day: date | None) -> date:
    """The Monday a plan's first full week starts on (a lead-in week may come before)."""
    return _next_monday(start or from_day or clock.today())


_DELOAD = BOOK.rule("deload.last_week.v1")
_RAMP = BOOK.rule("ramp.return.v1")
_RAMP_WEEKS = BOOK.rule("block.length.ramp.v1")
OLDER_BANDS = frozenset({"60_69", "70_plus"})
_JOINT_UNFRIENDLY = frozenset({"plyometrics", "olympic weightlifting", "strongman"})
#: The balance finisher from 60 (catalog id; movement pattern "other", so never an
#: automatic pick).
BALANCE_FINISHER = "single_leg_balance"
#: Back after having a baby: a short breathing and pelvic floor finisher
#: (population.after_birth.v1).
PELVIC_FLOOR_FINISHER = "breathing_pelvic_floor"
_AFTER_BIRTH_RULE = "population.after_birth.v1"
_AFTER_BIRTH = BOOK.rule(_AFTER_BIRTH_RULE)
_HIGH_BW = BOOK.rule("population.high_body_weight.v1")
_CARDIO = BOOK.rule("cardio.weekly_minutes.v1")
_SEATED = BOOK.rule("population.trains_seated.v1")
_WARM_UP = BOOK.rule("warmup.general.v1")


def cardio_minutes(goal: str | None, session_minutes: int | None) -> int:
    """Minutes of easy cardio at the end of each workout for this goal (0: none), shorter
    in a short session (cardio.weekly_minutes.v1)."""
    if rest.goal_kind(goal).value not in _CARDIO["goals"]:
        return 0
    full = rest.goal_kind(goal).value in _CARDIO.then.get("full_finisher_goals", [])
    if session_minutes and session_minutes < int(_CARDIO["short_below_minutes"]) and not full:
        return int(_CARDIO["short_finisher_minutes"])
    return int(_CARDIO["finisher_minutes"])


_INTERVALS = BOOK.rule("cardio.intervals_fat_loss.v1")


def interval_rounds(minutes: int, work: int | None = None, easy: int | None = None) -> int:
    """Rounds of hard + easy that fit the finisher's minutes, ending on a hard effort
    (cardio.intervals_fat_loss.v1)."""
    work, easy = work or int(_INTERVALS["work_seconds"]), easy or int(_INTERVALS["easy_seconds"])
    return max(1, (minutes * 60 + easy) // (work + easy))


def cardio_prescription(cardio: Exercise, minutes: int, goal: str | None, *,
                        intervals: bool = False, hard_seconds: int | None = None,
                        params: PlanParams | None = None) -> Prescription:
    """A few minutes of cardio at the end of a workout: easy moving (cardio.weekly_minutes.v1)
    or, with `intervals`, short hard efforts with easy moving between them in the same
    minutes (cardio.hard_efforts.v1; the dose from cardio.intervals_fat_loss.v1). Efforts of
    `hard_seconds`: as long as that, with half as much easy moving after each, never less than
    the rule's."""
    presc = _prescribe(cardio, params or DEFAULT_PARAMS, is_deload=False, power=False)
    presc.sets = 1
    presc.rep_low = presc.rep_high = None
    presc.work_seconds = minutes * 60
    presc.intensity_type, presc.intensity_value = IntensityType.none, None
    presc.tempo = None
    presc.why = [_CARDIO.trace("exercise", kind="cardio", minutes=minutes,
                               weekly_minutes=int(_CARDIO["weekly_minutes"]))]
    if intervals or hard_seconds:
        work = hard_seconds or int(_INTERVALS["work_seconds"])
        easy = rest.easy_seconds(work)
        presc.sets = interval_rounds(minutes, work, easy)
        presc.work_seconds, presc.rest_seconds = work, easy
        presc.intensity_type = IntensityType.rpe
        presc.intensity_value = float(_INTERVALS["effort_rpe"])
        presc.why = [hard_efforts.interval_why(rest.goal_kind(goal).value)]
    return presc


def pick_cardio(catalog: ExerciseCatalog, equipment: list[str] | None, slot: int,
                constraints: _Constraints) -> Exercise | None:
    """The day's cardio: the rule's picks the kit allows, taken in turn across the week."""
    from app.data.exercise_db import fits

    kit = implied_kit(equipment, None)
    ids = _SEATED["cardio_picks"] if constraints.seated else _CARDIO["picks"]
    picks = [ex for i in ids
             if (ex := catalog.get(i)) is not None and fits(ex, kit)
             and constraints.option_ok(ex)]
    return picks[slot % len(picks)] if picks else None
_BELOW_ENTRY = BOOK.rule("selection.start_below_entry.v1")


def high_body_weight(user: UserModel) -> bool:
    """Starting from a high body weight (population.high_body_weight.v1): a BMI from the
    rule's threshold, or, with no height given, a body weight from its kg threshold."""
    kg = user.body_mass_kg
    if kg is None:
        return False
    if user.height_cm:
        return bool((b := bmi(kg, user.height_cm)) and b >= float(_HIGH_BW["from_bmi"]))
    return kg >= float(_HIGH_BW["from_kg_without_height"])


def after_birth(user: UserModel) -> bool:
    """Back to training after having a baby: the life stage, or a goal that says so."""
    return user.life_stage == LifeStage.after_birth or any(
        rest.goal_kind(g) == GoalKind.after_birth
        for g in (user.training_goal(), *user.goals))


def starts_low(user: UserModel, experience: str | None) -> bool:
    """A beginner starting from a low base (selection.start_below_entry.v1): 60 or over,
    back after a birth, from a high body weight, or mostly sitting day to day."""
    if experience not in (None, "beginner"):
        return False
    return (user.age_group() in OLDER_BANDS or after_birth(user) or high_body_weight(user)
            or user.activity_level == ActivityLevel.inactive)
_AGE_LABEL = {"under_30": "under 30", "30_44": "30 to 44", "45_59": "45 to 59",
              "60_69": "60 to 69", "70_plus": "70 or over"}


def in_reserve(rir: float | None) -> str:
    """The reps still possible when the athlete stops, as the rule texts slot it in:
    "with {in_reserve} reps in reserve"."""
    n = rir or 0
    return str(int(n) if float(n).is_integer() else n)


_BEGINNER = "effort.beginner_start.v1"
_GUESSED = BOOK.rule("dose.guessed_level.v1")
_BODYWEIGHT = BOOK.rule("dose.bodyweight.v1")


def _prescribe(
    ex: Exercise, params: PlanParams, *, is_deload: bool, power: bool, guessed: bool = False
) -> Prescription:
    sets = max(int(_DELOAD["min_sets"]), params.sets - int(_DELOAD["sets_minus"])) \
        if is_deload else params.sets
    isolation = ex.mechanic == "isolation"
    static = ex.force == "static"
    # Core work takes the smaller exercises' reps, however many joints move.
    small = isolation or ex.movement_pattern in _TRUNK_REGION

    rl: int | None
    rh: int | None
    if static:
        rl = rh = None
    elif small and params.isolation_rep_low is not None:
        rl, rh = params.isolation_rep_low, params.isolation_rep_high or params.isolation_rep_low
    elif small:
        rl, rh = max(params.rep_low + 2, 10), params.rep_high + 3
    else:
        rl, rh = params.rep_low, params.rep_high

    if ex.equipment == "body only":
        intensity_type, intensity_value = IntensityType.bodyweight, None
        if rl is not None and rh is not None:
            rl, rh = max(rl, int(_BODYWEIGHT["rep_low"])), max(rh, int(_BODYWEIGHT["rep_high"]))
    else:
        intensity_type, intensity_value = IntensityType.rir, params.rir
    # A guessed level on bodyweight work: reps anyone at that rung can reach, whatever the
    # goal's band says (fat loss asked a new account for 10-15 push-ups, 2026-11-27).
    guessed = guessed and intensity_type == IntensityType.bodyweight and rl is not None
    if guessed and rl is not None and rh is not None:
        rl = min(rl, int(_GUESSED["rep_low"]))
        rh = max(rl, min(rh, int(_GUESSED["rep_high"])))

    notes = None
    if power and not isolation and not static:
        notes = "Explosive concentric (power emphasis)"

    presc = Prescription(
        exercise_id=ex.id,
        display_name=ex.name,
        sets=sets,
        rep_low=rl,
        rep_high=rh,
        work_seconds=HOLD_SECONDS if static else None,  # a timed hold: ends on time
        intensity_type=intensity_type if not static else IntensityType.bodyweight,
        intensity_value=intensity_value,
        tempo=params.tempo if not static else None,
        progression=ProgressionRule.double_progression,
        per_side=ex.unilateral,
        notes=notes,
    )
    presc.why = dose_why(presc, params.band, isolation=small)
    if guessed:
        presc.why.append(_GUESSED.trace(kind="dose", rep_low=presc.rep_low or 0,
                                        rep_high=presc.rep_high or 0))
    if is_deload:
        presc.why.append(_DELOAD.trace("exercise", kind="phase", sets=sets,
                                       base_sets=params.sets))
    return presc


def _ramp_reserve(presc: Prescription, params: PlanParams, ex: Exercise) -> float | None:
    """Reps in the tank the ramp-up week asks for on `presc`: its effort target (already
    raised by the ramp), or for a body-weight set the dose's reps in the tank plus the
    ramp's extra one. None for a timed hold, which has no reps to keep in the tank. Never
    0: a body-weight set has no effort target of its own, and "0 reps in reserve" told
    someone easing back in to train to failure (first-user feedback 2026-11-29)."""
    if presc.intensity_type == IntensityType.rir and presc.intensity_value is not None:
        return presc.intensity_value
    if presc.work_seconds is not None or (presc.rep_low is None and presc.rep_high is None):
        return None
    dose = BOOK.pick("dose", goal_band=params.band,
                     lift="isolation" if ex.mechanic == "isolation" else "compound")
    return float(dose["rir"]) + float(_RAMP["extra_rir"])


def dose_why(presc: Prescription, band: str, *, isolation: bool) -> list[Why]:
    """The dose rule behind a prescription's reps and effort (DESIGN.md §10)."""
    if presc.work_seconds is not None or (presc.rep_low is None and presc.rep_high is None):
        rule = BOOK.pick("dose", lift="hold")
        return [rule.trace(kind="dose", work_seconds=presc.work_seconds or HOLD_SECONDS)]
    rule = BOOK.pick("dose", goal_band=band, lift="isolation" if isolation else "compound")
    rir = presc.intensity_value if presc.intensity_type == IntensityType.rir else None
    out = [rule.trace(kind="dose", rep_low=presc.rep_low or 0, rep_high=presc.rep_high or 0,
                      rir=float(rir if rir is not None else rule["rir"]),
                      in_reserve=in_reserve(rir if rir is not None else rule["rir"]),
                      goal_band=band)]
    if presc.intensity_type == IntensityType.bodyweight:
        out.append(BOOK.rule("dose.bodyweight.v1").trace(kind="dose"))
    return out


_EXPERT_LEVELS = frozenset({"expert", "advanced"})


def _beginner_level(ex: Exercise) -> bool:
    return (ex.level or "beginner").strip().lower() == "beginner"


def is_expert_level(ex: Exercise) -> bool:
    """The catalog's expert-level skills: a one-arm chin-up is not a sensible default for
    anyone short of an advanced lifter."""
    return (ex.level or "").strip().lower() in _EXPERT_LEVELS


@dataclass(frozen=True)
class _Swap:
    """A chosen change for the block: `new_id` replaces an exercise, because of `need`
    (stalled | stale), with the facts its trace text uses."""

    old_id: str
    new_id: str
    need: str
    old_name: str
    facts: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class _Constraints:
    """What a new plan must respect beyond equipment: declared injuries (muscles to keep
    out), disliked/avoided exercises, measured starting loads, and whether the first week
    is a conservative ramp (DESIGN.md §9 calibration bridge)."""

    excluded_muscles: frozenset[str] = frozenset()
    excluded_patterns: frozenset[MovementPattern] = frozenset()
    avoid_names: tuple[str, ...] = ()
    e1rm_by_name: dict[str, float] | None = None
    ramp: bool = False
    # Expert-level skills on no capability ladder only for advanced lifters.
    allow_expert: bool = False
    # Lifts the athlete does or asked for, picked first within a pattern (normalized names).
    preferred: tuple[str, ...] = ()
    # Patterns the athlete barely trains: first in every session that can take them.
    lead_patterns: tuple[MovementPattern, ...] = ()
    # Equipment kinds the athlete prefers ("dumbbell", "machine"): picked first in a pattern.
    preferred_equipment: tuple[str, ...] = ()
    # The athlete's never-lists (declared "no barbells ever"): hard exclusions, unlike
    # `avoid_names` (dislikes), which only keep an exercise out of automatic picks.
    never_equipment: frozenset[str] = frozenset()
    never_names: tuple[str, ...] = ()
    # Capability ladders (DESIGN.md §5): the athlete's current rung per family, and the
    # one-rung-up stretch exercises this block carries (chosen once, by coaching push).
    levels: Mapping[str, capability.Level] = field(default_factory=dict)
    stretch_ids: frozenset[str] = frozenset()
    push: str = "moderate"
    # The athlete's measured weekly sets per pattern ("push": 8.5), for the decision trace.
    weekly_sets: Mapping[str, float] = field(default_factory=dict)
    # Novelty budget (DESIGN.md §10): what the athlete already knows, their novelty dial,
    # and the block's chosen changes (old exercise id -> its new replacement).
    history: novelty.History | None = None
    appetite: str = "moderate"
    swaps: Mapping[str, _Swap] = field(default_factory=dict)
    # Where each e1RM came from (normalized name -> "declared" | "measured").
    e1rm_from: Mapping[str, str] = field(default_factory=dict)
    # Age and sex (DESIGN.md §7 onboarding; rule book age.* / sex.*): the age range
    # (`AGE_BANDS` key) and the sex the athlete gave. Age shapes the first weeks and, from
    # 60, keeps picks joint-friendly; sex changes nothing (no claim backs it).
    age_group: str | None = None
    sex: str | None = None
    # New to training (onboarding answer, not raised by the record): the first weeks stay
    # further from failure (effort.beginner_start.v1).
    beginner: bool = False
    # Intermediate or advanced: trained for years (keeps barbell lifts on a fat-loss plan,
    # selection.easy_to_pair.v1).
    experienced: bool = False
    # How much they move outside lifting (ActivityLevel value), for the weekly walking
    # target (cardio.weekly_minutes.v1, goal.fat_loss_outside.v1).
    activity: str | None = None
    # The weekly walking minutes the last programme got them to (app/coach/walks.py).
    walk_from: int | None = None
    # Who the plan is for, beyond lifting (population.* rules): back after having a baby,
    # starting from a high body weight, and a beginner starting a step below the ladders'
    # entry rungs (selection.start_below_entry.v1).
    after_birth: bool = False
    high_body_weight: bool = False
    start_low: bool = False
    excluded_exercises: frozenset[str] = frozenset()  # safety.REGION_EXERCISES
    # The part of excluded_muscles / excluded_patterns kept out only for the lower back:
    # a back-sparing machine exercise (safety.spares_lower_back) may still train them.
    back_only_muscles: frozenset[str] = frozenset()
    back_only_patterns: frozenset[MovementPattern] = frozenset()
    # The athlete's workout length in minutes, when they gave one: a short one gets the
    # short warm-up (warmup.general.v1).
    window: int | None = None
    # The same for a knee: knee-friendly leg work (safety.spares_knee) may still train them.
    knee_only_muscles: frozenset[str] = frozenset()
    knee_only_patterns: frozenset[MovementPattern] = frozenset()
    # The plan brief (app/coach/plan_brief.py): lifts that matter most to the athlete
    # (catalog ids: picked for their pattern, which leads the day), weekdays they're
    # tired on (one set fewer), and one exercise for a focus area at the end of each day.
    priority_ids: tuple[str, ...] = ()
    lighter_days: frozenset[int] = frozenset()
    focus_ids: tuple[str, ...] = ()
    cardio_focus: bool = False  # they asked for cardio: a few minutes at the end of each day
    own_activity: tuple[str, ...] = ()  # other sport they do, counted in the weekly advice
    # They train seated (a wheelchair, can't stand): only `Exercise.seated` work and seated
    # cardio (population.trains_seated.v1).
    seated: bool = False
    # Stretches (mobility.stretches.v1): they asked to work on mobility (stretches end each
    # workout); they asked for stretching days on rest days; weekdays taken by a weekly
    # sport or a day they can't train; and stretching practices of their own (yoga,
    # Pilates), which shorten the stretches and count as one stretching day.
    mobility_focus: bool = False
    stretch_days: bool = False
    busy_days: frozenset[int] = frozenset()
    own_practice: tuple[str, ...] = ()
    # Short hard efforts (cardio.hard_efforts.v1): they asked for HIIT; they prefer steady
    # cardio; hard training of their own (a HIIT class), and the weekdays of a weekly one.
    hiit_asked: bool = False
    steady_cardio: bool = False
    own_hard: tuple[str, ...] = ()
    hard_class_days: frozenset[int] = frozenset()
    # The answers above for each exercise, worked out once: building a plan asks the same
    # exercise thousands of times. Constraints never change (frozen; `replace` starts empty).
    _memo: dict[tuple[str, str], bool] = field(
        default_factory=dict, init=False, repr=False, compare=False)

    def region_reason(self, ex: Exercise) -> str | None:
        """Why a known injury keeps `ex` out, or None. Machine isolation work is still fine
        for a lower back (safety.spares_lower_back) when nothing else keeps it out."""
        if ex.id in self.excluded_exercises:
            return "loads a region kept out for a known injury"
        spared = safety.spares_lower_back(ex)
        knee = safety.spares_knee(ex)
        hit = self.excluded_muscles & set(ex.primary_muscles or [])
        if hit and not (spared and hit <= self.back_only_muscles) \
                and not (knee and hit <= self.knee_only_muscles):
            return "trains a muscle kept out for a known injury"
        if ex.movement_pattern in self.excluded_patterns and not (
                spared and ex.movement_pattern in self.back_only_patterns) and not (
                knee and ex.movement_pattern in self.knee_only_patterns):
            return "a movement pattern kept out for a known injury"
        return None

    def knee_note(self, ex: Exercise) -> str | None:
        """The pain-free-depth note on knee-friendly leg work kept in for a sore knee."""
        if safety.spares_knee(ex) and (self.knee_only_muscles or self.knee_only_patterns):
            return i18n._(safety.KNEE_FRIENDLY_NOTE)
        return None

    @property
    def older(self) -> bool:
        return self.age_group in OLDER_BANDS

    @property
    def easy_rule(self) -> str | None:
        """The rule behind the plan's easy first weeks (an extra rep in the tank): the age
        rule or the beginner rule, whichever eases in longer. They never stack."""
        rules = [r for r in (self.age_rule, _BEGINNER if self.beginner else None,
                             _AFTER_BIRTH_RULE if self.after_birth else None) if r]
        if not rules:
            return None
        return max(rules, key=lambda r: int(BOOK.rule(r)["easy_weeks"]))

    def guessed(self, ex: Exercise) -> bool:
        """`ex` is bodyweight work on a ladder and the athlete's rung there is only a guess
        from their experience: no logged set or word of theirs sets it yet."""
        placed = capability.place(ex)
        if placed is None or not placed.family.reps_based or ex.id in self.stretch_ids:
            return False
        if self.start_low and placed.rung < capability.default_rung(placed.family, "beginner"):
            # A step below the entry rung already (a wall push-up): the dose's own reps,
            # not the guessed level's 5-10 (selection.start_below_entry.v1). A ladder with
            # no rung below its entry (single-leg work) stays a guess.
            return False
        level = self.levels.get(placed.family.key)
        return level is None or not level.known

    @property
    def age_rule(self) -> str | None:
        if self.older:
            return "age.older_adults.v1"
        if self.age_group == "45_59":
            return "age.midlife.v1"
        return None

    def familiar(self, ex: Exercise) -> bool:
        h = self.history
        return bool(h and ex.id in h.familiar) or _is_preferred(ex, self.preferred)

    def verdict(self, ex: Exercise) -> capability.Verdict:
        levels = self.levels or capability.levels_for(None, None)
        return capability.judge(ex, levels)

    def below_level(self, ex: Exercise) -> bool:
        """`ex` is on a step added below a ladder's first rung (wall push-up, sit-to-stand,
        door-frame row) and the athlete's level is above it: those steps are for people
        whose level is there, not a default pick."""
        v = self.verdict(ex)
        p = v.placement
        return bool(p and p.rung < p.family.added_below and v.gap < 0)

    def capable(self, ex: Exercise) -> bool:
        """Automatic picks stay at or below the athlete's rung (a block's chosen stretch
        excepted); an exercise on no ladder keeps the expert-skill gate."""
        v = self.verdict(ex)
        if not v.placed:
            if self.beginner and not _beginner_level(ex) and not self.familiar(ex):
                # New to training: beginner-level picks only, off the ladders too; a
                # harder one only as the block's chosen stretch (selection.beginner_basics).
                return ex.id in self.stretch_ids
            return self.allow_expert or not is_expert_level(ex)
        return v.gap <= 0 or ex.id in self.stretch_ids

    def never_reason(self, ex: Exercise) -> str | None:
        """Why the athlete's never-list rules `ex` out, or None."""
        if ex.equipment and ex.equipment in self.never_equipment:
            return f"uses {ex.equipment}, which the athlete never wants to use"
        hit = next((m for n in (ex.name, *ex.also_called, *ex.same_as) if (m := never_match(n, self.never_names))),
                   None) if self.never_names else None
        return f"the athlete never wants to do {hit}" if hit else None

    def allows(self, ex: Exercise) -> bool:
        key = ("allows", ex.id)
        hit = self._memo.get(key)
        if hit is None:
            hit = self._memo[key] = self.capable(ex) and self.option_ok(ex)
        return hit

    def option_ok(self, ex: Exercise) -> bool:
        key = ("option_ok", ex.id)
        hit = self._memo.get(key)
        if hit is None:
            hit = self._memo[key] = self._option_ok(ex)
        return hit

    def _option_ok(self, ex: Exercise) -> bool:
        """Everything `allows` checks but the athlete's rung: an easier or harder option
        offered beside a prescription may sit a step off their level, never off their
        never-lists, injuries or age limits."""
        if self.never_reason(ex) is not None:
            return False
        if self.seated and not ex.seated:
            return False  # population.trains_seated.v1
        placed = capability.place(ex)
        if self.older and (ex.category in _JOINT_UNFRIENDLY or is_expert_level(ex)
                           or (placed is not None and placed.family.key == "handstand")):
            # From 60: no jumps, expert-level lifts or upside-down work in automatic picks
            # (age.older_adults).
            return False
        if (self.after_birth or self.high_body_weight) and ex.category in _JOINT_UNFRIENDLY:
            # Back after a birth, or from a high body weight: no jumps, Olympic or
            # strongman lifts (population.after_birth.v1, population.high_body_weight.v1).
            return False
        if self.high_body_weight and _lifts_whole_body(ex):
            return False
        if self.after_birth and ex.id in _AFTER_BIRTH["not_yet_ids"]:
            return False
        if self.beginner and ex.category in _JOINT_UNFRIENDLY:
            # New to training: strength first, no jumps, Olympic or strongman lifts in
            # automatic picks (selection.beginner_basics.v1).
            return False
        if self.region_reason(ex) is not None:
            return False
        return self.avoided(ex) is None

    def avoided(self, ex: Exercise) -> str | None:
        """The dislike that covers `ex`, or None: its name, another name of the same exercise
        ("Dumbbell Incline Row" is the chest-supported row), or a version of it ("Cable
        Crunch" covers the seated one), unless they like that version."""
        names = [n.lower() for n in (ex.name, *ex.also_called, *ex.same_as)]
        likes = _norm(ex.name) in self.preferred
        for a in self.avoid_names:
            if a and (any(a in n for n in names) or (not likes and any(
                    set(exercise_phrase(a).split()) <= set(exercise_phrase(n).split())
                    for n in names))):
                return a
        return None


def _lifts_whole_body(ex: Exercise) -> bool:
    """Pull-ups, dips, hanging rows and jumping moves (population.high_body_weight.v1)."""
    placed = capability.place(ex)
    if placed is not None and placed.family.key in _HIGH_BW["whole_body_families"]:
        return True
    name = ex.name.lower()
    return ex.id in _HIGH_BW["whole_body_ids"] or any(
        w in name for w in _HIGH_BW["impact_words"])


# Day types. Up to 3 days/week every session is full body. From 4 days the week alternates
# upper / lower so the same muscle is never trained on back-to-back days and weekly volume
# stays under the per-muscle ceiling (the validator's recovery + ceiling invariants).
_UPPER_MUSCLES = frozenset({
    "chest", "lats", "middle back", "shoulders", "triceps", "biceps", "traps", "forearms", "neck",
})
_LOWER_MUSCLES = frozenset({
    "quadriceps", "hamstrings", "glutes", "calves", "lower back", "abductors", "adductors",
    "abdominals", "obliques",
})
_UPPER_PATTERNS: list[MovementPattern] = [MP(p) for p in _ORDER["upper"]]
_LOWER_PATTERNS: list[MovementPattern] = [MP(p) for p in _ORDER["lower"]]
# Push/pull/legs days (split.push_pull_legs.v1): a push day never shares a muscle with the
# pull day after it, and legs day is a lower-body day.
_PUSH_MUSCLES = frozenset({"chest", "shoulders", "triceps"})
_PULL_MUSCLES = frozenset({"lats", "middle back", "biceps", "traps", "forearms"})
#: The muscles a split day may train, and its patterns in order.
DAY_MUSCLES: dict[str, frozenset[str]] = {
    "upper": _UPPER_MUSCLES, "lower": _LOWER_MUSCLES, "legs": _LOWER_MUSCLES,
    "push": _PUSH_MUSCLES, "pull": _PULL_MUSCLES,
}
_DAY_PATTERNS: dict[str, list[MovementPattern]] = {
    "upper": _UPPER_PATTERNS, "lower": _LOWER_PATTERNS, "legs": _LOWER_PATTERNS,
    "push": [MP(p) for p in _ORDER["push"]], "pull": [MP(p) for p in _ORDER["pull"]],
}
#: A day kind's session focus (the workout's name).
DAY_FOCUS = {"upper": "upper_body", "lower": "lower_body", "legs": "legs", "push": "push",
             "pull": "pull"}

#: How a movement pattern reads in the decision trace.
PATTERN_WORDS = {
    MP.squat: "Squat", MP.hinge: "Deadlift-style", MP.lunge: "Single-leg", MP.horizontal_push: "Push",
    MP.vertical_push: "Overhead push", MP.horizontal_pull: "Row", MP.vertical_pull: "Pull-down",
    MP.core: "Core", MP.isolation: "Smaller muscles", MP.carry: "Carry",
}
#: The profile's pattern names (weekly_sets_by_pattern keys) per movement pattern.
_PROFILE_PATTERN = {MP.squat: "squat", MP.hinge: "hinge", MP.horizontal_push: "push",
                    MP.horizontal_pull: "pull"}


def _norm(name: str) -> str:
    """An exercise name as a key; one from before a rename gives today's key."""
    name = current_name(name)
    return "".join(ch if ch.isalnum() else "_" for ch in name.lower()).strip("_").replace("__", "_")


def _starting_load(
    ex: Exercise, presc: Prescription, constraints: _Constraints
) -> float | None:
    """Starting load from a measured or declared e1RM for this exercise (Epley inverted at
    the bottom of the rep range plus the prescribed reps in reserve), rounded to 2.5 kg."""
    if not constraints.e1rm_by_name or presc.rep_low is None:
        return None
    e1rm = constraints.e1rm_by_name.get(_norm(ex.name))
    if not e1rm:
        return None
    from app.coach.start_loads import load_for

    return load_for(e1rm, presc)


def set_start(presc: Prescription, ex: Exercise, load: float,
              constraints: _Constraints) -> None:
    """Put the starting weight on the prescription, with its decision trace."""
    source = constraints.e1rm_from.get(_norm(ex.name), "measured")
    presc.start_kg = float(load)
    presc.start_from = source
    presc.why.append(BOOK.rule("load.e1rm_start.v1").trace(
        "declared" if source == "declared" else None,
        kind="load", kg=float(load), reps=presc.rep_low or 0,
        in_reserve=in_reserve(presc.intensity_value),
    ))


def _for_week(presc: Prescription, ex: Exercise, params: PlanParams, constraints: _Constraints,
              *, lead: bool, is_ramp: bool, age_easy: bool) -> None:
    """What the week and the person add to a dose: the ramp-up or easy start, the note for a
    sore knee, and the starting weight."""
    if is_ramp:
        # Ease in: one set fewer on the session's main lift (kept to one exercise per
        # session so week 1 → 2 stays inside the validator's progression cap) and an
        # extra rep in reserve everywhere.
        if lead:
            presc.sets = max(int(_RAMP["min_sets"]), presc.sets - int(_RAMP["main_sets_minus"]))
        if presc.intensity_type == IntensityType.rir:
            presc.intensity_value = (presc.intensity_value or 0) + float(_RAMP["extra_rir"])
            drop_why(presc.why, "dose")
            presc.why[1:1] = dose_why(presc, params.band, isolation=ex.mechanic == "isolation")
        if (reserve := _ramp_reserve(presc, params, ex)) is not None:
            presc.why.append(_RAMP.trace("exercise", kind="phase",
                                         in_reserve=in_reserve(reserve), sets=presc.sets))
    if age_easy and not is_ramp and constraints.easy_rule \
            and presc.intensity_type == IntensityType.rir:
        # The first weeks at this age, or new to training: an extra rep in reserve
        # (age.* rules, effort.beginner_start.v1).
        easy = BOOK.rule(constraints.easy_rule)
        presc.intensity_value = (presc.intensity_value or 0) + float(easy["extra_rir"])
        drop_why(presc.why, "dose")
        presc.why[1:1] = dose_why(presc, params.band, isolation=ex.mechanic == "isolation")
        presc.why.append(easy.trace(
            "exercise", kind=easy.domain, in_reserve=in_reserve(presc.intensity_value),
            age_band=_AGE_LABEL.get(constraints.age_group or "", "your age")))
    if (note := constraints.knee_note(ex)) is not None:
        presc.notes = f"{presc.notes} {note}" if presc.notes else note
    load = _starting_load(ex, presc, constraints)
    if load:
        set_start(presc, ex, load, constraints)


def easy_weeks(constraints: _Constraints) -> int:
    """How many first weeks keep an extra rep in reserve for this person."""
    return int(BOOK.rule(constraints.easy_rule)["easy_weeks"]) if constraints.easy_rule else 0


def _build_session(
    session_date: date,
    slot: int,
    catalog: ExerciseCatalog,
    equipment: list[str],
    params: PlanParams,
    *,
    is_deload: bool,
    day_type: str = "full",
    constraints: _Constraints | None = None,
    is_ramp: bool = False,
    goal: str | None = None,
    age_easy: bool = False,
    finisher: Exercise | None = None,
    cardio: Exercise | None = None,
    cardio_minutes: int = 0,
    intervals: bool = False,
    stretches: Sequence[Exercise] = (),
    circuit: Sequence[Exercise] = (),
) -> Session:
    constraints = constraints or _Constraints()
    if day_type in DAY_MUSCLES:
        order, muscles, variety = list(_DAY_PATTERNS[day_type]), DAY_MUSCLES[day_type], slot // 2
    else:
        order, muscles, variety = [], None, slot
    cap = min(params.exercises_per_session, params.max_exercises or 99)
    pairs = pairs_every_lift(goal)

    def candidates_for(pattern: MovementPattern, used: set[str]) -> list[Exercise]:
        return [
            ex for ex in catalog.by_pattern(pattern, equipment)
            if ex.id not in used
            and constraints.allows(ex)
            # Jumps, throws and strongman lifts never fill a movement on their own
            # (selection.staples_first.v1): the slot goes to the next movement.
            and (ex.category not in _NEVER_STAPLES or constraints.familiar(ex)
                 or ex.id in constraints.stretch_ids or ex.id in constraints.priority_ids)
            and (muscles is None or (ex.primary_muscles and set(ex.primary_muscles) <= muscles))
        ]

    def workable(p: MovementPattern) -> bool:
        return bool(candidates_for(p, set()))

    def big_first(order: list[MovementPattern]) -> list[MovementPattern]:
        """The first movement with a multi-joint lift to pick leads: with squats and hinges
        out for a sore back, a leg curl or leg extension is all that is left of them."""
        lead = next((p for p in order if any(
            not small_lift(c) for c in candidates_for(p, set()))), None)
        return order if lead is None else [lead, *(p for p in order if p != lead)]

    lower_main = trunk = None
    if muscles is None:
        order = big_first(_full_day_order(slot, constraints, workable))
        # How often each movement came up earlier in the week: its exercises take turns over
        # the days that train it, not over every day.
        turns = Counter(p for day in range(slot)
                        for p in _full_day_order(day, constraints, workable)[:cap])
        lower_main = next((p for p in order[1:3] if p in _LOWER_REGION), None)
        trunk = next((p for p in order if p in _TRUNK_REGION), None)
    else:
        order = big_first(_lead_first(order, constraints))
        turns = Counter(dict.fromkeys(order, variety))

    priority_lead = None
    top: list[Exercise] = []
    for pid in constraints.priority_ids:
        # A lift the athlete said matters most: on a day its pattern is trained, it is the
        # pick and it leads (selection.priority_lift.v1).
        pex = catalog.get(pid)
        if pex is not None and pex.movement_pattern in order and any(
                c.id == pid for c in candidates_for(pex.movement_pattern, set())):
            priority_lead, top = pex.movement_pattern, [pex]
            order = [priority_lead, *(p for p in order if p != priority_lead)]
            break

    # Time left once every pattern has its lift (an upper or lower day has only five
    # patterns): more accessories, each on a muscle the day hasn't trained yet
    # (time.exercise_count.v1), so a 60-minute window isn't a 35-minute workout.
    fill_from = len(order)
    groups = [[ex for i in group if (ex := catalog.get(i)) is not None]
              for group in _FILL.get("lower" if day_type == "legs" else day_type, [])]
    order = [*order, *([MP.isolation] * len(groups))]
    prescriptions: list[Prescription] = []
    used: set[str] = set()
    # Muscles the day's accessories already train: one fill pick per muscle.
    trained: set[str] = set()
    for n, pattern in enumerate(order):
        if len(prescriptions) >= cap:
            break
        # Equipment filter is a hard constraint: never fall back to all exercises when
        # the user's equipment yields no candidate for a pattern (that would prescribe
        # equipment they don't have) — just skip the slot.
        if n >= fill_from:
            group = groups[n - fill_from]
            if not group or set(group[0].primary_muscles) & trained:
                continue
            candidates = [ex for ex in group if ex.id not in used and constraints.allows(ex)
                          and fits(ex, equipment)]
            # A second big lift for the same muscles and movement (a glute bridge after a hip
            # thrust) isn't new work.
            if any(e.mechanic == "compound" and e.movement_pattern == group[0].movement_pattern
                   and set(e.primary_muscles) & set(group[0].primary_muscles)
                   for i in used if (e := catalog.get(i)) is not None
                   and group[0].mechanic == "compound"):
                continue
            candidates = _with_weights(candidates)
        else:
            candidates = candidates_for(pattern, used)
        if not candidates:
            continue
        # With the full catalog, prefer conventional resistance movements over
        # plyometric/strongman novelties so the main slots are sensible staples; the
        # slot rotation below still varies the pick within the preferred tier.
        # The steps added below a ladder's first rung come last unless that is the
        # athlete's level.
        candidates = sorted(candidates, key=lambda c: (_selection_rank(c), constraints.below_level(c)))
        staples = _staples(pattern, params.band)
        if pattern in _LOWER_KEEP:
            # A squat or hinge slot is the day's lower-body main lift: multi-joint lifts
            # before back extensions and bridges (selection.lower_main_every_full_day.v1).
            # Only multi-joint lifts when there are any: rotating through the pool would
            # otherwise hand day 2 a glute bridge when a compound hinge exists.
            candidates = [c for c in candidates
                          if c.mechanic == "compound" or c.id in staples[-1]] or candidates
        if pairs and not constraints.experienced and not (
                set(_EASY_PAIR["later"]) & set(constraints.preferred_equipment)):
            # Paired sets go better with kit that is quick to set up
            # (selection.easy_to_pair.v1); a barbell lift when nothing else fits.
            candidates = [c for c in candidates
                          if c.equipment not in _EASY_PAIR["later"]] or candidates
            staples.insert(0, list(_EASY_PAIR["picks"].get(pattern.value, [])))
        # Their preferred equipment first ("dumbbells or machines over barbells"), when
        # the pattern has any: a ranking, so a pattern without it still gets filled.
        # First, not only (selection.liked_first.v1): the next times this movement comes
        # round in the week, other exercises and equipment take their turn.
        gear = [c for c in candidates if c.equipment in constraints.preferred_equipment]
        # A lift the athlete does or named ("the row machine over the chest-supported row")
        # is more specific than an equipment preference: it is still picked when its
        # equipment isn't the preferred kind.
        liked = [c for c in (gear or candidates)
                 if _is_preferred_here(c, constraints.preferred, catalog)] or [
            c for c in candidates if _is_preferred_here(c, constraints.preferred, catalog)]
        # The lift itself, by its own name, before longer names that contain it ("Lat
        # Pulldown" they do, not "Close-Grip Front Lat Pulldown").
        liked = [c for c in liked if _norm(c.name) in constraints.preferred] or liked
        # The block's stretch (one rung up, in a family they own) takes its pattern's slot
        # every time the pattern comes round, so it gets practiced; then a lift the athlete
        # already does (or asked for) beats a catalog pick; the slot rotation still varies
        # it when they do several for one pattern.
        stretch = [c for c in candidates if c.id in constraints.stretch_ids]
        repeats = _same_every_day(pattern, params.band, constraints)
        # Last block's lift for this slot stays (novelty budget continuity).
        history = constraints.history
        kept = [c for c in candidates if history and c.id in history.previous
                and not _repeats_too_often(c, slot, pattern, constraints)]
        if pattern == priority_lead and top and top[0] in candidates:
            ex = top[0]
        elif stretch:
            ex = stretch[0]
        elif kept:
            mine = history.slots.get(novelty.slot_key(slot, pattern.value)) if history else None
            ex = next((c for c in kept if c.id == mine), None) or kept[turns[pattern] % len(kept)]
        elif liked and repeats:
            ex = liked[turns[pattern] % len(liked)]
        else:
            if history is not None and history.known:
                # Nothing they know fits: a fresh pick, but never one they turned down.
                h = history
                candidates = [c for c in candidates if h.offerable(c)] or candidates
                # Nor one another of the week's workouts keeps for this movement.
                theirs = {x for key, x in h.slots.items() if key.endswith(f":{pattern.value}")}
                candidates = [c for c in candidates if c.id not in theirs] or candidates

            def best_known(pool: list[Exercise], staples: list[list[str]] = staples,
                           pattern: MovementPattern = pattern,
                           repeats: bool = repeats) -> list[Exercise]:
                by_id = {c.id: c for c in pool}
                lists = [k for ids in staples if (k := [by_id[i] for i in ids if i in by_id])]
                # The main lifts of someone getting stronger repeat; else the lists follow on.
                known = (lists[0] if repeats else [
                    by_id[i] for i in dict.fromkeys(c.id for k in lists for c in k)]
                         ) if lists else pool
                return known if pattern in _BODYWEIGHT_COUNTS else _with_weights(known)

            known = best_known(candidates)
            if liked or gear:
                well_known = {i for ids in staples for i in ids} & {c.id for c in known}
                known = _liked_first(liked or best_known(
                    [c for c in candidates if c in gear])[:1], known, mix=bool(well_known))
            ex = known[turns[pattern] % len(known)]
        swap = None if stretch else constraints.swaps.get(ex.id)
        if swap is not None:
            new = catalog.get(swap.new_id)
            if new is not None and new.id not in used and constraints.allows(new) and (
                muscles is None or set(new.primary_muscles) <= muscles
            ):
                ex = new
            else:
                swap = None
        used.add(ex.id)
        presc = _prescribe(ex, params, is_deload=is_deload, power=params.include_power,
                           guessed=constraints.guessed(ex))
        presc.easier, presc.harder = ladder_options(ex, catalog, equipment, constraints.option_ok)
        if pattern == priority_lead and top and ex.id == top[0].id:
            presc.why.insert(0, BOOK.rule("selection.priority_lift.v1").trace(
                kind="selection", lift=ex.name))
        presc.why[:0] = _selection_why(
            ex, pattern, constraints, first=not prescriptions, stretch=bool(stretch),
            liked=ex in liked, gear=ex in gear, kept=ex in kept and swap is None,
            lower=pattern == lower_main, trunk=pattern == trunk,
        )
        if pairs and ex.id in _EASY_PAIR["picks"].get(pattern.value, []):
            presc.why.append(_EASY_PAIR.trace(kind="selection",
                                              equipment=_gear_words(ex.equipment)))
        fresh = _novelty_why(ex, pattern, constraints, swap, stretch=bool(stretch))
        if fresh is not None:
            presc.why.append(fresh)
        if stretch:
            v = constraints.verdict(ex)
            presc.notes = i18n._("A step harder than your {rung}. Stop the set when "
                                 "your form slips; go back to the easier version if you can't "
                                 "reach the lowest number of reps", rung=i18n._(v.current_name))
        if not prescriptions and params.main_sets and not is_deload:
            presc.sets = params.main_sets
            presc.why.append(BOOK.pick("volume", goal_band=params.band).trace(
                kind="volume", sets=presc.sets))
        _for_week(presc, ex, params, constraints, lead=not prescriptions,
                  is_ramp=is_ramp, age_easy=age_easy)
        prescriptions.append(presc)
        if ex.mechanic == "isolation" or n >= fill_from:
            trained.update(ex.primary_muscles)
    prescriptions = _in_lift_order(prescriptions, catalog)
    if pairs:
        prescriptions = _in_lift_order(
            _swap_for_partners(prescriptions, catalog, equipment, constraints, used,
                               params, is_deload=is_deload),
            catalog)

    for focus_id in constraints.focus_ids:
        # A focus area the athlete asked for ("fix my posture"): one exercise for it at
        # the end of each workout (selection.focus_area.v1).
        fx = catalog.get(focus_id)
        if fx is None or fx.id in used:
            continue
        presc = _prescribe(fx, params, is_deload=is_deload, power=False)
        presc.sets = min(presc.sets, 3)
        presc.why.insert(0, BOOK.rule("selection.focus_area.v1").trace(
            kind="selection", exercise=fx.name))
        used.add(fx.id)
        prescriptions.append(presc)

    if circuit and cardio_minutes:
        # Short hard efforts as a circuit of moves done for time, after the lifting
        # (cardio.hard_efforts.v1): in place of the day's cardio.
        prescriptions += hard_efforts.circuit(circuit, cardio_minutes)
    elif cardio is not None and cardio_minutes and cardio.id not in used:
        prescriptions.append(cardio_prescription(cardio, cardio_minutes, goal,
                                                 intervals=intervals, params=params))

    if finisher is not None and finisher.id not in used:
        # From 60: a short balance finisher every workout (age.older_adults.v1); back
        # after a birth: breathing and pelvic floor work (population.after_birth.v1).
        presc = _prescribe(finisher, params, is_deload=False, power=False)
        presc.sets = 2
        presc.why = [BOOK.rule("age.older_adults.v1").trace("balance", kind="age")
                     if finisher.id == BALANCE_FINISHER else
                     BOOK.rule(_AFTER_BIRTH_RULE).trace("finisher", kind="population")]
        prescriptions.append(presc)

    for ex in stretches:
        # From 60, after a birth, or asked for: a few stretches for what the workout
        # trained close it (mobility.stretches.v1).
        if ex.id not in used:
            prescriptions.append(mobility.finish_prescription(ex))

    focus = DAY_FOCUS.get(day_type, "full_body")
    session = _finish(session_date, focus, prescriptions, catalog, goal,
                      warm_up_style=warm_up_style(constraints, equipment, catalog))
    return _fit_warm_up(session, constraints, catalog)


def _fit_warm_up(session: Session, constraints: _Constraints,
                 catalog: ExerciseCatalog) -> Session:
    """The warm-up counts inside the workout length (warmup.general.v1). Over the window,
    it gives time back before the workout loses a lift: first down to the shortest it can
    be, then without the easy cardio; the warm-up sets before heavy lifts go only once the fewest lifts are left (they matter more than an accessory)."""
    window, style = constraints.window, session.warm_up_style
    if not window or style is None or session.estimated_minutes <= window:
        return session
    lifts = [p for p in session.prescriptions if not _is_finisher(catalog.get(p.exercise_id))]
    at_floor = len([p for p in lifts if p.exercise_id not in constraints.focus_ids]) \
        <= MIN_EXERCISES_PER_SESSION
    for update in _warm_up_cuts(style, at_floor=at_floor):
        style = style.model_copy(update=update)
        session.warm_up_style = style
        if session.estimated_minutes <= window:
            return session
    # Still over with the fewest lifts and a focus area's exercise on top (selection.
    # focus_area.v1): the exercises after the main lift give a set each, from the last,
    # never below two, so nothing they asked for is dropped (time.session_window.v1).
    while at_floor and session.estimated_minutes > window:
        tail = [p for p in reversed(session.prescriptions[1:]) if p.sets > 2
                and (p in lifts or p.exercise_id in constraints.focus_ids)]
        if not tail:
            break
        tail[0].sets -= 1
    return session


def _warm_up_cuts(style: WarmUpStyle, *, at_floor: bool) -> list[dict[str, object]]:
    """What the warm-up gives back, in order, when the workout runs over its window."""
    from app.models import warm_up

    cuts: list[dict[str, object]] = [{"minutes": warm_up.shortest_minutes(style)}, {"moves_only": True}]
    if at_floor:
        cuts.append({"lighter": "none"})
    return cuts


def _shortest_warm_up(style: WarmUpStyle | None) -> WarmUpStyle | None:
    """The warm-up at its shortest short of the floor cuts, to judge whether a lift fits."""
    if style is None:
        return None
    for update in _warm_up_cuts(style, at_floor=False):
        style = style.model_copy(update=update)
    return style


def warm_up_style(constraints: _Constraints, equipment: list[str] | None,
                  catalog: ExerciseCatalog) -> WarmUpStyle:
    """Who the warm-up is for (warmup.general.v1, warmup.who.v1): the easy cardio their
    equipment allows, shorter for experienced lifters, longer and gentler from 60, low
    impact at a high body weight, breathing first after birth, seated moves when they
    train seated."""
    from app.data.exercise_db import fits
    from app.models import warm_up

    kit = implied_kit(equipment, None)
    picks = warm_up.SEATED_CARDIO if constraints.seated else warm_up.CARDIO_PICKS
    cardio = next((i for i in picks if (ex := catalog.get(i)) is not None and fits(ex, kit)
                   and constraints.option_ok(ex)), None)
    experienced = constraints.experienced and not constraints.older
    short = constraints.window is not None and constraints.window <= int(_WARM_UP["short_window"])
    if short:
        minutes: int | None = int(BOOK.rule("warmup.who.v1")["older_short_minutes"]
                                  if constraints.older else _WARM_UP["short_minutes"])
    else:
        minutes = int(_WARM_UP["experienced_minutes"]) if experienced else None
    return WarmUpStyle(
        minutes=minutes, short=short,
        cardio_id=cardio, older=constraints.older, low_impact=constraints.high_body_weight,
        seated=constraints.seated, after_birth=constraints.after_birth,
    )


def ladder_options(
    ex: Exercise, catalog: ExerciseCatalog, equipment: list[str] | None,
    ok: Callable[[Exercise], bool] | None = None,
) -> tuple[ExerciseOption | None, ExerciseOption | None]:
    """The step easier and the step harder than `ex` on its capability ladder (DESIGN.md
    §5) that the athlete can do with their kit (and that `ok` accepts): the nearest rung
    below and the next rung above. (None, None) off the ladders or for loaded lifts."""
    placed = capability.place(ex)
    if placed is None or not placed.family.reps_based:
        return None, None
    fam = placed.family

    def first_on(rung: int) -> ExerciseOption | None:
        for ex_id in fam.rungs[rung]:
            cand = catalog.get(ex_id)
            if cand is None or cand.id == ex.id:
                continue
            if not fits(cand, equipment):
                continue
            if ok is not None and not ok(cand):
                continue
            return ExerciseOption(exercise_id=cand.id, display_name=cand.name)
        return None

    easier = next((o for r in range(placed.rung - 1, -1, -1) if (o := first_on(r))), None)
    harder = first_on(placed.rung + 1) if placed.rung < fam.top else None
    return easier, harder


def _novelty_why(ex: Exercise, pattern: MovementPattern, constraints: _Constraints,
                 swap: _Swap | None, *, stretch: bool) -> Why | None:
    """The novelty trace on an exercise new to the athlete (DESIGN.md §10 novelty budget):
    why it came in, and what it replaced. None when it isn't new, or there's no history to
    be new against."""
    history = constraints.history
    if history is None or not history.known:
        return None
    if swap is not None:
        rule = BOOK.rule("novelty.stalled.v1" if swap.need == "stalled" else "novelty.stale.v1")
        variant = "one" if swap.need == "stale" and swap.facts.get("blocks") == 1 else None
        return rule.trace(variant, kind="novelty", need=swap.need, old=swap.old_name,
                          replaces_id=swap.old_id,
                          budgeted=True, **dict(swap.facts))
    if constraints.familiar(ex):
        return None
    words = PATTERN_WORDS.get(pattern, pattern.value.replace("_", " ").capitalize()).lower()
    rule = BOOK.rule("novelty.new.v1")
    if stretch:
        return rule.trace("stretch", kind="novelty", need="stretch", budgeted=False)
    if pattern in constraints.lead_patterns:
        return rule.trace("undertrained", kind="novelty", need="undertrained", pattern=words,
                          budgeted=False)
    return rule.trace(kind="novelty", need="gap", budgeted=False)


def _selection_why(ex: Exercise, pattern: MovementPattern, constraints: _Constraints, *,
                   first: bool, stretch: bool, liked: bool, gear: bool,
                   kept: bool = False, lower: bool = False,
                   trunk: bool = False) -> list[Why]:
    """Why this exercise got its slot (DESIGN.md §10 decision trace)."""
    words = PATTERN_WORDS.get(pattern, pattern.value.replace("_", " ").capitalize())
    out: list[Why] = []
    if lower:
        # The slot itself came from the full-body legs rule; the pick reason (familiar,
        # preferred gear...) still follows below.
        out.append(_LOWER_MAIN.trace(kind="selection", pattern=words))
    if trunk:
        out.append(_TRUNK.trace(kind="selection"))
    if stretch:
        v = constraints.verdict(ex)
        out.append(BOOK.rule("selection.stretch.v1").trace(
            kind="selection", current=v.current_name or "current level"))
    elif pattern in constraints.lead_patterns:
        key = _PROFILE_PATTERN.get(pattern)
        sets = constraints.weekly_sets.get(key) if key else None
        rule = BOOK.rule("selection.undertrained_lead.v1")
        out.append(rule.trace("measured", kind="selection", pattern=words, weekly_sets=sets)
                   if sets is not None else rule.trace(kind="selection", pattern=words))
    elif kept:
        out.append(BOOK.rule("novelty.continuity.v1").trace(kind="selection"))
    elif liked:
        out.append(BOOK.rule("selection.preferred_lift.v1").trace(kind="selection"))
    elif gear and ex.equipment:
        out.append(BOOK.rule("selection.preferred_equipment.v1").trace(
            kind="selection", equipment=_gear_words(ex.equipment)))
    elif not lower and not trunk:
        out.append(BOOK.rule("selection.pattern_order.v1").trace(
            kind="selection", pattern=words.lower() + " work"))
    if not stretch and constraints.beginner and _simple_version(ex, constraints):
        out.append(BOOK.rule("selection.simple_versions_first.v1").trace(kind="selection"))
    if first:
        out.append(BOOK.rule("selection.main_lift_first.v1").trace(kind="selection"))
    return out


def _simple_version(ex: Exercise, constraints: _Constraints) -> bool:
    """`ex` is the dumbbell or machine version of a main lift, picked because the athlete is
    new to lifting and has no measured or declared level for it
    (selection.simple_versions_first.v1)."""
    p = capability.place(ex.id)
    if p is None or p.family.key not in capability.SIMPLE_ENTRY:
        return False
    level = constraints.levels.get(p.family.key)
    return bool(level and not level.known and p.rung == capability.SIMPLE_ENTRY[p.family.key])


def _gear_words(equipment: str) -> str:
    return {"body only": "your bodyweight", "dumbbell": "dumbbells", "barbell": "a barbell",
            "machine": "a machine", "cable": "the cable stack", "kettlebells": "kettlebells",
            "bands": "bands"}.get(equipment, equipment)


def _finish(session_date: date, focus: str, prescriptions: list[Prescription],
            catalog: ExerciseCatalog, goal: str | None, *,
            warm_up_style: WarmUpStyle | None = None) -> Session:
    for p in prescriptions:
        # A hard-efforts circuit stays one (cardio.hard_efforts.v1); the lifts are re-paired.
        p.superset_group = hard_efforts.CIRCUIT_TAG if hard_efforts.in_circuit(p) else None
    # Superset the two trailing accessories to save time (never the finishers: cardio,
    # balance or pelvic floor work come on their own at the end).
    session_why: list[Why] = []
    trailing = int(BOOK.rule("time.superset_accessories.v1")["trailing"])
    lifts = [p for p in prescriptions if not _is_finisher(catalog.get(p.exercise_id))]
    if pairs_every_lift(goal) and len(lifts) >= 2:
        # Fat loss and fitness goals: every lift paired with one for another body part
        # (time.paired_sets.v1), the finishers after them.
        paired = _pair_by_region(lifts, catalog)
        prescriptions = paired + [p for p in prescriptions if p not in lifts]
        session_why.append(_PAIRED.trace(kind="time"))
    elif len(lifts) >= trailing:
        paired = superset_trailing(prescriptions, catalog)
        if paired is not None:
            prescriptions = paired
            session_why.append(BOOK.rule("time.superset_accessories.v1").trace(kind="time"))
    session = Session(date=session_date, focus=focus, prescriptions=prescriptions,
                      why=session_why, warm_up_style=warm_up_style)
    rest.assign_rests(session, catalog, goal)
    return session


_FINISHER_CATEGORIES = frozenset({"cardio", "mobility", "balance"})
_PAIRED = BOOK.rule("time.paired_sets.v1")
_EASY_PAIR = BOOK.rule("selection.easy_to_pair.v1")
_SAME_SPOT = BOOK.rule("time.same_spot_pairs.v1")
_LOWER_REGION = frozenset({MP.squat, MP.hinge, MP.lunge})
_LEG_MUSCLES = frozenset({"quadriceps", "hamstrings", "glutes", "calves", "adductors",
                          "abductors"})
_TRUNK_REGION = frozenset({MP.core, MP.rotation, MP.carry})
_HEAVY_MAIN = frozenset({MP.squat, MP.hinge})
#: Movements a bodyweight exercise trains as hard as a weight does: pull-ups and core work.
_BODYWEIGHT_COUNTS = _TRUNK_REGION | {MP.vertical_pull}


_BIG_FIRST = BOOK.rule("selection.big_lifts_first.v1")
_CORE_LAST = BOOK.rule("selection.core_last.v1")


def _lift_tier(ex: Exercise | None) -> int:
    """Where a lift goes in the workout: 0 explosive, 1 multi-joint, 2 single-joint,
    3 core and carries (selection.big_lifts_first.v1, selection.core_last.v1)."""
    if ex is None:
        return int(_BIG_FIRST["single_joint"])
    if (ex.movement_pattern is not None
            and ex.movement_pattern.value in _CORE_LAST["patterns"]):
        return int(_CORE_LAST["tier"])
    if ex.category in _CORE_LAST["explosive_categories"]:
        return int(_CORE_LAST["explosive_tier"])
    return int(_BIG_FIRST["multi_joint" if ex.mechanic == "compound" else "single_joint"])


def small_lift(ex: Exercise | None) -> bool:
    """A single-joint or core exercise: never opens a workout that has a bigger lift
    (selection.big_lifts_first.v1). Cardio and mobility work aren't lifts at all."""
    return not _is_finisher(ex) and _lift_tier(ex) >= int(_BIG_FIRST["single_joint"])


def big_lift_first[T](items: list[T], ex_of: Callable[[T], Exercise | None],
                      group_of: Callable[[T], str | None],
                      priority_ids: Collection[str]) -> list[T]:
    """A workout never opens with a small exercise while it has a bigger one
    (selection.big_lifts_first.v1): the first big one, with its group, goes ahead of it. An
    exercise they said matters most stays where it is."""
    lifts = [(i, ex) for i in items if (ex := ex_of(i)) and not _is_finisher(ex)]
    big = next((i for i, ex in lifts if not small_lift(ex)), None)
    if big is None or big is lifts[0][0] or lifts[0][1].id in priority_ids:
        return items
    ahead = [big, *(i for i in items if group_of(big) and group_of(i) == group_of(big)
                    and i is not big)]
    at = items.index(lifts[0][0])
    return [*items[:at], *ahead, *(i for i in items[at:] if not any(i is a for a in ahead))]


def _in_lift_order(prescriptions: list[Prescription],
                   catalog: ExerciseCatalog) -> list[Prescription]:
    """The day's lifts in training order: the lead lift (main, priority or least trained
    lift) stays first; then explosive moves, multi-joint lifts, single-joint lifts, and core
    work last. Ties keep the order they were picked in. The slot rotation picks by movement
    pattern, so a plank or a fly could otherwise land before a split squat or a row."""
    if len(prescriptions) < 3:
        return prescriptions
    head, rest = prescriptions[:1], prescriptions[1:]
    return head + sorted(rest, key=lambda p: _lift_tier(catalog.get(p.exercise_id)))


def _legs_push_pull_first(order: list[MovementPattern],
                          workable: Callable[[MovementPattern], bool]) -> list[MovementPattern]:
    """The day's first legs, push and pull patterns (that have something to pick) moved to
    the front, in their own order; the rest after them."""
    groups = (_LOWER_REGION, {MP.horizontal_push, MP.vertical_push},
              {MP.horizontal_pull, MP.vertical_pull})
    front = [p for p in order
             if workable(p) and any(p in g for g in groups)]
    picked: list[MovementPattern] = []
    for g in groups:
        first = next((p for p in front if p in g), None)
        if first is not None:
            picked.append(first)
    picked = [p for p in order if p in picked]
    return picked + [p for p in order if p not in picked]


_DONE_LYING = re.compile(r"\b(lie|lying|kneel\w*|plank|on all fours|hands and knees|get-up)\b",
                         re.IGNORECASE)


@cache
def _spot_of(equipment: str | None, needs: tuple[str, ...],
             words: str) -> str:
    if equipment in _SAME_SPOT["stations"]:
        return "station"
    if equipment in _SAME_SPOT["carried"] and not needs and not _DONE_LYING.search(words):
        return "anywhere"
    return "open"


def spot(ex: Exercise | None) -> str:
    """station | anywhere | open: where in a gym an exercise is done
    (time.same_spot_pairs.v1). Cable and machine exercises at their station, which seldom
    has floor space or a bench next to it; floor work, bench work, a barbell and bodyweight
    moves in the open area; dumbbell or kettlebell moves done standing or sitting
    anywhere, as the weights go where the athlete goes."""
    if ex is None:
        return "open"
    return _spot_of(ex.equipment, tuple(ex.needs),
                    " ".join([ex.name, *ex.instructions]))


def heavy_barbell(ex: Exercise | None) -> bool:
    """A barbell squat or hinge, done on its own: the superset review behind
    time.paired_sets.v1 advises against pairing heavy free-weight lifts."""
    return (ex is not None and ex.equipment in _EASY_PAIR["later"]
            and ex.movement_pattern in _HEAVY_MAIN)


def same_spot(a: Exercise | None, b: Exercise | None) -> bool:
    """`a` and `b` can be done back to back without crossing the gym
    (time.same_spot_pairs.v1): both at a station (a cable or machine), both in the open
    area, or one of them a dumbbell or kettlebell move done standing or sitting."""
    here, there = spot(a), spot(b)
    return here == there or "anywhere" in (here, there)


def superset_trailing(prescriptions: list[Prescription],
                      catalog: ExerciseCatalog) -> list[Prescription] | None:
    """`prescriptions` with two of the last lifts done back to back
    (time.superset_accessories.v1), or None when no two of them are done in one spot
    (time.same_spot_pairs.v1): a cable exercise and a plank stay apart. The last two when
    they share a spot; otherwise the latest pair from the last few lifts that does, the
    earlier one moved next to its partner when that keeps big lifts before small ones
    (finishers stay where they are)."""
    lifts = [p for p in prescriptions if not _is_finisher(catalog.get(p.exercise_id))]
    trailing = int(BOOK.rule("time.superset_accessories.v1")["trailing"])
    if len(lifts) < trailing:
        return None
    window = lifts[-int(_SAME_SPOT["window"]):] if len(lifts) > trailing else lifts
    exs = [catalog.get(p.exercise_id) for p in window]
    # The earlier one only moves past lifts as big as itself, so the workout still runs big
    # to small (selection.big_lifts_first.v1).
    tiers = [_lift_tier(e) for e in exs]
    # A barbell squat or hinge only when nothing else pairs.
    pairs = [(not (heavy_barbell(exs[i]) or heavy_barbell(exs[j])), j, i)
             for j in range(len(window)) for i in range(j)
             if same_spot(exs[i], exs[j]) and (len(lifts) == trailing or window[i] is not lifts[0])
             and all(t == tiers[i] for t in tiers[i + 1:j])]
    if not pairs:
        return None
    _, j, i = max(pairs)
    first, partner = window[i], window[j]
    out = [p for p in prescriptions if p is not first]
    out.insert(out.index(partner), first)
    first.superset_group = partner.superset_group = "A"
    return out


def _alone(prescriptions: list[Prescription], catalog: ExerciseCatalog) -> list[int]:
    """Where in `prescriptions` the lifts are that `_pair_by_region` leaves on their own."""
    lifts = [(i, p.model_copy(update={"superset_group": None}))
             for i, p in enumerate(prescriptions)
             if not _is_finisher(catalog.get(p.exercise_id)) and not hard_efforts.in_circuit(p)]
    at = {id(c): i for i, c in lifts}
    return [at[id(p)] for p in _pair_by_region([c for _, c in lifts], catalog)
            if not p.superset_group]


def _swap_for_partners(prescriptions: list[Prescription], catalog: ExerciseCatalog,
                       equipment: list[str], constraints: _Constraints, used: set[str],
                       params: PlanParams, *, is_deload: bool) -> list[Prescription]:
    """Where every lift is paired (time.paired_sets.v1), a pair is done in one
    spot (time.same_spot_pairs.v1). When two or more lifts would be left on their own
    (a cable crunch and a glute bridge on the floor; two lifts for the same muscles), one
    of them is swapped for a lift doing the same job that pairs, as long as that leaves
    fewer on their own. A barbell squat or hinge leading the day stays: it is done on its
    own on purpose."""
    alone = _alone(prescriptions, catalog)
    for _ in range(len(alone)):
        if len(alone) <= 1:
            break
        best: tuple[int, int, Prescription] | None = None
        for i in reversed(alone):
            old = catalog.get(prescriptions[i].exercise_id)
            if old is None or (i == 0 and heavy_barbell(old)):
                continue
            # As big a lift as the one it replaces, as well known (selection.staples_first.v1),
            # never one without weights in place of one with, nor a barbell squat or hinge.
            staples = {i for ids in _staples(old.movement_pattern, params.band) for i in ids} \
                if old.movement_pattern is not None else set()
            for c in same_job_pool(old, catalog, equipment):
                if c.mechanic != old.mechanic or heavy_barbell(c) or (
                        c.equipment == "body only" != old.equipment) or (
                        old.id in staples and c.id not in staples):
                    continue
                if c.id in used or not constraints.allows(c) or constraints.below_level(c) \
                        or c.category != old.category or _region(c) != _region(old):
                    continue
                was = prescriptions[i]
                # The effort of the lift it replaces: an easy first week stays easy.
                effort = params.rir if was.intensity_value is None else was.intensity_value
                new = _prescribe(c, replace(params, rir=effort), is_deload=is_deload, power=False,
                                 guessed=constraints.guessed(c))
                new.sets = was.sets
                if load := _starting_load(c, new, constraints):
                    set_start(new, c, load, constraints)
                new.easier, new.harder = ladder_options(c, catalog, equipment,
                                                        constraints.option_ok)
                new.why = [_PAIRED.trace(kind="selection"),
                           *(w for w in new.why if w.kind != "selection")]
                trial = [*prescriptions[:i], new, *prescriptions[i + 1:]]
                left = len(_alone(trial, catalog))
                if left < len(alone) and (best is None or left < best[0]):
                    best = (left, i, new)
            if best is not None and best[0] <= 1:
                break
        if best is None:
            break
        _, i, new = best
        used.discard(prescriptions[i].exercise_id)
        used.add(new.exercise_id)
        prescriptions = [*prescriptions[:i], new, *prescriptions[i + 1:]]
        alone = _alone(prescriptions, catalog)
    return prescriptions


def pairs_every_lift(goal: str | None) -> bool:
    """A goal whose workouts pair every lift with one for another body part
    (time.paired_sets.v1): fat loss, fitness, health, after a birth."""
    return rest.goal_kind(goal).value in _PAIRED["goals"]


def _region(ex: Exercise | None) -> str:
    """legs | trunk | push | pull: which part of the body an exercise mostly works (a
    pushing and a pulling exercise rest each other's muscles, so they pair too)."""
    if ex is None:
        return "push"
    if ex.movement_pattern in _LOWER_REGION or (
            ex.primary_muscles and set(ex.primary_muscles) <= _LEG_MUSCLES):
        return "legs"
    if ex.movement_pattern in _TRUNK_REGION:
        return "trunk"
    if ex.movement_pattern in (MP.horizontal_pull, MP.vertical_pull):
        return "pull"
    return "push"


def _pair_by_region(lifts: list[Prescription], catalog: ExerciseCatalog) -> list[Prescription]:
    """The lifts in pairs (A, B, C...), each with a lift for another body part or, failing
    that, other muscles; the first lift stays first (on its own when it is a barbell squat
    or hinge), and a lift with no partner left stays on its own."""
    remaining = list(lifts)
    out: list[Prescription] = []
    letters = iter("ABCDEFGH")
    while remaining:
        first = remaining.pop(0)
        ex = catalog.get(first.exercise_id)
        if not out and heavy_barbell(ex):
            out.append(first)
            continue
        region = _region(ex)
        muscles = set(ex.primary_muscles) if ex is not None else set()
        others = [catalog.get(p.exercise_id) for p in remaining]
        regions = [_region(o) for o in others]
        # Another body part first (legs with a push or a pull, a push with a pull); on an
        # upper or lower day, where most lifts share one, a lift for other muscles (squat
        # with a hamstring curl, a fly with a lateral raise). Then the partner from the body
        # part most of the rest share, so the lifts left over can still be paired; lifts
        # with the same number of sets first: a round is one set of each.
        # Core work is the partner of last resort, so it stays at the end of the workout
        # (selection.core_last.v1). Only a partner done in the same spot: no cable or machine
        # exercise with floor, bench or barbell work (time.same_spot_pairs.v1). And core work
        # pairs only once no other lift is left: pulled forward into a pair, it would come
        # before them (a dead bug paired with a row ahead of the leg press).
        options = [(remaining[i].sets == first.sets, r != "trunk", r != region,
                    regions.count(r), -i)
                   for i, (r, o) in enumerate(zip(regions, others, strict=True))
                   if same_spot(ex, o)
                   and (r != "trunk" or all(q == "trunk" for j, q in enumerate(regions) if j != i))
                   and (r != region or (muscles and o is not None and o.primary_muscles
                                      and not muscles & set(o.primary_muscles)))]
        partner = remaining[-max(options)[4]] if options else None
        if partner is None:
            out.append(first)
            continue
        remaining.remove(partner)
        if partner.sets != first.sets:
            # A round is one set of each (the watch repeats the pair as a whole): an eased
            # main lift (ramp-up week) eases its partner too.
            first.sets = partner.sets = min(first.sets, partner.sets)
        first.superset_group = partner.superset_group = next(letters)
        out += [first, partner]
    return out


def _lighten(session: Session, catalog: ExerciseCatalog) -> None:
    """A day the athlete said they're tired on: one set fewer on every lift, never below
    two (volume.lighter_day.v1). Finishers and cardio stay as they are."""
    from app.coach import lighter_day

    lighter_day.lighten(session, catalog)


def _is_finisher(ex: Exercise | None) -> bool:
    return ex is not None and (ex.category in _FINISHER_CATEGORIES
                               or ex.id in (BALANCE_FINISHER, PELVIC_FLOOR_FINISHER))


def fit_count(session: Session, catalog: ExerciseCatalog, goal: str | None,
              minutes: int | None) -> int:
    """How many of the session's exercises fit the athlete's session window (work + rests;
    the first exercises are the main lifts, so the tail goes first)."""
    n = len(session.prescriptions)
    if not minutes:
        return n
    while n > MIN_EXERCISES_PER_SESSION:
        trimmed = _finish(session.date, session.focus,
                          [p.model_copy(deep=True) for p in session.prescriptions[:n]],
                          catalog, goal, warm_up_style=_shortest_warm_up(session.warm_up_style))
        if trimmed.estimated_minutes <= minutes:
            break
        n -= 1
    return n


#: How much training each experience level stands for, lowest first ("returning" has
#: trained before but is coming back from a break).
_EXPERIENCE_RANK = {"beginner": 0, "returning": 1, "intermediate": 2, "advanced": 3}


def _experience(user: UserModel, inputs: PlanningInputs | None) -> str | None:
    """The experience the plan is built for: the onboarding answer, or what the training
    record shows when it shows more. A record can prove someone has trained at least that
    much, never that they haven't (a watch holds a year, not a career), so it only ever
    raises the answer (2026-11-27: a lifter of eight years who tapped "A few years")."""
    declared = user.experience_level.value if user.experience_level else None
    inferred = inputs.experience_band if inputs is not None else None
    if declared is None or inferred not in _EXPERIENCE_RANK:
        return declared or inferred
    if _EXPERIENCE_RANK[inferred] > _EXPERIENCE_RANK.get(declared, -1):
        return inferred
    return declared


def _constraints_for(user: UserModel, inputs: PlanningInputs | None,
                     history: novelty.History | None = None) -> _Constraints:
    regions = safety.injury_regions(user.injuries)
    excluded = frozenset(m for r in regions for m in safety.REGION_MUSCLES.get(r, set()))
    patterns = frozenset(p for r in regions for p in safety.REGION_PATTERNS.get(r, set()))
    back_muscles, back_patterns = safety.lower_back_only(regions)
    knee_muscles, knee_patterns = safety.region_only(regions, "knee")
    avoid = tuple(
        a.strip().lower() for a in [*user.dislikes, *(inputs.avoid if inputs else [])] if a.strip()
    )
    e1rm: dict[str, float] = {}
    if inputs is not None:
        for key, value in inputs.e1rm_estimates.items():
            if value and value > 0:
                e1rm[_norm(key.split(":", 1)[-1])] = float(value)
    ramp = needs_ramp(user, inputs)
    allow_expert = user.experience_level == "advanced" and user.age_group() not in OLDER_BANDS
    preferred = tuple(dict.fromkeys(
        _norm(n) for n in [*user.preferred_exercises, *(inputs.exercise_prior if inputs else [])]
        if n and n.strip()
    ))
    lead = tuple(dict.fromkeys(
        mp for p in (inputs.undertrained_patterns if inputs else [])
        for mp in _UNDERTRAINED_PATTERNS.get(str(p).strip().lower(), [])
        if mp not in patterns
    ))
    never_gear = frozenset(inputs.never_equipment) if inputs is not None else frozenset()
    never_names = tuple(inputs.never_exercises) if inputs is not None else ()
    gear = tuple(
        g for g in (inputs.preferred_equipment if inputs is not None else []) if g not in never_gear
    )
    experience = _experience(user, inputs)
    start_low = starts_low(user, experience)
    levels = capability.levels_for(inputs.capabilities if inputs is not None else None,
                                   experience,
                                   below=int(_BELOW_ENTRY["rungs_below"]) if start_low else 0)
    push = inputs.coaching_push if inputs is not None else "moderate"
    if not allow_expert and (capability.band(levels) == "advanced" or experience == "advanced") \
            and user.age_group() not in OLDER_BANDS:
        allow_expert = True
    base = _Constraints(excluded, patterns, avoid, e1rm or None, ramp, allow_expert,
                        preferred, lead, gear, never_gear, never_names, levels, frozenset(),
                        push, weekly_sets=dict(inputs.weekly_sets_by_pattern) if inputs else {},
                        history=history,
                        appetite=inputs.novelty_appetite if inputs is not None else "moderate",
                        age_group=user.age_group(), sex=user.sex,
                        beginner=experience == "beginner",
                        experienced=experience in ("intermediate", "advanced"),
                        activity=user.activity_level.value if user.activity_level else None,
                        after_birth=after_birth(user), high_body_weight=high_body_weight(user),
                        start_low=start_low,
                        e1rm_from=dict(inputs.e1rm_sources) if inputs is not None else {},
                        excluded_exercises=frozenset(
                            i for r in regions for i in safety.REGION_EXERCISES.get(r, ())),
                        back_only_muscles=back_muscles, back_only_patterns=back_patterns,
                        knee_only_muscles=knee_muscles, knee_only_patterns=knee_patterns,
                        # Every path (first plan, the coach's edits, an extra workout)
                        # keeps a seated athlete's exercises seated.
                        seated=plan_brief_seated(user))
    return replace(base, stretch_ids=_pick_stretches(base, implied_kit(user.equipment, inputs)))


def plan_brief_seated(user: UserModel) -> bool:
    """They train seated: the "Trains seated" coach note (population.trains_seated.v1)."""
    return any(n.kind == "condition" and n.text == SEATED_NOTE for n in user.coach_notes)


def _pick_stretches(constraints: _Constraints, equipment: list[str] | None) -> frozenset[str]:
    """The block's deliberate stretches (DESIGN.md §5): in a family where the athlete owns
    their rung (measured or declared, enough reps), the next rung up, as many as the
    coaching push allows (low none, moderate one, high two). Never during a ramp."""
    budget = capability.stretch_budget(constraints.push)
    if budget <= 0 or constraints.ramp:
        return frozenset()
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    picked: list[str] = []
    for fam in capability.FAMILIES:
        level = constraints.levels.get(fam.key)
        if level is None or not level.ready or level.rung >= fam.top:
            continue
        for ex_id in fam.rungs[level.rung + 1]:
            ex = catalog.get(ex_id)
            if ex is None or not fits(ex, equipment):
                continue
            if replace(constraints, stretch_ids=frozenset({ex_id})).allows(ex):
                picked.append(ex_id)
                break
        if len(picked) >= budget:
            break
    return frozenset(picked)


def _novelty_swaps(probes: list[tuple[str, list[Prescription]]], catalog: ExerciseCatalog,
                   equipment: list[str], constraints: _Constraints) -> dict[str, _Swap]:
    """The block's chosen changes (DESIGN.md §10 novelty budget), at most the budget: a
    stalled lift (main lifts too) first, longest stall first; then accessories that ran
    long enough, longest run first. Main lifts never rotate just for variety. Each
    replacement trains the same pattern with the same mechanic, is new to last block, fits
    every day it lands on, passes the athlete's constraints (rung, never-lists, injuries)
    and their preferred gear ranks first."""
    history = constraints.history
    n = novelty.budget(constraints.appetite)
    if history is None or n <= 0:
        return {}
    stale_after = novelty.stale_blocks(constraints.appetite)
    days: dict[str, set[str]] = defaultdict(set)
    main: set[str] = set()
    for day, prescriptions in probes:
        for i, p in enumerate(prescriptions):
            days[p.exercise_id].add(day)
            if i == 0:
                main.add(p.exercise_id)
    in_use = set(days)
    needs: list[tuple[int, int, str, str]] = []
    for ex_id in days:
        if ex_id in constraints.stretch_ids or ex_id not in history.previous:
            continue
        if ex_id in history.stalled:
            needs.append((0, -history.stalled[ex_id], ex_id, "stalled"))
        elif (ex_id not in main and stale_after
              and history.trained_blocks.get(ex_id, 0) >= stale_after):
            needs.append((1, -history.trained_blocks[ex_id], ex_id, "stale"))
    swaps: dict[str, _Swap] = {}
    for _, _, ex_id, need in sorted(needs):
        if len(swaps) >= n:
            break
        old = catalog.get(ex_id)
        if old is None or old.movement_pattern is None:
            continue
        isolation = old.mechanic == "isolation"
        known = history

        def fits(c: Exercise, old: Exercise = old, isolation: bool = isolation,
                 ex_id: str = ex_id, known: novelty.History = known) -> bool:
            if c.id == old.id or c.id in in_use or c.id in known.previous:
                return False
            if (c.mechanic == "isolation") != isolation or not known.offerable(c):
                return False
            if old.force and c.force and c.force != old.force:
                return False  # a rear-delt fly is no variation of an overhead press
            if capability.harder_than(old, c):
                return False  # a fresh challenge, never an easier rung of the same skill
            if not constraints.allows(c) or not c.primary_muscles or not _a_variation(c, old):
                return False
            return all(day not in DAY_MUSCLES or set(c.primary_muscles) <= DAY_MUSCLES[day]
                       for day in days[ex_id])

        pool = [c for c in same_job_pool(old, catalog, equipment) if fits(c)]
        if not pool:
            continue
        shared = set(old.primary_muscles)
        # Their preferred gear, then the same gear (a barbell squat stalls → another
        # barbell squat), then the most shared muscles, staples first.
        gear = old.equipment
        pool.sort(key=lambda c: (c.equipment not in constraints.preferred_equipment,
                                 c.equipment != gear,
                                 -len(shared & set(c.primary_muscles)), _selection_rank(c)))
        new = pool[0]
        in_use.add(new.id)
        facts = ({"exposures": history.stalled[ex_id]} if need == "stalled"
                 else {"blocks": history.trained_blocks[ex_id]})
        swaps[ex_id] = _Swap(old_id=ex_id, new_id=new.id, need=need, old_name=old.name,
                             facts=facts)
    return swaps


_FOCUS_MUSCLES = {"upper_body": _UPPER_MUSCLES, "lower_body": _LOWER_MUSCLES,
                  "push": _PUSH_MUSCLES, "pull": _PULL_MUSCLES, "legs": _LOWER_MUSCLES}


def _named_by_muscle(ex: Exercise) -> bool:
    """`ex` is a lift for one muscle: an isolation lift, or one the catalog files under
    pattern `isolation`, a label that says nothing about how it moves."""
    return ex.mechanic == "isolation" or ex.movement_pattern == MovementPattern.isolation


def same_force(c: Exercise, ex: Exercise) -> bool:
    """`c` pushes where `ex` pushes and pulls where it pulls (unlabelled counts as either)."""
    return not (ex.force and c.force and c.force != ex.force)


def does_the_same_job(c: Exercise, ex: Exercise) -> bool:
    """`c` can stand in for `ex`: it works `ex`'s main muscle and never turns a push into a
    pull. Every swap anywhere (the swap list, a vetoed or stale lift's replacement) passes
    this, however short the list ends up: a short list beats a wrong one.
    A lift for one muscle is named by that muscle, so `c` must have it as a main muscle of
    its own. A compound lift is named by its movement (see `same_job_pool`) and `c` must
    still work its main muscle (a glute-led kneeling squat: a back squat, which works the
    glutes too)."""
    worked = set(c.primary_muscles)
    if not _named_by_muscle(ex):
        worked |= set(c.secondary_muscles)
    return bool(set(ex.primary_muscles) & worked) and keeps_direction(c, ex)


#: Leg muscles: the catalog's push and pull labels say nothing about their lifts (a glute
#: bridge is a "push", a pull-through a "pull", both drive the hips forward).
_LEG_MUSCLES = frozenset({"quadriceps", "hamstrings", "glutes", "calves", "abductors",
                          "adductors"})


def keeps_direction(c: Exercise, ex: Exercise) -> bool:
    """`c` never turns `ex`'s push into a pull (a rear-delt fly is no overhead press), or
    either is held. For a leg lift the muscle alone decides."""
    return (same_force(c, ex) or "static" in (ex.force, c.force)
            or set(ex.primary_muscles) <= _LEG_MUSCLES)


def same_job_pool(ex: Exercise, catalog: ExerciseCatalog,
                  equipment: list[str] | None) -> list[Exercise]:
    """Every lift inside `equipment` that does `ex`'s job (`does_the_same_job`). A lift for
    one muscle draws on every lift for that muscle, whatever their pattern label (a leg
    extension: other quad isolation lifts, then squats and lunges for the quads); a compound
    lift draws on its own movement pattern (a squat: other squats)."""
    if ex.movement_pattern is None:
        return []
    source = (catalog.available(equipment) if _named_by_muscle(ex)
              else catalog.by_pattern(ex.movement_pattern, equipment))
    return [c for c in source if c.id != ex.id and does_the_same_job(c, ex)]


def same_muscle_pool(ex: Exercise, catalog: ExerciseCatalog,
                     equipment: list[str] | None) -> list[Exercise]:
    """Every lift inside `equipment` with `ex`'s main muscle as a main muscle of its own,
    pushing where `ex` pushes (`keeps_direction`), whatever its pattern label. What a lift for one muscle draws
    on already (`same_job_pool`); for a compound lift, the swaps past its own pattern, so a
    lift whose pattern holds few lifts (a Russian twist, a wall sit, a bodyweight squat at
    home) still gets a choice: crunches and side bends, squats, lunges."""
    main = set(ex.primary_muscles)
    return [c for c in catalog.available(equipment)
            if c.id != ex.id and main & set(c.primary_muscles)
            and keeps_direction(c, ex)]


#: Lifting categories: a lift of any kind can be swapped for one of these.
LIFTING = frozenset({"strength", "powerlifting"})
#: Not lifts: a stretch swaps for a stretch, a warm-up for a warm-up, cardio for cardio.
_NOT_LIFTS = frozenset({"mobility", "warm_up", "cardio"})


def same_kind(c: Exercise, ex: Exercise) -> bool:
    """`c` is the same kind of exercise as `ex`: a plain lift stands in for any lift (a
    Romanian deadlift for a power clean), but a snatch, a jump, a leg swing or a stretch
    only for one of its own kind (no hang snatch in place of a leg curl)."""
    kind, c_kind = _kind(ex), _kind(c)
    if c_kind == kind:
        return True
    return c_kind in LIFTING and kind not in _NOT_LIFTS


def _kind(ex: Exercise) -> str:
    """`ex`'s category, with a swing, clean or snatch the catalog files as a plain lift
    counted as the Olympic lift it is."""
    if ex.category in LIFTING:
        placed = capability.place(ex)
        if (placed is not None and placed.family.key == "olympic") \
                or _OLYMPIC_WORDS & _words(ex.name):
            return "olympic weightlifting"
    return ex.category


_OLYMPIC_WORDS = frozenset({"clean", "snatch", "jerk"})


def alternative_for(ex: Exercise, catalog: ExerciseCatalog, user: UserModel,
                    inputs: PlanningInputs | None, history: novelty.History, *,
                    taken: set[str], focuses: set[str]) -> Exercise | None:
    """What a vetoed new exercise goes back to: the same pattern and mechanic, inside the
    athlete's constraints, fitting every day it sits on, not already in the plan. A lift
    they know comes first, then their preferred gear, the same gear and shared muscles."""
    found = alternatives_for(ex, catalog, user, inputs, history, taken=taken, focuses=focuses,
                             limit=1)
    return found[0] if found else None


def alternatives_for(ex: Exercise, catalog: ExerciseCatalog, user: UserModel,
                     inputs: PlanningInputs | None, history: novelty.History, *,
                     taken: set[str], focuses: set[str], limit: int = 3,
                     same_lift: bool = False) -> list[Exercise]:
    """`alternative_for`'s best `limit` picks, best first: what the athlete can swap an
    exercise for. Distinct lifts only (no renamed copy of one already listed), one per kind
    of equipment before a second of any kind.
    `same_lift`: the same lift with other equipment (Dumbbell Bench Press for Barbell Bench
    Press) comes first, for a swap made for the equipment, not for variety."""
    if ex.movement_pattern is None:
        return []
    constraints = _constraints_for(user, inputs, history)
    isolation = ex.mechanic == "isolation"
    shared = set(ex.primary_muscles)

    def allowed(c: Exercise) -> bool:
        return (c.id != ex.id and c.id not in taken
                # A stretch swaps for a stretch, a lift for a lift (both can be pattern "other").
                and same_kind(c, ex)
                and constraints.allows(c) and bool(c.primary_muscles)
                and not constraints.below_level(c)
                and (constraints.familiar(c) or history.offerable(c))
                and all(set(c.primary_muscles) <= _FOCUS_MUSCLES[f] for f in focuses
                        if f in _FOCUS_MUSCLES))

    candidates = [c for c in same_job_pool(ex, catalog, user.equipment) if allowed(c)]
    # Closest first: the same mechanic and force. Then, so a full gym never comes up empty,
    # the other mechanic or held instead of moved (a Pallof press: a woodchop). Last, for a
    # compound lift, other lifts for its main muscle past its own pattern label: the
    # catalog's patterns are uneven (a Russian twist's "rotation" holds shoulder rotations),
    # and an exercise with a real swap never says "no close swap".
    close = [c for c in candidates
             if (c.mechanic == "isolation") == isolation and same_force(c, ex)]
    wider = [c for c in candidates if c not in close]
    seen = {c.id for c in candidates}
    beyond = [c for c in same_muscle_pool(ex, catalog, user.equipment)
              if c.id not in seen and allowed(c)]

    def rank(pool: list[Exercise]) -> list[Exercise]:
        return sorted(pool, key=lambda c: (same_lift and _a_variation(c, ex),
                                           not constraints.familiar(c),
                                           c.equipment not in constraints.preferred_equipment,
                                           c.equipment != ex.equipment,
                                           -len(shared & set(c.primary_muscles)),
                                           _selection_rank(c), staple_rank(c)))

    out: list[Exercise] = []

    def fits(c: Exercise) -> bool:
        return c not in out and not any(_a_copy(c, o) for o in (ex, *out))

    # A real choice: one lift per kind of equipment first, so a
    # dumbbell row offers a cable, machine or bodyweight row, not three more dumbbell rows;
    # then the rest in rank order. The best pick stays first, and the wider pool only fills
    # what the close one leaves.
    for pool in (rank(close), rank(wider), rank(beyond)):
        for c in pool:
            if len(out) < limit and c.equipment not in {o.equipment for o in out} and fits(c):
                out.append(c)
        for c in pool:
            if len(out) < limit and fits(c):
                out.append(c)
    return out


_SAME_LIFT_WORDS = frozenset({
    "barbell", "dumbbell", "dumbbells", "cable", "machine", "the", "a", "with", "to", "and",
    "full", "standard", "regular", "basic", "traditional", "conventional", "back", "bb", "db",
    "medium", "grip", "normal", "flat",
})


def _words(name: str) -> set[str]:
    return {w for w in _norm(name).split("_") if w and not w.isdigit()}


def _a_variation(c: Exercise, old: Exercise) -> bool:
    """`c` trains the pattern differently, not the same lift under another catalog name
    ("Barbell Full Squat" is the back squat; "Barbell Hack Squat" is a variation)."""
    return bool(_words(c.name) - _words(old.name) - _SAME_LIFT_WORDS)


def _a_copy(c: Exercise, old: Exercise) -> bool:
    """`c` is `old` again under another name. The same lift with other equipment isn't: the
    machine shoulder press is what someone looks for when the dumbbells are taken."""
    return c.name in old.same_as or (c.equipment == old.equipment and not _a_variation(c, old))


def novelty_entries(weeks: list[Week]) -> list[NewExercise]:
    """The block-start card's list: every exercise the trace marks new, once, in plan order."""
    out: dict[str, NewExercise] = {}
    for week in weeks:
        for session in week.sessions:
            for p in session.prescriptions:
                w = next((w for w in p.why if w.kind == "novelty"), None)
                if w is None or p.exercise_id in out:
                    continue
                replaces = str(w.facts.get("replaces_id") or "") or None
                out[p.exercise_id] = NewExercise(
                    exercise_id=p.exercise_id, display_name=p.display_name,
                    need=str(w.facts.get("need", "gap")), text=w.text,
                    replaces_id=replaces,
                    replaces_name=str(w.facts["old"]) if "old" in w.facts else None,
                    budgeted=bool(w.facts.get("budgeted")),
                )
    return list(out.values())


def _is_preferred(ex: Exercise, preferred: tuple[str, ...]) -> bool:
    name = _norm(ex.name)
    return any(p == name or (len(p) > 4 and (p in name or name in p)) for p in preferred)


def _is_preferred_here(ex: Exercise, preferred: tuple[str, ...],
                       catalog: ExerciseCatalog) -> bool:
    """`ex` is a lift the athlete does or named, for this slot: a name that only contains
    theirs counts unless theirs is itself a catalog lift of another movement ("Push Up" is
    a push, so "Push Up To Side Plank" in the core slot isn't the push-up they do)."""
    name = _norm(ex.name)
    for p in preferred:
        if p == name:
            return True
        if len(p) > 4 and (p in name or name in p):
            own = _catalog_by_name(catalog).get(p)
            if own is None or own.movement_pattern == ex.movement_pattern:
                return True
    return False


@lru_cache(maxsize=4)
def _catalog_by_name(catalog: ExerciseCatalog) -> dict[str, Exercise]:
    return {_norm(e.name): e for e in catalog.all()}


def _preference_rank(ex: Exercise, preferred: tuple[str, ...]) -> int:
    """Where `ex` stands in the athlete's preferred lifts (declared ones come first), or
    len(preferred) when it isn't one."""
    name = _norm(ex.name)
    return next((i for i, p in enumerate(preferred)
                 if p == name or (len(p) > 4 and (p in name or name in p))), len(preferred))


BLOCK_WEEKS = int(BOOK.rule("block.length.v1")["weeks"])


#: Kit an athlete clearly has when they can do a rung that needs it: someone who does
#: pull-ups (logged, or in their own words) has a bar to do them on.
_KIT_FROM_LEVELS: dict[str, tuple[str, int]] = {"pull-up bar": ("vertical_pull", 1)}


def implied_kit(equipment: list[str], inputs: PlanningInputs | None) -> list[str]:
    """`equipment` plus the home kit their known levels show they have (_KIT_FROM_LEVELS).
    Unknown (guessed) levels imply nothing; a gym has every kit already."""
    if not equipment or inputs is None or not inputs.capabilities:
        return list(equipment)
    out = list(equipment)
    for kit, (fam, rung) in _KIT_FROM_LEVELS.items():
        info = inputs.capabilities.get(fam) or {}
        try:
            known = int(info.get("rung", -1)) >= rung
        except (TypeError, ValueError):
            known = False
        if known and kit not in out:
            out.append(kit)
    return out


def plan_goal_words(goal: str, *, shown: bool = False) -> str:
    """A goal as the athlete reads it in the plan's title ("Lose weight"): a picked or
    model-read kind ("fat_loss") in its own words, typed text as typed, never an internal
    value (first-user feedback 2026-11-29: "Full-body fat_loss — 4-week block")."""
    from app.models.goal import GOAL_TEXT, GOAL_TITLE, parse_goal_kind

    kind = parse_goal_kind(goal)
    text = GOAL_TEXT[kind] if kind is not None else goal.replace("_", " ").strip()
    if shown and text.lower() in GOAL_TEXT.values():  # a picked goal, as stored
        text = i18n._(GOAL_TITLE.get(text.lower(), text.lower()))
    return text[:1].upper() + text[1:]


def generate_plan(
    user: UserModel,
    catalog: ExerciseCatalog,
    *,
    weeks: int | None = None,
    start: date | None = None,
    inputs: PlanningInputs | None = None,
    history: novelty.History | None = None,
    from_day: date | None = None,
    brief: PlanBrief | None = None,
    length: plan_length.Length | None = None,
    start_today: bool = False,
    walk_from: int | None = None,
) -> Plan:
    """Build the plan (`_build_plan`) and work out a first guess at the weight of every lift
    with nothing known yet, for this athlete (load.first_guess.v2)."""
    from app.coach.start_loads import planning_for, stamp_guesses

    with planning_for(user):  # workouts are fitted in their time with this athlete's guesses
        plan = _build_plan(user, catalog, weeks=weeks, start=start, inputs=inputs,
                           history=history, from_day=from_day, brief=brief, length=length,
                           start_today=start_today, walk_from=walk_from)
    return stamp_guesses(plan, user)


def for_build(user: UserModel, catalog: ExerciseCatalog, *, inputs: PlanningInputs | None = None,
              history: novelty.History | None = None, brief: PlanBrief | None = None
              ) -> tuple[UserModel, _Constraints]:
    """The person with the kit they really have, and what their programme must respect."""
    kit = implied_kit(user.equipment, inputs)
    if kit != list(user.equipment):
        user = user.model_copy(update={"equipment": kit})
    constraints = _with_brief(_constraints_for(user, inputs, history), brief, catalog, user)
    return user, _with_weekly_events(constraints, inputs)


def _build_plan(
    user: UserModel,
    catalog: ExerciseCatalog,
    *,
    weeks: int | None = None,
    start: date | None = None,
    inputs: PlanningInputs | None = None,
    history: novelty.History | None = None,
    from_day: date | None = None,
    brief: PlanBrief | None = None,
    length: plan_length.Length | None = None,
    start_today: bool = False,
    walk_from: int | None = None,
) -> Plan:
    """Assemble a validated block. `inputs` (the profile's calibration bridge, DESIGN.md §9)
    is optional: when present it supplies the layoff ramp, starting loads, avoided exercises
    and a measured frequency; declared answers on `user` always win. `history` (earlier
    blocks, logged lifts, vetoes) turns on the novelty budget: last block's lifts stay and
    new exercises come in only for a reason (DESIGN.md §10). `from_day` (the first plan:
    today) starts training this week: the chosen days still ahead this week become a short
    lead-in week before the block's first Monday (schedule.start_this_week.v1). `length`
    (app/coach/plan_length.py) says how many weeks; a bare `weeks` is taken as is, and
    neither means the first-plan length. `walk_from`: the weekly walking minutes to go on from."""
    if length is None:
        length = (plan_length.default(user) if weeks is None else plan_length.Length(
            weeks, BOOK.rule("block.length.v1").trace(kind="block", weeks=weeks),
            can_ramp=False))
    user, constraints = for_build(user, catalog, inputs=inputs, history=history, brief=brief)
    constraints = replace(constraints, walk_from=walk_from)
    # A ramp-up week after a break comes on top of the plan's weeks (block.length.ramp.v1).
    ramped = constraints.ramp and length.can_ramp
    weeks = length.weeks + (int(_RAMP_WEEKS["extra_weeks"]) if ramped else 0)
    peak_day = length.peak_day
    said = user.days_per_week or (inputs.days_per_week if inputs else None)
    days = said or int(_DAYS["days"])
    days = max(int(_DAYS["min_days"]), min(int(_DAYS["max_days"]), days))
    default = _WEEKDAYS.get(days, _WEEKDAYS[int(_DAYS["days"])])
    preferred = _preferred_schedule(days, inputs.training_days if inputs else [])
    minutes = user.session_minutes or (inputs.session_minutes if inputs else None)
    frequency = (BOOK.rule("frequency.athlete.v1") if said
                 else BOOK.rule("frequency.default_days.v1")).trace(kind="frequency", days=days)
    recurring = list(inputs.recurring_events) if inputs else []
    if recurring:
        # A weekly sport or a day they can't train: the weekdays that keep its muscles
        # 48 h from lifting for them, closest to their usual days (events.recurring.v1).
        base = preferred or default
        for schedule in _event_schedules(user, catalog, days, base, recurring, constraints,
                                         minutes, start):
            try:
                plan = _assemble(user, catalog, weeks, start, days, schedule, constraints,
                                 minutes, from_day, peak_day)
            except ValueError:
                continue
            rule = ("schedule.athlete_days.v1" if preferred and schedule == preferred
                    else "schedule.spread.v1")
            plan = _block_why(plan, frequency, rule, schedule, constraints, length, ramped)
            plan.blocks[0].why.extend(_recurring_why(recurring))
            return plan
    if preferred and preferred != default:
        # The athlete's own training days, unless they break a recovery rule (e.g. full
        # body on back-to-back days): then the standard spread.
        try:
            plan = _assemble(user, catalog, weeks, start, days, preferred, constraints, minutes,
                             from_day, peak_day)
            return _block_why(plan, frequency, "schedule.athlete_days.v1", preferred,
                              constraints, length, ramped)
        except ValueError:
            logger.info("Training days %s fail validation; using the standard spread", preferred)
    # "Any days work" on a first plan: the first workout is today, not the next spread day
    # (schedule.start_today.v1). Chosen days, a weekly sport or a later plan keep the spread.
    plan = _assemble(user, catalog, weeks, start, days, default, constraints, minutes, from_day,
                     peak_day, any_day=start_today and preferred is None and not recurring)
    return _block_why(plan, frequency, "schedule.spread.v1", default, constraints, length,
                      ramped)


_OUTSIDE = BOOK.rule("goal.fat_loss_outside.v1")


def wants_hard(goal: str | None, constraints: _Constraints) -> bool:
    """Whether this plan would have short hard efforts (cardio.hard_efforts.v1)."""
    return hard_efforts.wants_any(
        rest.goal_kind(goal).value, asked=constraints.hiit_asked, steady=constraints.steady_cardio
    )


def walking_start(constraints: _Constraints) -> int:
    """The minutes of walking a week to start from: where the last programme got them, else
    by how much they move now (cardio.weekly_minutes.v1)."""
    if constraints.walk_from is not None:
        return constraints.walk_from
    return int(dict(_CARDIO["start_minutes"]).get(constraints.activity or "",
                                                  _CARDIO["default_start_minutes"]))


def moving_why(goal: str | None, constraints: _Constraints) -> Why:
    """The plan's word on moving more, with a weekly walking target (`start_minutes`) for the
    goals that get one (cardio.weekly_minutes.v1)."""
    weekly = int(_CARDIO["weekly_minutes"])
    start = None
    if rest.goal_kind(goal).value in _CARDIO["walking_target_goals"] and not constraints.seated:
        start = weekly if constraints.own_activity else walking_start(constraints)
    activities = "; ".join(a[:1].lower() + a[1:] for a in constraints.own_activity) or None
    variant = ("block_own" if activities
               else "block_walk" if start is not None and start < weekly else "block")
    return _CARDIO.trace(variant, kind="cardio", weekly_minutes=weekly, start_minutes=start,
                         activities=activities)


def walking_target(plan: Plan) -> tuple[int, int] | None:
    """The weekly walking minutes this plan starts from and builds toward, when it set a
    target (`moving_why`, `fat_loss_outside_why`)."""
    for w in plan.blocks[0].why if plan.blocks else []:
        if w.rule == _CARDIO.id and (start := w.facts.get("start_minutes")) is not None:
            return int(start), int(w.facts["weekly_minutes"])
        if w.rule == _OUTSIDE.id:
            return int(w.facts["weekly_minutes"]), int(w.facts["goal_minutes"])
    return None


def walks_wanted(plan: Plan) -> bool:
    """Whether the walking target goes on days (cardio.walks.v1): not for someone who trains
    seated, nor when a sport of their own already covers the minutes."""
    return not any(w.rule == _SEATED.id or (w.rule == _CARDIO.id and w.variant == "block_own"
                                            and w.facts.get("start_minutes") is not None)
                   for w in plan.blocks[0].why)


def fat_loss_outside_why(constraints: _Constraints) -> Why:
    """A fat-loss plan's word on what happens outside the workouts, with the weekly walking
    target from how much they move now (goal.fat_loss_outside.v1)."""
    return _OUTSIDE.trace(kind="goal", weekly_minutes=walking_start(constraints),
                          goal_minutes=int(_OUTSIDE["goal_minutes"]),
                          goal_minutes_high=int(_OUTSIDE["goal_minutes_high"]))


def _block_why(plan: Plan, frequency: Why, schedule_rule: str, schedule: list[int],
               constraints: _Constraints, length: plan_length.Length, ramped: bool) -> Plan:
    """The block-level decisions on the plan's decision trace (DESIGN.md §10)."""
    block = plan.blocks[0]
    block.base_weeks = length.weeks
    band = rest.goal_band(block.goal)
    names = [WEEKDAYS[d].capitalize() for d in schedule]
    weekdays = ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]
    why = [
        BOOK.rule("goal.bands.v1").trace(rest.goal_focus(block.goal), kind="goal",
                                         goal_band=band),
        frequency,
        BOOK.rule(schedule_rule).trace(kind="schedule", weekdays=weekdays),
        length.why,
        BOOK.rule("effort.rir.v1").trace(kind="effort"),
        BOOK.rule("progression.double.v1").trace(kind="progression"),
    ]
    deload = next((w for w in block.weeks if w.is_deload), None)
    if deload is not None:
        why.append(_DELOAD.trace("block", kind="deload", week=deload.index))
    if constraints.ramp:
        why.append(_RAMP.trace("block", kind="ramp"))
    if ramped:
        why.append(_RAMP_WEEKS.trace(kind="block"))
    if constraints.age_rule:
        age = BOOK.rule(constraints.age_rule)
        why.append(age.trace("block", kind="age",
                             age_band=_AGE_LABEL.get(constraints.age_group or "", "your age"),
                             easy_weeks=int(age["easy_weeks"]),
                             extra_rir=int(age["extra_rir"])))
    if constraints.easy_rule == _BEGINNER:
        easy = BOOK.rule(_BEGINNER)
        why.append(easy.trace("block", kind="effort", easy_weeks=int(easy["easy_weeks"]),
                              extra_rir=int(easy["extra_rir"])))
    if cardio_minutes(block.goal, None):
        why.append(moving_why(block.goal, constraints))
    if rest.goal_focus(block.goal) == rest.FAT_LOSS:
        why.append(fat_loss_outside_why(constraints))
    built_hard = any(
        w.rule in (hard_efforts.RULE.id, hard_efforts.FAT_LOSS_RULE)
        for w0 in block.weeks
        for ses in w0.sessions
        for p in ses.prescriptions
        for w in p.why
    )
    if (
        built_hard
        or constraints.steady_cardio
        or (constraints.own_hard and wants_hard(block.goal, constraints))
    ):
        why += hard_efforts.block_why(
            built=built_hard,
            asked=constraints.hiit_asked,
            steady=constraints.steady_cardio,
            own=constraints.own_hard,
        )
    if constraints.after_birth:
        rule = BOOK.rule(_AFTER_BIRTH_RULE)
        why.append(rule.trace("block", kind="population", easy_weeks=int(rule["easy_weeks"]),
                              extra_rir=int(rule["extra_rir"])))
    if constraints.high_body_weight:
        why.append(_HIGH_BW.trace("block", kind="population"))
    if constraints.seated:
        why.append(_SEATED.trace("block", kind="population"))
    if constraints.start_low:
        why.append(_BELOW_ENTRY.trace(kind="selection"))
    if constraints.sex:
        why.append(BOOK.rule("sex.same_program.v1").trace(kind="sex"))
    if constraints.history is not None and constraints.history.known:
        n = novelty.budget(constraints.appetite)
        why.append(BOOK.rule("novelty.budget.v1").trace(
            None if n else "none", kind="novelty", budget=n, appetite=constraints.appetite,
            chosen=sum(1 for e in block.novelty if e.budgeted)))
    # The mobility sessions' reasons (_add_mobility) come last.
    block.why = why + [w for w in block.why if w.kind == "mobility"]
    return plan


def _recurring_why(recurring: list[dict]) -> list[Why]:
    out = []
    for ev in recurring:
        day = str(ev.get("weekday", "")).capitalize() + "s"
        if ev.get("unavailable"):
            out.append(BOOK.rule("events.unavailable.v1").trace(kind="event", days=day))
        else:
            muscles = ", ".join(ev.get("muscles") or []) or "the muscles it uses"
            out.append(BOOK.rule("events.recurring.v1").trace(
                kind="event", activity=str(ev.get("activity") or "your sport"),
                weekday=day, muscles=muscles))
    return out


def _event_schedules(
    user: UserModel, catalog: ExerciseCatalog, days: int, base: list[int],
    recurring: list[dict], constraints: _Constraints, minutes: int | None,
    start: date | None,
) -> list[list[int]]:
    """Weekday sets for `days` sessions, best first, around the athlete's weekly events:
    never on a day they can't train, few sets for a sport's muscles within 48 h of it (the
    week wraps: Sunday is next to Monday), not on a hard sport's day, and as close to
    `base` (their own days, else the standard spread) as that allows. Scored with
    events.option_score.v2."""
    from itertools import combinations

    spacing = BOOK.rule("events.spacing.v1")
    weights = BOOK.rule("events.option_score.v2")["weights"]
    def wd(e: dict) -> int:
        return WEEKDAYS.index(str(e["weekday"]).capitalize())

    recurring = [e for e in recurring if str(e.get("weekday", "")).capitalize() in WEEKDAYS]
    away = {wd(e) for e in recurring if e.get("unavailable")}
    sport = [e for e in recurring if not e.get("unavailable") and e.get("muscles")]
    hard = {wd(e) for e in recurring
            if not e.get("unavailable") and str(e.get("intensity")) == "hard"}
    goal = user.training_goal()
    params = params_for(goal, minutes)
    kinds = day_kinds(days, user.split_choice)
    monday = _next_monday(start or clock.today())
    # What each slot loads: the same probe the block is built from.
    loads: list[dict[str, int]] = []
    for slot in range(days):
        kind = kinds[slot]
        probe = _build_session(monday + timedelta(days=base[slot] if slot < len(base) else slot),
                               slot, catalog, user.equipment, params, is_deload=False,
                               day_type=kind, constraints=constraints, goal=goal)
        per: dict[str, int] = {}
        for p in probe.prescriptions:
            ex = catalog.get(p.exercise_id)
            for m in (ex.primary_muscles if ex else []) or []:
                per[m] = per.get(m, 0) + p.sets
        loads.append(per)

    def cost(schedule: tuple[int, ...]) -> float:
        total = 0.0
        for slot, day in enumerate(schedule):
            for ev in sport:
                gap = abs(day - wd(ev))
                gap = min(gap, 7 - gap)
                if gap * 24 < int(spacing["min_hours"]):
                    w = float(spacing["intensity_weight"].get(str(ev.get("intensity")), 0.6))
                    total += w * sum(loads[slot].get(m, 0) for m in ev["muscles"])
            if day in hard:
                total += float(weights["same_day"]) / float(weights["close_set"])
        moved = sum(1 for day in schedule if day not in base)
        return float(weights["close_set"]) * total + float(weights["move"]) * moved

    combos = [c for c in combinations(range(7), days) if not away & set(c)]
    combos.sort(key=lambda c: (cost(c), sum(abs(a - b) for a, b in zip(c, base, strict=False))))
    return [list(c) for c in combos[:12]]


_START_THIS_WEEK = BOOK.rule("schedule.start_this_week.v1")
_START_TODAY = BOOK.rule("schedule.start_today.v1")


def lead_in_days(schedule: list[int], block_start: date, from_day: date,
                 any_day: bool = False) -> list[date]:
    """The days of the short first week: the schedule's days from `from_day` up to the
    block's first Monday. With any day (they said any day works), today goes first when it
    isn't one of them: in place of the next one when that is tomorrow (two hard days in a
    row), ahead of it otherwise; not when tomorrow is the block's first workout."""
    monday = block_start - timedelta(days=7)
    days = [d for d in (monday + timedelta(days=wd) for wd in schedule)
            if from_day <= d < block_start]
    if not any_day or from_day in days:
        return days
    block_first = block_start + timedelta(days=min(schedule))
    gap = int(_START_TODAY["min_rest_days"])
    if ((days[0] if days else block_first) - from_day).days > gap:
        return [from_day, *days]
    if days and ((days[1] if len(days) > 1 else block_first) - from_day).days > gap:
        return [from_day, *days[1:]]
    return days


def _day_has_work(kind: str, catalog: ExerciseCatalog, equipment: list[str],
                  constraints: _Constraints) -> bool:
    """A split day of this kind has at least one exercise the athlete can do."""
    muscles = DAY_MUSCLES.get(kind)
    if muscles is None:
        return True
    return any(constraints.allows(ex) and ex.primary_muscles
               and set(ex.primary_muscles) <= muscles
               for p in _DAY_PATTERNS[kind] for ex in catalog.by_pattern(p, equipment))


def mobility_picks(constraints: _Constraints, user: UserModel) -> dict[str, object]:
    """How a mobility session's holds are picked for this athlete (mobility.stretches.v1)."""
    return {
        "seated": constraints.seated,
        "standing_first": constraints.older or constraints.high_body_weight,
        "after_birth": constraints.after_birth,
        "no_kneeling": bool(constraints.knee_only_muscles or constraints.knee_only_patterns),
        "allows": constraints.option_ok,
        "hold_seconds": int(mobility.RULE["older_hold_seconds"] if constraints.older
                            else mobility.RULE["hold_seconds"]),
    }


def _add_mobility(weeks: list[Week], block_start: date, schedule: list[int],
                  constraints: _Constraints, catalog: ExerciseCatalog, user: UserModel,
                  peak_day: date | None, *, finishing: bool) -> list[Why]:
    """Stretching days on rest days, only when the athlete asked for them
    (mobility.stretches.v1); their own yoga or Pilates counts as one. Returns the block's
    why, with the stretches that close each workout (`finishing`) first."""
    variant = mobility.who(older=constraints.older, after_birth=constraints.after_birth,
                           asked=constraints.mobility_focus) if finishing else None
    picks = mobility_picks(constraints, user)
    own = list(constraints.own_practice)
    finish_hold = int(mobility.RULE["hold_seconds"])
    if constraints.stretch_days:
        n = max(0, int(mobility.RULE["days_per_week"]) - len(own))
        weekdays = mobility.days(schedule, n, constraints.busy_days)
        rest_from = (peak_day - timedelta(days=plan_length.rest_days_before())
                     if peak_day is not None else None)
        mobility.add_to_weeks(weeks, block_start, weekdays, catalog=catalog, variant="days",
                              rest_from=rest_from, **picks)
    built = sum(len(w.mobility) for w in weeks)
    return mobility.block_why(variant, hold=finish_hold, own=own,
                              days_asked=constraints.stretch_days,
                              day_hold=int(picks["hold_seconds"]),  # type: ignore[arg-type]
                              built_days=built)


def _lead_in_week(schedule: list[int], block_start: date, from_day: date | None,
                  any_day: bool, build) -> Week | None:
    """The short first week (schedule.start_this_week.v1): the chosen training days from
    `from_day` up to the block's first Monday, built like week 1, as a lead-in week (index
    0: not part of the block's week-to-week progression); today first when any day works
    (schedule.start_today.v1). None when the block already starts on `from_day` or no day
    is left this week."""
    if from_day is None or from_day >= block_start:
        return None
    sessions = []
    # The first workout someone ever does is the plan's opener (slot 0), whatever day they
    # start: a Friday start used to take the week's 3rd template, which led with push-ups
    # (2026-11-27). The days left this week run the week's workouts in order.
    for slot, day in enumerate(lead_in_days(schedule, block_start, from_day, any_day)):
        session = build(slot, day)
        added = any_day and day == from_day and day.weekday() not in schedule
        rule = _START_TODAY if added else _START_THIS_WEEK
        session.why.append(rule.trace(kind="schedule"))
        sessions.append(session)
    if not sessions:
        return None
    return Week(index=0, sessions=sessions,
                note=i18n._("Short first week: your first full week starts Monday"))


def _preferred_schedule(days: int, training_days: list[str]) -> list[int] | None:
    """Weekday indexes for `days` sessions on the athlete's training days: all of them when
    the counts match, an even spread when they list more, topped up from the standard
    spread when they list fewer. None when they named no usable weekday."""
    wanted = sorted({WEEKDAYS.index(d) for d in training_days if d in WEEKDAYS})
    if not wanted:
        return None
    if len(wanted) > days:
        step = len(wanted) / days
        return [wanted[int(i * step)] for i in range(days)]
    extra = [d for d in _WEEKDAYS.get(days, _WEEKDAYS[3]) if d not in wanted]
    return sorted(wanted + extra[: days - len(wanted)])


def _priority_pick(phrase: str, catalog: ExerciseCatalog, constraints: _Constraints,
                   user: UserModel) -> str | None:
    """The catalog lift an athlete means by "the deadlift matters most": its name says it
    (exactly, else contains it), the barbell version when they didn't say (that is what
    "the deadlift" means in a gym), a staple first; None when they can't do any."""
    hits = [ex for ex in catalog.all()
            if ex.category in ("strength", "powerlifting") and _is_preferred(ex, (phrase,))
            and constraints.allows(ex) and fits(ex, user.equipment or None)]
    if not hits:
        return None
    named_kit = next((k for k in ("dumbbell", "kettlebell", "cable", "machine", "barbell")
                      if k in phrase), None)
    best = min(hits, key=lambda ex: (
        _norm(ex.name) not in (phrase, f"barbell_{phrase}"),
        ex.equipment != (named_kit or "barbell"),
        ex.mechanic != "compound",
        _selection_rank(ex),
        len(ex.name),
    ))
    return best.id


def _with_weekly_events(constraints: _Constraints, inputs: PlanningInputs | None) -> _Constraints:
    """Weekly events as mobility constraints (mobility.stretches.v1): their days stay free
    of mobility sessions, and a weekly yoga or Pilates class counts as one."""
    recurring = [e for e in (inputs.recurring_events if inputs else [])
                 if str(e.get("weekday", "")).capitalize() in WEEKDAYS]
    if not recurring:
        return constraints
    busy = frozenset(WEEKDAYS.index(str(e["weekday"]).capitalize()) for e in recurring)
    named = [str(e.get("activity") or e.get("name") or "") for e in recurring]
    own = tuple(dict.fromkeys([*constraints.own_practice, *mobility.own_practice(named)]))
    hard_days = frozenset(
        WEEKDAYS.index(str(e["weekday"]).capitalize())
        for e, n in zip(recurring, named, strict=True)
        if hard_efforts.own_hard([n])
    )
    own_hard = tuple(dict.fromkeys([*constraints.own_hard, *hard_efforts.own_hard(named)]))
    return replace(
        constraints,
        busy_days=constraints.busy_days | busy,
        own_practice=own,
        own_hard=own_hard,
        hard_class_days=constraints.hard_class_days | hard_days,
    )


def _with_brief(constraints: _Constraints, brief: PlanBrief | None,
                catalog: ExerciseCatalog, user: UserModel) -> _Constraints:
    """The plan brief (what the athlete told the coach) as planner constraints."""
    if not brief:
        return constraints
    constraints = replace(constraints, seated=constraints.seated or brief.seated)
    focus_ids: list[str] = []
    for area in brief.focus:
        pick = next((ex.id for i in FOCUS_PICKS.get(area, ())
                     if (ex := catalog.get(i)) is not None and constraints.allows(ex)
                     and fits(ex, user.equipment or None)),
                    None)
        if pick is not None and pick not in focus_ids:
            focus_ids.append(pick)
    priority_ids = [pid for phrase in brief.priority
                    if (pid := _priority_pick(phrase, catalog, constraints, user)) is not None]
    return replace(
        constraints,
        priority_ids=tuple(dict.fromkeys(priority_ids)),
        lighter_days=brief.lighter_days,
        focus_ids=tuple(focus_ids),
        cardio_focus="cardio" in brief.focus,
        own_activity=brief.own_activity,
        mobility_focus="mobility" in brief.focus,
        stretch_days="stretching_days" in brief.focus,
        own_practice=tuple(mobility.own_practice(brief.own_activity)),
        hiit_asked=hard_efforts.ASKED_FOCUS in brief.focus,
        steady_cardio=hard_efforts.STEADY_FOCUS in brief.focus,
        own_hard=tuple(hard_efforts.own_hard(brief.own_activity)),
    )


def _assemble(
    user: UserModel,
    catalog: ExerciseCatalog,
    weeks: int,
    start: date | None,
    days: int,
    schedule: list[int],
    constraints: _Constraints,
    minutes: int | None = None,
    from_day: date | None = None,
    peak_day: date | None = None,
    any_day: bool = False,
) -> Plan:
    goal_text = user.training_goal()
    params = params_for(goal_text, minutes)
    block_start = block_start_for(start, from_day)
    constraints = replace(constraints, window=minutes)

    kinds = day_kinds(days, user.split_choice)
    ppl = wants_ppl(days, user.split_choice)
    if ppl and not all(_day_has_work(k, catalog, user.equipment, constraints) for k in kinds):
        # A push or pull day with nothing they can do (all pulling kept out for their upper
        # back, say) would be an empty workout: upper and lower days spread what they can.
        kinds, ppl = day_kinds(days), False

    def day_type(slot: int) -> str:
        return kinds[slot % len(kinds)] if kinds else "full"

    def day_why(slot: int) -> Why:
        kind = day_type(slot)
        if kind == "full":
            return BOOK.rule("split.full_body.v1").trace(
                "single" if days == 1 else None, kind="split", days=days)
        if ppl:
            return BOOK.rule("split.push_pull_legs.v1").trace(kind, kind="split", days=days)
        return BOOK.rule("split.upper_lower.v1").trace(kind, kind="split", days=days)

    # Exercises per slot that fit the athlete's session window, decided once on a regular
    # week so every week of the block runs the same sessions.
    finisher = (catalog.get(BALANCE_FINISHER) if constraints.older
                else catalog.get(PELVIC_FLOOR_FINISHER) if constraints.after_birth else None)
    if finisher is not None and constraints.seated and not finisher.seated:
        finisher = None  # a standing balance drill has no seated version here
    cardio_min = cardio_minutes(goal_text, minutes) or (
        cardio_minutes("fitness", minutes) if constraints.cardio_focus else 0
    )
    # Short hard efforts on some workouts (cardio.hard_efforts.v1): which ones, intervals
    # or a circuit, and their minutes when the goal has no cardio finisher.
    goal_kind = rest.goal_kind(goal_text).value
    hard_slots = (
        hard_efforts.slots(
            schedule,
            [day_type(s) for s in range(len(schedule))],
            goal_kind=goal_kind,
            asked=constraints.hiit_asked,
            steady=constraints.steady_cardio,
            own=len(constraints.own_hard),
            hard_class_days=constraints.hard_class_days,
        )
        if not constraints.after_birth or constraints.hiit_asked
        else hard_efforts.fat_loss_only(len(schedule), goal_kind)
    )
    hard_min = cardio_min or hard_efforts.finisher_minutes(minutes)
    cardio = {
        slot: pick_cardio(catalog, user.equipment, slot, constraints)
        if cardio_min or slot in hard_slots
        else None
        for slot in range(len(schedule))
    }
    circuit_ok = not (
        constraints.seated
        or constraints.after_birth
        or (constraints.older and not constraints.hiit_asked)
    )
    hard_kind: dict[int, str] = {}
    circuits: dict[int, list[Exercise]] = {}
    for turn, slot in enumerate(hard_slots):
        pick = cardio[slot]
        machine = pick is not None and pick.equipment == "machine"
        kind = hard_efforts.kind_for(
            turn, asked=constraints.hiit_asked, machine=machine, circuit_ok=circuit_ok
        )
        moves = (
            hard_efforts.circuit_moves(
                catalog, minutes=hard_min, turn=turn, allows=constraints.option_ok
            )
            if kind == "circuit"
            else []
        )
        if kind == "circuit" and not moves:
            kind = "intervals"
        if kind == "intervals" and cardio[slot] is None:
            continue
        hard_kind[slot], circuits[slot] = kind, moves
    # Stretches closing each workout, for the people they help most (mobility.stretches.v1).
    stretch_variant = mobility.who(older=constraints.older, after_birth=constraints.after_birth,
                                   asked=constraints.mobility_focus)
    stretch_count = mobility.finish_count(window=minutes, own=bool(constraints.own_practice))
    stretch_picks = mobility_picks(constraints, user)
    stretches = {slot: mobility.finish_stretches(
        day_type(slot), catalog=catalog, count=stretch_count, turn=slot,
        seated=bool(stretch_picks["seated"]), standing_first=bool(stretch_picks["standing_first"]),
        no_kneeling=bool(stretch_picks["no_kneeling"]), allows=stretch_picks["allows"],
    ) if stretch_variant else [] for slot in range(len(schedule))}
    # Minutes of cardio per workout: a fat-loss finisher keeps its full length unless the
    # fewest lifts still overrun the window, then it drops to the short one.
    cardio_by_slot = {
        slot: hard_min if slot in hard_kind else cardio_min for slot in range(len(schedule))
    }
    per_slot: dict[int, PlanParams] = {}
    probes: list[tuple[str, list[Prescription]]] = []
    for slot, wd in enumerate(schedule):
        probe = _build_session(
            block_start + timedelta(days=wd), slot, catalog, user.equipment, params,
            is_deload=False, day_type=day_type(slot), constraints=constraints, goal=goal_text,
        )
        window = minutes
        if (finisher is not None or cardio[slot] is not None or stretches[slot]) and minutes:
            # The finishers' minutes (balance or pelvic floor, cardio, stretches) come out
            # of the window first.
            with_it = _build_session(
                block_start + timedelta(days=wd),
                slot,
                catalog,
                user.equipment,
                params,
                is_deload=False,
                day_type=day_type(slot),
                constraints=constraints,
                goal=goal_text,
                finisher=finisher,
                cardio=cardio[slot],
                cardio_minutes=cardio_by_slot[slot],
                stretches=stretches[slot],
                circuit=circuits.get(slot, ()),
            )
            # (work only: the warm-up is the same on both and fit_count counts it)
            extra = (estimate_session_seconds(with_it.prescriptions)
                     - estimate_session_seconds(probe.prescriptions))
            window = max(1, minutes - -(-extra // 60))
        # The cap counts the lifts; a focus area's exercise (selection.focus_area.v1) is
        # added after them, so the lifts make room for it rather than run over the window.
        focus_n = sum(p.exercise_id in constraints.focus_ids for p in probe.prescriptions)
        lifts_n = len(probe.prescriptions) - focus_n
        fits = max(MIN_EXERCISES_PER_SESSION,
                   fit_count(probe, catalog, goal_text, window) - focus_n)
        per_slot[slot] = (
            replace(params, max_exercises=fits)
            if fits < lifts_n else params
        )
        # A shorter cap can reorder the day (the lower-body main lift moves up to stay in),
        # so the capped day is checked against the window itself.
        while window and fits > MIN_EXERCISES_PER_SESSION and fits < lifts_n:
            capped = _build_session(
                block_start + timedelta(days=wd),
                slot,
                catalog,
                user.equipment,
                per_slot[slot],
                is_deload=False,
                day_type=day_type(slot),
                constraints=constraints,
                goal=goal_text,
                finisher=finisher,
                cardio=cardio[slot],
                cardio_minutes=cardio_by_slot[slot],
                stretches=stretches[slot],
                circuit=circuits.get(slot, ()),
            )
            if capped.estimated_minutes <= minutes:
                break
            fits -= 1
            per_slot[slot] = replace(params, max_exercises=fits)
        while window and len(stretches[slot]) > 1:
            # Still over the window at the fewest lifts: the stretches give way one by one
            # (mobility.stretches.v1), the lifts never do.
            capped = _build_session(
                block_start + timedelta(days=wd),
                slot,
                catalog,
                user.equipment,
                per_slot[slot],
                is_deload=False,
                day_type=day_type(slot),
                constraints=constraints,
                goal=goal_text,
                finisher=finisher,
                cardio=cardio[slot],
                cardio_minutes=cardio_by_slot[slot],
                stretches=stretches[slot],
                circuit=circuits.get(slot, ()),
            )
            if capped.estimated_minutes <= minutes:
                break
            stretches[slot] = stretches[slot][:-1]
        short = int(_CARDIO["short_finisher_minutes"])
        if cardio[slot] is not None and minutes and cardio_by_slot[slot] > short:
            capped = _build_session(
                block_start + timedelta(days=wd),
                slot,
                catalog,
                user.equipment,
                per_slot[slot],
                is_deload=False,
                day_type=day_type(slot),
                constraints=constraints,
                goal=goal_text,
                finisher=finisher,
                cardio=cardio[slot],
                cardio_minutes=cardio_by_slot[slot],
                stretches=stretches[slot],
                circuit=circuits.get(slot, ()),
            )
            if capped.estimated_minutes > minutes:
                cardio_by_slot[slot] = short
        probes.append((day_type(slot), probe.prescriptions[:fits]))
    if constraints.history is not None and constraints.history.known:
        constraints = replace(constraints, swaps=_novelty_swaps(
            probes, catalog, user.equipment, constraints))

    easing = easy_weeks(constraints)
    built_weeks: list[Week] = []
    for w in range(weeks):
        # The last week is lighter; always when the plan builds up to a big day (taper).
        is_deload = w == weeks - 1 and (weeks >= int(_DELOAD["min_block_weeks"])
                                        or peak_day is not None)
        is_ramp = constraints.ramp and w == 0 and not is_deload
        age_easy = w < easing and not is_deload
        easy_week = is_deload or is_ramp or (age_easy and constraints.age_rule is not None)
        sessions = [
            _build_session(
                block_start + timedelta(weeks=w, days=wd),
                slot,
                catalog,
                user.equipment,
                per_slot[slot],
                is_deload=is_deload,
                day_type=day_type(slot),
                constraints=constraints,
                is_ramp=is_ramp,
                goal=goal_text,
                age_easy=age_easy,
                finisher=finisher,
                cardio=cardio[slot],
                cardio_minutes=cardio_by_slot[slot],
                stretches=stretches[slot],
                # Not in a lighter or ramp-up week, nor the easy first weeks from 60 (steady
                # cardio then); the easy start for someone new to lifting is about the
                # lifts, so their efforts start right away (cardio.hard_efforts.v1).
                intervals=hard_kind.get(slot) == "intervals" and not easy_week,
                circuit=circuits.get(slot, ()) if not easy_week else (),
            )
            for slot, wd in enumerate(schedule)
        ]
        if is_deload and peak_day is not None:
            # Fresh for the big day: nothing on it or the rest days before it.
            rest_from = peak_day - timedelta(days=plan_length.rest_days_before())
            kept = [(slot, s) for slot, s in enumerate(sessions)
                    if not rest_from <= s.date <= peak_day]
        else:
            kept = list(enumerate(sessions))
        sessions = [s for _, s in kept]
        for slot, session in kept:
            session.why.insert(0, day_why(slot))
            if not is_deload and session.date.weekday() in constraints.lighter_days:
                _lighten(session, catalog)
        if not is_deload and constraints.lighter_days:
            from app.coach import lighter_day

            other_days = [sum(p.sets for p in s.prescriptions) for _, s in kept
                          if s.date.weekday() not in constraints.lighter_days]
            for _, session in kept:
                if other_days and session.date.weekday() in constraints.lighter_days:
                    lighter_day.below(session, min(other_days), catalog)
        for _, session in kept:
            if minutes:
                session.why.append(BOOK.rule("time.session_window.v1").trace(
                    kind="time", count=len(session.prescriptions),
                    estimated=session.estimated_minutes, minutes=minutes))
        note = None
        if is_deload:
            note = i18n._("Lighter week: fewer sets, keep your technique sharp")
        elif is_ramp:
            note = i18n._("Ramp-up week after your break: lighter main exercises, and you stop each set one rep earlier")
        elif age_easy:
            note = i18n._("Easy start: you stop each set one rep earlier while you settle in")
        built_weeks.append(Week(index=w + 1, is_deload=is_deload, sessions=sessions, note=note))

    mobility_why = _add_mobility(built_weeks, block_start, schedule, constraints, catalog, user,
                                 peak_day, finishing=any(stretches.values()))

    lead_in = _lead_in_week(schedule, block_start, from_day, any_day, lambda slot, day: _build_session(
        day, slot, catalog, user.equipment, per_slot[slot], is_deload=False,
        day_type=day_type(slot), constraints=constraints, is_ramp=constraints.ramp,
        goal=goal_text, age_easy=easing > 0, finisher=finisher,
        cardio=cardio[slot], cardio_minutes=cardio_by_slot[slot], stretches=stretches[slot],
    ))
    if lead_in is not None:
        for slot, session in enumerate(lead_in.sessions):
            session.why.insert(0, day_why(slot))
        built_weeks.insert(0, lead_in)

    goal = plan_goal_words(user.training_goal() or "strength")
    shape = (i18n._("push, pull and legs") if ppl
             else i18n._("upper and lower body") if splits_upper_lower(days)
             else i18n._("full body"))
    plan = Plan(
        user_id=user.user_id,
        lighter_weekdays=sorted(constraints.lighter_days),
        # The title is read, in the reader's language; block.goal is the kind of
        # programme it is built as (code reads its band from it).
        title=i18n._("{goal}: {weeks} weeks, {shape}", goal=plan_goal_words(
            user.goals[0] if user.goals else "strength", shown=True), weeks=weeks, shape=shape),
        discipline=Discipline.strength,
        blocks=[
            Block(
                name="Ramp-up block" if constraints.ramp else "Block 1",
                goal=goal,
                progression=ProgressionRule.double_progression,
                weeks=built_weeks,
                novelty=novelty_entries(built_weeks),
                why=mobility_why,
            )
        ],
    )

    issues = safety.validate_plan(plan, catalog)
    issues += [i for s in plan.all_sessions() for i in rest.rest_issues(s)]
    if issues:  # surface rather than silently ship an incoherent/unsafe plan.
        raise ValueError("Plan failed validation: " + "; ".join(issues))
    return plan
