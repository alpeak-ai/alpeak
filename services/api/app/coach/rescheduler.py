"""The deterministic rescheduler: 2-3 ways to fit the plan around a planned event, scored
and ranked, recommended option first (DESIGN.md §9 planned events).

Given the plan and an event (bouldering Wednesday, travel Friday to Sunday), it looks at the
open sessions of each week the event touches and tries every way to place them on the free
days of their own week (a session never changes week, so weekly volume stays where the
block put it), or to skip one, or to keep a day and ease the lifts that load the event's
muscles. Each candidate is scored on three things, the rule book's weights
(`events.option_score.v2`):

* **volume kept**: the share of the week's planned sets still done;
* **recovery spacing**: sets for the event's muscles less than 48 h from it
  (`events.spacing.v1`, weighted by how hard the event is; a hard event on a lifting day
  costs a little too);
* **change**: how many sessions move, and how far.

A week has at most 6 sessions and 7 days, so trying every placement is exact and instant;
no solver is needed. Every option is checked by the safety validator on a copy of the plan
(back-to-back muscles, weekly ceilings) before it is offered, and comes out as a plain
`PlanDiff` the existing apply path commits (`POST /plans/{id}/adapt/apply`).

A week that already works around the event gets no options: the card says why (no workout
within 48 h trains the muscles it loads).
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from pydantic import Field

from app import clock, i18n, i18n_content
from app.coach import ad_hoc, adaptation, events, safety
from app.data.exercise_db import ExerciseCatalog
from app.models import EventIntensity, Plan, PlannedEvent, Session, SessionStatus
from app.models.common import Base
from app.models.diff import DiffOp, DiffOpType, LoopType, PlanDiff
from app.rulebook import get as rulebook

BOOK = rulebook()
_SPACING = BOOK.rule("events.spacing.v1")
_SCORE = BOOK.rule("events.option_score.v2")
#: Most sessions per week tried in every placement; beyond it only sessions near the event
#: may move (the others keep their day).
MAX_MOVABLE = 4
_INTENSITY = {EventIntensity.easy: "easy", EventIntensity.moderate: "moderate",
              EventIntensity.hard: "hard"}


class OptionScore(Base):
    total: float
    volume_kept: float  # 0..1, share of the week's planned sets still done
    sets_kept: int
    sets_planned: int
    close_sets: float  # sets for the event's muscles < 48 h from it (intensity-weighted)
    same_day: int  # lifting sessions on a hard event's day
    moved: int
    days_shifted: int
    skipped: int
    eased: int


class ChangedWorkout(Base):
    """One workout an option changes, as the card lists it: its day after the change, its
    focus and what changes in it (change_log lines)."""

    session_id: str
    date: date
    focus: str
    lines: list[str] = Field(default_factory=list)
    tag: str = "changed"


class Option(Base):
    """One way to fit the plan around the event, as an applicable diff."""

    kind: str  # keep | move | ease | skip (the biggest kind of change in it)
    label: str
    summary: list[str] = Field(default_factory=list)
    # What it does to each workout, in the order of the days.
    changes: list[ChangedWorkout] = Field(default_factory=list)
    ops: list[DiffOp] = Field(default_factory=list)
    score: OptionScore
    recommended: bool = False
    # Plan-check warnings this way knowingly goes past, because it follows what the
    # athlete said (fewer sets on a short day, a day off): the save accepts these only.
    accepted: list[str] = Field(default_factory=list)


class Reschedule(Base):
    event: PlannedEvent
    options: list[Option] = Field(default_factory=list)
    # Plain words for the card / reply: what the options are about, or why there are none.
    note: str = ""
    fits: bool = False  # the week already works around it
    rationale: str = ""


# ------------------------------------------------------------------ the week's facts

@dataclass
class _Slot:
    session: Session
    sets: int
    # Per event muscle overlap: prescription id -> sets that load the event's muscles.
    loading: dict[str, int] = field(default_factory=dict)

    @property
    def loading_sets(self) -> int:
        return sum(self.loading.values())


def _weight(ev: PlannedEvent) -> float:
    return float(_SPACING["intensity_weight"][_INTENSITY[ev.intensity]])


def _loading(session: Session, muscles: set[str], catalog: ExerciseCatalog) -> dict[str, int]:
    out: dict[str, int] = {}
    for p in session.prescriptions:
        ex = catalog.get(p.exercise_id)
        if ex is not None and muscles & set(ex.primary_muscles or []):
            out[p.id] = p.sets
    return out


@dataclass
class _Week:
    monday: date
    slots: list[_Slot]  # open sessions that may move (planned / synced, not in the past)
    days: list[date]  # days an open session may go to
    fixed: set[date]  # days held by sessions that stay (done, past, or not movable)
    events: list[PlannedEvent]  # every event in or next to this week
    planned_sets: int
    # Weekdays the plan trains on (the days the athlete picked): a move off them costs more.
    training_weekdays: frozenset[int] = frozenset()


def _weeks_touched(ev: PlannedEvent) -> list[date]:
    """Mondays of the weeks the event is in, or next to (a Sunday climb reaches Monday's
    session; a day off on a Monday doesn't, but costs nothing to look at)."""
    reach = timedelta(days=0 if ev.unavailable else 1)
    first = ad_hoc.monday(ev.date - reach)
    last = ad_hoc.monday(max(ev.end_date or ev.date, ev.date) + reach)
    out, d = [], first
    while d <= last:
        out.append(d)
        d += timedelta(weeks=1)
    return out


def _week(plan: Plan, monday: date, today: date, catalog: ExerciseCatalog,
          focus: PlannedEvent) -> _Week | None:
    sunday = monday + timedelta(days=6)
    sessions = [s for s in plan.all_sessions()
                if monday <= s.date <= sunday and s.status != SessionStatus.skipped]
    if not sessions:
        return None
    # Sports a day either side of the week reach its sessions; days off only matter inside.
    reach = timedelta(days=1)
    near = [e for e in plan.events
            if any((monday <= d <= sunday) if e.unavailable
                   else (monday - reach <= d <= sunday + reach) for d in e.days())]
    if focus.id not in {e.id for e in near}:
        near.append(focus)
    away = {d for e in near if e.unavailable for d in e.days()}
    open_ = [s for s in sessions
             if s.status in (SessionStatus.planned, SessionStatus.synced) and s.date >= today]
    if len(open_) > MAX_MOVABLE:
        # Keep the ones far from any event where they are.
        def dist(s: Session) -> int:
            return min((abs((d - s.date).days) for e in near for d in e.days()), default=9)
        open_ = sorted(open_, key=dist)[:MAX_MOVABLE]
    fixed = {s.date for s in sessions if s not in open_}
    days = [monday + timedelta(days=i) for i in range(7)]
    days = [d for d in days if d >= today and d not in away and d not in fixed]
    muscles = {m for e in near for m in e.muscles}
    slots = [_Slot(session=s, sets=sum(p.sets for p in s.prescriptions),
                   loading=_loading(s, muscles, catalog)) for s in open_]
    planned = sum(p.sets for s in sessions for p in s.prescriptions)
    return _Week(monday=monday, slots=slots, days=days, fixed=fixed, events=near,
                 planned_sets=planned,
                 training_weekdays=frozenset(s.date.weekday() for s in plan.all_sessions()))


# ------------------------------------------------------------------ scoring

@dataclass
class _Candidate:
    week: _Week
    placement: tuple[date | None, ...]  # per slot: its new day, None = skipped
    eased: frozenset[str] = frozenset()  # slot session ids whose loading lifts are eased
    score: OptionScore | None = None

    def placement_key(self) -> tuple:
        return tuple((d or date.max).toordinal() for d in self.placement)

    def kind(self) -> str:
        moved = any(d is not None and d != s.session.date
                    for s, d in zip(self.week.slots, self.placement, strict=True))
        if any(d is None for d in self.placement):
            return "skip"
        if self.eased:
            return "ease"
        return "move" if moved else "keep"


def _close(week: _Week, slot: _Slot, day: date, catalog: ExerciseCatalog, *,
           eased: bool = False) -> tuple[float, int]:
    """Intensity-weighted sets for each event's muscles < 48 h from it if `slot` is on
    `day` (eased: one set fewer on each of those lifts, and the rest count for less at one
    more rep in reserve), and whether it lands on a hard event's day."""
    reach = int(_SPACING["min_hours"]) // 24 - 1
    total = 0.0
    same = 0
    for ev in week.events:
        if ev.unavailable:
            continue
        gap = min(abs((d - day).days) for d in ev.days())
        if gap == 0 and ev.intensity == EventIntensity.hard:
            same = 1
        if ev.muscles and gap <= reach:
            per = _loading(slot.session, set(ev.muscles), catalog).values()
            if eased:
                sets = sum(max(adaptation.MIN_SETS, n - 1) for n in per)
                sets *= float(_SCORE["eased_factor"])
            else:
                sets = sum(per)
            total += sets * _weight(ev)
    return total, same


def _score(c: _Candidate, catalog: ExerciseCatalog, cache: dict) -> OptionScore:
    w = _SCORE["weights"]
    week = c.week
    kept = week.planned_sets
    close = 0.0
    same = moved = shifted = skipped = eased = off_day = 0
    for slot, day in zip(week.slots, c.placement, strict=True):
        if day is None:
            kept -= slot.sets
            skipped += 1
            continue
        ease = slot.session.id in c.eased and bool(slot.loading)
        key = (slot.session.id, day, ease)
        if key not in cache:
            cache[key] = _close(week, slot, day, catalog, eased=ease)
        sets, on_hard_day = cache[key]
        if ease:
            n = sum(1 for v in slot.loading.values() if v > adaptation.MIN_SETS)
            kept -= n
            eased += len(slot.loading)
        close += sets
        same += on_hard_day
        if day != slot.session.date:
            moved += 1
            shifted += abs((day - slot.session.date).days)
            off_day += day.weekday() not in week.training_weekdays
    planned = max(1, week.planned_sets)
    total = (
        float(w["volume"]) * kept / planned
        - float(w["close_set"]) * close
        - float(w["same_day"]) * same
        - float(w["move"]) * moved
        - float(w["day_shift"]) * shifted
        - float(w["off_day_move"]) * off_day
        - float(w["ease"]) * eased
    )
    return OptionScore(
        total=round(total, 2), volume_kept=round(kept / planned, 3), sets_kept=kept,
        sets_planned=week.planned_sets, close_sets=round(close, 1), same_day=same,
        moved=moved, days_shifted=shifted, skipped=skipped, eased=eased,
    )


def _candidates(week: _Week, catalog: ExerciseCatalog) -> list[_Candidate]:
    """Every placement of the week's open sessions on its free days (or skipped), plus an
    eased variant of each placement that still lifts near the event."""
    cache: dict = {}
    out: list[_Candidate] = []
    choices: list[date | None] = [*week.days, None]
    n = len(week.slots)
    for placement in itertools.product(choices, repeat=n):
        days = [d for d in placement if d is not None]
        if len(days) != len(set(days)):
            continue
        cand = _Candidate(week=week, placement=tuple(placement))
        cand.score = _score(cand, catalog, cache)
        out.append(cand)
        near = frozenset(
            s.session.id for s, d in zip(week.slots, placement, strict=True)
            if d is not None and s.loading and cache[(s.session.id, d, False)][0] > 0
        )
        if near:
            eased = _Candidate(week=week, placement=tuple(placement), eased=near)
            eased.score = _score(eased, catalog, cache)
            out.append(eased)
    out.sort(key=lambda c: (-(c.score.total if c.score else 0), c.placement_key()))
    return out


# ------------------------------------------------------------------ ops and words

def _day(d: date) -> str:
    return i18n_content.short_date(d)


def _focus(s: Session) -> str:
    return i18n_content.focus_name(s.focus)


def _ops(cands: Iterable[_Candidate], ev: PlannedEvent) -> list[DiffOp]:
    ops: list[DiffOp] = []
    name = events.in_sentence(ev)
    for c in cands:
        for slot, day in zip(c.week.slots, c.placement, strict=True):
            s = slot.session
            if day is None:
                ops.append(DiffOp(
                    op=DiffOpType.set_session_status, session_id=s.id, new_status="skipped",
                    rationale=i18n._("Skip {focus} on {day} ({event})", focus=_focus(s), day=_day(s.date),
                                     event=name),
                ))
                continue
            if day != s.date:
                ops.append(DiffOp(
                    op=DiffOpType.move_session, session_id=s.id, new_date=day,
                    rationale=i18n._("Move {focus} from {day} to {new_day}", focus=_focus(s),
                                     day=_day(s.date), new_day=_day(day)),
                ))
            if s.id in c.eased:
                for p in s.prescriptions:
                    if p.id not in slot.loading:
                        continue
                    if p.sets > adaptation.MIN_SETS:
                        ops.append(DiffOp(
                            op=DiffOpType.adjust_sets, session_id=s.id, prescription_id=p.id,
                            sets_delta=-1,
                            rationale=i18n._("{exercise}: one set fewer ({event} close by)",
                                             exercise=i18n_content.exercise_name(p.exercise_id, p.display_name),
                                             event=name),
                        ))
                    if p.intensity_value is not None:
                        ops.append(DiffOp(
                            op=DiffOpType.adjust_intensity, session_id=s.id,
                            prescription_id=p.id, intensity_delta=1.0,
                            rationale=i18n._("{exercise}: one more rep in reserve",
                                             exercise=i18n_content.exercise_name(p.exercise_id, p.display_name)),
                        ))
    return ops


def _label(cands: list[_Candidate], ev: PlannedEvent, weeks: int) -> str:
    first = cands[0]
    parts: list[str] = []
    # Days that only get lighter read as one part ("lighter pulling work on Tuesday and
    # Thursday"), where the first of them would be.
    eased_days: list[date] = []
    eased_at: int | None = None
    for slot, day in zip(first.week.slots, first.placement, strict=True):
        s = slot.session
        wd = i18n.day_name(s.date)
        muscles = _muscle_phrase(first.week)
        if day is None:
            parts.append(i18n._("skip {weekday}'s {focus}", weekday=wd, focus=_focus(s)))
        elif day != s.date:
            # The eased lifts travel with the session: name them on the move, not on the
            # day the session left.
            if s.id in first.eased:
                parts.append(i18n._("move {weekday}'s {focus} to {new_day} with lighter {muscles} work",
                                    weekday=wd, focus=_focus(s), new_day=i18n.day_name(day), muscles=muscles))
            else:
                parts.append(i18n._("move {weekday}'s {focus} to {new_day}", weekday=wd, focus=_focus(s),
                                    new_day=i18n.day_name(day)))
        elif s.id in first.eased:
            if eased_at is None:
                eased_at = len(parts)
            eased_days.append(s.date)
    if eased_at is not None:
        days = i18n.join_and([i18n.day_name(d) for d in sorted(eased_days)])
        parts.insert(eased_at, i18n._("lighter {muscles} work on {weekday}",
                                      muscles=_muscle_phrase(first.week), weekday=days))
    if not parts:
        return i18n._("Keep the week as it is")
    text = i18n.pgettext("between changes", "; ").join(parts)
    text = text[0].upper() + text[1:]
    return text + (" " + i18n._("(every week)") if ev.series and weeks > 1 else "")


_MUSCLE_GROUPS: list[tuple[frozenset[str], str]] = [
    (frozenset({"lats", "biceps", "forearms", "middle back", "traps"}), i18n.N_("pulling")),
    (frozenset({"quadriceps", "hamstrings", "glutes", "calves", "adductors", "abductors"}),
     i18n.N_("leg")),
    (frozenset({"chest", "triceps", "shoulders"}), i18n.N_("pushing")),
]


def _muscle_phrase(week: _Week, ev: PlannedEvent | None = None) -> str:
    """'pulling' / 'leg' / 'shoulders and lats': the work a sport near this week loads."""
    muscles = set(ev.muscles) if ev is not None and ev.muscles else {
        m for e in week.events if not e.unavailable for m in e.muscles}
    for group, word in _MUSCLE_GROUPS:
        if muscles and muscles <= group:
            return i18n._(word)
    if sum(1 for group, _ in _MUSCLE_GROUPS if muscles & group) >= len(_MUSCLE_GROUPS):
        return i18n._("whole-body")
    return i18n.join_and([i18n_content.muscle_name(m) for m in sorted(muscles)[:2]]) or i18n._("same-muscle")


def _sport(week: _Week, ev: PlannedEvent) -> PlannedEvent | None:
    """The sport the spacing is about: the event itself, else one near it in the week."""
    if ev.muscles and not ev.unavailable:
        return ev
    return next((e for e in week.events if e.muscles and not e.unavailable), None)


def _summary(cands: list[_Candidate], ev: PlannedEvent, *, each_week: bool = False
             ) -> list[str]:
    """What an option keeps and changes, in plain words (for a weekly event: one week's
    worth, said once)."""
    sc = _sum_scores(cands[:1] if each_week else cands)
    per = " " + i18n._("each week") if each_week else ""
    lines = []
    if sc.sets_kept >= sc.sets_planned:
        lines.append(i18n._("Keeps all of the week's sets")
                     + (f" ({sc.sets_planned})" if sc.sets_planned else ""))
    else:
        lines.append(i18n._("Keeps {pct}% of the week's sets ({kept} of {planned})",
                            pct=round(100 * sc.volume_kept), kept=sc.sets_kept, planned=sc.sets_planned))
    sport = _sport(cands[0].week, ev)
    if sport is not None:
        what, name = _muscle_phrase(cands[0].week, sport), events.in_sentence(sport)
        if sc.close_sets <= 0:
            lines.append(i18n._("No {muscles} work within 48 h of {event}", muscles=what, event=name))
        elif sc.eased:
            lines.append(i18n._("Some {muscles} work within 48 h of {event} (lighter)", muscles=what, event=name))
        else:
            lines.append(i18n._("Some {muscles} work within 48 h of {event}", muscles=what, event=name))
    if sc.moved:
        lines.append(i18n.ngettext("{n} workout moves", "{n} workouts move", sc.moved) + per)
    if sc.skipped:
        lines.append(i18n.ngettext("{n} workout skipped", "{n} workouts skipped", sc.skipped) + per)
    if not (sc.moved or sc.skipped or sc.eased):
        lines.append(i18n._("Nothing moves"))
    return lines


def _sum_scores(cands: list[_Candidate]) -> OptionScore:
    scores = [c.score for c in cands if c.score is not None]
    kept = sum(s.sets_kept for s in scores)
    planned = sum(s.sets_planned for s in scores)
    return OptionScore(
        total=round(sum(s.total for s in scores) / max(1, len(scores)), 2),
        volume_kept=round(kept / max(1, planned), 3), sets_kept=kept, sets_planned=planned,
        close_sets=round(sum(s.close_sets for s in scores), 1),
        same_day=sum(s.same_day for s in scores), moved=sum(s.moved for s in scores),
        days_shifted=sum(s.days_shifted for s in scores),
        skipped=sum(s.skipped for s in scores), eased=sum(s.eased for s in scores),
    )


# ------------------------------------------------------------------ options

def options(plan: Plan, event: PlannedEvent, catalog: ExerciseCatalog, *,
            today: date | None = None) -> Reschedule:
    """Up to `max_options` validated ways to fit the plan around `event` (already on the
    plan, or about to be), best first. A recurring event (a `series`) is planned on every
    week it touches; the options then apply the same change to each of those weeks."""
    today = today or clock.today()
    work = plan.model_copy(deep=True)
    if event.id not in {e.id for e in work.events}:
        events.add_events(work, [event])
    # A sport saved before the sport map knew its name is read again (never "loads nothing").
    events.refresh_muscles(work.events)
    event = next((e for e in work.events if e.id == event.id), event)
    group = ([e for e in work.events if e.series == event.series and e.date >= today]
             if event.series else [event])
    weeks: list[_Week] = []
    seen: set[date] = set()
    for ev in group or [event]:
        for monday in _weeks_touched(ev):
            if monday in seen:
                continue
            seen.add(monday)
            wk = _week(work, monday, today, catalog, ev)
            if wk is not None and wk.slots:
                weeks.append(wk)
    out = Reschedule(event=event)
    name = events.in_sentence(event)
    if not weeks:
        out.fits = True
        out.note = i18n._("No open workouts near {event}, so nothing in the plan needs to change.", event=name)
        return out

    combos = _combos(weeks, catalog, series=event.series, plan=work)
    if not combos:
        return _always(out, work, event, catalog, today)
    top = combos[0]
    if all(c.kind() == "keep" for c in top) and all(
            c.score is not None and c.score.close_sets == 0 and c.score.same_day == 0
            for c in top):
        out.fits = True
        # Say why, so "nothing changes" reads as a decision and not as a missed step.
        out.note = (i18n._("No workout within 48 h of {event} works the same muscles, so your "
                           "week stays as it is.", event=name)
                    if event.muscles and not event.unavailable else
                    i18n._("Nothing in your week needs to change for {event}.", event=name))
        return out

    picked: list[Option] = []
    seen: set[tuple] = set()
    # The best, then the best of each other kind of change (so the card shows different
    # ideas, not three near-copies), then the next best move.
    for kind in ("best", "ease", "skip", "move", "keep"):
        if len(picked) >= int(_SCORE["max_options"]):
            break
        if kind == "keep" and picked:
            break  # "keep as is" only shows when nothing better passes the validator
        pool = combos if kind == "best" else [
            c for c in combos if _kind(c, series=bool(event.series)) == kind]
        tried = 0
        for combo in pool:
            sig = _signature(combo)
            if sig in seen:
                continue
            option = _option(work, combo, event, len(weeks), catalog)
            tried += 1
            if option is not None:
                seen.add(sig)
                picked.append(option)
                break
            if tried >= _TRIES:
                break  # the validator keeps refusing this kind (e.g. back-to-back muscles)
    picked.sort(key=lambda o: -o.score.total)
    if not picked:
        return _always(out, work, event, catalog, today)
    picked[0].recommended = True
    out.options = picked
    out.rationale = i18n._("{event}. Ranked on how much of the week's training it keeps, recovery around it and how "
                           "little the week changes.", event=events.shown(event))
    out.note = out.rationale
    return out


_TRIES = 12


def _always(out: Reschedule, plan: Plan, event: PlannedEvent, catalog: ExerciseCatalog,
            today: date) -> Reschedule:
    """When no way of moving the week passes every plan check, there is still always a
    working answer, never a dead end: on days they can't train, those workouts are
    dropped (what they said is a fact: the plan follows it); around a sport, the week
    stays as it is."""
    name = events.in_sentence(event)
    blocked = [s for s in plan.all_sessions()
               if event.unavailable and event.covers(s.date) and s.date >= today
               and s.status in (SessionStatus.planned, SessionStatus.synced)]
    if not blocked:
        out.fits = True
        out.note = i18n._("Your week stays as it is around {event}.", event=name)
        return out
    ops = [DiffOp(op=DiffOpType.set_session_status, session_id=s.id, new_status="skipped",
                  rationale=i18n._("Skip {focus} on {day} ({event})", focus=_focus(s),
                                   day=_day(s.date), event=name))
           for s in blocked]
    diff = PlanDiff(ops=ops, scope="block", rationale=i18n._("Around {event}", event=name),
                    loop_type=LoopType.short)
    result = adaptation.validate_and_apply(plan, diff, catalog, today=today)
    issues: set = set()
    if not result.applied:
        # Their own days off: the plan's warnings never keep a workout on a day they
        # can't train.
        issues = set(safety.validate_plan(adaptation.apply_diff(plan, diff, catalog), catalog,
                                          today=today))
        result = adaptation.validate_and_apply(plan, diff, catalog, today=today,
                                               accepted=issues)
    planned = sum(p.sets for s in blocked for p in s.prescriptions)
    label = (i18n.ngettext("Skip {n} workout", "Skip {n} workouts", len(blocked))
             if len(blocked) > 1 else
             i18n._("Skip {weekday}'s {focus}", weekday=i18n.day_name(blocked[0].date),
                    focus=_focus(blocked[0])))
    out.options = [Option(
        kind="skip", label=label, summary=[], ops=ops, recommended=True,
        accepted=sorted(issues),
        changes=changed_workouts(result.plan, ops) if result.applied else [],
        score=OptionScore(total=0.0, volume_kept=0.0, sets_kept=0, sets_planned=planned,
                          close_sets=0.0, same_day=0, moved=0, days_shifted=0,
                          skipped=len(blocked), eased=0),
    )]
    out.note = out.rationale = events.shown(event)
    return out


def _kind(combo: list[_Candidate], *, series: bool = False) -> str:
    """The biggest kind of change in it (for a weekly event: in the repeated week; a week
    with its own trip may skip a session without making the option a skip)."""
    weeks = combo[:1] if series else combo
    return max((c.kind() for c in weeks), key=["keep", "move", "ease", "skip"].index)


def _signature(combo: list[_Candidate]) -> tuple:
    return tuple((c.week.monday, c.placement, c.eased) for c in combo)


def _first_valid(plan: Plan, cands: list[_Candidate], series: str, catalog: ExerciseCatalog,
                 tries: int = 30) -> _Candidate | None:
    """The best placement of one week that passes the validator on its own."""
    for c in cands[:tries]:
        ops = _ops([c], PlannedEvent(date=c.week.monday, series=series))
        if not ops:
            return c
        result = adaptation.validate_and_apply(plan, PlanDiff(ops=ops), catalog)
        if result.applied and _landed(result.plan, ops):
            return c
    return None


def _combos(weeks: list[_Week], catalog: ExerciseCatalog, *, series: str | None,
            plan: Plan | None = None) -> list[list[_Candidate]]:
    """Whole-change candidates (one per week touched, the week the label describes
    first), best total first. A weekly series makes the same change every week: the
    candidates of a plain week of the series (no other event in it), carried to the other
    plain weeks by weekday; a week with its own event too (a trip) gets its own best
    placement. Otherwise each week's best few are combined."""
    per_week = [[c for c in _candidates(wk, catalog) if _valid(c)] for wk in weeks]
    if any(not cands for cands in per_week):
        return []
    if series and len(weeks) > 1 and plan is not None:
        plain = [all(e.series == series for e in wk.events) for wk in weeks]
        full = max(len(wk.slots) for wk in weeks)
        t = next((i for i, wk in enumerate(weeks) if plain[i] and len(wk.slots) == full),
                 next((i for i, p in enumerate(plain) if p), 0))
        cache: dict = {}
        own: dict[int, _Candidate | None] = {}
        combos = []
        for c in per_week[t]:
            combo = [c]
            for i, wk in enumerate(weeks):
                if i == t:
                    continue
                if not plain[i]:
                    if i not in own:
                        own[i] = _first_valid(plan, per_week[i], series, catalog)
                    if own[i] is None:
                        break
                    combo.append(own[i])
                    continue
                carried = _carry(c, wk)
                carried.score = _score(carried, catalog, cache.setdefault(wk.monday, {}))
                combo.append(carried)
            else:
                combos.append(combo)
    else:
        width = None if len(per_week) == 1 else 24
        combos = [list(c) for c in itertools.product(*(cands[:width] for cands in per_week))]
    combos.sort(key=lambda combo: (-sum(c.score.total for c in combo if c.score),
                                   [c.placement_key() for c in combo]))
    return combos


def _carry(c: _Candidate, wk: _Week) -> _Candidate:
    """The first week's change on another week of a series: each session on the same
    weekday goes where its counterpart went (or keeps its day when that day isn't free)."""
    by_weekday = {s.session.date.weekday(): (d, s.session.id in c.eased)
                  for s, d in zip(c.week.slots, c.placement, strict=True)}
    placement: list[date | None] = []
    eased: set[str] = set()
    used: set[date] = set()
    for slot in wk.slots:
        target, ease = by_weekday.get(slot.session.date.weekday(), (slot.session.date, False))
        day = None if target is None else wk.monday + timedelta(days=target.weekday())
        if day is not None and (day not in wk.days or day in used):
            day = slot.session.date if slot.session.date in wk.days else None
        if day is not None:
            used.add(day)
        if ease:
            eased.add(slot.session.id)
        placement.append(day)
    return _Candidate(week=wk, placement=tuple(placement), eased=frozenset(eased))


def _valid(c: _Candidate) -> bool:
    """No session placed on a day the athlete can't train (the free days already
    exclude them; this guards the week's fixed copy)."""
    away = {d for e in c.week.events if e.unavailable for d in e.days()}
    return all(d is None or d not in away for d in c.placement)


def _option(plan: Plan, chosen: list[_Candidate], ev: PlannedEvent, weeks: int,
            catalog: ExerciseCatalog) -> Option | None:
    ops = _ops(chosen, ev)
    sc = _sum_scores(chosen)
    kind = _kind(chosen, series=bool(ev.series))
    if ops:
        diff = PlanDiff(ops=ops, scope="block" if weeks > 1 else "session",
                        rationale=i18n._("Around {event}", event=events.in_sentence(ev)), loop_type=LoopType.short)
        result = adaptation.validate_and_apply(plan, diff, catalog)
        if not result.applied:
            return None
        # Every op must have landed (a refused move would make the card lie).
        if not _landed(result.plan, ops):
            return None
        changes = changed_workouts(result.plan, ops)
    else:
        changes = []
    return Option(kind=kind, label=_label(chosen, ev, weeks),
                  summary=_summary(chosen, ev, each_week=bool(ev.series) and weeks > 1),
                  ops=ops, score=sc, changes=changes)


def changed_workouts(after: Plan, ops: list[DiffOp]) -> list[ChangedWorkout]:
    """The workouts `ops` changed in `after`, with what changed (their change marks)."""
    ids = {op.session_id for op in ops if op.session_id}
    out = [ChangedWorkout(session_id=s.id, date=s.date, focus=s.focus, lines=s.change.lines,
                          tag=s.change.tag)
           for s in after.all_sessions() if s.id in ids and s.change is not None]
    return sorted(out, key=lambda c: c.date)


def _landed(after: Plan, ops: list[DiffOp]) -> bool:
    by_id = {s.id: s for s in after.all_sessions()}
    for op in ops:
        if op.op == DiffOpType.move_session:
            s = by_id.get(op.session_id or "")
            if s is None or s.date != op.new_date:
                return False
    return True
