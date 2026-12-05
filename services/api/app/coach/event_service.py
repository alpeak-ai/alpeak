"""Recording planned events and offering the ways to fit the plan around them (DESIGN.md §9
planned events). Shared by the API (`/plans/{id}/events`) and the coach's `plan_event` tool.

An event is a fact, not a plan change: it is saved straight away (version-checked, like a
logged workout). What it does to the sessions is a proposal: the rescheduler's options come
back as one card; the best way is saved at once, and another way on the card replaces it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from app.coach import events, plan_service, rescheduler
from app.coach.schemas import AdaptPreviewOut, RescheduleOptionOut
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import Plan, PlannedEvent, ProfileTrait, TraitSource, TraitStatus
from app.models.common import utcnow


@dataclass
class Recorded:
    plan: Plan
    added: list[PlannedEvent]
    reschedule: rescheduler.Reschedule
    recurring: bool = False
    replaced: list[str] = field(default_factory=list)


def record(repo: Repository, catalog: ExerciseCatalog, plan_id: str, event: PlannedEvent, *,
           every_week: bool = False, today: date | None = None) -> Recorded:
    """Put `event` on the plan (with a copy every week to the end of the block when
    `every_week`, and the weekly pattern kept as a declared trait for the next block), then
    work out the options. Raises PlanNotFoundError / PlanVersionConflict."""
    today = today or date.today()
    added: list[PlannedEvent] = []

    def _mut(p: Plan) -> None:
        batch = events.weekly_copies(p, event) if every_week else [event]
        added[:] = events.add_events(p, batch)
        p.version += 1
        p.updated_at = utcnow()

    plan = plan_service.update_plan(repo, plan_id, _mut)
    if every_week and added:
        remember_recurring(repo, plan.user_id, added[0])
    first = added[0] if added else event
    return Recorded(plan=plan, added=added, recurring=every_week,
                    reschedule=rescheduler.options(plan, first, catalog, today=today))


def remove(repo: Repository, plan_id: str, event_id: str, *, series: bool = False
           ) -> tuple[Plan, list[PlannedEvent]]:
    """Take an event (or its whole weekly series) off the plan; a weekly series also leaves
    the declared trait, so the next block stops planning around it."""
    gone: list[PlannedEvent] = []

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
        ) for o in r.options],
        note=r.note,
    )
