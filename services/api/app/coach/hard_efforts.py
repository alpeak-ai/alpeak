"""Short hard efforts (HIIT) inside the plan (rule book `cardio.hard_efforts.v1`).

Alpeak is a strength coach, so HIIT is never a separate track: it is the few minutes at
the end of some workouts. Who gets it:

- losing fat (`cardio.intervals_fat_loss.v1` gives that goal's reason and the interval
  dose) and getting fitter: the finisher of every other workout;
- anyone who asks for it ("I love HIIT"), whatever their goal: the same workouts, with a
  finisher of its own when their goal has no cardio finisher;
- nobody who prefers steady cardio.

Where it goes: always after the lifting (lifting first protects leg strength), never on a
workout the day before a workout with leg lifts, nor the day before a hard class of
their own; it moves to another workout that fits, or is left out. Hard training they do on
their own (a HIIT class, CrossFit, spinning) counts: one fewer hard finisher for each.

Two flavours, low-impact by default: intervals on the cardio rule's picks (bike, rower,
elliptical, brisk walk) or a short circuit of moves done for time (step jacks, shadow
boxing, skater steps, step-back burpees). The circuit comes when there is no cardio
machine in their equipment, and on every other hard finisher for someone who asked. No
circuit from 60 unless asked, after a birth or training seated: intervals only. Jumping
versions (jumping jacks, burpees) are in the catalog for those who ask for them.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import TYPE_CHECKING, Literal

from app import rulebook
from app.models.plan import IntensityType, Prescription, ProgressionRule, Why

if TYPE_CHECKING:
    from app.data.exercise_db import ExerciseCatalog
    from app.models import Exercise

RULE = rulebook.get().rule("cardio.hard_efforts.v1")
FAT_LOSS_RULE = "cardio.intervals_fat_loss.v1"
#: The `superset_group` tag a circuit's moves share (done back to back as one round).
CIRCUIT_TAG = "H"
#: Focus areas (what the athlete told the coach): they asked for HIIT, or prefer steady.
ASKED_FOCUS = "hiit"
STEADY_FOCUS = "steady_cardio"

Kind = Literal["intervals", "circuit"]


def own_hard(activities: Iterable[str]) -> list[str]:
    """The hard training of their own among what they told the coach they do ("HIIT class
    on Tuesdays", "CrossFit 3x a week"): each counts as one hard finisher."""
    words = [str(w) for w in RULE["own_words"]]
    return [a for a in activities if any(w in a.lower() for w in words)]


def wants_any(goal_kind: str, *, asked: bool, steady: bool) -> bool:
    """Whether this athlete's plan has hard finishers at all."""
    if steady:
        return False
    return asked or goal_kind in RULE["goals"]


def slots(
    schedule: Sequence[int],
    day_types: Sequence[str],
    *,
    goal_kind: str,
    asked: bool = False,
    steady: bool = False,
    own: int = 0,
    hard_class_days: Iterable[int] = (),
) -> list[int]:
    """The weekly slots (indexes into `schedule`, weekdays 0 = Monday) whose finisher is
    short hard efforts: every other workout from the rule's first slot, minus one for each
    hard activity of their own, each moved off a workout the day before a leg workout or a
    hard class of theirs (to another workout that fits, else left out)."""
    if not wants_any(goal_kind, asked=asked, steady=steady) or not schedule:
        return []
    first, every = int(RULE["from_slot"]), int(RULE["every"])
    n = len(schedule)
    wanted = [s for s in range(n) if s >= first and (s - first) % every == 0]
    if not wanted and asked:
        wanted = [0]  # one workout a week: it gets them
    wanted = wanted[: max(0, len(wanted) - own)]
    legs = set(RULE["leg_day_types"])
    before_class = {(d - 1) % 7 for d in hard_class_days}

    def fits(s: int) -> bool:
        day = schedule[s]
        if day in before_class:
            return False
        nxt = (s + 1) % n
        gap = (schedule[nxt] - day) % 7 or 7
        return not (gap == 1 and day_types[nxt % len(day_types)] in legs)

    chosen: list[int] = []
    for s in wanted:
        if fits(s):
            chosen.append(s)
            continue
        # Another workout that fits, not next to one already chosen (two hard finishers
        # in a row are one too many).
        spare = [
            o
            for o in range(n)
            if o not in chosen
            and o not in wanted
            and fits(o)
            and all(abs(o - c) > 1 for c in chosen)
        ]
        if spare:
            chosen.append(min(spare, key=lambda o: abs(o - s)))
    return sorted(chosen)


def kind_for(turn: int, *, asked: bool, machine: bool, circuit_ok: bool) -> Kind:
    """Intervals or a circuit for the `turn`-th hard finisher of the week: a circuit with no
    cardio machine to do intervals on, and every other one for someone who asked; never
    when a circuit doesn't suit them (`circuit_ok`)."""
    if not circuit_ok:
        return "intervals"
    if not machine:
        return "circuit"
    return "circuit" if asked and turn % 2 == 1 else "intervals"


def finisher_minutes(session_minutes: int | None) -> int:
    """Minutes of hard efforts for someone who asked and whose goal has no cardio finisher:
    shorter on a short workout."""
    if session_minutes and session_minutes < 45:
        return int(RULE["asked_short_minutes"])
    return int(RULE["asked_minutes"])


def circuit_moves(
    catalog: ExerciseCatalog,
    *,
    minutes: int,
    turn: int = 0,
    allows: Callable[[Exercise], bool] = lambda ex: True,
) -> list[Exercise]:
    """The circuit's moves, low-impact, in an order that changes with `turn` so the week's
    circuits differ; fewer moves on a short finisher."""
    count = int(RULE["circuit_moves_short" if minutes <= 6 else "circuit_moves"])
    pool = [
        ex for i in RULE["circuit_picks"] if (ex := catalog.get(str(i))) is not None and allows(ex)
    ]
    if len(pool) < 2:
        return []
    start = turn % len(pool)
    return (pool[start:] + pool[:start])[:count]


def circuit_rounds(moves: int, minutes: int) -> int:
    """Rounds of the circuit that fit the finisher's minutes (at least one)."""
    work, rest = int(RULE["circuit_work_seconds"]), int(RULE["circuit_rest_seconds"])
    between = int(RULE["circuit_round_rest_seconds"])
    one = moves * work + (moves - 1) * rest
    return max(1, (minutes * 60 + between) // (one + between))


def circuit(moves: Sequence[Exercise], minutes: int) -> list[Prescription]:
    """The circuit's prescriptions: each move for the rule's seconds, hard, a short rest
    before the next, a longer one between rounds (stated, so re-derived rests keep them)."""
    work, rest = int(RULE["circuit_work_seconds"]), int(RULE["circuit_rest_seconds"])
    rounds = circuit_rounds(len(moves), minutes)
    out: list[Prescription] = []
    for i, ex in enumerate(moves):
        last = i == len(moves) - 1
        out.append(
            Prescription(
                exercise_id=ex.id,
                display_name=ex.name,
                sets=rounds,
                rep_low=None,
                rep_high=None,
                work_seconds=work,
                intensity_type=IntensityType.rpe,
                intensity_value=float(RULE["circuit_effort_rpe"]),
                tempo=None,
                progression=ProgressionRule.none,
                superset_group=CIRCUIT_TAG,
                rest_override_seconds=int(RULE["circuit_round_rest_seconds"]) if last else rest,
                why=[RULE.trace("circuit", kind="cardio", work=work, rest=rest)],
            )
        )
    return out


def in_circuit(p: Prescription) -> bool:
    """`p` is a move of a hard-efforts circuit (its tag is kept when a workout is re-paired)."""
    return any(w.rule == RULE.id and w.variant == "circuit" for w in p.why)


def interval_why(goal_kind: str) -> Why:
    """Why today's finisher is intervals: the fat-loss reason, getting fitter, or asked."""
    if goal_kind == "fat_loss":
        return rulebook.get().rule(FAT_LOSS_RULE).trace("exercise", kind="cardio")
    return RULE.trace("fitness" if goal_kind in RULE["goals"] else "asked", kind="cardio")


def block_why(*, built: bool, asked: bool, steady: bool, own: Sequence[str]) -> list[Why]:
    """What the plan's "Why?" says about hard efforts."""
    if steady:
        return [RULE.trace("block_steady", kind="cardio")]
    out: list[Why] = []
    if built:
        out.append(RULE.trace("block_asked" if asked else "block", kind="cardio"))
    if own:
        out.append(RULE.trace("block_own", kind="cardio"))
    return out


def fat_loss_only(workouts: int, goal_kind: str) -> list[int]:
    """With the "hard_efforts" feature switched off: only the fat-loss intervals of
    cardio.intervals_fat_loss.v1, on every other workout as before this rule."""
    rule = rulebook.get().rule(FAT_LOSS_RULE)
    if goal_kind not in rule["goals"]:
        return []
    first, every = int(rule["from_slot"]), int(rule["every"])
    return [s for s in range(workouts) if s >= first and (s - first) % every == 0]
