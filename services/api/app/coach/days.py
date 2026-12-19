"""Life gets in the way (DESIGN.md §9): one picture of the days ahead, and one pass that
fits the plan to it.

Every day is one of four kinds: a normal day, a day off (they can't train), a day with
other equipment (away, at home, a hotel gym) or a short day (less time than usual). The
newest thing the athlete said about a day decides its kind, and only on the days that
message names: a day off said inside a trip takes that day, the rest of the trip stays as
it was. Sports sit on top of any day and add load around it.

The records live on `Plan.events` (`PlannedEvent` ranges). A day record (off, other
equipment, short) never overlaps another one: `make_room` keeps it that way, and every
write goes through `event_service.record`. A sport or a weekly habit is not a day record.

`fit` recomputes every week the said days touch, from this picture, in one pass:

1. each workout on a day with other equipment gets the version for what they'll have,
   each workout on a short day the version that fits their time;
2. around days off and sports, the week's workouts move, get lighter or are dropped
   (the rescheduler's placements, scored and checked), with the first step's versions in;
3. a workout that lands on a day with other equipment or less time gets that day's
   version too.

There is always a working answer: when no way of moving the week passes every plan check,
the workouts on days off are dropped (what they said is a fact) and a workout whose day
version can't pass is dropped rather than left undoable. Nothing in the result talks in
plan-rule terms.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from app import clock, i18n, i18n_content
from app.coach import adaptation, away, events, novelty, rescheduler, safety
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import Plan, PlannedEvent, Prescription, Session, SessionStatus
from app.models.diff import DiffOp, DiffOpType, PlanDiff
from app.models.plan import session_seconds

OFF, OTHER_EQUIPMENT, SHORT = "off", "equipment", "short"


def kind(event: PlannedEvent) -> str | None:
    """The kind of day a record makes (None for a sport or a weekly habit)."""
    if event.series:
        return None
    if event.unavailable:
        return OFF
    if event.equipment is not None:
        return OTHER_EQUIPMENT
    if event.max_minutes:
        return SHORT
    return None


def is_day_record(event: PlannedEvent) -> bool:
    return kind(event) is not None


@dataclass
class Day:
    day: date
    kind: str = ""  # "" normal | off | equipment | short
    record: PlannedEvent | None = None
    sports: list[PlannedEvent] = field(default_factory=list)

    @property
    def equipment(self) -> list[str] | None:
        return self.record.equipment if self.kind == OTHER_EQUIPMENT and self.record else None

    @property
    def minutes(self) -> int | None:
        return self.record.max_minutes if self.kind == SHORT and self.record else None


def day_map(plan: Plan, first: date, last: date) -> dict[date, Day]:
    """Each day from `first` to `last` as the plan's records say (newest record first,
    should two ever overlap)."""
    records = sorted((e for e in plan.events if is_day_record(e)),
                     key=lambda e: e.created_at, reverse=True)
    out: dict[date, Day] = {}
    d = first
    while d <= last:
        rec = next((e for e in records if e.covers(d)), None)
        out[d] = Day(day=d, kind=kind(rec) or "" if rec else "", record=rec,
                     sports=[e for e in plan.events if not is_day_record(e)
                             and not e.unavailable and e.covers(d)])
        d += timedelta(days=1)
    return out


def make_room(plan: Plan, record: PlannedEvent) -> tuple[PlannedEvent, list[PlannedEvent],
                                                         list[PlannedEvent]]:
    """Day by day, the newest word wins: the records `record` replaces (every day record
    overlapping it) and their parts on days it doesn't name, which stay. A generic name
    ("away") takes the older record's telling one ("travel") for the same trip."""
    if not is_day_record(record):
        return record, [], []
    hit = [e for e in plan.events if is_day_record(e) and events.overlaps(e, record)]
    generic = {"away", "event"}
    if record.activity.lower() in generic:
        named = next((e.activity for e in hit if e.activity.lower() not in generic), None)
        if named:
            record = record.model_copy(update={"activity": named})
    kept = [part for e in hit for part in events.outside(e, record)]
    return record, hit, kept


