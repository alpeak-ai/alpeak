"""A change that fails the plan's checks becomes a version that works.

The athlete comes with a problem ("move today's workout to tomorrow"); the plan's checks
(app/coach/safety.py) may refuse the change as asked: tomorrow would train the same muscles
as the day after, two days in a row. The athlete must never get the check's words back;
they get a solution. Before a refused change reaches them, `find` looks for the closest
version that passes, in this order:

1. **also move other workouts** (a moved or added workout keeps the day asked for): the
   open workouts of the weeks around it may go to other free days of their own week, fewest
   moves first, then the shortest shifts. The week's work stays where the block put it;
   only when no placement inside the weeks works may a workout on a week's last day go one
   day on, to the next week's free Monday (a move on a Friday to Saturday, with a Sunday
   workout training the same muscles, has no other room). Weekly limits are checked on the
   result like any change;
2. **another day**: the moved workout goes to the nearest day that works, the day asked
   for excepted (the athlete asked to leave the old day, so it is not offered back);
3. **fewer sets**: an added exercise or extra sets over a weekly or per-workout limit keep
   the change with fewer sets, never below `adaptation.MIN_SETS`.

Every candidate goes through `adaptation.validate_and_apply`, the single verdict, so a fix
is exactly as safe as any other change. `why` says what the checks found in plain words
and in the reader's language, for the fix's sentence and for the rare change nothing fixes.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date, timedelta

from app import i18n, i18n_content
from app.coach import ad_hoc, adaptation
from app.data.exercise_db import ExerciseCatalog
from app.models import Plan, Session, SessionStatus
from app.models.diff import DiffOp, DiffOpType, PlanDiff

#: Open workouts per week that may move to make room (the ones closest to the asked day).
MAX_MOVABLE = 4
#: Other workouts one fix may move: more than that is a new week, not the asked change.
MAX_OTHER_MOVES = 2
#: Candidates validated before giving up (each is a plan copy and a full check).
MAX_TRIES = 400
#: How far from the asked day another day may be.
MAX_DAYS_AWAY = 6


@dataclass
class Fix:
    """A version of a refused change that passes the checks."""

    diff: PlanDiff
    result: adaptation.DiffResult
    kind: str  # "moved_others" | "other_day" | "fewer_sets"
    words: str  # the athlete's sentence: what is different from the ask, and why
    note: str  # the same for the coach model, in English
    moved: list[tuple[date, date]] = field(default_factory=list)  # other workouts: from, to


# ------------------------------------------------------------------ plain words

def _muscles(issues: list, kind: str | tuple[str, ...]) -> list[str]:
    kinds = (kind,) if isinstance(kind, str) else kind
    found = [i.muscle for i in issues if getattr(i, "kind", None) in kinds and i.muscle]
    return [i18n_content.muscle_name(m) for m in dict.fromkeys(found)]


#: More muscles than this and the sentence says "the same muscles" without the list (a
#: full-body workout trains nearly all of them).
MAX_NAMED = 3


def sentence(text: str) -> str:
    """A sentence ending on a short date ("… sam. 5 déc.") keeps one full stop."""
    return text[:-1] if text.endswith("..") else text


def reasons(issues: list) -> list[str]:
    """What the checks found, each as what the change "would mean": "training the same
    muscles two days in a row (chest and lats)". Only what the athlete can picture: no
    numbers, limits, dates or ids. Empty when no issue says what it is about."""
    out: list[str] = []
    if names := _muscles(issues, "recovery"):
        out.append(i18n._("training the same muscles two days in a row ({muscles})",
                          muscles=i18n.join_and(names)) if len(names) <= MAX_NAMED else
                   i18n._("training the same muscles two days in a row"))
    if names := _muscles(issues, "weekly"):
        out.append(i18n._("more work in one week for your {muscles} than they can recover from",
                          muscles=i18n.join_and(names)))
    if names := _muscles(issues, "jump"):
        out.append(i18n._("adding work for your {muscles} faster than is safe from one week "
                          "to the next", muscles=i18n.join_and(names)))
    exercises = {i.exercise: i.name for i in issues if getattr(i, "kind", None) == "session_sets"}
    if exercises:
        out.append(i18n._("too many sets of {exercise} in one workout",
                          exercise=i18n.join_and([i18n_content.exercise_name(e, n)
                                                  for e, n in exercises.items()])))
    if any(getattr(i, "kind", None) == "pattern_gap" for i in issues):
        out.append(i18n._("a workout with two exercises for one movement and none for another"))
    if any(getattr(i, "kind", None) == "empty" for i in issues):
        out.append(i18n._("leaving a workout with no exercises"))
    return out


def why(issues: list) -> str:
    """One plain clause for "it would mean …", in the reader's language."""
    return i18n.join_and(reasons(issues)) or i18n._("asking more of your body than is safe this week")


