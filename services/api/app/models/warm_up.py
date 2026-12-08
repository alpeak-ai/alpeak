"""The warm-up before a workout (rule book `warmup.*`).

Two parts, both worked out from the workout itself every time it is read, so they always
match the day's lifts and weights, whatever changed since the plan was built:

- the **general warm-up**: a few minutes of easy cardio, then moves that prepare the day's
  lifts (`warmup.general.v1`), fitted to the person (`warmup.who.v1`): longer and with
  something to hold from 60, breathing first after birth, low impact at a high body weight,
  seated moves for someone who trains seated, and shorter for experienced lifters;
- **lighter sets** before a lift (`warmup.lighter_sets.v1`): three climbing to the working
  weight before a heavy lift (6 reps or fewer), one before the first lift of a new body
  region, none on smaller exercises, bodyweight or timed work. They never count toward
  weekly sets, progress or starting weights.

What the planner knows about the person is kept on the session (`WarmUpStyle`); the coach
changes it ("skip the warm-up today", "I cycle to the gym").
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.models.plan import SECONDS_PER_REP, LighterSet, WarmUp, WarmUpStep, WarmUpStyle, Why

if TYPE_CHECKING:
    from app.data.exercise_db import ExerciseCatalog
    from app.models.exercise import Exercise
    from app.models.plan import Prescription, Session


# --------------------------------------------------------------------------- moves

#: Moves that prepare each body region, best first. All need no equipment.
MOVES: dict[str, tuple[str, ...]] = {
    "lower": ("leg_swings", "bodyweight_squat", "hip_circles", "lunge_and_reach", "rock_backs",
              "ankle_rocks"),
    "push": ("arm_circles", "wall_push_up", "walkout"),
    "pull": ("shoulder_rolls", "open_book", "arm_circles"),
    "core": ("hip_circles", "cat_cow", "bird_dog"),
}
SEATED_MOVES: tuple[str, ...] = ("arm_circles", "shoulder_rolls", "seated_trunk_turns")
#: Getting down to the floor and back up, or kneeling: left out from 60.
FLOOR_MOVES = frozenset({"walkout", "lunge_and_reach", "rock_backs", "ankle_rocks", "open_book",
                         "cat_cow", "bird_dog"})
#: Moves that load the arms and belly in a plank or a deep lunge: left out at a high body
#: weight and after birth.
HEAVY_MOVES = frozenset({"walkout", "lunge_and_reach"})
BREATHING = "breathing_pelvic_floor"
MARCHING = "marching_in_place"
#: Easy cardio, first the planner can use with the athlete's equipment.
CARDIO_PICKS: tuple[str, ...] = ("stationary_bike", "rowing_machine", "elliptical", MARCHING)
SEATED_CARDIO: tuple[str, ...] = ("arm_ergometer", "seated_punches", MARCHING)

_REGION = {"squat": "lower", "lunge": "lower", "hinge": "lower",
           "horizontal_push": "push", "vertical_push": "push",
           "horizontal_pull": "pull", "vertical_pull": "pull"}
_NOT_LIFTS = frozenset({"cardio", "mobility", "balance", "warm_up"})
_LIFT_CATEGORIES = frozenset({"strength", "powerlifting", "olympic weightlifting", "strongman"})


def region(ex: Exercise | None) -> str:
    pattern = ex.movement_pattern.value if ex is not None and ex.movement_pattern else None
    return _REGION.get(pattern or "", "core")


def _catalog() -> ExerciseCatalog:
    from app.data.exercise_db import get_catalog

    return get_catalog()


def _rule(rule_id: str):
    from app import rulebook

    return rulebook.get().rule(rule_id)


def is_lift(ex: Exercise | None) -> bool:
    return ex is not None and ex.category not in _NOT_LIFTS


def general(session: Session, catalog: ExerciseCatalog | None = None) -> WarmUp | None:
    """The general warm-up for `session`; None when it has no lifts, starts with cardio
    (its first easy minutes are the warm-up) or the athlete skips it today."""
    catalog = catalog or _catalog()
    style = session.warm_up_style or WarmUpStyle()
    if style.skip or not session.prescriptions:
        return None
    exercises = [catalog.get(p.exercise_id) for p in session.prescriptions]
    first = exercises[0]
    if first is not None and first.category == "cardio":
        return None
    lifts = [ex for ex in exercises if is_lift(ex)]
    if not lifts:
        return None
    rule, who = _rule("warmup.general.v1"), _rule("warmup.who.v1")
    n_moves = int(rule["moves"])
    move_s = int(rule["move_seconds"])
    minutes = style.minutes or int(rule["minutes"])
    if style.older and not style.short:
        minutes = style.minutes or int(who["older_minutes"])
        move_s = 60
    minutes += max(0, style.extra_minutes)
    total = minutes * 60

    moves = _pick_moves(lifts, style, n_moves, catalog)
    steps: list[WarmUpStep] = []
    # After a birth it starts with breathing, unless the workout ends with that already.
    breathe = style.after_birth and all(p.exercise_id != BREATHING for p in session.prescriptions)
    if breathe and (b := catalog.get(BREATHING)) is not None:
        steps.append(WarmUpStep(exercise_id=b.id, name=b.name, seconds=60, kind="move"))
    if style.short:
        moves = moves[:2]
    if not style.moves_only:
        cardio = catalog.get(style.cardio_id or MARCHING) or catalog.get(MARCHING)
        used = sum(s.seconds for s in steps) + len(moves) * move_s
        if cardio is not None:
            steps.append(WarmUpStep(exercise_id=cardio.id, name=cardio.name,
                                    seconds=max(60, total - used), kind="cardio"))
    for ex in moves:
        steps.append(WarmUpStep(exercise_id=ex.id, name=ex.name, seconds=move_s,
                                per_side=ex.unilateral, kind="move"))
    shown = -(-sum(s.seconds for s in steps) // 60)
    why = [rule.trace("moves_only" if style.moves_only else "default", kind="warmup",
                      minutes=shown)]
    if style.older:
        why.append(who.trace("older", kind="warmup", minutes=shown))
    if breathe:
        why.append(who.trace("after_birth", kind="warmup"))
    elif style.low_impact or style.after_birth:
        why.append(who.trace("low_impact", kind="warmup"))
    if style.seated:
        why.append(who.trace("seated", kind="warmup"))
    return WarmUp(minutes=shown, steps=steps, why=why)


def _pick_moves(lifts: list[Exercise | None], style: WarmUpStyle, n: int,
                catalog: ExerciseCatalog) -> list[Exercise]:
    """`n` moves for the day's body regions, taken in turn in the order the lifts come."""
    if style.seated:
        lists = [SEATED_MOVES]
    else:
        regions = list(dict.fromkeys(region(ex) for ex in lifts))
        lists = [MOVES[r] for r in regions]

    def allowed(move_id: str) -> bool:
        if style.older and move_id in FLOOR_MOVES:
            return False
        return not ((style.low_impact or style.after_birth) and move_id in HEAVY_MOVES)

    picked: list[Exercise] = []
    cursors = [0] * len(lists)
    while len(picked) < n and any(c < len(options) for c, options in zip(cursors, lists, strict=True)):
        for i, options in enumerate(lists):
            while cursors[i] < len(options):
                move_id = options[cursors[i]]
                cursors[i] += 1
                ex = catalog.get(move_id)
                if ex is not None and allowed(move_id) and ex not in picked:
                    picked.append(ex)
                    break
            if len(picked) >= n:
                break
    return picked