def restore_ops(plan: Plan, records: list[PlannedEvent], today: date) -> list[DiffOp]:
    """Put back the workouts these records changed (other equipment, shorter), where they
    still have the changed version and are still to do."""
    ops: list[DiffOp] = []
    seen: set[str] = set()
    for rec in records:
        for op in away.restore_ops(plan, rec, today=today):
            if op.session_id not in seen:
                seen.add(op.session_id or "")
                ops.append(op)
    return ops


# ------------------------------------------------------------------ one day's version

def fit_minutes(session: Session, minutes: int, catalog: ExerciseCatalog | None = None
                ) -> list[Prescription] | None:
    """The session within `minutes`, as a real shorter workout: the smaller exercises at
    the end come down to two sets, then the last ones go (never fewer than two exercises,
    never the only one of a main movement, so the workout stays balanced), then the rest
    come down a set at a time. None when it already fits."""
    budget = minutes * 60
    if session_seconds(session) <= budget:
        return None
    work = [p.model_copy(deep=True) for p in session.prescriptions]

    def cut() -> bool:
        for floor, pool in ((2, work[1:]), (1, work)):
            for p in reversed(pool):
                if p.sets > floor:
                    p.sets -= 1
                    return True
            droppable = [i for i in range(len(work) - 1, 0, -1) if _spare(work, i, catalog)]
            if floor == 2 and len(work) > 2 and droppable:
                gone = work.pop(droppable[0])
                mates = [q for q in work if gone.superset_group
                         and q.superset_group == gone.superset_group]
                if len(mates) == 1:
                    mates[0].superset_group = None
                return True
        return False

    while session_seconds(session, work) > budget and cut():
        pass
    return stand_for(session.prescriptions, work)


def stand_for(full: list[Prescription], kept: list[Prescription]) -> list[Prescription]:
    """A shorter version of a workout (`kept`, from `full`) that still stands for the full
    one in the weekly checks (`Prescription.stands_for`), so the full workouts coming back
    aren't a jump."""
    by_id = {p.id: p for p in full}
    for k in kept:
        orig = by_id.get(k.id)
        k.stands_for = dict(orig.stands_for) if orig is not None and orig.stands_for \
            else {k.exercise_id: orig.sets if orig is not None else k.sets}
    kept_ids = {k.id for k in kept}
    for p in full:
        if p.id not in kept_ids and kept:
            for ex_id, n in (p.stands_for or {p.exercise_id: p.sets}).items():
                kept[0].stands_for[ex_id] = kept[0].stands_for.get(ex_id, 0) + n
    return kept


def _spare(work: list[Prescription], i: int, catalog: ExerciseCatalog | None) -> bool:
    """Whether the workout keeps every main movement without exercise `i`."""
    if catalog is None:
        return True
    from app.coach import safety

    def pattern(p: Prescription):
        ex = catalog.get(p.exercise_id)
        return ex.movement_pattern if ex else None

    mine = pattern(work[i])
    return mine not in safety.MAIN_PATTERNS or any(
        pattern(q) == mine for j, q in enumerate(work) if j != i)


def _version(session: Session, day: Day, catalog: ExerciseCatalog, ctx: _Ctx
             ) -> list[Prescription] | None:
    if day.kind == OTHER_EQUIPMENT:
        return away.adapt_session(session, catalog, list(day.equipment or [away.BODY_ONLY]),
                                  ctx.user, ctx.inputs, ctx.history,
                                  rationale=_why(day))
    if day.kind == SHORT and day.minutes:
        return fit_minutes(session, day.minutes, catalog)
    return None


def _why(day: Day) -> str:
    if day.kind == OTHER_EQUIPMENT:
        return i18n._("Away, {kit}.", kit=away.kit_words(list(day.equipment or [])))
    if day.kind == SHORT:
        return i18n._("Fits in {minutes} min.", minutes=day.minutes)
    return ""