def blocked_words(issues: list) -> str:
    """The athlete's sentence for a change nothing fixes."""
    return i18n._("I can't make that change as it is: it would mean {why}.", why=why(issues))


def _day(d: date) -> str:
    from app.coach.session_edit import day_label

    return day_label(d)


def _move_rationale(s: Session, new_day: date) -> str:
    return i18n._("Move {focus} from {day} to {new_day}", focus=i18n_content.focus_name(s.focus),
                  day=_day(s.date), new_day=_day(new_day))


# ------------------------------------------------------------------ the search

def find(plan: Plan, diff: PlanDiff, refused: adaptation.DiffResult,
         catalog: ExerciseCatalog, *, today: date) -> Fix | None:
    """The closest version of a refused `diff` that passes the checks, or None."""
    if not diff.ops or refused.applied or refused.conflict:
        return None
    issues = list(refused.new_issues or [])
    moves = [op for op in diff.ops if op.op == DiffOpType.move_session and op.new_date]
    adds = [op for op in diff.ops if op.op == DiffOpType.add_session and op.new_session]
    if moves or adds:
        fix = _also_move_others(plan, diff, catalog, today, issues)
        if fix is None and len(moves) == 1 and not adds:
            fix = _another_day(plan, diff, moves[0], catalog, today, issues)
        if fix is not None:
            return fix
    return _fewer_sets(plan, diff, catalog, issues, today)


def _valid(plan: Plan, diff: PlanDiff, catalog: ExerciseCatalog, today: date
           ) -> adaptation.DiffResult | None:
    result = adaptation.validate_and_apply(plan, diff, catalog, today=today)
    return result if result.applied else None


def _with(diff: PlanDiff, ops: list[DiffOp]) -> PlanDiff:
    return diff.model_copy(update={"ops": ops})


@dataclass
class _Week:
    slots: list[Session]  # open workouts that may move
    days: list[date]  # free days they may go to (their own day included)
    spill: date | None = None  # the next week's Monday, free, for the week's last-day workout


def _weeks(applied: Plan, pinned: set[str], targets: list[date], today: date,
           away: set[date]) -> list[_Week]:
    """The weeks around the asked days, with the workouts that may make room."""
    mondays = sorted({ad_hoc.monday(t + timedelta(days=k)) for t in targets for k in (-1, 0, 1)})
    out: list[_Week] = []
    for monday in mondays:
        sunday = monday + timedelta(days=6)
        sessions = [s for s in applied.all_sessions()
                    if monday <= s.date <= sunday and s.status != SessionStatus.skipped]
        open_ = [s for s in sessions if s.id not in pinned and s.date >= today
                 and s.status in (SessionStatus.planned, SessionStatus.synced)]
        open_ = sorted(open_, key=lambda s: min(abs((s.date - t).days) for t in targets))
        open_ = open_[:MAX_MOVABLE]
        held = {s.date for s in sessions if s not in open_}
        days = [monday + timedelta(days=i) for i in range(7)]
        days = [d for d in days if d >= today and d not in held and d not in away]
        if open_:
            out.append(_Week(slots=open_, days=days, spill=_spill(applied, sunday, away)))
    return out


def _spill(applied: Plan, sunday: date, away: set[date]) -> date | None:
    """The day after the week, when the plan has a week there and that day is free."""
    nxt = sunday + timedelta(days=1)
    if nxt in away or nxt not in ad_hoc._weeks_by_monday(applied):
        return None
    if any(s.date == nxt and s.status != SessionStatus.skipped for s in applied.all_sessions()):
        return None
    return nxt


def _placements(week: _Week) -> list[tuple[int, int, int, tuple[date, ...]]]:
    """Every way to put the week's open workouts on its free days, as (out of the week,
    moved, days shifted, placement), inside the week first, then fewest moves. At most
    `MAX_OTHER_MOVES` workouts move; only a workout on the week's last day may take the
    next week's free Monday."""
    out = []
    for placement in itertools.product([*week.days, *filter(None, [week.spill])],
                                       repeat=len(week.slots)):
        if len(set(placement)) != len(placement):
            continue
        if any(d == week.spill and s.date != d - timedelta(days=1)
               for s, d in zip(week.slots, placement, strict=True)):
            continue
        shifts = [abs((d - s.date).days) for s, d in zip(week.slots, placement, strict=True)]
        moved = sum(1 for x in shifts if x)
        if moved <= MAX_OTHER_MOVES:
            out.append((int(week.spill in placement), moved, sum(shifts), placement))
    out.sort(key=lambda c: (c[0], c[1], c[2], tuple(d.toordinal() for d in c[3])))
    return out