# ----------------------------------------------------------------------- lighter sets


def _increment(p: Prescription) -> float:
    per = p.load_per
    return 4.0 if per == "kettlebell" else 2.0 if per == "dumbbell" else 2.5


def lighter_sets(session: Session, catalog: ExerciseCatalog | None = None) -> dict[str, list[LighterSet]]:
    """{prescription id: its lighter sets}, for the lifts that get them."""
    from app.coach.start_loads import first_guess, loadable

    catalog = catalog or _catalog()
    style = session.warm_up_style or WarmUpStyle()
    if style.skip or style.lighter == "none":
        return {}
    rule = _rule("warmup.lighter_sets.v1")
    heavy_max = int(rule["heavy_max_reps"])
    bar = float(rule["bar_kg"])
    seen: set[str] = set()
    out: dict[str, list[LighterSet]] = {}
    for p in session.prescriptions:
        ex = catalog.get(p.exercise_id)
        if ex is None or ex.category not in _LIFT_CATEGORIES:
            continue
        where = region(ex)
        first_here = where not in seen
        seen.add(where)
        if ex.mechanic != "compound" or not loadable(p):
            continue
        working = p.start_kg if p.start_kg is not None else first_guess(p)
        if not working:
            continue
        top = p.rep_high or p.rep_low or 0
        heavy = bool(top) and top <= heavy_max
        # The full climb only where nothing has warmed this part of the body yet; a heavy
        # lift after another on the same part gets the one set.
        scheme = rule["heavy"] if heavy and first_here else (
            rule["first_of_region"] if heavy or (first_here and style.lighter == "all")
            else None)
        if not scheme:
            continue
        sets = steps_to(float(working), scheme, _increment(p),
                        bar if ex.equipment == "barbell" else 0.0)
        if sets:
            for k, one in enumerate(sets):
                one.rest_seconds = int(rule["rest_before_work_seconds"] if k == len(sets) - 1
                                       else rule["rest_between_seconds"])
            out[p.id] = sets
    return out


