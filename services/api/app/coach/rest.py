"""Rest prescription — how long to rest between sets and between exercises (DESIGN.md §10).

Deterministic, like the rest of the planner. Rest scales with three things:

- **Lift type.** A session's main lift and heavy barbell squats/hinges need the longest
  recovery between sets; other compounds less; isolation and core work the least.
- **Intensity.** Low-rep work (≤5 reps) is treated as a heavy lift; sets left far from
  failure (≥3 reps in reserve) recover faster.
- **Goal.** Strength work rests longest so load stays high, hypertrophy moderately (long
  enough to keep reps up), conditioning / general fitness shortest.

Supersets have no rest inside a round (A straight into B) and one rest after each round.
A circuit (three or more exercises sharing a tag) works the same way. A rest the coach stated
(`rest_override_seconds`, "1 min leg raises, 30 s pause, ...") always wins over these
defaults. Between exercises the athlete gets the longer of the two exercises' rests (the next lift
should start recovered) with a 90 s floor for moving and setting up, capped at 3 min.
"""

from __future__ import annotations

from app import rulebook
from app.models import Exercise, IntensityType, MovementPattern, Prescription, Session
from app.models.goal import GOAL_BAND, GoalKind
from app.models.plan import drop_why, groups, is_timed

MP = MovementPattern

STRENGTH, HYPERTROPHY, CONDITIONING = "strength", "hypertrophy", "conditioning"
BANDS = (STRENGTH, HYPERTROPHY, CONDITIONING)

# Every number below comes from the rule book (DESIGN.md §10); the names stay for callers.
_BOOK = rulebook.get()
# seconds between sets by goal band and lift class (rest.<band>.v1)
REST_TABLE: dict[str, dict[str, int]] = {
    band: {k: int(v) for k, v in _BOOK.rule(f"rest.{band}.v1").then.items()} for band in BANDS
}
# rest after each round of a superset pair, by goal band (rest.superset_round.v1)
SUPERSET_ROUND_REST: dict[str, int] = {
    band: int(_BOOK.rule("rest.superset_round.v1")[band]) for band in BANDS
}

TRANSITION_FLOOR = int(_BOOK.rule("rest.transition.v1")["floor"])
TRANSITION_CAP = int(_BOOK.rule("rest.transition.v1")["cap"])
_BOUNDS = _BOOK.rule("safety.rest_bounds.v1")
MIN_REST, MAX_REST = int(_BOUNDS["min_seconds"]), int(_BOUNDS["max_seconds"])  # validator
MIN_TIMED_REST = int(_BOUNDS["min_timed_seconds"])  # timed intervals (40 s on / 20 s off)
HEAVY_MAX_REPS = int(_BOOK.rule("rest.lift_class.v1")["heavy_max_reps"])
_EASY = _BOOK.rule("rest.easy_sets.v1")

_HEAVY_PATTERNS = {MP.squat, MP.hinge}


def named_goal_kind(goal: str | None) -> GoalKind | None:
    """The goal kind the words name (goal.bands.v1): the kinds are tried in the rule's
    order and the first whose words appear wins; None when they name none."""
    g = (goal or "").lower()
    rule = _BOOK.rule("goal.bands.v1")
    words = {
        GoalKind.after_birth: rule["after_birth"], GoalKind.health: rule["health"],
        GoalKind.strength: rule[STRENGTH], GoalKind.fat_loss: rule[FAT_LOSS],
        GoalKind.fitness: rule[CONDITIONING], GoalKind.muscle: rule[HYPERTROPHY],
    }
    for name in rule["order"]:
        kind = GoalKind(name)
        if any(k in g for k in words[kind]):
            return kind
    return None


def goal_kind(goal: str | None) -> GoalKind:
    """What the athlete is training for, from the goal's words; a goal that names none of
    the kinds ("run my first 5K") is all-round fitness, never building muscle
    (goal.bands.v1). For an athlete, pass `UserModel.training_goal()`: it holds the kind
    the coach read from their own words."""
    return named_goal_kind(goal) or GoalKind(_BOOK.rule("goal.bands.v1")["fallback"])


def goal_band(goal: str | None) -> str:
    """strength | hypertrophy | conditioning, from the goal kind (goal.bands.v1)."""
    return GOAL_BAND[goal_kind(goal)]


FAT_LOSS = "fat_loss"
HEALTH = GoalKind.health.value
AFTER_BIRTH = GoalKind.after_birth.value


def goal_focus(goal: str | None) -> str:
    """What the athlete is training *for*, for explaining the plan: the goal band, except
    that fat loss, everyday strength and a return after birth read as themselves
    (goal.bands.v1). Same dose and rests as their band; only the reasons given differ."""
    kind = goal_kind(goal)
    if kind in (GoalKind.fat_loss, GoalKind.health, GoalKind.after_birth):
        return kind.value
    return GOAL_BAND[kind]


def lift_class(ex: Exercise | None, presc: Prescription, *, main: bool) -> str:
    if is_timed(presc):
        return "core"  # timed hold / interval
    if ex is not None and (ex.force == "static" or ex.movement_pattern == MP.core):
        return "core"
    if ex is not None and ex.mechanic == "isolation":
        return "isolation"
    heavy_lift = ex is not None and ex.movement_pattern in _HEAVY_PATTERNS and (
        ex.equipment == "barbell"
    )
    if main or heavy_lift or (presc.rep_low is not None and presc.rep_low <= HEAVY_MAX_REPS):
        return "heavy"
    return "compound"