def _make_room(plan: Plan, diff: PlanDiff, catalog: ExerciseCatalog, today: date,
               tries: int = MAX_TRIES,
               ) -> tuple[PlanDiff, adaptation.DiffResult, list[tuple[date, date]]] | None:
    """`diff` with the fewest other workouts of the weeks around its days moved, the
    least, so that it passes: (the diff, its verdict, the other workouts' from/to days)."""
    applied = adaptation.apply_diff(plan, diff, catalog)
    pinned = {op.session_id for op in diff.ops if op.op == DiffOpType.move_session}
    pinned |= {op.new_session.id for op in diff.ops
               if op.op == DiffOpType.add_session and op.new_session}
    targets = [op.new_date for op in diff.ops
               if op.op in (DiffOpType.move_session, DiffOpType.add_session) and op.new_date]
    if not targets:
        return None
    # Days off, and the days the athlete asked to leave: nothing else moves onto those.
    away = {d for e in plan.events if e.unavailable for d in e.days()}
    away |= {s.date for s in plan.all_sessions() if s.id in pinned}
    weeks = _weeks(applied, pinned, targets, today, away)
    if not weeks:
        return None
    per_week = [_placements(w) for w in weeks]
    combos = []
    for choice in itertools.product(*per_week):
        moved = sum(c[1] for c in choice)
        days = [d for c in choice for d in c[3]]
        if len(set(days)) != len(days):
            continue  # a spilled workout and the next week's own on the same Monday
        if 0 < moved <= MAX_OTHER_MOVES:
            combos.append((sum(c[0] for c in choice), moved, sum(c[2] for c in choice), choice))
    combos.sort(key=lambda c: (c[0], c[1], c[2]))
    for *_, choice in combos[:tries]:
        extra: list[DiffOp] = []
        moved_days: list[tuple[date, date]] = []
        for week, (*_, placement) in zip(weeks, choice, strict=True):
            for s, d in zip(week.slots, placement, strict=True):
                if d != s.date:
                    extra.append(DiffOp(op=DiffOpType.move_session, session_id=s.id,
                                        new_date=d, rationale=_move_rationale(s, d)))
                    moved_days.append((s.date, d))
        candidate = _with(diff, [*diff.ops, *extra])
        if (result := _valid(plan, candidate, catalog, today)) is not None:
            return candidate, result, moved_days
    return None


def _others(moved_days: list[tuple[date, date]]) -> str:
    return i18n.join_and([i18n._("the {day} workout to {new_day}", day=_day(a), new_day=_day(b))
                          for a, b in moved_days])


def _others_note(moved_days: list[tuple[date, date]]) -> str:
    return ", ".join(f"the {a} session to {b}" for a, b in moved_days)


def _also_move_others(plan: Plan, diff: PlanDiff, catalog: ExerciseCatalog, today: date,
                      issues: list) -> Fix | None:
    """Keep the asked days; move the fewest other workouts of those weeks, the least."""
    found = _make_room(plan, diff, catalog, today)
    if found is None:
        return None
    candidate, result, moved_days = found
    asked = next(op.new_date for op in diff.ops if op.new_date)
    words = sentence(i18n._(
        "Moving it to {day} alone would mean {why}, so I've also moved {moves}.",
        day=_day(asked), why=why(issues), moves=_others(moved_days)))
    note = ("The change as asked failed the plan checks; this card keeps the athlete's day "
            f"and also moves {_others_note(moved_days)}.")
    return Fix(diff=candidate, result=result, kind="moved_others", words=words, note=note,
               moved=moved_days)