def steps_to(working: float, scheme: list[list[float]], increment: float,
             floor_kg: float = 0.0) -> list[LighterSet]:
    """The lighter sets climbing to `working`: each a fraction of it, rounded to a real
    step, never below `floor_kg` (an empty bar), dropped when it would land within one
    step of the working weight or repeat the one before."""
    out: list[LighterSet] = []
    for fraction, reps in scheme:
        kg = max(floor_kg, round(working * fraction / increment) * increment)
        if kg <= 0 or kg > working - increment + 1e-9:
            continue
        if out and kg <= out[-1].kg:
            continue
        out.append(LighterSet(kg=round(kg, 2), reps=int(reps)))
    return out


def seconds(session: Session, prescriptions: list[Prescription] | None = None) -> int:
    """Time the warm-up adds to `session` (or to `session` with `prescriptions` instead):
    the general warm-up, then every lighter set with its short rest and the longer rest
    before the first working set."""
    if prescriptions is not None:
        session = session.model_copy(update={"prescriptions": prescriptions})
    catalog = _catalog()
    total = 0
    if (warm := general(session, catalog)) is not None:
        total += sum(s.seconds for s in warm.steps)
    for sets in lighter_sets(session, catalog).values():
        total += sum(s.reps * SECONDS_PER_REP + s.rest_seconds for s in sets)
    return total


def lighter_sets_why(session: Session, catalog: ExerciseCatalog | None = None) -> dict[str, Why]:
    """A plain reason per lift with lighter sets ("Lighter sets first (20, 40, 60 kg)…")."""
    catalog = catalog or _catalog()
    rule = _rule("warmup.lighter_sets.v1")
    out: dict[str, Why] = {}
    for pid, sets in lighter_sets(session, catalog).items():
        shown = ", ".join(f"{_kg(s.kg)} kg x {s.reps}" for s in sets)
        out[pid] = rule.trace("heavy" if len(sets) > 1 else "first_of_region",
                              kind="warmup", sets=shown)
    return out


def _kg(kg: float) -> str:
    return str(int(kg)) if float(kg).is_integer() else str(kg)