@dataclass
class _Ctx:
    user: object
    inputs: object
    history: novelty.History


def _context(repo: Repository, catalog: ExerciseCatalog, plan: Plan) -> _Ctx:
    from app.coach.profile import ProfileService

    user = repo.get_user_model(plan.user_id)
    others = [p for p in repo.list_plans(plan.user_id) if p.id != plan.id]
    return _Ctx(user=user, inputs=ProfileService(repo).get_planning_inputs(plan.user_id),
                history=novelty.history_for(others, user, catalog))


def _open(s: Session, today: date) -> bool:
    return s.date >= today and s.status in (SessionStatus.planned, SessionStatus.synced)


def _version_ops(plan: Plan, catalog: ExerciseCatalog, ctx: _Ctx, days: dict[date, Day],
                 today: date, sessions: list[Session],
                 originals: dict[str, dict[str, list[Prescription]]]) -> list[DiffOp]:
    """Step 1 (and 3): each workout on a day with other equipment or less time gets that
    day's version; one whose version can't pass the plan checks is dropped instead (an
    undoable workout is no answer). Records each changed workout's original on its day's
    record (`originals`: record id -> session id -> prescriptions)."""
    ops: list[DiffOp] = []
    for s in sessions:
        day = days.get(s.date)
        if day is None or day.kind not in (OTHER_EQUIPMENT, SHORT) or not _open(s, today):
            continue
        new = _version(s, day, catalog, ctx)
        if new is None:
            continue
        op = DiffOp(op=DiffOpType.set_exercises, session_id=s.id, new_prescriptions=new,
                    rationale=_why(day))
        trial = adaptation.validate_and_apply(plan, PlanDiff(ops=[*ops, op]), catalog,
                                              today=today)
        if not trial.applied and not trial.conflict:
            # Fewer sets on a short day, or other lifts away, follow from what they said:
            # a lower week than the plan's usual ramp is no reason to keep an undoable
            # workout. Only a change that loses a workout stays refused.
            issues = set(safety.validate_plan(
                adaptation.apply_diff(plan, PlanDiff(ops=[*ops, op]), catalog), catalog,
                today=today))
            trial = adaptation.validate_and_apply(plan, PlanDiff(ops=[*ops, op]), catalog,
                                                  today=today, accepted=issues)
        if not trial.applied:
            op = DiffOp(op=DiffOpType.set_session_status, session_id=s.id,
                        new_status="skipped", rationale=_why(day))
        elif day.record is not None:
            originals.setdefault(day.record.id, {}).setdefault(
                s.id, [p.model_copy(deep=True) for p in s.prescriptions])
        ops.append(op)
    return ops


# ------------------------------------------------------------------ the pass

@dataclass
class Fitted:
    reschedule: rescheduler.Reschedule
    # record id -> session id -> the workout before its day's version (kept on the record,
    # so taking the record off puts it back).
    originals: dict[str, dict[str, list[Prescription]]] = field(default_factory=dict)


def weeks_of(event: PlannedEvent) -> tuple[date, date]:
    """The Monday-to-Sunday weeks a record or sport touches (a sport reaches a day each
    side)."""
    reach = timedelta(days=0 if is_day_record(event) else 1)
    first = events.ad_hoc.monday(event.date - reach)
    last = events.ad_hoc.monday(max(event.end_date or event.date, event.date) + reach)
    return first, last + timedelta(days=6)


