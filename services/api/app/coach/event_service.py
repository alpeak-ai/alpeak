"""Recording planned events and offering the ways to fit the plan around them (DESIGN.md §9
planned events). Shared by the API (`/plans/{id}/events`) and the coach's `plan_event` tool.

An event is a fact, not a plan change: it is saved straight away (version-checked, like a
logged workout). What it does to the sessions is a proposal: the rescheduler's options come
back as one card; the best way is saved at once, and another way on the card replaces it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING

from app import clock, i18n
from app.coach import away, days, events, plan_service, rescheduler
from app.coach.schemas import AdaptPreviewOut, RescheduleOptionOut
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import (
    Plan,
    PlannedEvent,
    ProfileTrait,
    SessionStatus,
    TraitSource,
    TraitStatus,
)
from app.models.common import utcnow
from app.models.diff import DiffOp, DiffOpType, PlanDiff

if TYPE_CHECKING:
    from app.coach.week_writer import Written

logger = logging.getLogger(__name__)


@dataclass
class Recorded:
    plan: Plan
    added: list[PlannedEvent]
    reschedule: rescheduler.Reschedule
    recurring: bool = False
    replaced: list[str] = field(default_factory=list)
    kept: list[PlannedEvent] = field(default_factory=list)  # older days that still hold


def record(repo: Repository, catalog: ExerciseCatalog, plan_id: str, event: PlannedEvent, *,
           every_week: bool = False, today: date | None = None) -> Recorded:
    """Put `event` on the plan (with a copy every week to the end of the block when
    `every_week`, and the weekly pattern kept as a declared trait for the next block), then
    work out the ways to fit the weeks it touches (`days.fit`). A day record (a day off,
    other equipment, less time) replaces older ones only on the days it names
    (`days.make_room`); the workouts those changed go back first. Raises
    PlanNotFoundError / PlanVersionConflict."""
    from app.models import LoopType, PlanDiff

    today = today or clock.today()
    added: list[PlannedEvent] = []
    replaced: list[str] = []
    kept: list[PlannedEvent] = []
    if away.is_away(event) or days.is_day_record(event):
        every_week = False  # days away or off are never weekly
    if not every_week:
        current = repo.get_plan(plan_id)
        if current is not None:
            event, hit, kept = days.make_room(current, event)
            replaced = [e.id for e in hit]
            back = days.restore_ops(current, hit, today)
            if back:
                plan_service.apply_diff_versioned(
                    repo, catalog, plan_id,
                    PlanDiff(ops=back, scope="block", rationale=back[0].rationale,
                             loop_type=LoopType.manual),
                    expected_version=current.version)
    event = event.model_copy(update={"originals": {}})

    def _mut(p: Plan) -> None:
        p.events = [e for e in p.events if e.id not in replaced]
        batch = events.weekly_copies(p, event) if every_week else [event]
        added[:] = events.add_events(p, batch)
        events.add_events(p, kept)
        p.version += 1
        p.updated_at = utcnow()

    plan = plan_service.update_plan(repo, plan_id, _mut)
    if every_week and added:
        remember_recurring(repo, plan.user_id, added[0])
    first = added[0] if added else event
    fitted = days.fit(repo, catalog, plan, first, also=kept, today=today)
    if fitted.originals:
        plan = _keep_originals(repo, plan_id, fitted.originals)
    return Recorded(plan=plan, added=added, recurring=every_week, replaced=replaced,
                    kept=kept, reschedule=clear_days_off(plan, fitted.reschedule, catalog,
                                                         today))


class GaveUp(Exception):
    """The week writer couldn't write the weeks: nothing was saved."""


def write_days(repo: Repository, catalog: ExerciseCatalog, gateway, turns, user_id: str,
               plan: Plan, said: str, *, through: date | None = None,
               today: date | None = None, add: list[PlannedEvent] | None = None,
               drop: set[str] | None = None) -> Written | None:
    """The weeks written again by the week writer (app/coach/week_writer.py) with `said` as
    the newest note about their days: the plan with its notes and days saved, and the card
    (not applied yet). None when the writer isn't theirs or the model can't answer now
    (keyless install, allowance used up): the day records answer then. Raises GaveUp
    (nothing saved), TurnRefusedError, PlanVersionConflict."""
    from app.coach import week_writer
    from app.llm.gateway import LLMNotConfiguredError, LLMUnusableError

    if not week_writer.available(repo, gateway, user_id):
        return None
    try:
        with turns.turn(user_id):
            w = week_writer.write(repo, catalog, gateway, plan, said,
                                  today=today or clock.today(), through=through, add=add,
                                  drop=drop)
    except week_writer.WriterGaveUp as exc:
        logger.warning("week writer gave up, week left as it was: %s", exc)
        raise GaveUp(str(exc)) from exc
    except LLMUnusableError as exc:
        raise GaveUp(str(exc)) from exc
    except LLMNotConfiguredError:
        return None
    keep_weekly(repo, user_id, plan, w.plan, add, drop)
    return w


