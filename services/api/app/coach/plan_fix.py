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
   the change with fewer sets in the weeks over it: down to `adaptation.MIN_SETS` each, then
   in fewer of the week's workouts. Later weeks build on that, so "more triceps from next
   week" grows from week to week instead of being refused.

Every candidate goes through `adaptation.validate_and_apply`, the single verdict, so a fix
is exactly as safe as any other change. `why` says what the checks found in plain words
and in the reader's language, for the fix's sentence and for the rare change nothing fixes.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date, timedelta

from app import i18n, i18n_content
from app.coach import ad_hoc, adaptation, safety
from app.data.exercise_db import ExerciseCatalog
from app.models import Plan, Prescription, Session, SessionStatus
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
        out.append(i18n._("a big jump in work for your {muscles} from one week to the next",
                          muscles=i18n.join_and(names)))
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
    """The same change with fewer sets of what is over a limit, one set at a time, the
    biggest first, never below `adaptation.MIN_SETS` (nor below what the workout had); then
    in fewer workouts, the week's last first."""
    if not any(getattr(i, "kind", None) in _TOO_MANY for i in issues):
        return None
    over = issues
    ops = [op.model_copy(deep=True) for op in diff.ops]
    trimmed: dict[str, tuple[str, int]] = {}  # prescription id -> (exercise, sets now)
    left_out = False
    for _ in range(MAX_TRIES):
        issue = next((i for i in over if getattr(i, "kind", None) in _TOO_MANY), None)
        if issue is None:
            return None  # only something fewer sets don't help is left
        extras = _extras(plan, ops, issue, catalog)
        big = max((e for e in extras if e.sets > e.floor), key=lambda e: e.sets - e.floor,
                  default=None)
        if big is not None:
            if big.row is not None:
                big.row.sets -= 1
                trimmed[big.row.id] = (i18n_content.exercise_name(
                    big.row.exercise_id, big.row.display_name), big.row.sets)
                _reword(big.op, big.session)
            else:
                big.op.sets_delta = (big.op.sets_delta or 0) - 1
        else:
            new = max((e for e in extras if e.new), key=lambda e: e.session.date, default=None)
            if new is None:
                return None
            _leave_out(plan, ops, new, catalog)
            left_out = True
            if not ops:
                return None
        candidate = _with(diff, ops)
        result = adaptation.validate_and_apply(plan, candidate, catalog, today=today)
        if not result.applied:
            over = list(result.new_issues or [])
            continue
        # One line per exercise, and none when the card lists many (live 2026-11-30: a
        # change to 12 workouts listed "Barbell Bench Press: 3 sets" over and over) or when
        # an exercise's sets differ between workouts.
        named = list(dict.fromkeys(trimmed.values()))
        if left_out or len(named) > MAX_NAMED_TRIMS or len({n for n, _ in named}) < len(named):
            named = []
        changes = i18n.join_and([i18n.ngettext("{exercise}: {count} set", "{exercise}: {count} sets",
                                               n, exercise=name, count=n)
                                 for name, n in named])
        words = (i18n._("The full version would mean {why}, so I've used fewer sets: {changes}.",
                        why=why(issues), changes=changes) if changes else
                 i18n._("The full version would mean {why}, so I've used fewer sets.",
                        why=why(issues)))
        # A step too big for one week, spread over the next ones: how it's built, not a
        # "full version" nobody asked for.
        words = _builds_up(result.plan, issues, catalog) or words
        note = ("The change as asked failed the plan checks; this card is the same change with "
                "fewer sets" + (", in fewer of the workouts" if left_out else "") + ".")
        return Fix(diff=candidate, result=result, kind="fewer_sets", words=words, note=note)
    return None


