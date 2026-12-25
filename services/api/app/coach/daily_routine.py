"""The routine of the mobility programme (rule book `mobility.daily_routine.v1`), behind the
feature switch `mobility_routine`: a few minutes that feel good, for wherever someone feels
stiff or sore. The programme itself is app/coach/routine_programme.py.

They say where they feel it, or nothing for all over. Fixed rules, no AI, and worked out
afresh from what they did (`models/routine.py`):

* **Each spot gets something that loosens it**, what felt good to them first.
* **Then what helps it last**: a little strength, and the everyday movement it is needed for
  (`routine_moves.Selection`), one step harder at a time when it doesn't leave them worse.
* **Worse than usual**, or worse after the last one: only gentle things there that day.
* The rest is what to plan around: `fits`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import pairwise

from app import rulebook
from app.coach.routine_moves import (
    ALL_OVER,
    BONES_LADDERS,
    EVERYDAY,
    MOVES,
    OPEN,
    PICKS,
    PRACTISE,
    STRONG,
    SUPPLE,
    WARM,
    Move,
    Pick,
    Selection,
    suits_seated,
)
from app.data.exercise_db import ExerciseCatalog
from app.data.exercise_db import fits as has_equipment
from app.models import ExperienceLevel, UserModel
from app.models.routine import After, Limit, Routine, RoutineDay, RoutinePick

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
    #: Under 60 with nothing to plan around but joints that bend far.
    supple: bool = False

    @property
    def selection(self) -> Selection:
        return SUPPLE if self.supple else EVERYDAY

    @property
    def careful(self) -> bool:
        """Goes up a step more slowly."""
        return bool(self.limits & {Limit.balance, Limit.bones}) or self.older or self.after_birth


#: Words in what they told the coach that name something to plan around. Never asked of
#: everyone: most people would wonder why.
_TOLD = {Limit.bones: ("osteopor", "osteopen", "weak bones", "fragile bones", "brittle bones"),
         Limit.bendy: ("hypermobil", "hyperlax", "ehlers", "double-jointed", "double jointed")}


def told(user: UserModel) -> frozenset[Limit]:
    """What to plan around that they said in their own words (setup, or the coach)."""
    from app.coach import plan_brief, safety

    notes = [n.text for n in user.coach_notes if n.kind == "condition"]
    said = safety.fold(" ".join([*user.injuries, *notes]))
    limits = {limit for limit, words in _TOLD.items() if any(w in said for w in words)}
    if plan_brief.SEATED_NOTE in notes:
        limits.add(Limit.seated)
    return frozenset(limits)


def person(routine: Routine, user: UserModel, areas: Iterable[str] | None = None) -> Person:
    """`areas`: where they feel it today."""
    from app.coach import planner

    limits = frozenset(routine.limits) | told(user)
    older = user.age_group() in planner.OLDER_BANDS
    trained = {ExperienceLevel.intermediate: 2, ExperienceLevel.advanced: 3}
    level = trained.get(user.experience_level, 1) if user.experience_level else 1
    if older or limits & {Limit.balance, Limit.bones, Limit.seated}:
        level = 1
    return Person(limits=limits, sore=tuple(routine.areas if areas is None else areas), hidden=frozenset(routine.hidden),
                  equipment=tuple(user.equipment), level=level, older=older,
                  after_birth=planner.after_birth(user),
                  supple=user.age_group() is not None and not older and not limits - {Limit.bendy}
                  and not planner.after_birth(user))


def ladder(pick: Pick, who: Person) -> list[Move]:
    """The steps of `pick` this person can go through."""
    ids = BONES_LADDERS.get(pick.id, pick.ladder) if Limit.bones in who.limits or who.older else pick.ladder
    return [MOVES[i] for i in ids if suits(MOVES[i], who, practice=True)]


def possible(pick: Pick, who: Person) -> bool:
    if pick.only is not None and Limit(pick.only) not in who.limits:
        return False
    return bool(ladder(pick, who))


def suits(move: Move, who: Person, *, practice: bool = False) -> bool:
    """Can this person do `move` on an ordinary day?"""
    f, limits = move.flags, who.limits
    if move.id in who.hidden and not practice:
        return False
    if "supple" in f and not who.supple or who.supple and move.pos == "sit":
        return False
    if Limit.seated in limits and not suits_seated(move):
        return False
    if Limit.no_floor in limits and (move.pos == "floor" or "to_floor" in f):
        return False
    # Nobody was asked about their bones: from 60 the back stays straight either way.
    if (Limit.bones in limits or who.older) and "flex" in f:
        return False
    if Limit.bendy in limits and "endrange" in f:
        return False
    if Limit.balance in limits and move.id in ("leg_swings", "squat_deep",
                                               "bodyweight_good_morning"):
        return False
    if move.id == "single_leg_balance" and limits & {Limit.balance, Limit.bones}:
        return False  # both feet stay down when a fall would cost most
    if Limit.seated in limits and move.id == "seated_march":
        return False  # someone in a wheelchair may not have the use of their legs
    if who.after_birth and move.id in ("dead_bug", "cobra"):
        return False
    return practice or move.level <= who.level


def fits(move: Move, who: Person, bad: Iterable[str], catalog: ExerciseCatalog, *,
         practice: bool = False) -> bool:
    """Can they do it today, with `bad` the areas to go gently on, and what they own?
    `practice`: as the step of a pick, which its ladder decides."""
    ex = catalog.get(move.id)
    if ex is None or not suits(move, who, practice=practice):
        return False
    if not ex.routine_only and not has_equipment(ex, list(who.equipment)):
        return False
    if ex.routine_only and "bands" in ex.needs and "bands" not in who.equipment:
        return False
    return all(a not in move.hard and (a not in move.moves or a in move.gentle) for a in bad)


# ------------------------------------------------------------------ where they are


@dataclass
class Progress:
    """Where someone is on `day`, from the routines before it."""

    steps: dict[str, int] = field(default_factory=dict)
    #: Picks whose step is new since they last practised it.
    fresh: set[str] = field(default_factory=set)
    #: How far each exercise has grown (a couple of reps a level).
    levels: dict[str, int] = field(default_factory=dict)
    routines: int = 0
    away: bool = False


def routines(routine: Routine, before: date | None = None) -> list[RoutineDay]:
    return [d for d in routine.days if d.done and (before is None or d.day < before)]


def picks_for(areas: Iterable[str], who: Person) -> list[str]:
    """The everyday movements that go with where they feel it."""
    wanted = [p for a in (list(areas) or ALL_OVER) for p in who.selection.area_picks[a]]
    return [p for p in dict.fromkeys(wanted) if possible(PICKS[p], who)]


def with_picks(routine: Routine, who: Person, day: date) -> Routine:
    """The routine with what today's areas work towards in it, from today when it's new."""
    has = {p.id for p in routine.picks}
    new = [RoutinePick(id=p, since=day) for p in picks_for(who.sore, who) if p not in has]
    return routine.model_copy(update={"picks": [*routine.picks, *new]}) if new else routine


def said_on(routine: Routine, user: UserModel, day: date) -> RoutineDay:
    """That day's entry, made for where they feel it when it's the first; what it works
    towards is on the routine from then on."""
    entry = routine.on(day)
    if entry is None:
        entry = routine.day(day)
        entry.areas = routine.areas
    routine.picks = with_picks(routine, person(routine, user, entry.areas), day).picks
    return entry


def practised(routine: Routine, done: Iterable[str]) -> list[str]:
    """The movements it works towards that are among the exercises done."""
    ids = set(done)
    return [p.id for p in routine.picks if p.id in PICKS
            and ids & {*PICKS[p.id].ladder, *BONES_LADDERS.get(p.id, ())}]


def left_worse(d: RoutineDay, areas: Iterable[str] | None = None) -> bool:
    """That day ended worse, in one of `areas` when they named where they felt it."""
    return d.after == After.worse and (
        areas is None or not d.areas or bool(set(d.areas) & set(areas)))


def _sorer_after(routine: Routine, day: date, areas: frozenset[str]) -> bool:
    """The next morning was worse than usual in one of `areas`."""
    after = routine.on(day + timedelta(days=1))
    return after is not None and after.worse and bool(set(after.areas) & areas)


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
        worse: int = 0  # in a row
        fresh: bool = False

    at: dict[str, At] = {}
    for p in routine.picks:
        steps = ladder(PICKS[p.id], who) if p.id in PICKS else []
        if steps:
            at[p.id] = At(steps, 0, p.since)

    top = int(_N["most_levels"])

    def grow(ex_id: str, by: int) -> None:
        out.levels[ex_id] = max(-2, min(top, out.levels.get(ex_id, 0) + by))
        since_change[ex_id] = 0

    def back_from_a_break(on: date) -> None:
        """Days away: everything one step back, and up again from there."""
        for a in at.values():
            a.step, a.since, a.count, a.worse, a.fresh = max(0, a.step - 1), on, 0, 0, False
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
            # Worse there twice in three days: one step back, for as long as it takes.
            bad = d.worse and bool(set(d.areas) & areas)
            if bad and a.step > 0 and d.day > a.since:
                recent = before[max(0, i - 2):i + 1]
                if sum(x.worse and bool(set(x.areas) & areas) for x in recent) >= 2:
                    a.step, a.since, a.count, a.worse = a.step - 1, d.day, 0, 0
                    continue
            if pick_id not in d.practised:
                continue
            a.fresh = False
            if left_worse(d, areas):
                a.worse += 1
                if a.worse >= 2:
                    a.step, a.since, a.count, a.worse = max(0, a.step - 1), d.day, 0, 0
                continue
            if bad or _sorer_after(routine, d.day, areas):
                continue
            a.worse = 0
            a.count += 1
            nxt = a.steps[a.step + 1] if a.step + 1 < len(a.steps) else None
            if nxt is None:
                continue
            # Slower when they need care, or the next step loads where they feel it; slowest
            # when a fall or a strain would cost most.
            slow = who.careful or bool(nxt.hard & set(d.areas))
            times = 2 if who.limits & {Limit.balance, Limit.bones} else 1
            need, wait = (("careful_routines", "careful_days") if slow
                          else ("step_routines", "step_days"))
            ready = (a.count >= int(_N[need]) * times
                     and (d.day - a.since).days >= int(_N[wait]) * times - 1
                     # One thing at a time gets harder.
                     and (last_up is None or (d.day - last_up).days >= (7 if slow else 3)))
            if ready:
                a.step, a.since, a.count, a.worse, a.fresh = a.step + 1, d.day, 0, 0, True
                last_up = d.day
        if not d.worse and d.after != After.worse:
            for ex_id in d.done:
                move = MOVES.get(ex_id)
                if move is None or not move.roles & {STRONG, PRACTISE} or "own_time" in move.flags:
                    continue
                since_change[ex_id] = since_change.get(ex_id, 0) + 1
                if since_change[ex_id] >= int(_N["grow_after"]):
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
    #: What is different today: (what, the pick or exercise it is about).
    changed: tuple[str, str | None] | None = None


def gentler_since(routine: Routine, day: date, sore: Iterable[str]) -> RoutineDay | None:
    """The last routine, when in the last few days it left them worse where they feel it now."""
    last = next((d for d in reversed(routines(routine, day))), None)
    if last is None or not left_worse(last, sore or None) or (day - last.day).days > 3:
        return None
    return last


def keeps_getting_worse(routine: Routine, day: date) -> bool:
    """Worse after three of the last routines, within two weeks: not for a routine to sort out."""
    recent = [d for d in routines(routine, day + timedelta(days=1)) if d.after is not None][-4:]
    return sum(left_worse(d) and (day - d.day).days <= 14 for d in recent) >= 3


def build(routine: Routine, who: Person, day: date, catalog: ExerciseCatalog, *,
          worse: bool = False) -> Today:
    """The routine for `day`, for where they feel it (`who.sore`; nothing: all over).
    `worse`: more than usual."""
    routine = with_picks(routine, who, day)
    last = gentler_since(routine, day, who.sore)
    bad: list[str] = list(who.sore) if worse else []
    if last is not None:
        bad = list(dict.fromkeys([*bad, *(a for a in who.sore or last.areas
                                          if not last.areas or a in last.areas)]))
    now = progress(routine, who, day)
    turn = now.routines
    month = max(0, (day - routine.started).days) // 28
    week = max(0, (day - routine.started).days) // 7
    target = routine.minutes * 60
    short = routine.minutes <= 3
    zones = list(who.sore) or list(ALL_OVER)
    where = frozenset(zones)

    def ok(move: Move, practice: bool = False) -> bool:
        return fits(move, who, bad, catalog, practice=practice)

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

    # What today's areas work towards, taking turns.
    order = [p for p in picks_for(who.sore, who) if p in now.steps]
    order = order[turn % len(order):] + order[:turn % len(order)] if order else []

    def practice(pick_id: str) -> Move | None:
        steps = ladder(PICKS[pick_id], who)
        return next((steps[i] for i in range(min(now.steps[pick_id], len(steps) - 1), -1, -1)
                     if ok(steps[i], True)), None)

    leads = [p for p in order if practice(p) is not None]
    leads = leads[:1 if routine.minutes <= 5 else 2]
    for p in leads:
        add(practice(p), PRACTISE, pick=p, keep=True)
    if not leads:
        add(next((MOVES[i] for i in who.selection.stand_ins if ok(MOVES[i])), None), PRACTISE, keep=True)
    focus = PICKS[leads[0]] if leads else PICKS[order[0]] if order else next(iter(PICKS.values()))
    others = [PICKS[p] for p in order if p != focus.id]
    standing_up = any("stands" in i.move.flags and i.role == PRACTISE for i in items)

    def choices(role: str, picks: Iterable[Pick]) -> list[Move]:
        ids = [i for p in picks for i in (p.strengthen if role == STRONG else p.loosen)]
        moves = [MOVES[i] for i in dict.fromkeys(ids)]
        return [m for m in moves
                if ok(m) and m.id not in taken() and m.level <= who.level
                # What loads an area that is sore most days is only for practising.
                and not m.hard & set(who.sore)
                # The same movement once.
                and not (standing_up and m.id == "sit_to_stand")]

    def pick_from(role: str) -> list[Move]:
        return liked_first(choices(role, [focus]) or choices(role, others))

    def liked_first(moves: list[Move]) -> list[Move]:
        """What felt good to them, when there is some; it comes back in turns."""
        return [m for m in moves if m.id in routine.liked] or moves

    # Warm up what they practise first; twice on a stiff or sore morning.
    if who.after_birth:
        add(next((m for m in [MOVES["breathing_pelvic_floor"]] if ok(m)), None),
            WARM, keep=not short)
    warm = [MOVES[i] for i in who.selection.warm_ups if ok(MOVES[i]) and i not in taken()
            and not MOVES[i].hard & set(who.sore)]
    warm.sort(key=lambda m: not m.moves & where)
    if warm and not any(i.role == WARM for i in items):
        best = [m for m in warm if m.moves & where] or warm
        add(best[0 if bad else turn % len(best)], WARM, keep=not short)

    # Every spot gets something that loosens it. More spots than there's time for take turns.
    def loosens(area: str) -> list[Move]:
        ids = dict.fromkeys([*who.selection.soothe[area], *(i for i in routine.liked
                                              if i in MOVES and OPEN in MOVES[i].roles)])
        return liked_first([m for i in ids if (m := MOVES[i]) and area in m.moves and ok(m)
                            and i not in taken() and not m.hard & set(who.sore)])

    most_zones = (2 if who.sore else 1) if short else 3 if routine.minutes <= 5 else 4
    if len(zones) > most_zones:
        zones = zones[turn % len(zones):] + zones[:turn % len(zones)]
    for area in zones[:most_zones]:
        found = loosens(area)
        if found:
            m = found[0 if bad else (week if len(found) > 1 else 0) % len(found)]
            add(m, OPEN if OPEN in m.roles else STRONG, keep=True)

    # What stays for four weeks: one that strengthens.
    if not short:
        found = pick_from(STRONG)
        if found:
            add(found[month % min(3, len(found))], STRONG, stays=True)

    if Limit.balance in who.limits and not short:
        add(next((MOVES[i] for i in BALANCE_DRILLS if ok(MOVES[i])), None), STRONG, keep=True)
    if Limit.bones in who.limits and turn % 2 == 0 and not short:
        squeeze = MOVES["shoulder_blade_squeeze"]
        add(squeeze if ok(squeeze) else None, STRONG)

    def length() -> int:
        return sum(i.total for i in items) + _moving_seconds(_ordered(items))

    # Then what changes from week to week, until the time is used.
    slack = int(_N["slack_seconds"])
    # A second round of what strengthens, from the second week on.
    if week >= 1 and not bad:
        for i in items:
            if i.stays and i.role == STRONG and length() + i.total <= target + slack:
                i.rounds = 2
    turns = (OPEN,) if short else (
        (STRONG, OPEN) if Limit.bendy in who.limits or turn % 2 else (OPEN, STRONG))
    empty = 0
    most = int(_N["most_exercises"][str(routine.minutes)])
    while length() < target - slack and empty < len(turns) and len(items) < most:
        role = turns[len(items) % len(turns)] if not empty else turns[(len(items) + empty) % len(turns)]
        found = [m for m in pick_from(role) or _anything(role, ok, who, taken(), where, standing_up)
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
    if keeps_getting_worse(routine, day):
        changed = ("keeps", None)
    elif last is not None:
        changed = ("since", None)
    elif worse and who.sore:
        changed = ("worse", None)
    elif now.away:
        changed = ("away", None)
    else:
        new = next((i.pick for i in items if i.pick in now.fresh), None)
        if new:
            changed = ("step", new)
        elif good := next((i.move.id for i in items if i.move.id in routine.liked), None):
            changed = ("liked", good)
    return Today(items=_ordered(items), seconds=length(), changed=changed)


def on_day(routine: Routine, user: UserModel, day: date, catalog: ExerciseCatalog) -> Today:
    """`build`, from what they said that day (nothing yet: where they felt it last)."""
    said = routine.on(day) or RoutineDay(day=day, areas=routine.areas)
    return build(routine, person(routine, user, said.areas), day, catalog, worse=said.worse)


def _anything(role: str, ok, who: Person, taken: set[str], areas: frozenset[str],
              standing_up: bool) -> list[Move]:
    """When what helps their picks has run out: anything gentle in that role, where they
    need it first."""
    if role == OPEN and Limit.bendy in who.limits:
        return []
    found = [m for m in MOVES.values()
            if role in m.roles and PRACTISE not in m.roles and WARM not in m.roles
            and "balance" not in m.moves and ok(m) and m.id not in taken
            and (who.supple or m.pos != "floor") and not m.hard & set(who.sore) and m.level == 1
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
        if i.role == PRACTISE and not _on_floor(i):
            return 5, 2 - there
        if _on_floor(i):
            return (4 if i.move.id != "breathing_pelvic_floor" else 1), i.role == PRACTISE
        return (1, 0) if i.role == WARM else (2, there)

    out = sorted(items, key=rank)
    if any(i.move.id == "breathing_pelvic_floor" for i in out):
        # Lying down once: the breathing opens the routine, the rest of the floor follows it.
        floor = [i for i in out if _on_floor(i)]
        rest = [i for i in out if not _on_floor(i)]
        bed = [i for i in rest if i.move.pos == "bed"]
        out = bed + floor + [i for i in rest if i not in bed]
    return out


# ------------------------------------------------------------------ how it goes


def looser(routine: Routine, day: date) -> tuple[int, int]:
    """How many of the last routines left them looser: (looser, answered), up to seven."""
    said = [d.after for d in routines(routine, day + timedelta(days=1)) if d.after][-7:]
    return sum(a == After.looser for a in said), len(said)