def _another_day(plan: Plan, diff: PlanDiff, move: DiffOp, catalog: ExerciseCatalog,
                 today: date, issues: list) -> Fix | None:
    """The moved workout on the nearest other day that works (later first on a tie); if
    no day works as the week stands, the nearest day that works with the fewest other
    workouts moved too."""
    session = next((s for s in plan.all_sessions() if s.id == move.session_id), None)
    asked = move.new_date
    if session is None or asked is None:
        return None
    away = {d for e in plan.events if e.unavailable for d in e.days()}
    days = [asked + timedelta(days=k) for k in range(-MAX_DAYS_AWAY, MAX_DAYS_AWAY + 1)]
    days = [d for d in days if d >= today and d not in (asked, session.date) and d not in away]
    days.sort(key=lambda d: (abs((d - asked).days), d < asked))
    free: list[tuple[date, PlanDiff]] = []
    for d in days:
        if ad_hoc.session_on(plan, d, exclude=session.id) is not None:
            continue
        try:
            ad_hoc.check_placeable(plan, d)
        except ad_hoc.AdHocError:
            continue
        op = move.model_copy(update={"new_date": d, "rationale": _move_rationale(session, d)})
        free.append((d, _with(diff, [op if o is move else o for o in diff.ops])))
    for d, candidate in free:
        if (result := _valid(plan, candidate, catalog, today)) is None:
            continue
        words = sentence(i18n._(
            "Moving it to {day} would mean {why}, so I've put it on {new_day} instead.",
            day=_day(asked), why=why(issues), new_day=_day(d)))
        note = (f"The change as asked failed the plan checks; this card moves the session to "
                f"{d} instead of {asked}.")
        return Fix(diff=candidate, result=result, kind="other_day", words=words, note=note)
    per_day = max(1, MAX_TRIES // max(1, len(free)))
    for d, candidate in free:
        found = _make_room(plan, candidate, catalog, today, tries=per_day)
        if found is None:
            continue
        fixed, result, moved_days = found
        words = sentence(i18n._(
            "Moving it to {day} would mean {why}, so I've put it on {new_day} and also moved "
            "{moves}.", day=_day(asked), why=why(issues), new_day=_day(d),
            moves=_others(moved_days)))
        note = (f"The change as asked failed the plan checks; this card moves the session to "
                f"{d} instead of {asked} and also moves {_others_note(moved_days)}.")
        return Fix(diff=fixed, result=result, kind="other_day", words=words, note=note,
                   moved=moved_days)
    return None


#: More exercises trimmed than this and the sentence names none: the card lists them.
MAX_NAMED_TRIMS = 3


def _fewer_sets(plan: Plan, diff: PlanDiff, catalog: ExerciseCatalog,
                issues: list, today: date) -> Fix | None:
    """The same change with fewer sets on what it adds, one set at a time, the biggest
    first, never below `adaptation.MIN_SETS` (nor below what the workout had)."""
    if not any(getattr(i, "kind", None) in ("weekly", "jump", "session_sets") for i in issues):
        return None
    ops = [op.model_copy(deep=True) for op in diff.ops]
    before = {p.id: p.sets for s in plan.all_sessions() for p in s.prescriptions}
    trimmed: dict[str, tuple[str, int]] = {}  # prescription id -> (exercise, sets now)
    for _ in range(MAX_TRIES):
        # What may lose a set: set_exercises rows above what they had (or MIN_SETS for new
        # rows), and positive adjust_sets deltas above one.
        best = None
        for op in ops:
            if op.op == DiffOpType.set_exercises and op.new_prescriptions:
                for p in op.new_prescriptions:
                    floor = max(adaptation.MIN_SETS, before.get(p.id, 0))
                    if p.sets > floor and (best is None or p.sets > best[0]):
                        best = (p.sets, op, p)
            elif (op.op == DiffOpType.adjust_sets and (delta := op.sets_delta or 0) > 1
                  and (best is None or delta > best[0])):
                best = (delta, op, None)
        if best is None:
            return None
        _, op, p = best
        if p is not None:
            p.sets -= 1
            trimmed[p.id] = (i18n_content.exercise_name(p.exercise_id, p.display_name), p.sets)
        else:
            op.sets_delta -= 1
        candidate = _with(diff, ops)
        result = _valid(plan, candidate, catalog, today)
        if result is None:
            continue
        # One line per exercise, and none when the card lists many (live 2026-11-30: a
        # change to 12 workouts listed "Barbell Bench Press: 3 sets" over and over).
        named = list(dict.fromkeys(trimmed.values()))
        if len(named) > MAX_NAMED_TRIMS:
            named = []
        changes = i18n.join_and([i18n.ngettext("{exercise}: {count} set", "{exercise}: {count} sets",
                                               n, exercise=name, count=n)
                                 for name, n in named])
        words = (i18n._("The full version would mean {why}, so I've used fewer sets: {changes}.",
                        why=why(issues), changes=changes) if changes else
                 i18n._("The full version would mean {why}, so I've used fewer sets.",
                        why=why(issues)))
        note = "The change as asked failed the plan checks; this card is the same change with fewer sets."
        return Fix(diff=candidate, result=result, kind="fewer_sets", words=words, note=note)
    return None