def fit(repo: Repository, catalog: ExerciseCatalog, plan: Plan, focus: PlannedEvent, *,
        also: list[PlannedEvent] | None = None, today: date | None = None) -> Fitted:
    """The ways to fit every week `focus` touches to the days as they now stand, best
    first, each one applicable as it is on `plan` (see the module doc). `focus` is the
    record or sport just said; the pass covers its weeks whole, whatever was said before,
    and the weeks of `also` (the older records' days that still stand)."""
    today = today or clock.today()
    spans = [weeks_of(e) for e in [focus, *(also or [])]]
    first, last = min(a for a, _ in spans), max(b for _, b in spans)
    days = day_map(plan, first - timedelta(days=1), last + timedelta(days=1))
    ctx = _context(repo, catalog, plan)
    originals: dict[str, dict[str, list[Prescription]]] = {}
    in_range = [s for s in plan.all_sessions() if first <= s.date <= last]

    base = _version_ops(plan, catalog, ctx, days, today, in_range, originals)
    after = adaptation.apply_diff(plan, PlanDiff(ops=base), catalog) if base else plan

    # Step 2: around days off and sports, the rescheduler's placements on the week as it
    # stands after step 1 (it reads every day off and sport in each week it looks at).
    anchor = focus if (focus.unavailable or not is_day_record(focus)) else next(
        (e for e in after.events if (e.unavailable or not is_day_record(e))
         and not e.series and e.date <= last and (e.end_date or e.date) >= first), None)
    out = rescheduler.Reschedule(event=focus)
    if anchor is not None:
        moved = rescheduler.options(after, anchor, catalog, today=today)
        out.note, out.fits, out.rationale = moved.note, moved.fits, moved.rationale
        tried = [_with(base, o, plan, after, catalog, ctx, days, today, originals)
                 for o in moved.options]
        out.options = [o for o in tried if o is not None]
    if not out.options and base:
        allowed = set(safety.validate_plan(adaptation.apply_diff(plan, PlanDiff(ops=base),
                                                                 catalog), catalog, today=today))
        result = adaptation.validate_and_apply(plan, PlanDiff(ops=base), catalog, today=today,
                                               accepted=allowed)
        # A day off with no workout on it changes nothing itself; the ops only keep the
        # other days as they were (they were put back above and refitted): "your week
        # works as it is", not "workouts with dumbbells".
        idle = focus.unavailable and not any(
            focus.covers(s.date) and s.status == SessionStatus.planned
            for s in plan.all_sessions())
        out.options = [rescheduler.Option(
            kind="keep" if idle else focus_kind(focus),
            label=_label({}, None) if idle else _label(days, focus), ops=base,
            recommended=True,
            summary=_days_summary(plan, base),
            accepted=sorted(allowed),
            changes=rescheduler.changed_workouts(result.plan, base) if result.applied else [],
            score=_score(plan, base))]
        out.fits = False
    if out.options:
        out.options[0].recommended = True
        for o in out.options[1:]:
            o.recommended = False
        out.note = out.rationale = _note(focus)
    elif not out.note or is_day_record(focus):
        out.fits = True
        # A day record's own name ("indisponible", "away, can't train") reads badly in a
        # sentence: say what holds instead.
        out.note = (i18n._("No workouts on those days, so your week stays as it is.")
                    if is_day_record(focus) and focus.end_date and focus.end_date > focus.date
                    else i18n._("No workout that day, so your week stays as it is.")
                    if is_day_record(focus)
                    else i18n._("Nothing in your week needs to change for {event}.",
                                event=events.in_sentence(focus)))
    return Fitted(reschedule=out, originals=originals)


def _with(base: list[DiffOp], option: rescheduler.Option, plan: Plan, after: Plan,
          catalog: ExerciseCatalog, ctx: _Ctx, days: dict[date, Day], today: date,
          originals: dict) -> rescheduler.Option | None:
    """One way of moving the week, with step 1's versions in front and step 3 after: a
    workout it moves onto a day with other equipment or less time gets that day's
    version. None when the whole doesn't apply."""
    ops = [*base, *option.ops]
    moved = adaptation.apply_diff(after, PlanDiff(ops=option.ops), catalog) if option.ops \
        else after
    landed = [s for s in moved.all_sessions()
              if s.id in {op.session_id for op in option.ops if op.op == DiffOpType.move_session}]
    ops += _version_ops(moved, catalog, ctx, days, today, landed, originals)
    # The day versions were checked on their own (step 1); the whole is checked for what
    # the moves add on top.
    allowed = set(safety.validate_plan(adaptation.apply_diff(plan, PlanDiff(ops=base), catalog),
                                       catalog, today=today)) if base else set()
    result = adaptation.validate_and_apply(plan, PlanDiff(ops=ops), catalog, today=today,
                                           accepted=allowed)
    if not result.applied:
        return None
    label = option.label if not base else (
        f"{option.label}; {_lower(_label(days, None))}" if option.kind != "keep"
        else _label(days, None))
    return option.model_copy(update={
        "ops": ops, "label": label,
        "summary": option.summary or _days_summary(plan, ops), "accepted": sorted({*option.accepted, *allowed}),
        "changes": rescheduler.changed_workouts(result.plan, ops)})