def _round15(seconds: float) -> int:
    return int(round(seconds / 15) * 15)


def easy_seconds(work: int) -> int:
    """Easy moving after a hard effort: the rule's, or half as long as the effort when that
    is more."""
    return max(int(_BOOK.rule("cardio.intervals_fat_loss.v1")["easy_seconds"]), work // 2)


def is_interval(ex: Exercise | None, presc: Prescription) -> bool:
    """Short hard efforts on a cardio machine (cardio.intervals_fat_loss.v1): the time
    between efforts is easy moving set by that rule, not a rest."""
    return (
        ex is not None
        and ex.category == "cardio"
        and is_timed(presc)
        and presc.sets > 1
        and presc.intensity_type == IntensityType.rpe
        and presc.superset_group is None
    )


def rest_between_sets(
    ex: Exercise | None, presc: Prescription, *, goal: str | None, main: bool
) -> int:
    if is_interval(ex, presc):
        return easy_seconds(presc.work_seconds or 0)
    band = goal_band(goal)
    cls = lift_class(ex, presc, main=main)
    rest = REST_TABLE[band][cls]
    easy = (
        presc.intensity_type == IntensityType.rir
        and presc.intensity_value is not None
        and presc.intensity_value >= _EASY["rir_at_least"]
    )
    if easy and cls in ("compound", "isolation"):
        rest -= int(_EASY["minus_seconds"])
    return max(MIN_REST, min(MAX_REST, _round15(rest)))


def min_rest(p: Prescription) -> int:
    return MIN_TIMED_REST if is_timed(p) else MIN_REST


def clamp_override(p: Prescription, seconds: int, *, inside_round: bool) -> int:
    """A stated rest within the validator's bounds (0 allowed between the exercises of a
    round: straight into the next one)."""
    low = 0 if inside_round else min_rest(p)
    return max(low, min(MAX_REST, int(seconds)))


def assign_rests(session: Session, catalog, goal: str | None) -> None:
    """Set `rest_seconds` and `rest_after_seconds` on every prescription of a session."""
    ps = session.prescriptions
    band = goal_band(goal)
    classes: dict[str, str] = {}
    for i, p in enumerate(ps):
        ex = catalog.get(p.exercise_id) if catalog is not None else None
        p.rest_seconds = rest_between_sets(ex, p, goal=goal, main=i == 0)
        classes[p.id] = lift_class(ex, p, main=i == 0)
    blocks = groups(ps)
    for group in blocks:
        last = group[-1]
        if len(group) > 1:
            # supersets / circuits: one rest per round, shared by every exercise of it
            for p in group:
                p.rest_seconds = SUPERSET_ROUND_REST[band]
            for p in group[:-1]:
                if p.rest_override_seconds is not None:
                    p.rest_after_seconds = clamp_override(
                        p, p.rest_override_seconds, inside_round=True
                    )
                else:
                    p.rest_after_seconds = 0
        if last.rest_override_seconds is not None:
            round_rest = clamp_override(last, last.rest_override_seconds, inside_round=False)
            for p in group:
                p.rest_seconds = round_rest
    for i, group in enumerate(blocks):
        last = group[-1]
        nxt = blocks[i + 1][0] if i + 1 < len(blocks) else None
        if nxt is None:
            last.rest_after_seconds = None
        else:
            want = max(TRANSITION_FLOOR, last.rest_seconds or 0, nxt.rest_seconds or 0)
            last.rest_after_seconds = min(TRANSITION_CAP, want)
    _trace_rests(blocks, band, classes, intervals={
        p.id for p in ps if is_interval(catalog.get(p.exercise_id) if catalog else None, p)})


def _trace_rests(blocks: list[list[Prescription]], band: str, classes: dict[str, str],
                 intervals: frozenset[str] | set[str] = frozenset()) -> None:
    """Each exercise's rest, and the rule it came from, on its decision trace (intervals
    explain their easy minutes themselves)."""
    for group in blocks:
        last = group[-1]
        for p in group:
            drop_why(p.why, "rest")
            if p.id in intervals:
                continue
            if last.rest_override_seconds is not None and (len(group) == 1 or p is last):
                rule, variant, facts = "rest.stated.v1", None, {}
            elif len(group) > 1:
                rule, variant, facts = "rest.superset_round.v1", None, {"round": True}
            else:
                rule, variant = f"rest.{band}.v1", classes.get(p.id, "compound")
                facts = {"lift_class": variant}
            seconds = p.rest_seconds or 0
            p.why.append(_BOOK.rule(rule).trace(
                variant, kind="rest", rest=clock_text(seconds), rest_seconds=seconds,
                goal_band=band, **facts,
            ))


def clock_text(seconds: int) -> str:
    return rulebook.clock(seconds)


def rest_issues(session: Session) -> list[str]:
    """Validator invariants: every set has a sane rest and every exercise but the last a
    rest before the next one."""
    out: list[str] = []
    ps = session.prescriptions
    for i, p in enumerate(ps):
        low = min_rest(p)
        if p.rest_seconds is None or not low <= p.rest_seconds <= MAX_REST:
            out.append(
                f"{session.date} {p.display_name}: rest between sets {p.rest_seconds!r} s "
                f"outside {low}-{MAX_REST} s."
            )
        if i + 1 < len(ps) and p.rest_after_seconds is None:
            out.append(f"{session.date} {p.display_name}: no rest before the next exercise.")
    return out
