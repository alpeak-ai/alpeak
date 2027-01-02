"""Adaptation — the dual-loop self-actualization engine (M2, Chunk 5; DESIGN §7).

Two loops, one mechanism (the Plan is a versioned, diffable document; the LLM proposes a
`PlanDiff`, the deterministic validator disposes):

* **Short loop** (in-the-moment): a chat message like "my lower back is cranky, swap the
  RDLs" → a *scoped* diff (today's session only). The LLM proposes the diff (referencing
  today's exercises by name, choosing a substitute from a shortlist we hand it); we resolve
  its proposal into a typed `PlanDiff` and, if it's offline or unusable, fall back to a
  deterministic pain-aware swap. Either way the proposal is run through the validator.
* **Medium loop** (across weeks): accumulated Actuals vs Prescriptions → a block-level diff
  (progress load/volume when you're beating the top of the rep range; back off when sessions
  are missed or RPE is consistently maxed). Deterministic, with **hysteresis** — it needs a
  sustained, corroborated signal before changing, and caps the weekly change (anti-whipsaw).

Every proposed diff is run through `validate_and_apply`, which applies it to a *copy* of the
plan and re-runs `safety.validate_plan`; a diff that introduces a new hard issue is rejected
rather than shipped.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field, field_validator

from app import clock, i18n, i18n_content
from app.coach import capability, change_log, red_flags, reply_language, rest, safety, session_edit
from app.coach.long_loop import LongLoopEngine
from app.coach.planner import is_expert_level
from app.coach.profile import AthleteProfile
from app.coach.session_edit import ExerciseSpec
from app.data.exercise_db import ExerciseCatalog, fits
from app.llm.gateway import LLMUnusableError
from app.models import (
    DiffOp,
    DiffOpType,
    Feature,
    LoopType,
    MovementPattern,
    Plan,
    PlanDiff,
    Prescription,
    Session,
    SessionStatus,
    Week,
    utcnow,
)

if TYPE_CHECKING:
    from app.coach.forecast import LiftStatus

logger = logging.getLogger(__name__)

# Hysteresis: the medium loop only acts on a muscle/exercise once it has this many
# corroborating logged sessions, and never changes volume by more than the cap per pass.
MIN_SESSIONS_FOR_SIGNAL = 2
MAX_SETS_CHANGE_PER_PASS = 1
MIN_SETS = 2  # never drop a working set below this


@dataclass
class DiffResult:
    plan: Plan  # the resulting plan (version-bumped) if applied; else the original
    diff: PlanDiff
    applied: bool
    rejected_reason: str | None = None
    new_issues: list[str] | None = None
    conflict: bool = False  # version check failed — a concurrent writer moved the plan
    version: int | None = None  # plan version the verdict applies to


# --------------------------------------------------------------------- apply
def _find(plan: Plan, session_id: str | None, presc_id: str | None):
    for s in plan.all_sessions():
        if session_id and s.id != session_id:
            continue
        if presc_id is None:
            if s.id == session_id:
                return s, None
            continue
        for p in s.prescriptions:
            if p.id == presc_id:
                return s, p
    return None, None


def apply_diff(plan: Plan, diff: PlanDiff, catalog: ExerciseCatalog | None = None) -> Plan:
    """Deterministically apply a diff to a *copy* of the plan and return it (version bumped).
    Pure: the input plan is untouched, so callers can validate the result before persisting.
    With a catalog, a session whose exercise was swapped gets its rests re-derived (a squat
    swapped for a leg extension should not keep 3 min between sets).
    """
    from app.coach import ad_hoc

    out = plan.model_copy(deep=True)
    swapped: set[str] = set()
    _apply_moves(out, [op for op in diff.ops if op.op == DiffOpType.move_session], catalog)
    for op in diff.ops:
        if op.op == DiffOpType.add_session:
            # The session was built at proposal time; re-check the day is still free and
            # placeable on the *current* plan (it may have moved since the preview).
            if op.new_session is not None and ad_hoc.session_on(out, op.new_session.date) is None:
                extra = op.new_session.model_copy(deep=True)
                if out.lighter_weekdays:
                    from app.coach import lighter_day

                    lighter_day.follow(extra, out.lighter_weekdays, catalog)
                try:
                    ad_hoc.place_session(out, extra)
                except ad_hoc.AdHocError:
                    pass
            continue
        if op.op == DiffOpType.move_session:
            continue  # applied together, below
        session, presc = _find(out, op.session_id, op.prescription_id)
        if op.op == DiffOpType.set_exercises:
            # Built (rests included) at proposal time, so the applied session is exactly
            # the previewed one. Unknown exercise ids (a hand-edited op) are refused.
            if session is not None and op.new_prescriptions and (
                catalog is None
                or all(catalog.get(p.exercise_id) for p in op.new_prescriptions)
            ):
                from app.coach import trace

                new = [p.model_copy(deep=True) for p in op.new_prescriptions]
                trace.note_rewrite(session.prescriptions, new, op.rationale)
                session.prescriptions = new
            continue
        if op.op == DiffOpType.set_warm_up:
            if session is not None and op.warm_up_style is not None:
                session.warm_up_style = op.warm_up_style.model_copy()
            continue
        if op.op == DiffOpType.set_session_status:
            if session and op.new_status:
                try:
                    session.status = SessionStatus(op.new_status)
                except ValueError:
                    pass
        elif op.op == DiffOpType.swap_exercise:
            if presc and op.new_exercise_id:
                from app.coach import trace

                trace.note_change(presc, op.rationale, exercise_changed=True)
                if op.new_exercise_id != presc.exercise_id:
                    # Another lift: the old one's weight means nothing for it (a squat's
                    # 80 kg is no leg extension weight). Its first guess stands in until a
                    # known weight or a logged set refreshes it (start_loads).
                    presc.start_kg = presc.start_from = None
                    presc.first_guess_kg = None
                    presc.why[:] = [w for w in presc.why if w.rule != "load.e1rm_start.v1"]
                presc.exercise_id = op.new_exercise_id
                presc.display_name = op.new_display_name or presc.display_name
                if session is not None:
                    swapped.add(session.id)
                # The note was about the old exercise; why it changed is in the trace.
                presc.notes = None
        elif op.op == DiffOpType.adjust_sets and presc and op.sets_delta:
            presc.sets = max(MIN_SETS, presc.sets + op.sets_delta)
            if diff.loop_type == LoopType.medium:
                presc.reviewed_on = clock.today()
            from app.coach import trace

            trace.note_change(presc, op.rationale, exercise_changed=False)
        elif (
            op.op == DiffOpType.adjust_intensity
            and presc
            and op.intensity_delta is not None
            and presc.intensity_value is not None
        ):
            presc.intensity_value = max(0.0, presc.intensity_value + op.intensity_delta)
            from app.coach import trace

            trace.note_change(presc, op.rationale, exercise_changed=False)
    if catalog is not None and swapped:
        for block in out.blocks:
            for week in block.weeks:
                for s in week.sessions:
                    if s.id in swapped:
                        rest.assign_rests(s, catalog, block.goal)
    out.version += 1
    out.updated_at = utcnow()
    return out


def _apply_moves(out: Plan, moves: list[DiffOp], catalog: ExerciseCatalog | None = None
                 ) -> None:
    """Move sessions to new days, all at once: a reshuffled week (Monday's session to
    Tuesday and Tuesday's to Thursday, or two sessions trading days) lands as a whole. A
    move whose day is taken by a session that isn't moving, or that falls outside the
    plan, is left out."""
    from app.coach import ad_hoc

    wanted = {op.session_id: op.new_date for op in moves if op.session_id and op.new_date}
    known = {s.id for s in out.all_sessions()}
    wanted = {sid: day for sid, day in wanted.items() if sid in known}
    targets: dict = {}
    ok: dict = {}
    for sid, day in wanted.items():
        occupant = ad_hoc.session_on(out, day, exclude=sid)
        if (occupant is not None and occupant.id not in wanted) or day in targets:
            continue
        try:
            ad_hoc.check_placeable(out, day)
        except ad_hoc.AdHocError:
            continue
        targets[day] = sid
        ok[sid] = day
    # A session moving onto a day whose own session stays put (its move was refused) can't
    # go either.
    changed = True
    while changed:
        changed = False
        for sid, day in list(ok.items()):
            occupant = ad_hoc.session_on(out, day, exclude=sid)
            if occupant is not None and occupant.id not in ok:
                del ok[sid]
                changed = True
    # Week Mondays before anything leaves: a week whose sessions all move (a weekly event
    # reshuffling every day) has no dates left to read its Monday from.
    weeks = [(ad_hoc.monday(min(s.date for s in w.sessions)), w)
             for b in out.blocks for w in b.weeks if w.sessions]
    home = {s.id: w.index for b in out.blocks for w in b.weeks for s in w.sessions}
    # Empty weeks stay until every session has landed: a lead-in week holding only the
    # moving session would otherwise be dropped, and the session put back into that
    # detached week would be lost (live 2026-12-04: Saturday's lead-in workout moved to
    # Friday vanished from the plan after Apply).
    moved = [s for s in (ad_hoc.remove_session(out, sid, keep_empty_weeks=True) for sid in ok)
             if s is not None]
    from app.coach import lighter_day

    def _week(day: date) -> Week | None:
        return next((w for m, w in weeks if m == ad_hoc.monday(day)), None)

    # Sessions landing in a plan week first: one going before the plan reads where the plan
    # starts from the sessions in it, so they must be back in (every workout moving up a day
    # after one done early leaves none behind).
    moved.sort(key=lambda s: _week(ok[s.id]) is None)
    for s in moved:
        s.date = ok[s.id]
        week = _week(s.date)
        if out.lighter_weekdays:
            # A tired weekday stays lighter whatever lands on it (lighter_day.py).
            lighter_day.follow(s, out.lighter_weekdays, catalog,
                               is_deload=week is not None and week.is_deload)
        if week is None:
            ad_hoc.place_session(out, s)
        else:
            week.sessions.append(s)
            week.sessions.sort(key=lambda x: x.date)
        # Weekly totals keep it in the week it was programmed for (safety.weekly_volume).
        landed = next(w.index for b in out.blocks for w in b.weeks if s in w.sessions)
        programmed = s.counts_in_week if s.counts_in_week is not None else home[s.id]
        s.counts_in_week = programmed if programmed != landed else None
    ad_hoc.drop_empty_lead_in(out)


def lost_sessions(before: Plan, after: Plan) -> list[str]:
    """Ids of sessions in `before` missing from `after`. No change removes a workout (a
    skip keeps it, marked skipped), so any id here means the change went wrong."""
    kept = {s.id for s in after.all_sessions()}
    return [s.id for s in before.all_sessions() if s.id not in kept]


def validate_and_apply(plan: Plan, diff: PlanDiff, catalog: ExerciseCatalog, *,
                       today: date | None = None,
                       accepted: Collection[str] = ()) -> DiffResult:
    """Apply the diff to a copy, re-validate, and accept only if it introduces no *new* hard
    safety issue (DESIGN §7: a local edit can't blow up the week's volume/recovery). Issues
    already present in the base plan don't count against the diff, nor do `accepted` ones:
    the exact issues a change the athlete asked for strains, told as a heads-up
    (app/coach/session_move.py, tools.py `as_asked`)."""
    before = set(safety.validate_plan(plan, catalog, today=today))
    candidate = apply_diff(plan, diff, catalog)
    lost = lost_sessions(plan, candidate)
    if lost:
        # Never report a change that dropped a workout as done: the athlete would be told
        # it moved while the plan no longer has it.
        logger.warning("plan change lost sessions %s; refused", lost)
        return DiffResult(plan=plan, diff=diff, applied=False,
                          rejected_reason="the change would lose a workout")
    after = [*safety.validate_plan(candidate, catalog, today=today),
             *safety.pattern_gaps(plan, candidate, catalog)]
    new_issues = [i for i in after if i not in before and i not in accepted]
    if new_issues:
        return DiffResult(
            plan=plan, diff=diff, applied=False,
            rejected_reason="would introduce a safety/coherence issue",
            new_issues=new_issues,
        )
    # Every changed workout says what changed (app/coach/change_log.py).
    change_log.mark(plan, candidate, {op.session_id for op in diff.ops if op.session_id})
    return DiffResult(plan=candidate, diff=diff, applied=True)


# ---------------------------------------------------------------- short loop
# Which movement patterns to prefer as a gentler substitute for a cranky body region. Maps a
# body part (from the safety screen) → patterns to AVOID and a joint-friendly replacement.
_REGION_AVOID: dict[str, set[MovementPattern]] = safety.REGION_PATTERNS

# Muscles that are *loaded or heavily stabilised* by training a region — a safe substitute
# for a sore region must not recruit these (as a primary OR secondary mover). This catches
# cases the pattern filter misses, e.g. a Glute-Ham Raise is "isolation" (not "hinge") yet
# still loads the lower back, so it's a bad swap for a lower-back complaint.
_REGION_MUSCLES: dict[str, set[str]] = safety.REGION_MUSCLES

# Exercise categories we won't auto-substitute IN for a strength prescription — a sore lifter
# does not want a plyometric "sprint" dropped in for their deadlift.
_UNSAFE_SUB_CATEGORIES = {"plyometrics", "cardio", "warm_up"}

_WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}


def _region_muscles(body_parts: tuple[str, ...]) -> set[str]:
    out: set[str] = set()
    for part in body_parts:
        out |= _REGION_MUSCLES.get(part, set())
    return out


def _loads_region(ex, region_muscles: set[str]) -> bool:
    """True if the exercise recruits any muscle associated with the sore region (primary or
    secondary) — i.e. it would NOT spare that region."""
    if not region_muscles:
        return False
    trained = set(ex.primary_muscles or []) | set(ex.secondary_muscles or [])
    return bool(trained & region_muscles)


def target_sessions(
    plan: Plan, message: str = "", *, on=None
) -> list[Session]:
    """Resolve which planned session(s) a short-loop request refers to.

    Honours an explicit day ("on wednesday"), "first/next/this week", or "every/all" — so a
    request isn't silently applied to the wrong day (the "I said wednesday, not today" bug).
    Falls back to the next upcoming planned session. Returns [] if nothing matches.
    """
    t = f" {message.lower()} "
    planned = [s for s in plan.all_sessions() if s.status == SessionStatus.planned]
    if not planned:
        return []
    today = on or clock.today()

    # Explicit weekday, e.g. "on wednesday" → the next planned session on that weekday.
    for word, wd in _WEEKDAYS.items():
        if f" {word} " in t:
            matches = [s for s in planned if s.date.weekday() == wd and s.date >= today]
            matches = matches or [s for s in planned if s.date.weekday() == wd]
            if matches:
                return [min(matches, key=lambda s: s.date)]

    # "every / all / each" → all upcoming sessions (e.g. "swap RDLs everywhere").
    if any(w in t for w in (" every ", " all ", " each ", " always ", " throughout ")):
        upcoming = [s for s in planned if s.date >= today] or planned
        return sorted(upcoming, key=lambda s: s.date)

    # "first week" / "week 1" → that whole week's sessions.
    wk = None
    if " first week " in t or " week 1 " in t or " week one " in t:
        wk = 1
    else:
        import re

        m = re.search(r"week\s*(\d+)", t)
        if m:
            wk = int(m.group(1))
    if wk is not None:
        out = [
            s
            for b in plan.blocks
            for w in b.weeks
            if w.index == wk
            for s in w.sessions
            if s.status == SessionStatus.planned
        ]
        if out:
            return sorted(out, key=lambda s: s.date)

    # Default: the next upcoming planned session.
    nxt = _todays_session(plan, on=on)
    return [nxt] if nxt else []


def _todays_session(plan: Plan, on=None) -> Session | None:
    """The next upcoming (or today's) planned session — the target of a short-loop edit."""
    today = on or clock.today()
    upcoming = [
        s for s in plan.all_sessions()
        if s.status == SessionStatus.planned and s.date >= today
    ]
    if upcoming:
        return min(upcoming, key=lambda s: s.date)
    planned = [s for s in plan.all_sessions() if s.status == SessionStatus.planned]
    return min(planned, key=lambda s: s.date) if planned else None



_LEVEL_RANK = {"beginner": 0, "intermediate": 1}


def _level_rank(ex) -> int:
    """Easier skills first (the sort is stable, so catalog order holds within a level): a
    swap is usually asked for because something is too hard, never to make it harder."""
    return _LEVEL_RANK.get((ex.level or "").strip().lower(), 2)


def _named_substitute(catalog: ExerciseCatalog, ex, *, gentle: bool = False, avoid=None,
                      region_muscles: set[str] | None = None, equipment: list[str] | None = None,
                      exclude=None):
    """A deterministic replacement for `ex`. Like-for-like (same movement pattern, overlapping
    primary muscle) by default; when `avoid` patterns / `region_muscles` are given (a sore
    region) it picks a DIFFERENT exercise that does not load the sore region at all. Honours
    the user's equipment, biases to machine/cable when `gentle`, never drops in a plyo/cardio
    movement. Returns None if nothing suitable exists."""
    avoid = avoid or set()
    region_muscles = region_muscles or set()
    muscles = set(ex.primary_muscles or [])

    def _usable(c) -> bool:
        if c.id == ex.id:
            return False
        if (c.category or "").lower() in _UNSAFE_SUB_CATEGORIES:
            return False
        # A substitute is never a harder skill than what it replaces: not a higher rung of
        # the same capability ladder, and not an off-ladder expert skill.
        if capability.harder_than(c, ex):
            return False
        if is_expert_level(c) and not is_expert_level(ex) and capability.place(c) is None:
            return False
        if exclude is not None and exclude(c):
            return False  # e.g. on the athlete's never-list
        return fits(c, equipment)

    if avoid or region_muscles:
        pool = [
            c for c in catalog.all()
            if _usable(c)
            and c.movement_pattern not in avoid
            and not _loads_region(c, region_muscles)
        ]
        if gentle:
            pool = [c for c in pool if c.equipment in ("machine", "cable")] or pool
        overlap = [c for c in pool if muscles & set(c.primary_muscles or [])]
        chosen = sorted(overlap or pool, key=_level_rank)
        return chosen[0] if chosen else None

    pool = [c for c in catalog.all() if _usable(c) and c.movement_pattern == ex.movement_pattern]
    if gentle:
        pool = [c for c in pool if c.equipment in ("machine", "cable")] or pool
    overlap = [c for c in pool if muscles & set(c.primary_muscles or [])]
    chosen = sorted(overlap or pool, key=_level_rank)
    return chosen[0] if chosen else None


# ----------------------------------------------------- LLM-proposed short loop
# The LLM owns intent: from the user's natural-language message plus the UPCOMING plan
# (sessions by date/weekday/week, prescriptions by id, each with movement pattern, muscles,
# equipment), it resolves WHICH session(s), WHICH exercise(s), and WHAT action — including
# "on wednesday", "first week", "swap deadlift", or a correction to an earlier turn. It drafts
# typed ops addressing the real ids we handed it; the deterministic disposer then validates
# every op (ids exist, substitute is in-catalog + equipment-available + actually spares a sore
# region) before the safety validator re-checks the whole plan. "LLM proposes, validator
# disposes." No key / unparseable model output → LLMNotConfiguredError / LLMUnusableError
# (no deterministic fallback for chat).


class ShortLoopOp(BaseModel):
    """One change the model proposes, addressing ids it was given in the context."""

    session_id: str | None = Field(
        default=None, description="the session to change; omit for add_session"
    )
    prescription_id: str | None = Field(
        default=None,
        description="the exercise to change, for swap / ease / harder / remove / adjust",
    )
    exercise: str | None = Field(
        default=None,
        description="the name of the exercise to change, exactly as the plan shows it "
        "(swap / ease / harder / remove / adjust); used when prescription_id doesn't match",
    )
    action: str = Field(
        description="set_exercises | add_exercise | adjust | remove | swap | ease | harder "
        "| skip_session | move | add_session | warm_up | stretches | hard_efforts"
    )
    exercises: list[ExerciseSpec] | None = Field(
        default=None,
        description="set_exercises: the session's complete new exercise list, in order "
        "(keep an exercise by its prescription_id, add one by catalog name; anything not "
        "listed is removed). add_exercise: the exercises to add (a finisher or a circuit at "
        "the end is add_exercise, never set_exercises). Put in every exercise "
        "the athlete names for a new circuit or finisher, with their dose, even one already "
        "in the session: it moves there and keeps its id. add_session: optional, the "
        "exercises you want in it (the server picks them when omitted).",
    )
    position: int | None = Field(
        default=None,
        description="add_exercise: 1-based slot to insert at (default: the end)",
    )
    apply_to: str | None = Field(
        default=None,
        description="set_exercises / add_exercise / remove / adjust: 'session' (default) "
        "or 'rest_of_block' to make the same change to the later sessions of the block "
        "that run the same exercises. warm_up: 'session' (default) or 'rest_of_block' "
        "for every workout from that one on",
    )
    warm_up: str | None = Field(
        default=None,
        description="warm_up: 'skip' (no warm-up), 'shorter', 'longer' (a cold or stiff "
        "day), 'moves_only' (they arrive warm: no easy cardio first) or 'normal' (back to "
        "the usual warm-up)",
    )
    stretches: str | None = Field(
        default=None,
        description="stretches: 'end_of_workouts' (a few stretches for what each workout "
        "trained close every workout still to do, picked by the server) or 'none' (take "
        "them out). session_id is optional: from that workout on",
    )
    hard_efforts: str | None = Field(
        default=None,
        description="hard_efforts: 'add' (a few minutes of short hard efforts, intervals or "
        "a circuit, at the end of some workouts still to do, placed by the server) or "
        "'none' (back to easy cardio). session_id is optional: from that workout on",
    )
    sets: int | None = Field(default=None, description="adjust: new working sets")
    rep_low: int | None = Field(default=None, description="adjust: new bottom of the rep range")
    rep_high: int | None = Field(default=None, description="adjust: new top of the rep range")
    rir: float | None = Field(default=None, description="adjust: new reps-in-reserve target")
    work_seconds: int | None = Field(
        default=None, description="adjust: make it timed, seconds of work per set/interval"
    )
    rest_seconds: int | None = Field(
        default=None, description="adjust: the rest after each set/interval, in seconds"
    )
    swap_to: str | None = Field(
        default=None, description="for 'swap': the catalog exercise name to swap in"
    )
    day: str | None = Field(
        default=None,
        description="for add_session / move: the day as the user said it — a weekday "
        "('thursday', 'next monday'), 'today' or 'tomorrow'. Preferred over `date`: the "
        "server works out the date.",
    )
    date: str | None = Field(
        default=None,
        description="YYYY-MM-DD, only if the user gave an explicit date; `day` wins if "
        "both are given",
    )
    focus: str | None = Field(
        default=None,
        description="for add_session: full_body (default) | upper_body | lower_body",
    )
    rationale: str = ""


#: Exercises the athlete asked for by name: a level rule or plan check on them is theirs.
ASKED_FOR_HELP = ("exercises the athlete asked for by name (or gave the dose for), as you put "
                  "them in the ops: a level rule or plan check on them is their call")


class ShortLoopProposal(BaseModel):
    """The model's structured reply. `is_edit` lets the model say 'this wasn't an edit'
    (e.g. 'no that's it', 'thanks') so we acknowledge instead of changing the plan."""

    is_edit: bool = Field(
        default=True,
        description="false if the message is not actually a request to change the plan",
    )
    ops: list[ShortLoopOp] = Field(default_factory=list)
    reply: str = Field(default="", description="a short, warm coach reply to the user")
    asked_for: list[str] = Field(default_factory=list, description=ASKED_FOR_HELP)
    health_concern: str | None = Field(
        default=None,
        description=f"a health red flag in the message: {red_flags.MODEL_KINDS}; null "
        "when there is none",
    )
    health_quote: str = Field(default="", description="the athlete's words that say it")

    @field_validator("health_concern", mode="before")
    @classmethod
    def _concern(cls, v: Any) -> Any:
        from app.coach.red_flags import parse_kind

        return parse_kind(v)

    @field_validator("health_quote", mode="before")
    @classmethod
    def _quote(cls, v: Any) -> Any:
        return "" if v is None else str(v)


class HealthConcernError(Exception):
    """The short loop's model read a health red flag in the message (with the athlete's
    words): no plan change; the caller answers with the fixed red-flag reply."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _exercise_info(catalog: ExerciseCatalog, exercise_id: str) -> dict:
    ex = catalog.get(exercise_id)
    if ex is None:
        return {}
    return {
        "movement_pattern": ex.movement_pattern.value if ex.movement_pattern else None,
        "primary_muscles": list(ex.primary_muscles or []),
        "secondary_muscles": list(ex.secondary_muscles or []),
        "equipment": ex.equipment,
        "category": ex.category,
    }


def short_loop_context(
    plan: Plan,
    catalog: ExerciseCatalog,
    *,
    equipment: list[str] | None = None,
    injuries: list[str] | None = None,
    on=None,
) -> dict | None:
    """Ground the model with the upcoming plan it may edit: every planned session (with its
    date, weekday and week index) and each prescription by id, annotated with the exercise
    metadata the model needs to reason about swaps and soreness. Returns None if there's
    nothing planned."""
    today = on or clock.today()
    
    # If today is a rest day and the user wants to train, offer to move tomorrow's session
    # to today. This is handled implicitly by the LLM understanding the date.
    sessions = []
    for b in plan.blocks:
        for w in b.weeks:
            for s in w.sessions:
                if s.status != SessionStatus.planned or s.date < today:
                    continue
                sessions.append(
                    {
                        "session_id": s.id,
                        "date": s.date.isoformat(),
                        "weekday": s.date.strftime("%A"),
                        "week": w.index,
                        "focus": s.focus,
                        "ad_hoc": s.ad_hoc,
                        "deload": w.is_deload,
                        "minutes": s.estimated_minutes,
                        # Warm-up minutes inside `minutes` (0: none today).
                        "warm_up_minutes": s.warm_up.minutes if s.warm_up else 0,
                        "prescriptions": [
                            {
                                "prescription_id": p.id,
                                "exercise": p.display_name,
                                "dose": session_edit.numbers(p),
                                **({"superset": p.superset_group} if p.superset_group else {}),
                                **_exercise_info(catalog, p.exercise_id),
                            }
                            for p in s.prescriptions
                        ],
                    }
                )
    if not sessions:
        return None
    sessions.sort(key=lambda s: s["date"])
    start = plan.start_date()
    return {
        "today": today.isoformat(),
        "today_weekday": today.strftime("%A"),
        "plan_starts": start.isoformat() if start else None,
        "user_equipment": sorted(equipment or []),
        "known_injuries": list(injuries or []),
        "sessions": sessions,
    }


def sessions_named(plan: Plan, by_id: dict[str, Any]) -> list[Session]:
    """The plan's workouts named in `by_id`, in date order."""
    return sorted((s for s in plan.all_sessions() if s.id in by_id), key=lambda s: s.date)


def _locate(plan: Plan, session_id: str | None):
    """(session, week) for an id, or (None, None)."""
    for b in plan.blocks:
        for w in b.weeks:
            for s in w.sessions:
                if s.id == session_id:
                    return s, w
    return None, None


_SET_EXERCISES = {"set_exercises", "rewrite", "rewrite_session", "edit_session",
                  "set_session", "edit"}
_ADD_EXERCISE = {"add_exercise", "add_exercises"}
_ADJUST = {"adjust", "adjust_exercise", "set_dose"}


def _resolve_short_loop(
    plan: Plan,
    catalog: ExerciseCatalog,
    proposal: ShortLoopProposal,
    context: dict,
    *,
    injuries: tuple[str, ...] = (),
    equipment: list[str] | None = None,
    user=None,
    inputs=None,
    notes: list[str] | None = None,
    today: date | None = None,
    replaceable: set[str] | None = None,
    replaced: set[str] | None = None,
    state=None,
    asked: list[str] | tuple[str, ...] = (),
) -> PlanDiff:
    """Dispose: turn the model's proposed ops into a typed, validated `PlanDiff`. We trust only
    ids present in the context and screen every exercise the model picks for the athlete
    (catalog, equipment, sore areas and injuries, expert skills, dislikes). What doesn't pass
    is left out with a note in `notes` saying why, so the model can choose again; the whole
    result then goes through the plan validator.

    Session edits (set_exercises / add_exercise / remove / adjust) are built on a scratch
    copy so several ops on one session add up; they come out as one `set_exercises` op per
    session carrying the session's final prescriptions.

    `replaceable` are sessions an add_session may take the day of (the extra sessions of a
    pending, not-yet-applied proposal: "make Thursday upper body instead"); the ids it
    took are added to `replaced`."""
    replaceable = replaceable or set()
    replaced = replaced if replaced is not None else set()
    valid_presc = {
        p["prescription_id"]: s["session_id"]
        for s in context["sessions"]
        for p in s["prescriptions"]
    }
    valid_sessions = {s["session_id"] for s in context["sessions"]}
    region_muscles = _region_muscles(injuries)
    screen = session_edit.Screen.for_user(
        user, injuries=injuries, inputs=inputs, equipment=equipment, asked=asked,
    )
    goal = user.training_goal() if user is not None else None

    from app.coach import ad_hoc

    notes = notes if notes is not None else []
    today = today or clock.today()
    # Every op builds on the ones before it within one proposal (two extra days in a week,
    # a swap then a new exercise on the same session).
    scratch = plan.model_copy(deep=True)
    ops: list[DiffOp] = []
    edit_at: dict[str, DiffOp] = {}  # session_id -> its set_exercises op
    before_edit: dict[str, list[Prescription]] = {}

    def emit_edit(session: Session, new: list[Prescription], why: str = "",
                  same_as: Session | None = None, deload: bool = False) -> bool:
        built = session_edit.with_rests(session, new, catalog, goal)
        before = before_edit.setdefault(
            session.id, [p.model_copy(deep=True) for p in session.prescriptions]
        )
        session.prescriptions = built.prescriptions
        summary = session_edit.summarize_change(before, built.prescriptions)
        if summary == session_edit.NO_CHANGE and session.id not in edit_at:
            notes.append(f"{session_edit.day_label(session.date)}: nothing to change")
            return False
        op_out = DiffOp(
            op=DiffOpType.set_exercises,
            session_id=session.id,
            new_prescriptions=[p.model_copy(deep=True) for p in built.prescriptions],
            rationale=(
                (i18n._("Same change on {day} (lighter week)", day=session_edit.day_label(session.date))
                 if deload else i18n._("Same change on {day}", day=session_edit.day_label(session.date)))
                if same_as is not None
                else f"{session_edit.day_label(session.date)}: {summary}"
            ),
            evidence=[why] if why else [],
        )
        if session.id in edit_at:
            # The session's latest state goes last, so it lands after any op it builds on.
            ops.remove(edit_at[session.id])
        edit_at[session.id] = op_out
        ops.append(op_out)
        return True

    def edit_session(sid: str, op: ShortLoopOp, change) -> None:
        """Run `change(session, week) -> new prescriptions | None` on the scratch session,
        then (apply_to=rest_of_block) carry it to the later sessions of the same template."""
        session, week = _locate(scratch, sid)
        if session is None or week is None:
            notes.append(f"{op.action}: unknown or past session_id {sid!r}")
            return
        later = (
            session_edit.same_template_later(scratch, sid)
            if (op.apply_to or "").strip().lower() in ("rest_of_block", "block", "all")
            else []
        )
        before = [p.model_copy(deep=True) for p in session.prescriptions]
        new = change(session, week)
        if new is None:
            return
        if not new:
            notes.append(
                f"{op.action}: that would leave {session_edit.day_label(session.date)} "
                "with no exercises; use skip_session to drop the session"
            )
            return
        if not emit_edit(session, new, op.rationale):
            return
        after = session.prescriptions
        for other, deload in later:
            carried = session_edit.carry_over(before, after, other.prescriptions, deload=deload)
            emit_edit(other, carried, op.rationale, same_as=session, deload=deload)

    for op in proposal.ops:
        action = (op.action or "").strip().lower().replace(" ", "_")
        if op.session_id and op.session_id not in valid_sessions:
            # "2026-12-02", "Thursday", "full_body_wednesday": the session the model means.
            found = resolve_session_ref(context, op.session_id, today)
            if found is not None:
                logger.info("short loop: resolved session_id %r -> %r", op.session_id, found)
                op = op.model_copy(update={"session_id": found})

        if action in ("add_session", "add", "move", "move_session", "reschedule"):
            try:
                day, fixed = ad_hoc.resolve_op_day(op.day, op.date, today)
            except ad_hoc.AdHocError as exc:
                notes.append(f"{action}: {exc}")
                continue
            if fixed:
                notes.append(f"{action}: {fixed}")
            if day < today:
                notes.append(f"{action}: {day.isoformat()} is in the past")
                continue
            clash = ad_hoc.session_on(
                scratch, day, exclude=op.session_id if action != "add_session" else None
            )
            if clash is not None and clash.id in replaceable and action in ("add_session", "add"):
                ad_hoc.remove_session(scratch, clash.id)
                replaced.add(clash.id)
                clash = None
            if clash is not None and action in ("add_session", "add"):
                # Live 2026-12-01: "extra upper body tomorrow" on a day with a workout got
                # "pick another day" back. They want more that day: it goes in that workout.
                notes.append(
                    f"{action}: there is already a workout on {day.isoformat()} (session_id "
                    f"{clash.id!r}). Don't send the athlete to another day: put what they "
                    "asked for into that workout (add_exercise, or set_exercises with more "
                    "sets) and propose that now"
                )
                continue
            if clash is not None:
                notes.append(
                    f"{action}: there is already a session on {day.isoformat()} "
                    f"(session_id {clash.id!r})"
                )
                continue
            try:
                ad_hoc.check_placeable(scratch, day)
            except ad_hoc.AdHocError as exc:
                notes.append(f"{action}: {exc}")
                continue
            if action in ("add_session", "add"):
                if user is None:
                    notes.append("add_session: not available here")
                    continue
                if op.exercises:
                    picked = session_edit.build_prescriptions(
                        op.exercises, [], catalog, screen, notes,
                        label=session_edit.day_label(day),
                    )
                    focus = (op.focus or "").strip().lower()
                    if focus not in ("full_body", "upper_body", "lower_body"):
                        focus = session_edit.infer_focus(picked, catalog)
                    new = session_edit.with_rests(
                        Session(date=day, focus=focus, ad_hoc=True), picked, catalog, goal
                    )
                else:
                    new = ad_hoc.build_session(
                        scratch, user, catalog, day, focus=op.focus, inputs=inputs,
                        state=state,
                    )
                if not new.prescriptions:
                    notes.append(
                        f"add_session: no exercise fits {day.isoformat()} (equipment, "
                        "injuries, or muscles trained the day before/after)"
                    )
                    continue
                ad_hoc.place_session(scratch, new)
                names = ", ".join(p.display_name for p in new.prescriptions)
                ops.append(
                    DiffOp(
                        op=DiffOpType.add_session,
                        new_date=day,
                        new_session=new,
                        new_display_name=names,
                        # Always the server's words: the model's own dates can be wrong.
                        rationale=i18n._("Add a {focus} workout on {day}",
                                         focus=i18n_content.focus_name(new.focus),
                                         day=session_edit.day_label(day)),
                    )
                )
            else:
                sid = op.session_id if op.session_id in valid_sessions else None
                moved = ad_hoc.remove_session(scratch, sid) if sid else None
                if moved is None:
                    notes.append(f"move: unknown or past session_id {op.session_id!r}" + _sessions_hint(context))
                    continue
                old_day = moved.date
                moved.date = day
                ad_hoc.place_session(scratch, moved)
                ops.append(
                    DiffOp(
                        op=DiffOpType.move_session,
                        session_id=sid,
                        new_date=day,
                        rationale=i18n._("Move {focus} from {day} to {new_day}",
                                         focus=i18n_content.focus_name(moved.focus),
                                         day=session_edit.day_label(old_day),
                                         new_day=session_edit.day_label(day)),
                    )
                )
            continue

        if action in ("warm_up", "warmup", "set_warm_up"):
            from app.models import warm_up as warm_up_model

            sid = op.session_id if op.session_id in valid_sessions else None
            if sid is None and op.prescription_id in valid_presc:
                sid = valid_presc[op.prescription_id]
            change = (op.warm_up or "").strip().lower().replace(" ", "_").replace("-", "_")
            session, _week = _locate(scratch, sid) if sid else (None, None)
            if session is None:
                notes.append(f"warm_up: unknown or past session_id {op.session_id!r}" + _sessions_hint(context))
                continue
            if change not in warm_up_model.CHANGES:
                notes.append(f"warm_up: say what to change, one of {', '.join(warm_up_model.CHANGES)}")
                continue
            targets = [session]
            if (op.apply_to or "").strip().lower() in ("rest_of_block", "block", "all"):
                targets += sorted(
                    (s for s in scratch.all_sessions()
                     if s.id != session.id and s.date > session.date
                     and s.status == SessionStatus.planned and s.prescriptions),
                    key=lambda s: s.date,
                )
            for target in targets:
                style = warm_up_model.changed(target.warm_up_style, change)
                if style is None or style == target.warm_up_style:
                    continue
                target.warm_up_style = style
                ops.append(DiffOp(
                    op=DiffOpType.set_warm_up, session_id=target.id, warm_up_style=style,
                    rationale=f"{session_edit.day_label(target.date)}: "
                              f"{warm_up_model.change_words(change)}",
                    evidence=[op.rationale] if op.rationale else [],
                ))
            continue

        if action in ("hard_efforts", "hard_effort", "hiit", "intervals"):
            from app.coach import hard_edit

            change = hard_edit.change_of(op.hard_efforts)
            if change is None:
                notes.append("hard_efforts: say 'add' or 'none'")
                continue
            sid = op.session_id if op.session_id in valid_sessions else None
            start, _week = _locate(scratch, sid) if sid else (None, None)
            found = hard_edit.changes(
                scratch, today, change=change, catalog=catalog,
                constraints=screen.constraints, user=user,
                from_day=start.date if start is not None else None)
            changed = 0
            for target in sessions_named(scratch, found):
                if emit_edit(target, found[target.id], op.rationale):
                    changed += 1
            if not changed:
                notes.append(
                    "hard_efforts: the workouts still to do already have them, or none can "
                    "take them; nothing changed" if change == hard_edit.ADD
                    else "hard_efforts: no workout still to do has hard efforts to take out")
            continue

        if action in ("stretches", "stretch", "stretching"):
            from app.coach import stretch_edit

            change = stretch_edit.change_of(op.stretches)
            if change is None:
                notes.append("stretches: say 'end_of_workouts' or 'none'")
                continue
            sid = op.session_id if op.session_id in valid_sessions else None
            start, _week = _locate(scratch, sid) if sid else (None, None)
            workouts = stretch_edit.workouts_to_do(
                scratch, today, start.date if start is not None else None)
            changed = 0
            for turn, target in enumerate(workouts):
                new = (stretch_edit.with_stretches(target, catalog=catalog,
                                                   constraints=screen.constraints,
                                                   user=user, turn=turn)
                       if change == stretch_edit.ADD
                       else stretch_edit.without_stretches(target, catalog))
                if new is not None and emit_edit(target, new, op.rationale):
                    changed += 1
            if not changed:
                notes.append(
                    "stretches: every workout still to do already ends with stretches"
                    if change == stretch_edit.ADD
                    else "stretches: no workout still to do has stretches to take out")
            continue

        if action == "skip_session":
            sid = op.session_id if op.session_id in valid_sessions else None
            if sid is None and op.prescription_id in valid_presc:
                sid = valid_presc[op.prescription_id]
            if sid is not None:
                ops.append(
                    DiffOp(
                        op=DiffOpType.set_session_status,
                        session_id=sid,
                        new_status=SessionStatus.skipped.value,
                        rationale=op.rationale or i18n._("Skipping this workout to recover."),
                    )
                )
            else:
                notes.append(f"skip_session: unknown or past session_id {op.session_id!r}" + _sessions_hint(context))
            continue

        if action in _SET_EXERCISES or action in _ADD_EXERCISE:
            sid = op.session_id if op.session_id in valid_sessions else None
            if sid is None and op.prescription_id in valid_presc:
                sid = valid_presc[op.prescription_id]
            if sid is None:
                notes.append(f"{action}: unknown or past session_id {op.session_id!r}" + _sessions_hint(context))
                continue
            if not op.exercises:
                notes.append(f"{action}: give the exercises")
                continue
            specs = op.exercises
            if action in _SET_EXERCISES and _finisher_only(scratch, sid, specs):
                # A finisher written as the session's whole list would wipe the workout
                # (live test 2026-11-30: a 3-round core circuit came back as the session's
                # only exercises, so the week lost its loaded work): it goes at the end.
                action = "add_exercise"

            if action in _SET_EXERCISES:
                def rewrite(session, week, specs=specs):
                    return session_edit.build_prescriptions(
                        specs, session.prescriptions, catalog, screen, notes,
                        deload=week.is_deload, label=session_edit.day_label(session.date),
                    )
                edit_session(sid, op, rewrite)
            else:
                def add(session, week, specs=specs, position=op.position):
                    have = {p.exercise_id: p for p in session.prescriptions}
                    fresh = []
                    moved: set[str] = set()
                    for p in session_edit.build_prescriptions(
                        [x.model_copy(update={"prescription_id": None}) for x in specs],
                        [], catalog, screen, notes, deload=week.is_deload,
                        label=session_edit.day_label(session.date),
                    ):
                        old = have.get(p.exercise_id)
                        if old is not None and old.actuals:
                            notes.append(f"{p.display_name} is already in that session")
                            continue
                        if old is not None:
                            # "…1 min plank" in a new finisher when the session already has
                            # a 40 s plank: the athlete's new one replaces it, here.
                            p.id = old.id
                            moved.add(old.id)
                        fresh.append(p)
                    if not fresh:
                        return None
                    out = [p.model_copy(deep=True) for p in session.prescriptions
                           if p.id not in moved]
                    # The added group keeps its own tag: an "A" finisher must not merge
                    # with an "A" superset it lands next to.
                    used = {p.superset_group for p in out if p.superset_group}
                    free = (c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c not in used)
                    retag: dict[str, str] = {}
                    for p in fresh:
                        if p.superset_group in used:
                            if p.superset_group not in retag:
                                retag[p.superset_group] = next(free)
                            p.superset_group = retag[p.superset_group]
                    at = len(out) if not position else max(0, min(len(out), position - 1))
                    result = out[:at] + fresh + out[at:]
                    session_edit.fix_supersets(result)
                    return result
                edit_session(sid, op, add)
            continue

        if op.prescription_id not in valid_presc:
            # Models invent ids ("deadlift_monday_3011") or pass an exercise id: find the
            # plan's exercise they mean by name and day before giving up on the op.
            found = resolve_prescription(scratch, context, op, catalog)
            if found not in valid_presc:
                notes.append(_unknown_presc_note(action, op, scratch, context))
                continue
            logger.info("short loop: resolved prescription_id %r -> %r",
                        op.prescription_id, found)
            op = op.model_copy(update={"prescription_id": found})
        sid = valid_presc[op.prescription_id]
        presc = _presc_by_id(scratch, op.prescription_id)
        ex = catalog.get(presc.exercise_id) if presc else None

        if action == "remove":
            pid = op.prescription_id
            edit_session(sid, op, lambda session, week, pid=pid: [
                p for p in session.prescriptions if p.id != pid
            ])
        elif action in _ADJUST:
            if all(v is None for v in (op.sets, op.rep_low, op.rep_high, op.rir,
                                       op.work_seconds, op.rest_seconds)):
                notes.append(
                    f"{action}: give sets, rep_low/rep_high, rir, work_seconds or rest_seconds"
                )
                continue
            pid = op.prescription_id

            def adjust(session, week, pid=pid, op=op):
                specs = [
                    session_edit.ExerciseSpec(
                        prescription_id=p.id, sets=op.sets, rep_low=op.rep_low,
                        rep_high=op.rep_high, rir=op.rir, work_seconds=op.work_seconds,
                        rest_seconds=op.rest_seconds,
                    ) if p.id == pid else session_edit.ExerciseSpec(prescription_id=p.id)
                    for p in session.prescriptions
                ]
                return session_edit.build_prescriptions(
                    specs, session.prescriptions, catalog, screen, notes,
                    deload=week.is_deload,
                )
            edit_session(sid, op, adjust)
        elif action == "swap":
            sub = None
            if op.swap_to:
                # The model's pick stands unless it can't: then it hears why and can choose
                # again, instead of being silently given something else.
                cand = session_edit.resolve_name(catalog, op.swap_to)
                why = (
                    "isn't in the exercise catalog (find_exercises lists real names)"
                    if cand is None else
                    "is the same exercise" if ex is not None and cand.id == ex.id else
                    screen.why_not(cand)
                )
                if why is not None:
                    alts = session_edit.safe_alternatives(catalog, screen, like=ex or cand)
                    # "; " between names: some have a comma ("Low Step-Up, Bottom Stair").
                    notes.append(
                        f"swap: {op.swap_to!r} {why}"
                        + (f"; these pass for {ex.name if ex else 'that slot'}: "
                           f"{'; '.join(a.name for a in alts)} (pick one as swap_to, "
                           "or remove the exercise)"
                           if alts else "; remove the exercise instead")
                    )
                    continue
                sub = cand
            elif ex is not None:
                avoid = _avoid_for(injuries)
                sub = _named_substitute(
                    catalog, ex, gentle=bool(region_muscles), avoid=avoid,
                    region_muscles=region_muscles, equipment=equipment,
                    exclude=lambda c: screen.constraints.never_reason(c) is not None,
                )
            if sub is not None:
                if presc is not None:
                    presc.exercise_id, presc.display_name = sub.id, sub.name
                ops.append(
                    DiffOp(
                        op=DiffOpType.swap_exercise,
                        session_id=sid,
                        prescription_id=op.prescription_id,
                        new_exercise_id=sub.id,
                        new_display_name=sub.name,
                        rationale=op.rationale
                        or (f"Swapped {ex.name} \u2192 {sub.name}." if ex else f"Swapped to {sub.name}."),
                    )
                )
            else:
                notes.append(f"swap: no suitable substitute for {ex.name if ex else 'that'}")
        elif action in ("ease", "harder"):
            delta = 1.0 if action == "ease" else -1.0
            if presc is not None and presc.intensity_value is not None:
                presc.intensity_value = max(0.0, presc.intensity_value + delta)
            ops.append(
                DiffOp(
                    op=DiffOpType.adjust_intensity, session_id=sid,
                    prescription_id=op.prescription_id, intensity_delta=delta,
                    rationale=op.rationale or (
                        i18n._("Made it a little easier.") if action == "ease"
                        else i18n._("Made it a little harder.")
                    ),
                )
            )
        else:
            notes.append(f"unknown action {op.action!r}")

    return PlanDiff(ops=ops, scope="session", rationale=proposal.reply or "", loop_type=LoopType.short)


def _weekday_in(text: str) -> int | None:
    import re

    for w in re.split(r"[^a-z]+", (text or "").lower()):
        for name, wd in _WEEKDAYS.items():
            if len(w) >= 3 and name.startswith(w):
                return wd
    return None


def resolve_prescription(
    plan: Plan, context: dict, op: ShortLoopOp, catalog: ExerciseCatalog,
) -> str | None:
    """The real prescription_id an op with an unknown one means, or None.

    Mistral often writes its own ids ("deadlift_monday_3011") or a catalog exercise id
    instead of the prescription_id it was given, so the op used to be dropped and the
    turn ran out of tool rounds with no card. We look for the plan exercise it names:
    the op's `exercise`, else the words of the id; within the op's session when that id
    is real, else on the weekday the id names, else the earliest upcoming session that
    has it. Only an unambiguous match counts."""
    offered = [s["session_id"] for s in context["sessions"]]
    by_id = {s.id: s for s in plan.all_sessions() if s.id in set(offered)}
    sessions = [by_id[sid] for sid in offered if sid in by_id]
    if op.session_id in by_id:
        sessions = [by_id[op.session_id]]
    else:
        wd = _weekday_in(op.prescription_id or "")
        if wd is None:
            wd = _weekday_in(op.session_id or "")
        if wd is not None:
            sessions = [s for s in sessions if s.date.weekday() == wd] or sessions
    sessions.sort(key=lambda s: s.date)

    hints = [h for h in (op.exercise, op.prescription_id) if h]
    for s in sessions:
        found = session_edit.match_prescription(s.prescriptions, hints, catalog)
        if found is not None:
            return found.id
    return None


def resolve_session_ref(context: dict, ref: str, today: date) -> str | None:
    """The offered session a made-up session_id means: an ISO date in it, else a weekday
    word (the next upcoming session on that day). None when nothing offered matches."""
    import re

    sessions = sorted(context["sessions"], key=lambda s: s["date"])
    m = re.search(r"\d{4}-\d{2}-\d{2}", ref)
    if m:
        hits = [s for s in sessions if s["date"] == m.group(0)]
        return hits[0]["session_id"] if len(hits) == 1 else None
    wd = _weekday_in(ref)
    if wd is None:
        return None
    hits = [s for s in sessions
            if date.fromisoformat(s["date"]).weekday() == wd
            and date.fromisoformat(s["date"]) >= today]
    return hits[0]["session_id"] if hits else None


def _finisher_only(plan: Plan, sid: str, specs: list[ExerciseSpec]) -> bool:
    """A set_exercises list that is only new timed work (a core circuit, a plank) for a
    session with loaded exercises: the coach meant to add a finisher, not to replace the
    whole workout with it. Keeping any exercise of the session, or one untimed entry,
    means a real rewrite."""
    session, _ = _locate(plan, sid)
    if session is None or not specs:
        return False
    if not any(not p.work_seconds for p in session.prescriptions):
        return False
    have = {p.id for p in session.prescriptions}
    # A new "1 min plank" when the session has a 40 s plank is still a finisher: the add
    # path moves the plank there.
    return all(spec.work_seconds and spec.prescription_id not in have for spec in specs)


def _sessions_hint(context: dict, limit: int = 6) -> str:
    """The next sessions by date with their real ids, so the next round can pick one."""
    sessions = sorted(context["sessions"], key=lambda s: s["date"])[:limit]
    if not sessions:
        return "; there are no upcoming planned sessions"
    listed = "; ".join(
        f"{date.fromisoformat(s['date']).strftime('%a %d %b')} = {s['session_id']}"
        for s in sessions
    )
    return f"; upcoming sessions (session_id): {listed}"


def _unknown_presc_note(action: str, op: ShortLoopOp, plan: Plan, context: dict) -> str:
    """Say which ids are real, so the next round can use one instead of guessing again."""
    note = f"{action}: unknown prescription_id {op.prescription_id!r}"
    offered = {s["session_id"] for s in context["sessions"]}
    session = next((s for s in plan.all_sessions()
                    if s.id == op.session_id and s.id in offered), None)
    if session is not None and session.prescriptions:
        listed = "; ".join(f"{p.display_name} = {p.id}" for p in session.prescriptions)
        note += f"; that session's prescription_ids: {listed}"
    else:
        note += "; copy a prescription_id from get_plan, or name the exercise in `exercise`"
    return note


def _presc_by_id(plan: Plan, presc_id: str):
    for s in plan.all_sessions():
        for p in s.prescriptions:
            if p.id == presc_id:
                return p
    return None


def _avoid_for(injuries: tuple[str, ...]) -> set[MovementPattern]:
    avoid: set[MovementPattern] = set()
    for part in injuries:
        avoid |= _REGION_AVOID.get(part, set())
    return avoid


def _sub_ok(cand, original, region_muscles: set[str], equipment: list[str] | None) -> bool:
    """A model-named substitute is acceptable if it exists, isn't the same exercise, isn't a
    plyo/cardio drop-in, is equipment-available, and \u2014 for a sore region \u2014 doesn't load it."""
    if cand is None or (original is not None and cand.id == original.id):
        return False
    if (cand.category or "").lower() in _UNSAFE_SUB_CATEGORIES:
        return False
    if region_muscles and _loads_region(cand, region_muscles):
        return False
    return fits(cand, equipment)


def propose_short_loop(
    plan: Plan,
    catalog: ExerciseCatalog,
    gateway,
    message: str,
    body_parts: tuple[str, ...],
    *,
    equipment: list[str] | None = None,
    recent_dialogue: list[dict] | None = None,
    on=None,
    user=None,
    inputs=None,
) -> PlanDiff:
    """LLM-proposed short-loop edit (DESIGN \u00a77). The model resolves intent (which session, which
    exercise, what action) from the message + upcoming plan context, and drafts typed ops; the
    disposer validates them. `body_parts` are the regions to keep safe (from the screen and/or
    known injuries). No LLM (or unusable model output) raises — there is no deterministic
    fallback for chat."""
    injuries = tuple(dict.fromkeys(body_parts))  # de-dupe, keep order
    context = short_loop_context(
        plan, catalog, equipment=equipment, injuries=list(injuries), on=on
    )
    if context is None:
        return PlanDiff(scope="session", rationale=i18n._("There's no upcoming workout to adjust."), loop_type=LoopType.short)

    system = (
        "You are an experienced strength coach adjusting a client's EXISTING training plan in "
        "response to an in-the-moment message. Today's date is "
        + clock.today().isoformat()
        + ". You are given the upcoming plan as JSON: each "
        "session has an id, date, weekday and week number, and each prescription has an id, "
        "exercise name, movement pattern, muscles worked, and equipment. Resolve the user's "
        "intent yourself from natural language \u2014 which session(s) they mean (they may say a "
        "weekday like 'wednesday', 'first week', or nothing \u2192 the next session), which "
        "exercise(s), and what to do. For each change emit one op with the REAL session_id / "
        "prescription_id from the context and an action: 'set_exercises' (the session's "
        "complete new exercise list in `exercises`: keep one by prescription_id, add one by "
        "catalog name, with sets/rep_low/rep_high/rir as you judge best; anything left out "
        "is removed), 'add_exercise', 'adjust' (sets/reps/rir of one exercise), 'remove', "
        "'swap' (set swap_to to a real catalog exercise that spares any sore area; "
        "machine/cable is gentler), 'ease' (reduce intensity), 'harder' (increase "
        "intensity), or 'skip_session'. A change of emphasis ('more arms', 'shorter') means "
        "reshaping the session with set_exercises, not only swapping like for like. If the "
        "message is NOT a request to change the plan "
        "(e.g. 'no that's it', 'thanks', a question), set is_edit=false and ops=[] and just "
        "reply conversationally. Don't touch what the user didn't ask about. Never invent "
        "ids. Keep a "
        "short, warm reply explaining what you changed (or why nothing changed). "
        + red_flags.PROMPT_RULES
        + f" If the message has a red flag, set health_concern ({red_flags.MODEL_KINDS}) "
        "and health_quote (their exact words), with ops=[]."
    )
    history = list(recent_dialogue or [])
    user_msg = (
        f"User said: {message!r}\n\n"
        f"Sore/affected areas to protect: {list(injuries) or 'none mentioned'}\n\n"
        f"Upcoming plan (JSON):\n{json.dumps(context, indent=2, default=str)}"
    )
    proposal, _ = gateway.complete_json(
        schema=ShortLoopProposal,
        messages=history + [{"role": "user", "content": user_msg}],
        feature=Feature.adaptation,
        system=reply_language.add(system),
        max_tokens=3072,
    )
    if proposal is None:
        # No deterministic fallback: an unusable model reply means no answer, not a
        # scripted one.
        raise LLMUnusableError("short-loop model output was unusable")
    if proposal.health_concern and red_flags.quoted(message, proposal.health_quote,
                                                        proposal.health_concern):
        raise HealthConcernError(proposal.health_concern)
    diff = _resolve_short_loop(
        plan, catalog, proposal, context, injuries=injuries, equipment=equipment,
        user=user, inputs=inputs, asked=proposal.asked_for,
    )
    # Carry the model's conversational reply even when it decided nothing needed changing.
    if not diff.ops and proposal.reply:
        diff.rationale = proposal.reply
    # Add loop type for evidence trails (DESIGN.md)
    diff.loop_type = LoopType.short
    return diff


# --------------------------------------------------------------- medium loop
def _latest_actual(presc: Prescription):
    return presc.actuals[-1] if presc.actuals else None


#: HRV readiness (z vs the 28-day baseline) at or below this means recovery is stretched.
RECOVERY_SUPPRESSED_Z = -1.0


def _ease_upcoming(plan: Plan, as_of: date, rationale: str) -> list[DiffOp]:
    """−1 set on the main lift of each upcoming session in the next 7 days (one op per
    session, never below 2 sets): the capped, reversible way to back off (§9 guardrail)."""
    ops: list[DiffOp] = []
    for session in plan.all_sessions():
        if session.status != SessionStatus.planned or not 0 <= (session.date - as_of).days < 7:
            continue
        main = next((p for p in session.prescriptions if p.sets > MIN_SETS), None)
        if main is None or any(p.reviewed_on for p in session.prescriptions):
            continue  # nothing to take off, or a review already changed this workout
        ops.append(DiffOp(
            op=DiffOpType.adjust_sets, session_id=session.id, prescription_id=main.id,
            sets_delta=-MAX_SETS_CHANGE_PER_PASS, rationale=rationale,
        ))
    return ops


def _remaining(plan: Plan, exercise_id: str, as_of: date) -> list[tuple[Session, Prescription]]:
    """Where the plan still has this exercise, from `as_of` on, lighter weeks aside."""
    return [(s, p) for b in plan.blocks for w in b.weeks if not w.is_deload for s in w.sessions
            if s.status == SessionStatus.planned and not s.ad_hoc and s.date >= as_of
            for p in s.prescriptions if p.exercise_id == exercise_id]


def _sets_ops(targets: list[tuple[Session, Prescription]], delta: int, rationale: str,
              evidence: list[str] | None = None) -> list[DiffOp]:
    return [DiffOp(op=DiffOpType.adjust_sets, session_id=s.id, prescription_id=p.id,
                   sets_delta=delta, rationale=rationale, evidence=evidence or [])
            for s, p in targets if delta > 0 or p.sets > MIN_SETS]


def _since_review(plan: Plan, exercise_id: str) -> date | None:
    """The day a review last changed this exercise's sets: what was logged up to then is
    already acted on."""
    return max((p.reviewed_on for s in plan.all_sessions() for p in s.prescriptions
                if p.exercise_id == exercise_id and p.reviewed_on), default=None)


def propose_medium_loop(
    plan: Plan,
    catalog: ExerciseCatalog,
    *,
    hrv_readiness_z: float | None = None,
    as_of: date | None = None,
    forecast_status: list[LiftStatus] | None = None,
    window_minutes: int | None = None,
) -> PlanDiff:
    """Read accumulated Actuals (+ recovery) and propose a block-level progression/regression
    diff: what changes is the exercise in every workout still to do (lighter weeks aside),
    never a workout already done.

    Signals (per exercise, over its logged sessions since a review last changed it, so the
    same workouts never move the plan twice):
      * consistently at/above the top of the prescribed rep range, RPE ≤ 8 → add a set
        (progress), capped at +1/pass.
      * consistently RPE ≥ 9.5 → remove a set (back off).
    Hysteresis: needs ≥ MIN_SESSIONS_FOR_SIGNAL corroborating logged sessions before acting,
    so one good/bad day never whipsaws the plan.

    Added sets go in one exercise at a time, the clearest signal first, and only while the
    plan's checks pass and the workouts stay within the athlete's usual length
    (`window_minutes`; unknown: the plan's longest workout): seven exercises progressing at once don't make every workout a
    quarter of an hour longer.

    Forecasts (`forecast_status`, from `forecast.check`): a lift ahead of its band gets a set
    on its next workout (unless recovery is low); one below it for 2+ weeks running names the
    visible cause first and then eases a set on its next workout, except when the cause is
    only missed sessions (showing up is the fix, not a lighter dose).

    Recovery gates progression: when HRV readiness is ≥ 1 SD under baseline
    (`hrv_readiness_z`), no set is added and the coming week's main lifts ease off: the
    logged sets can look fine while the athlete is overreaching (§9 medium loop inputs).
    Missing a third or more of the sessions so far (and at least two) eases the coming
    week the same way instead of only saying so.

    The rationale is one short line per kind of change, however many exercises change (each op
    keeps its own reason, for the exercise's "Why?"); the review card has their names.
    """
    from app.coach import session_length

    as_of = as_of or clock.today()
    suppressed = hrv_readiness_z is not None and hrv_readiness_z <= RECOVERY_SUPPRESSED_Z

    # Logged performance by exercise_id across the plan's done sessions.
    hits: dict[str, list] = {}
    skipped = 0
    enough = False  # an exercise logged often enough to judge
    for session in plan.all_sessions():
        if session.status == SessionStatus.skipped:
            skipped += 1
        if session.status != SessionStatus.done:
            continue
        for presc in session.prescriptions:
            a = _latest_actual(presc)
            if a is not None:
                hits.setdefault(presc.exercise_id, []).append((session.date, presc, a))

    raises: list[tuple[int, str, list[DiffOp]]] = []  # times, exercise, ops
    ops: list[DiffOp] = []
    lowered: list[str] = []
    touched: set[str] = set()
    for exercise_id, logged in hits.items():
        enough = enough or len(logged) >= MIN_SESSIONS_FOR_SIGNAL
        since = _since_review(plan, exercise_id)
        records = [(p, a) for day, p, a in logged if since is None or day > since]
        if len(records) < MIN_SESSIONS_FOR_SIGNAL:
            continue  # not enough corroboration yet (anti-whipsaw)
        beat_top = 0
        maxed_rpe = 0
        for presc, a in records:
            top = presc.rep_high or presc.rep_low
            if a.reps is not None and top is not None and a.reps >= top and (a.rpe or 0) <= 8:
                beat_top += 1
            if (a.rpe or 0) >= 9.5:
                maxed_rpe += 1
        targets = _remaining(plan, exercise_id, as_of)
        name = i18n_content.exercise_name(exercise_id, records[-1][0].display_name)
        if beat_top >= MIN_SESSIONS_FOR_SIGNAL:
            found = _sets_ops(targets, MAX_SETS_CHANGE_PER_PASS, i18n._(
                "You did all your reps on {exercise} {times} times, so it gets one more set.",
                exercise=name, times=beat_top))
            if found:
                raises.append((beat_top, exercise_id, found))
        elif maxed_rpe >= MIN_SESSIONS_FOR_SIGNAL:
            found = _sets_ops(targets, -MAX_SETS_CHANGE_PER_PASS, i18n._(
                "{exercise} has been an all-out effort {times} times, so I'm taking off a set "
                "to protect your recovery.", exercise=name, times=maxed_rpe))
            if found:
                ops.extend(found)
                lowered.append(name)
                touched.add(exercise_id)

    elapsed = sum(1 for s_ in plan.all_sessions() if s_.date < as_of)
    missed_a_lot = skipped >= MIN_SESSIONS_FOR_SIGNAL and skipped * 3 >= max(1, elapsed)
    said: list[str] = []
    if (suppressed or missed_a_lot) and not ops:
        reason = (
            i18n._("Your recovery readings are well below your usual, so I'm easing this week "
                   "to let you recover.") if suppressed
            else i18n._("You missed {skipped} of {elapsed} workouts so far, so I'm easing back "
                        "in this week rather than piling on.", skipped=skipped, elapsed=elapsed)
        )
        if eased := _ease_upcoming(plan, as_of, reason):
            ops.extend(eased)
            said.append(reason)

    # Their usual length, else the longest workout the plan has for them.
    window = window_minutes or max(
        (s.estimated_minutes for s in plan.all_sessions() if s.status == SessionStatus.planned),
        default=None)

    def fits(more: list[DiffOp]) -> bool:
        diff = PlanDiff(ops=[*ops, *more], scope="block", loop_type=LoopType.medium)
        result = validate_and_apply(plan, diff, catalog, today=as_of)
        return result.applied and not session_length.check(
            plan, result.plan, diff, window, catalog)[1]

    raised: list[str] = []
    held = suppressed and bool(raises)
    if not suppressed:
        for _times, exercise_id, found in sorted(raises, key=lambda r: -r[0]):
            if fits(found):
                ops.extend(found)
                raised.append(i18n_content.exercise_name(exercise_id, _name_in(plan, exercise_id)))
                touched.add(exercise_id)
    if lowered:
        said.append(i18n._("{exercise} took everything you had: one set fewer.", exercise=lowered[0]) if len(lowered) == 1
            else i18n._("{n} exercises took everything you had: one set fewer each.", n=len(lowered)))
    if raised:
        said.insert(0, i18n._("You did all your reps on {exercise}: one more set.", exercise=raised[0]) if len(raised) == 1
            else i18n._("You did all your reps on {n} exercises: one more set each.", n=len(raised)))
    if held and not said:
        said.append(i18n._("No extra sets while your recovery is low."))
    if forecast_status:
        said += _forecast_ops(plan, forecast_status, ops, touched, as_of,
                              fits=None if suppressed else fits)

    if not ops and _only_lighter_weeks_left(plan, as_of):
        said.append(i18n._("Only your lighter week is left. Nothing to change."))
    rationale = "\n".join(said) or (
        i18n._("Your plan suits you right now. Nothing to change.") if enough
        else i18n._("Not enough recent workouts to suggest a change yet. Keep logging them."))
    return PlanDiff(ops=ops, scope="block", rationale=rationale, evidence=[], loop_type=LoopType.medium)


def _only_lighter_weeks_left(plan: Plan, as_of: date) -> bool:
    left = [w.is_deload for b in plan.blocks for w in b.weeks for s in w.sessions
            if s.status == SessionStatus.planned and not s.ad_hoc and s.date >= as_of]
    return bool(left) and all(left)


def _name_in(plan: Plan, exercise_id: str) -> str:
    return next((p.display_name for s in plan.all_sessions() for p in s.prescriptions
                 if p.exercise_id == exercise_id), exercise_id)


def _forecast_ops(plan: Plan, statuses: list[LiftStatus], ops: list[DiffOp], touched: set[str],
                  as_of: date, *, fits: Callable[[list[DiffOp]], bool] | None) -> list[str]:
    """Expected vs actual (DESIGN.md §9 forecasts) on top of the per-session signals: adds to
    `ops` and returns what to say. `fits`: whether more sets have room (None: no set is added,
    recovery is low). A next workout a review already changed is left alone."""
    from app.coach.forecast import is_missed_cause

    ahead: list[str] = []
    eased: list[LiftStatus] = []
    behind: list[LiftStatus] = []
    for st in statuses:
        if st.exercise_id in touched:
            continue
        nxt = min(_remaining(plan, st.exercise_id, as_of), key=lambda t: t[0].date, default=None)
        if nxt is not None and nxt[1].reviewed_on is not None:
            continue
        if st.ahead_confirmed and nxt is not None and fits is not None:
            found = _sets_ops([nxt], MAX_SETS_CHANGE_PER_PASS,
                              st.text + " " + i18n._("Adding a set on the next workout."),
                              [f"forecast:{st.exercise_id}:ahead"])
            if fits(found):
                ops.extend(found)
                ahead.append(st.lift)
        elif st.behind:
            only_missed = bool(st.causes) and all(is_missed_cause(c) for c in st.causes)
            found = [] if only_missed or nxt is None else _sets_ops(
                [nxt], -MAX_SETS_CHANGE_PER_PASS,
                st.text + " " + i18n._("Easing a set on the next workout."),
                [f"forecast:{st.exercise_id}:below"])
            ops.extend(found)
            (eased if found else behind).append(st)
    said: list[str] = []
    if ahead:
        said.append(i18n._("{exercise} is going better than planned: one more set next time.", exercise=ahead[0]) if len(ahead) == 1
            else i18n._("{n} exercises are going better than planned: one more set each next time.", n=len(ahead)))
    if eased:
        said.append(i18n._("{exercise} is going slower than planned: one set fewer next time.", exercise=eased[0].lift) if len(eased) == 1
            else i18n._("{n} exercises are going slower than planned: one set fewer each next time.", n=len(eased)))
    if behind:
        said.append(i18n._("{exercise} is going slower than planned.", exercise=behind[0].lift) if len(behind) == 1
            else i18n._("{n} exercises are going slower than planned.", n=len(behind)))
    if causes := list(dict.fromkeys(c for st in [*eased, *behind] for c in st.causes)):
        said.append(i18n._("Likely why: {causes}.", causes="; ".join(causes)))
    return said


def propose_long_loop(
    plan: Plan,
    catalog: ExerciseCatalog,
    profile: AthleteProfile | None = None,
    historical_plans: list[Plan] | None = None,
    as_of: date | None = None,
) -> PlanDiff | None:
    """Propose long loop adjustments (DESIGN.md §9).
    
    The long loop performs:
    - Profile re-estimation
    - Long-term capacity trend analysis
    - Detraining detection
    - Feeds updated PlanningInputs to the planner
    
    Args:
        plan: Current plan
        catalog: Exercise catalog
        profile: Current athlete profile (optional)
        historical_plans: Historical plans for trend analysis (optional)
        as_of: Date to analyze as of (optional)
        
    Returns:
        PlanDiff with long loop adjustments, or None if no adjustments needed
    """

    from app.coach.profile import AthleteProfile
    
    engine = LongLoopEngine()
    
    # If we have a profile, use it
    if profile is None:
        # Create a minimal profile for offline testing
        from app.coach.profile import AthleteProfile
        profile = AthleteProfile()
    
    result = engine.analyze(profile, plan, historical_plans, as_of)
    
    if result.diff is None:
        return None
    
    # Ensure the diff has the correct loop type
    result.diff.loop_type = LoopType.long
    
    return result.diff