def _note(focus: PlannedEvent) -> str:
    """What the card says under the days: what their workouts become."""
    if kind(focus) == OTHER_EQUIPMENT:
        return i18n._("Your workouts in those days now work {kit}. The usual ones are back "
                      "after.", kit=away.kit_words(list(focus.equipment or [])))
    return events.shown(focus)


def _days_summary(plan: Plan, ops: list[DiffOp]) -> list[str]:
    """One line per workout a day's version changes: "Monday: Push-ups, Lunges, Plank"."""
    by_id = {s.id: s for s in plan.all_sessions()}
    out: list[str] = []
    for op in ops:
        s = by_id.get(op.session_id)
        if s is None or op.op != DiffOpType.set_exercises or not op.new_prescriptions:
            continue
        names = ", ".join(i18n_content.exercise_name(p.exercise_id, p.display_name)
                          for p in op.new_prescriptions[:3])
        out.append(i18n._("{day}: {names}", day=i18n.day_name(s.date), names=names))
    return out


def focus_kind(focus: PlannedEvent) -> str:
    k = kind(focus)
    return {OTHER_EQUIPMENT: "away", SHORT: "short"}.get(k or "", "ease")


def _label(days: dict[date, Day], focus: PlannedEvent | None) -> str:
    """What step 1 does, in plain words: "Workouts with dumbbells", "Workouts in 30 min",
    or both."""
    kits = sorted({away.kit_words(list(d.equipment or [])) for d in days.values()
                   if d.kind == OTHER_EQUIPMENT})
    mins = sorted({d.minutes for d in days.values() if d.kind == SHORT and d.minutes})
    parts = [i18n._("Workouts {kit}", kit=k) for k in kits]
    parts += [i18n._("Workouts in {minutes} min", minutes=m) for m in mins]
    return "; ".join(parts) or i18n._("Your week as it is")


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:]


def _score(plan: Plan, ops: list[DiffOp]) -> rescheduler.OptionScore:
    by_id = {s.id: s for s in plan.all_sessions()}
    planned = sum(p.sets for op in ops for p in (by_id[op.session_id].prescriptions
                                                 if op.session_id in by_id else []))
    kept = sum(p.sets for op in ops for p in op.new_prescriptions or [])
    skipped = sum(1 for op in ops if op.op == DiffOpType.set_session_status)
    return rescheduler.OptionScore(
        total=1.0, volume_kept=(kept / planned) if planned else 1.0, sets_kept=kept,
        sets_planned=planned, close_sets=0.0, same_day=0, moved=0, days_shifted=0,
        skipped=skipped, eased=0)


def save_originals(plan: Plan, originals: dict[str, dict[str, list[Prescription]]]) -> bool:
    """Keep on each record the workouts its days changed (the first copy wins)."""
    changed = False
    for e in plan.events:
        for sid, prescs in originals.get(e.id, {}).items():
            if sid not in e.originals:
                e.originals[sid] = prescs
                changed = True
    return changed


__all__ = ["OFF", "OTHER_EQUIPMENT", "SHORT", "Day", "Fitted", "day_map", "fit", "fit_minutes",
           "is_day_record", "kind", "make_room", "restore_ops", "save_originals", "weeks_of"]