def keep_weekly(repo: Repository, user_id: str, before: Plan, after: Plan,
                add: list[PlannedEvent] | None, drop: set[str] | None) -> None:
    """A weekly sport put on or taken off is also kept for the next plan, or forgotten
    (the planner builds around the `recurring_events` trait)."""
    if add and add[0].series:
        remember_recurring(repo, user_id, add[0])
    for series in {e.series for e in before.events if drop and e.id in drop and e.series}:
        if not any(e.series == series for e in after.events):
            forget_recurring(repo, user_id, series)


def written(plan: Plan, first: date, last: date) -> list[PlannedEvent]:
    """The days the writer saved between `first` and `last`."""
    return [e for e in plan.events if e.note == "written" and not e.series
            and e.date <= last and (e.end_date or e.date) >= first]


def stranded(plan: Plan, today: date) -> list:
    """Open workouts from today on that sit on a day they said they can't train."""
    off = [e for e in plan.events if e.unavailable]
    return [s for s in plan.all_sessions()
            if s.date >= today and s.status in (SessionStatus.planned, SessionStatus.synced)
            and any(e.covers(s.date) for e in off)]


def clear_days_off(plan: Plan, r: rescheduler.Reschedule, catalog: ExerciseCatalog,
                   today: date) -> rescheduler.Reschedule:
    """Every way on the card leaves no workout on a day they can't train: a workout a way
    leaves there is skipped with it (or one way skipping them, when there was none). It
    follows what they said, so the checks this goes past are accepted."""
    from app.coach import adaptation, safety

    def _clear(ops: list[DiffOp], accepted: list[str]) -> tuple[list[DiffOp], list[str]]:
        after = adaptation.apply_diff(plan, PlanDiff(ops=ops), catalog) if ops else plan
        left = stranded(after, today)
        if not left:
            return ops, accepted
        why = i18n._("You can't train that day.")
        ops = [*ops, *(DiffOp(op=DiffOpType.set_session_status, session_id=x.id,
                              new_status=SessionStatus.skipped.value, rationale=why)
                       for x in left)]
        done = adaptation.apply_diff(plan, PlanDiff(ops=ops), catalog)
        return ops, sorted(set(accepted) | set(safety.validate_plan(done, catalog, today=today)))

    def _changes(ops: list[DiffOp], accepted: list[str]) -> list:
        done = adaptation.validate_and_apply(plan, PlanDiff(ops=ops), catalog, today=today,
                                             accepted=set(accepted))
        return rescheduler.changed_workouts(done.plan, ops) if done.applied else []

    if not r.options:
        if not stranded(plan, today):
            return r
        ops, accepted = _clear([], [])
        r.options = [rescheduler.Option(
            kind="skip", label=i18n._("Skip the workouts on the days you can't train"),
            ops=ops, recommended=True, accepted=accepted,
            changes=_changes(ops, accepted), score=days._score(plan, ops))]
        r.fits = False
        return r
    for o in r.options:
        ops, accepted = _clear(list(o.ops), list(o.accepted))
        if len(ops) != len(o.ops):
            o.ops, o.accepted = ops, accepted
            o.changes = _changes(ops, accepted)
    return r


def fit_now(repo: Repository, catalog: ExerciseCatalog, user_id: str, plan: Plan,
            event: PlannedEvent, today: date | None = None) -> AdaptPreviewOut:
    """Fit the weeks around an event already on the plan and save the best way straight
    away, with Undo (a day off that still had a workout on it, from before every way
    cleared its days)."""
    from app.coach import change_commit

    today = today or clock.today()
    plan, r = options(repo, catalog, plan, event, today=today)
    preview = preview_out(plan, r)
    if preview.ops:
        saved = change_commit.commit(repo, catalog, user_id, preview)
        if saved is not None:
            return saved
    # The best way no longer saves (the plan moved on): those days are cleared on their own.
    now = repo.get_plan(plan.id) or plan
    if not stranded(now, today):
        return preview
    bare = clear_days_off(now, rescheduler.Reschedule(event=event), catalog, today)
    only = preview_out(now, bare)
    return change_commit.commit(repo, catalog, user_id, only) or only


def _keep_originals(repo: Repository, plan_id: str,
                    originals: dict[str, dict[str, list]]) -> Plan:
    def _mut(p: Plan) -> None:
        if days.save_originals(p, originals):
            p.version += 1
            p.updated_at = utcnow()

    return plan_service.update_plan(repo, plan_id, _mut)


def options(repo: Repository, catalog: ExerciseCatalog, plan: Plan, event: PlannedEvent, *,
            today: date | None = None) -> tuple[Plan, rescheduler.Reschedule]:
    """The ways to fit the weeks of an event already on the plan, recomputed now from the
    days as they stand (`days.fit`), with the plan they apply to."""
    if events.refresh_muscles([e.model_copy() for e in plan.events]):
        plan = _refresh_muscles(repo, plan.id)
        event = next((e for e in plan.events if e.id == event.id), event)
    fitted = days.fit(repo, catalog, plan, event, today=today)
    if fitted.originals:
        plan = _keep_originals(repo, plan.id, fitted.originals)
    return plan, clear_days_off(plan, fitted.reschedule, catalog, today or clock.today())