def _builds_up(plan: Plan, issues: list, catalog: ExerciseCatalog) -> str | None:
    """How the sets grow, when the muscles that went up too fast get more in a week after
    the first one; None when they don't."""
    if any(getattr(i, "kind", None) != "jump" for i in issues):
        return None
    volume = safety.weekly_volume(plan, catalog)
    first = min(i.week for i in issues)
    grows = {m: (volume[first].get(m, 0), max(c.get(m, 0) for w, c in volume.items() if w >= first))
             for m in {i.muscle for i in issues}}
    if any(most <= start for start, most in grows.values()):
        return None
    names = i18n.join_and(_muscles(issues, "jump"))
    if len(grows) == 1:
        (start, most), = grows.values()
        return i18n._("I'm easing your {muscles} in: {start} sets the first week, then up to {most} a week.",
                      muscles=names, start=start, most=most)
    return i18n._("I'm starting your {muscles} light the first week, then building up.",
                  muscles=names)


#: The checks that fewer sets answer.
_TOO_MANY = ("weekly", "jump", "session_sets")


@dataclass
class _Extra:
    """Sets a change adds to what one check found too many of."""

    op: DiffOp
    session: Session  # as it is in the plan
    sets: int  # now, and the fewest it can go to while the exercise stays
    floor: int
    new: bool  # the exercise wasn't there before: it can be left out
    row: Prescription | None = None  # its row in a rewritten workout


def _extras(plan: Plan, ops: list[DiffOp], issue: safety.Issue, catalog: ExerciseCatalog
            ) -> list[_Extra]:
    """What the change adds to the muscle and week, or the exercise and day, of `issue`."""
    def counts(p: Prescription) -> bool:
        if issue.exercise:
            return p.exercise_id == issue.exercise
        return issue.muscle in safety._muscles_for(p, catalog)

    home = {s.id: (w.index if s.counts_in_week is None else s.counts_in_week, s)
            for b in plan.blocks for w in b.weeks for s in w.sessions}
    out: list[_Extra] = []
    for op in ops:
        week, session = home.get(op.session_id or "", (None, None))
        if session is None or (issue.week is not None and week != issue.week) or (
                issue.exercise and session.date not in issue.days):
            continue
        before = {p.id: p for p in session.prescriptions}
        if op.op == DiffOpType.set_exercises:
            for p in op.new_prescriptions or []:
                was = before.get(p.id)
                had = was.sets if was is not None and counts(was) else 0
                if counts(p) and p.sets > had:
                    out.append(_Extra(op, session, p.sets, max(adaptation.MIN_SETS, had),
                                      new=not had, row=p))
        elif (was := before.get(op.prescription_id or "")) is None:
            continue
        elif op.op == DiffOpType.adjust_sets and (op.sets_delta or 0) > 0 and counts(was):
            out.append(_Extra(op, session, op.sets_delta or 0, 1, new=True))
        elif op.op == DiffOpType.swap_exercise and not counts(was) and counts(
                was.model_copy(update={"exercise_id": op.new_exercise_id or was.exercise_id})):
            out.append(_Extra(op, session, was.sets, was.sets, new=True))
    return out


def _leave_out(plan: Plan, ops: list[DiffOp], extra: _Extra, catalog: ExerciseCatalog) -> None:
    """Take one added exercise out of the change; a workout with nothing else changed, or
    where it took another exercise's place, stays as it is in the plan."""
    from app.coach import session_edit

    op, session = extra.op, extra.session
    rows = [p for p in op.new_prescriptions or [] if p is not extra.row]
    if extra.row is not None and len(rows) >= len(session.prescriptions):
        session_edit.fix_supersets(rows)
        goal = next(b.goal for b in plan.blocks for w in b.weeks if session in w.sessions)
        op.new_prescriptions = session_edit.with_rests(session, rows, catalog, goal).prescriptions
        if _reword(op, session):
            return
    ops[:] = [o for o in ops if o is not op]


def _reword(op: DiffOp, session: Session) -> bool:
    """A rewritten workout's line says what it holds now; False when nothing changes."""
    from app.coach import session_edit

    change = session_edit.summarize_change(session.prescriptions, op.new_prescriptions or [])
    op.rationale = f"{_day(session.date)}: {change}"
    return change != session_edit.NO_CHANGE
