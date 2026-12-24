"""The daily mobility routine (rule book `mobility.daily_routine.v1`), behind the feature
switch `mobility_routine`: a few minutes a day that loosen, strengthen and practise the
everyday things a person wants to do more easily (reach a shelf, get up from the floor).

Fixed rules, no AI, and worked out afresh from what they did (`models/routine.py`):

* **Practice climbs a ladder** (`Pick.ladder`), one step at a time, when they show they can:
  enough routines at a step and not hard, or easy twice in a row. A morning sorer than usual
  doesn't count, and wipes nothing out. Hard twice, or sore twice in three days, goes one
  step back.
* **How they feel today** changes today only. Stiff: a longer warm-up. Sore (more than usual,
  for someone who is sore most days): nothing that loads that area, something gentle for it
  first.
* **Strength grows** a couple of reps at a time, then to a harder exercise.
* The rest is what to plan around: `fits`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import pairwise

from app import rulebook
from app.coach.routine_moves import (
    BONES_LADDERS,
    MOVES,
    OPEN,
    PICKS,
    PRACTISE,
    SOOTHE,
    STAND_INS,
    STRONG,
    WARM,
    WARM_UPS,
    Move,
    Pick,
    suits_seated,
)
from app.data.exercise_db import ExerciseCatalog
from app.data.exercise_db import fits as has_equipment
from app.models import ExperienceLevel, UserModel
from app.models.routine import Ease, Effort, Feel, Limit, Routine, RoutineDay

FEATURE = "mobility_routine"
RULE = rulebook.get().rule("mobility.daily_routine.v1")
_N = RULE.then

BALANCE_DRILLS = ("tandem_stance", "single_leg_balance")


# ------------------------------------------------------------------ who it is for


@dataclass(frozen=True)
class Person:
    """What the routine is built around: their answers, and what the app knows already."""

    limits: frozenset[Limit] = frozenset()
    sore: tuple[str, ...] = ()
    hidden: frozenset[str] = frozenset()
    equipment: tuple[str, ...] = ()
    level: int = 1
    older: bool = False
    after_birth: bool = False

    @property
    def careful(self) -> bool:
        """Goes up a step more slowly."""
        return bool(self.limits & {Limit.balance, Limit.bones}) or self.older or self.after_birth


def person(routine: Routine, user: UserModel) -> Person:
    from app.coach import planner

    limits = frozenset(routine.limits)
    older = user.age_group() in planner.OLDER_BANDS
    trained = {ExperienceLevel.intermediate: 2, ExperienceLevel.advanced: 3}
    level = trained.get(user.experience_level, 1) if user.experience_level else 1
    if older or limits & {Limit.balance, Limit.bones, Limit.seated}:
        level = 1
    return Person(limits=limits, sore=tuple(routine.sore), hidden=frozenset(routine.hidden),
                  equipment=tuple(user.equipment), level=level, older=older,
                  after_birth=planner.after_birth(user))


def ladder(pick: Pick, who: Person) -> list[Move]:
    """The steps of `pick` this person can go through."""
    ids = BONES_LADDERS.get(pick.id, pick.ladder) if Limit.bones in who.limits else pick.ladder
    return [MOVES[i] for i in ids if suits(MOVES[i], who, practice=True)]


def possible(pick: Pick, who: Person) -> bool:
    if pick.only is not None and Limit(pick.only) not in who.limits:
        return False
    if Limit.seated in who.limits and pick.standing:
        return False
    return bool(ladder(pick, who))


def suits(move: Move, who: Person, *, practice: bool = False) -> bool:
    """Can this person do `move` on an ordinary day?"""
    f, limits = move.flags, who.limits
    if move.id in who.hidden and not practice:
        return False
    if Limit.seated in limits and not suits_seated(move):
        return False
    if Limit.no_floor in limits and (move.pos == "floor" or "to_floor" in f):
        return False
    if Limit.bones in limits and ("flex" in f or move.id == "overhead_squat_stick"):
        return False
    if Limit.bendy in limits and "endrange" in f:
        return False
    if Limit.balance in limits and move.id in ("floor_full", "leg_swings", "overhead_squat_stick",
                                               "stairs_down", "squat_deep",
                                               "bodyweight_good_morning"):
        return False
    if move.id == "single_leg_balance" and limits & {Limit.balance, Limit.bones}:
        return False  # both feet stay down when a fall would cost most
    if Limit.seated in limits and move.id == "seated_march":
        return False  # someone in a wheelchair may not have the use of their legs
    if who.after_birth and move.id in ("dead_bug", "cobra"):
        return False
    return practice or move.level <= who.level


def fits(move: Move, who: Person, sore: str | None, catalog: ExerciseCatalog, *,
         practice: bool = False) -> bool:
    """Can they do it today, with `sore` the area to leave alone, and what they own?
    `practice`: as the step of a pick, which its ladder decides."""
    ex = catalog.get(move.id)
    if ex is None or not suits(move, who, practice=practice):
        return False
    if not ex.routine_only and not has_equipment(ex, list(who.equipment)):
        return False
    if ex.routine_only and "bands" in ex.needs and "bands" not in who.equipment:
        return False
    return sore is None or (sore not in move.hard
                            and (sore not in move.moves or sore in move.gentle))


# ------------------------------------------------------------------ where they are


@dataclass
class Progress:
    """Where someone is on `day`, from the routines before it."""

    steps: dict[str, int] = field(default_factory=dict)
    #: Picks whose step is new since they last practised it.
    fresh: set[str] = field(default_factory=set)
    #: Picks at the top of their ladder, easy twice in a row.
    reached: set[str] = field(default_factory=set)
    #: How far each exercise has grown (a couple of reps a level).
    levels: dict[str, int] = field(default_factory=dict)
    routines: int = 0
    away: bool = False


def routines(routine: Routine, before: date | None = None) -> list[RoutineDay]:
    return [d for d in routine.days if d.done and (before is None or d.day < before)]


def _sorer_after(routine: Routine, day: date, areas: frozenset[str]) -> bool:
    """The next morning was sore in one of `areas`."""
    after = routine.on(day + timedelta(days=1))
    return after is not None and after.feel == Feel.sore and after.area in areas


def _start(pick_id: str, start: Ease, steps: list[Move], who: Person) -> int:
    if start != Ease.fine or who.careful or not steps:
        return 0
    return 0 if steps[0].moves & set(who.sore) else min(1, len(steps) - 1)


def progress(routine: Routine, who: Person, day: date) -> Progress:
    out = Progress()
    done = routines(routine, day)
    out.routines = len(done)
    out.away = bool(done) and (day - done[-1].day).days >= int(_N["away_days"])
    last_up: date | None = None

    @dataclass
    class At:
        steps: list[Move]
        step: int
        since: date
        count: int = 0
        efforts: list[Effort] = field(default_factory=list)
        fresh: bool = False

    at: dict[str, At] = {}
    for p in routine.picks:
        steps = ladder(PICKS[p.id], who) if p.id in PICKS else []
        if steps:
            at[p.id] = At(steps, _start(p.id, p.start, steps, who), p.since)

    top = int(_N["most_levels"])

    def grow(ex_id: str, by: int) -> None:
        out.levels[ex_id] = max(-2, min(top, out.levels.get(ex_id, 0) + by))
        since_change[ex_id] = 0

    def back_from_a_break(on: date) -> None:
        """Days away: everything one step back, and up again from there."""
        for a in at.values():
            a.step, a.since, a.count, a.efforts, a.fresh = max(0, a.step - 1), on, 0, [], False
        for ex_id in list(out.levels):
            grow(ex_id, -1)

    since_change: dict[str, int] = {}
    last_done: date | None = None
    before = [d for d in routine.days if d.day < day]
    for i, d in enumerate(before):
        if d.done:
            if last_done is not None and (d.day - last_done).days >= int(_N["away_days"]):
                back_from_a_break(d.day)
            last_done = d.day
        for ex_id, by in d.changed.items():
            grow(ex_id, by)
        for pick_id, a in at.items():
            areas = a.steps[a.step].moves
            # Sore there twice in three days: one step back, for as long as it takes.
            if d.feel == Feel.sore and d.area in areas and a.step > 0:
                recent = [x for x in before[:i + 1] if x.feel is not None][-3:]
                if sum(x.feel == Feel.sore and x.area in areas for x in recent) >= 2 and (
                        d.day > a.since):
                    a.step, a.since, a.count, a.efforts = a.step - 1, d.day, 0, []
                    continue
            if pick_id not in d.practised:
                continue
            a.fresh = False
            if (d.feel == Feel.sore and d.area in areas) or _sorer_after(routine, d.day, areas):
                continue
            a.count += 1
            if d.effort is not None:
                a.efforts = [*a.efforts, d.effort][-2:]
            if a.efforts == [Effort.hard, Effort.hard]:
                if a.step > 0:
                    a.step -= 1
                a.since, a.count, a.efforts = d.day, 0, []
                continue
            held, easy = (d.day - a.since).days, a.efforts == [Effort.easy, Effort.easy]
            nxt = a.steps[a.step + 1] if a.step + 1 < len(a.steps) else None
            # Slower too when the next step loads what is sore most days.
            if who.careful or (nxt is not None and nxt.hard & set(who.sore)):
                ok = easy if who.limits & {Limit.balance, Limit.bones} else (
                    not a.efforts or a.efforts[-1] != Effort.hard)
                ready = (a.count >= int(_N["careful_routines"]) and ok
                         and held >= int(_N["careful_days"]) - 1
                         and (last_up is None or (d.day - last_up).days >= 7))
            else:
                ready = (a.count >= int(_N["step_routines"]) and held >= int(_N["step_days"]) - 1
                         and (not a.efforts or a.efforts[-1] != Effort.hard)) or (
                             a.count >= int(_N["easy_routines"]) and easy
                             and held >= int(_N["easy_days"]) - 1)
                # One thing at a time gets harder.
                ready = ready and (last_up is None or (d.day - last_up).days >= 3)
            if not ready:
                continue
            if a.step + 1 < len(a.steps):
                a.step, a.since, a.count, a.efforts, a.fresh = a.step + 1, d.day, 0, [], True
                last_up = d.day
            elif easy and a.steps[-1].id == PICKS[pick_id].ladder[-1]:
                out.reached.add(pick_id)
        if d.feel != Feel.sore:
            for ex_id in d.done:
                move = MOVES.get(ex_id)
                if move is None or not move.roles & {STRONG, PRACTISE} or "own_time" in move.flags:
                    continue
                since_change[ex_id] = since_change.get(ex_id, 0) + 1
                if since_change[ex_id] >= int(_N["grow_after"]) and d.effort != Effort.hard:
                    grow(ex_id, 1)
    if out.away:
        back_from_a_break(day)
    for pick_id, a in at.items():
        out.steps[pick_id] = a.step
        if a.fresh:
            out.fresh.add(pick_id)
    return out


# ------------------------------------------------------------------ today's routine


@dataclass
class Item:
    move: Move
    role: str
    pick: str | None = None
    rounds: int = 1
    level: int = 0
    stays: bool = False  # the same one for four weeks
    keep: bool = False  # never left out to fit the time

    @property
    def reps(self) -> int:
        return max(3, self.move.reps + 2 * self.level) if self.move.reps else 0

    @property
    def hold(self) -> int:
        if not self.move.hold or "own_time" in self.move.flags or WARM in self.move.roles:
            return self.move.hold
        return max(10, self.move.hold + 5 * self.level)

    @property
    def seconds(self) -> int:
        """One round on one side."""
        return self.hold or self.reps * self.move.pace

    @property
    def total(self) -> int:
        return (self.seconds * (2 if self.move.sides else 1) + int(_N["change_seconds"])) * self.rounds


@dataclass
class Today:
    items: list[Item]
    seconds: int
    #: What is different today: (what, the pick or area it is about).
    changed: tuple[str, str | None] | None = None


def build(routine: Routine, who: Person, day: date, catalog: ExerciseCatalog, *,
          feel: Feel | None = None, area: str | None = None, short: bool = False,
          strength_day: bool = False) -> Today:
    """The routine for `day`. `short`: the three-minute one. `strength_day`: a workout does
    the strength work today, so this one loosens and practises."""
    sore = area if feel == Feel.sore else None
    now = progress(routine, who, day)
    turn = now.routines
    month = max(0, (day - routine.started).days) // 28
    week = max(0, (day - routine.started).days) // 7
    target = int(_N["short_seconds"]) if short else routine.minutes * 60

    def ok(move: Move, practice: bool = False) -> bool:
        return fits(move, who, sore, catalog, practice=practice)

    items: list[Item] = []

    def taken() -> set[str]:
        return {i.move.id for i in items}

    def add(move: Move | None, role: str, **more) -> bool:
        if move is None or move.id in taken():
            return False
        level = now.levels.get(move.id, 0)
        # Grown as far as it goes, or someone who trains: the next exercise up, unless they
        # came back from it.
        while move.harder and (level >= int(_N["most_levels"]) or who.level > 1):
            up = MOVES[move.harder]
            if not ok(up) or up.level > who.level or now.levels.get(up.id, 0) < 0 or (
                    up.hard & set(who.sore)):
                break
            move, level = up, now.levels.get(up.id, 0)
        if move.id in taken():
            return False
        items.append(Item(move, role, level=level, **more))
        return True

    # Their picks, taking turns; a bad day may rule some out.
    order = [p.id for p in routine.picks if p.id in now.steps]
    order = order[turn % len(order):] + order[:turn % len(order)] if order else []
    # What goes easily now comes up less often.
    if turn % 3:
        order.sort(key=lambda p: p in now.reached)

    def practice(pick_id: str) -> Move | None:
        steps = ladder(PICKS[pick_id], who)
        return next((steps[i] for i in range(min(now.steps[pick_id], len(steps) - 1), -1, -1)
                     if ok(steps[i], True)), None)

    leads = [p for p in order if practice(p) is not None]
    leads = leads[:1 if short or (routine.minutes <= 5 and len(order) < 3) else 2]
    for p in leads:
        add(practice(p), PRACTISE, pick=p, keep=True)
    if not leads:
        add(next((MOVES[i] for i in STAND_INS if ok(MOVES[i])), None), PRACTISE, keep=True)
    focus = PICKS[leads[0]] if leads else PICKS[order[0]] if order else next(iter(PICKS.values()))
    others = [PICKS[p] for p in order if p != focus.id]
    to_floor = any("to_floor" in i.move.flags for i in items)
    standing_up = any("stands" in i.move.flags and i.role == PRACTISE for i in items)

    def choices(role: str, picks: Iterable[Pick]) -> list[Move]:
        ids = [i for p in picks for i in (p.strengthen if role == STRONG else p.loosen)]
        moves = [MOVES[i] for i in dict.fromkeys(ids)]
        return [m for m in moves
                if ok(m) and m.id not in taken() and m.level <= who.level
                # What loads an area that is sore most days is only for practising.
                and not m.hard & set(who.sore)
                # Down to the floor once at most, and the same movement once.
                and not (to_floor and m.pos == "floor")
                and not (standing_up and m.id == "sit_to_stand")]

    def pick_from(role: str) -> list[Move]:
        return choices(role, [focus]) or choices(role, others)

    # Warm up what they practise first; twice on a stiff or sore morning.
    if who.after_birth:
        add(next((m for m in [MOVES["breathing_pelvic_floor"]] if ok(m) and not to_floor), None),
            WARM, keep=True)
    warm = [MOVES[i] for i in WARM_UPS if ok(MOVES[i]) and i not in taken()
            and not MOVES[i].hard & set(who.sore)]
    warm.sort(key=lambda m: not m.moves & focus.areas)
    rough = feel in (Feel.stiff, Feel.sore)
    if warm and not any(i.role == WARM for i in items):
        best = [m for m in warm if m.moves & focus.areas] or warm
        add(best[0 if rough else turn % len(best)], WARM, keep=True)
    if rough and not short:
        # Another movement: marching sitting and standing is the same one twice.
        same = {"marching_in_place", "seated_march"}
        add(next((m for m in warm if m.id not in taken()
                  and not (m.id in same and same & taken())), None), WARM)

    # A sore area gets its gentle moves first.
    if sore:
        soothing = [MOVES[i] for i in SOOTHE[sore] if ok(MOVES[i]) and i not in taken()
                    and not (to_floor and MOVES[i].pos == "floor")]
        for m in soothing[:1 if short else 2]:
            add(m, OPEN if OPEN in m.roles else STRONG, keep=True)

    # What stays for four weeks: one that strengthens, one that loosens.
    for role in (OPEN,) if short or strength_day else (STRONG, OPEN):
        found = pick_from(role)
        if found and not (sore and role == OPEN):
            add(found[month % min(3, len(found))], role, stays=True)

    if (Limit.balance in who.limits or (who.older and turn % 2 == 0)) and not short:
        drill = next((MOVES[i] for i in BALANCE_DRILLS if ok(MOVES[i])), None)
        add(drill, STRONG, keep=Limit.balance in who.limits)
    if Limit.bones in who.limits and turn % 2 == 0 and not short:
        squeeze = MOVES["shoulder_blade_squeeze"]
        add(squeeze if ok(squeeze) else None, STRONG)

    def length() -> int:
        return sum(i.total for i in items) + _moving_seconds(_ordered(items))

    # Then what changes from week to week, until the time is used.
    slack = int(_N["slack_seconds"])
    # A second round of what strengthens, from the second week on.
    if week >= 1 and not rough:
        for i in items:
            if i.stays and i.role == STRONG and length() + i.total <= target + slack:
                i.rounds = 2
    turns = (OPEN,) if strength_day or short else (
        (STRONG, OPEN) if Limit.bendy in who.limits or turn % 2 else (OPEN, STRONG))
    empty = 0
    most = int(_N["most_exercises"][str(routine.minutes)])
    while length() < target - slack and empty < len(turns) and len(items) < most:
        role = turns[len(items) % len(turns)] if not empty else turns[(len(items) + empty) % len(turns)]
        found = [m for m in pick_from(role) or _anything(role, ok, who, taken(), focus.areas, standing_up)
                 if length() + Item(m, role).total <= target + slack]
        if found and add(found[(week + turn) % len(found)], role):
            empty = 0
        else:
            empty += 1
    # Still short of their time: once more, what they practise first. Nothing twice in the
    # first week that loads an area that is sore most days.
    again = sorted((i for i in items if i.role != WARM and "own_time" not in i.move.flags
                    and not (week == 0 and i.move.hard & set(who.sore))),
                   key=lambda i: (i.role != PRACTISE, i.role != STRONG, i.move.sides))
    for i in again:
        if i.rounds == 1 and length() < target - slack and length() + i.total <= target + slack:
            i.rounds = 2
    # Little suits them, and there is time left: a third round.
    for i in again:
        if i.rounds == 2 and length() < target - 2 * slack and length() + i.total // 2 <= target + slack:
            i.rounds = 3
    while length() > target + slack:
        extra = next((i for i in reversed(items) if i.rounds > 1), None)
        if extra is not None:
            extra.rounds -= 1
            continue
        out = next((i for i in reversed(items) if not i.keep and not i.stays), None) or next(
            (i for i in reversed(items) if not i.keep and len(items) > 3), None)
        if out is None:
            break
        items.remove(out)

    changed: tuple[str, str | None] | None = None
    if sore:
        changed = ("sore", sore)
    elif feel == Feel.stiff and sum(i.role == WARM for i in items) > 1:
        changed = ("stiff", None)
    elif now.away:
        changed = ("away", None)
    else:
        new = next((i.pick for i in items if i.pick in now.fresh), None)
        if new:
            changed = ("step", new)
    return Today(items=_ordered(items), seconds=length(), changed=changed)


def _anything(role: str, ok, who: Person, taken: set[str], areas: frozenset[str],
              standing_up: bool) -> list[Move]:
    """When what helps their picks has run out: anything gentle in that role, where they
    need it first."""
    if role == OPEN and Limit.bendy in who.limits:
        return []
    found = [m for m in MOVES.values()
            if role in m.roles and PRACTISE not in m.roles and WARM not in m.roles
            and "balance" not in m.moves and ok(m) and m.id not in taken
            and m.pos != "floor" and not m.hard & set(who.sore) and m.level == 1
            and not (standing_up and m.id == "sit_to_stand")]
    return [m for m in found if m.moves & areas] or found


def _on_floor(i: Item) -> bool:
    return i.move.pos == "floor"


def _moving_seconds(ordered: list[Item]) -> int:
    """Fetching the chair, getting down to the floor and back up."""
    places = [i.move.pos for i in ordered if i.move.pos != "any"]
    return int(_N["floor_seconds"]) * sum(a != b for a, b in pairwise(places))


def _ordered(items: list[Item]) -> list[Item]:
    """Out of bed first, then warm up, loosen and strengthen, the floor together, and what
    they practise last, with warm joints. Sitting together and standing together, starting
    the way the warm-up ends."""
    warm = [i.move.pos for i in items if i.role == WARM and i.move.pos in ("sit", "stand")]
    first = warm[-1] if warm else "sit"

    def rank(i: Item) -> tuple[int, int]:
        there = 0 if i.move.pos == first else 1 if i.move.pos == "any" else 2
        if i.move.pos == "bed":
            return 0, 0
        if i.role == PRACTISE:
            return 5, 2 - there
        if _on_floor(i):
            return (4 if i.move.id != "breathing_pelvic_floor" else 1), 0
        return (1, 0) if i.role == WARM else (2, there)

    out = sorted(items, key=rank)
    if any(i.move.id == "breathing_pelvic_floor" for i in out):
        # Lying down once: the breathing opens the routine, the rest of the floor follows it.
        floor = [i for i in out if _on_floor(i)]
        rest = [i for i in out if not _on_floor(i)]
        bed = [i for i in rest if i.move.pos == "bed"]
        out = bed + floor + [i for i in rest if i not in bed]
    return out


# ------------------------------------------------------------------ looking back


def week_days(routine: Routine, day: date) -> list[date]:
    """The days this week they did it."""
    monday = day - timedelta(days=day.weekday())
    return [d.day for d in routines(routine) if monday <= d.day < monday + timedelta(days=7)]


def check_due(routine: Routine, day: date) -> bool:
    """Four weeks since they last said how each thing is, with routines in between."""
    last = max([routine.started, *(p.since for p in routine.picks),
                *(c.day for c in routine.checks)])
    did = sum(1 for d in routines(routine) if d.day >= last)
    return (day - last).days >= int(_N["check_days"]) and did >= int(_N["check_routines"])