def _refresh_muscles(repo: Repository, plan_id: str) -> Plan:
    """Save the muscles of sports saved with none (`events.refresh_muscles`), so the plan,
    the coach and the event row all read the same."""
    def _mut(p: Plan) -> None:
        if events.refresh_muscles(p.events):
            p.version += 1
            p.updated_at = utcnow()

    return plan_service.update_plan(repo, plan_id, _mut)




def remove(repo: Repository, plan_id: str, event_id: str, *, series: bool = False,
           catalog: ExerciseCatalog | None = None) -> tuple[Plan, list[PlannedEvent]]:
    """Take an event (or its whole weekly series) off the plan; a weekly series also leaves
    the declared trait, so the next block stops planning around it. An away stretch puts
    back the workouts it changed first."""
    gone: list[PlannedEvent] = []
    _restore_away(repo, catalog, plan_id, event_id)

    def _mut(p: Plan) -> None:
        gone[:] = events.remove_event(p, event_id, series=series)
        if gone:
            p.version += 1
            p.updated_at = utcnow()

    plan = plan_service.update_plan(repo, plan_id, _mut)
    if series:
        for s in {e.series for e in gone if e.series}:
            forget_recurring(repo, plan.user_id, s)
    return plan, gone


def _restore_away(repo: Repository, catalog: ExerciseCatalog | None, plan_id: str,
                  event_id: str) -> None:
    from app.models import LoopType, PlanDiff

    plan = repo.get_plan(plan_id)
    event = next((e for e in plan.events if e.id == event_id), None) if plan else None
    if plan is None or event is None or not event.originals:
        return
    ops = away.restore_ops(plan, event)
    if not ops:
        return
    if catalog is None:
        from app.data.exercise_db import get_catalog
        catalog = get_catalog()
    result = plan_service.apply_diff_versioned(
        repo, catalog, plan_id,
        PlanDiff(ops=ops, scope="block", rationale=ops[0].rationale,
                 loop_type=LoopType.manual),
        expected_version=plan.version)
    if not result.applied:
        logger.info("away workouts not put back: %s", result.rejected_reason)


def _recurring_trait(repo: Repository, user_id: str) -> ProfileTrait | None:
    return next((t for t in repo.list_traits(user_id) if t.key == events.RECURRING_KEY
                 and t.source == TraitSource.declared
                 and t.status not in (TraitStatus.rejected, TraitStatus.superseded)), None)


def remember_recurring(repo: Repository, user_id: str, event: PlannedEvent) -> ProfileTrait:
    """Keep a weekly event as the declared `recurring_events` trait (one entry per series;
    the same activity on the same weekday replaces the older entry)."""
    existing = _recurring_trait(repo, user_id)
    value = dict(existing.value) if existing is not None and isinstance(existing.value, dict) \
        else {}
    entry = events.recurring_entry(event)
    value = {k: v for k, v in value.items() if not (
        isinstance(v, dict) and v.get("weekday") == entry["weekday"]
        and str(v.get("activity", "")).lower() == event.activity.lower())}
    value[event.series or event.id] = entry
    trait = ProfileTrait(
        user_id=user_id, key=events.RECURRING_KEY, value=value, source=TraitSource.declared,
        confidence=1.0, status=TraitStatus.active,
        evidence=[*(existing.evidence[-4:] if existing else []), f"event:{event.id}"],
        first_seen=existing.first_seen if existing is not None else utcnow(),
        last_seen=utcnow(), metadata={"from": "planned_event"},
    )
    return repo.save_trait(trait)


def forget_recurring(repo: Repository, user_id: str, series: str) -> None:
    existing = _recurring_trait(repo, user_id)
    if existing is None or not isinstance(existing.value, dict) or series not in existing.value:
        return
    value = {k: v for k, v in existing.value.items() if k != series}
    repo.save_trait(existing.model_copy(update={"value": value, "last_seen": utcnow()}))


def preview_out(plan: Plan, r: rescheduler.Reschedule) -> AdaptPreviewOut:
    """The rescheduler's options as the card the client applies (recommended first)."""
    best = next((o for o in r.options if o.recommended), None)
    return AdaptPreviewOut(
        plan_id=plan.id,
        loop="short",
        scope="block" if r.event.series else "session",
        rationale=r.rationale or r.note,
        ops=[op.model_dump(mode="json") for op in best.ops] if best is not None else [],
        applicable=True,
        expected_version=plan.version,
        accepted=list(best.accepted) if best is not None else [],
        event=r.event.model_dump(mode="json"),
        options=[RescheduleOptionOut(
            kind=o.kind, label=o.label, summary=o.summary,
            ops=[op.model_dump(mode="json") for op in o.ops], recommended=o.recommended,
            score=o.score.model_dump(),
            changes=[c.model_dump(mode="json") for c in o.changes],
            accepted=list(o.accepted),
        ) for o in r.options],
        note=r.note,
    )
