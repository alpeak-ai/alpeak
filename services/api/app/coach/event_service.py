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

from app.coach import away, events, plan_service, rescheduler
from app.coach.schemas import AdaptPreviewOut, RescheduleOptionOut
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import Plan, PlannedEvent, ProfileTrait, TraitSource, TraitStatus
from app.models.common import utcnow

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
    work out the options. Raises PlanNotFoundError / PlanVersionConflict."""
    today = today or date.today()
    added: list[PlannedEvent] = []
    replaced: list[str] = []
    kept: list[PlannedEvent] = []
    if not every_week:
        event, replaced, kept = _make_room(repo, catalog, plan_id, event)

    def _mut(p: Plan) -> None:
        p.events = [e for e in p.events if e.id not in replaced]
        batch = events.weekly_copies(p, event) if every_week else [event]
        added[:] = events.add_events(p, batch)
        events.add_events(p, kept)
        p.version += 1
        p.updated_at = utcnow()

    if away.is_away(event):
        every_week = False  # a stretch away is never weekly
    plan = plan_service.update_plan(repo, plan_id, _mut)
    for part in kept:
        _refit(repo, catalog, plan_id, part, today)
    if kept:
        plan = repo.get_plan(plan_id) or plan
    if every_week and added:
        remember_recurring(repo, plan.user_id, added[0])
    first = added[0] if added else event
    if away.is_away(first):
        reschedule = away.options(repo, catalog, plan, first, today=today)
        if first.originals:
            plan = _save_originals(repo, plan_id, first)
        return Recorded(plan=plan, added=added, reschedule=reschedule, replaced=replaced,
                        kept=kept)
    return Recorded(plan=plan, added=added, recurring=every_week, replaced=replaced, kept=kept,
                    reschedule=rescheduler.options(plan, first, catalog, today=today))


def _make_room(repo: Repository, catalog: ExerciseCatalog, plan_id: str,
               event: PlannedEvent) -> tuple[PlannedEvent, list[str], list[PlannedEvent]]:
    """Day by day, the newest word wins: a stretch (days off, or days away) said now
    replaces what was said before on the days it names, and only those. The rest of an
    older stretch stays as it was ("I can't work out on the 19th" inside a trip takes the
    19th off; the trip's other days keep their away workouts). The workouts an older away
    stretch changed go back first. Returns the event to save (keeping an older, more
    telling name for the same trip), the ids it replaces and the older parts that stay."""
    plan = repo.get_plan(plan_id)
    if plan is None or not events.is_stretch(event):
        return event, [], []
    hit = [e for e in plan.events if events.is_stretch(e) and events.overlaps(e, event)]
    if not hit:
        return event, [], []
    for e in hit:
        _restore_away(repo, catalog, plan_id, e.id)
    generic = {"away", "event"}
    if event.activity.lower() in generic:
        named = next((e.activity for e in hit if e.activity.lower() not in generic), None)
        if named:
            event = event.model_copy(update={"activity": named})
    kept = [part for e in hit for part in events.outside(e, event)]
    return event.model_copy(update={"originals": {}}), [e.id for e in hit], kept


def _refit(repo: Repository, catalog: ExerciseCatalog, plan_id: str, part: PlannedEvent,
           today: date) -> None:
    """Fit the workouts of an older away stretch's remaining days again (their old
    workouts were put back when the newer message took some of its days)."""
    from app.models import LoopType, PlanDiff

    plan = repo.get_plan(plan_id)
    stored = next((e for e in plan.events if e.id == part.id), None) if plan else None
    if plan is None or stored is None or not away.is_away(stored):
        return
    r = away.options(repo, catalog, plan, stored, today=today)
    best = next((o for o in r.options if o.recommended), None)
    if best is None or not best.ops:
        return
    result = plan_service.apply_diff_versioned(
        repo, catalog, plan_id,
        PlanDiff(ops=best.ops, scope="block", rationale=r.rationale, loop_type=LoopType.short),
        expected_version=plan.version)
    if result.applied and stored.originals:
        _save_originals(repo, plan_id, stored)


def options(repo: Repository, catalog: ExerciseCatalog, plan: Plan, event: PlannedEvent, *,
            today: date | None = None) -> tuple[Plan, rescheduler.Reschedule]:
    """The ways to fit the plan around an event already on it, recomputed now, with the
    plan they apply to."""
    if away.is_away(event):
        reschedule = away.options(repo, catalog, plan, event, today=today)
        if event.originals:
            plan = _save_originals(repo, plan.id, event)
        return plan, reschedule
    if events.refresh_muscles([e.model_copy() for e in plan.events]):
        plan = _refresh_muscles(repo, plan.id)
        event = next((e for e in plan.events if e.id == event.id), event)
    return plan, rescheduler.options(plan, event, catalog, today=today)


def _refresh_muscles(repo: Repository, plan_id: str) -> Plan:
    """Save the muscles of sports saved with none (`events.refresh_muscles`), so the plan,
    the coach and the event row all read the same."""
    def _mut(p: Plan) -> None:
        if events.refresh_muscles(p.events):
            p.version += 1
            p.updated_at = utcnow()

    return plan_service.update_plan(repo, plan_id, _mut)


def _save_originals(repo: Repository, plan_id: str, event: PlannedEvent) -> Plan:
    """Keep on the stored event the workouts its option changes (first copy wins), so
    taking the event off can put them back."""
    def _mut(p: Plan) -> None:
        for e in p.events:
            if e.id == event.id:
                for sid, prescs in event.originals.items():
                    e.originals.setdefault(sid, prescs)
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
    if plan is None or event is None or not away.is_away(event) or not event.originals:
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
        event=r.event.model_dump(mode="json"),
        options=[RescheduleOptionOut(
            kind=o.kind, label=o.label, summary=o.summary,
            ops=[op.model_dump(mode="json") for op in o.ops], recommended=o.recommended,
            score=o.score.model_dump(),
            changes=[c.model_dump(mode="json") for c in o.changes],
        ) for o in r.options],
        note=r.note,
    )
