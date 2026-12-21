"""Recording planned events and offering the ways to fit the plan around them (DESIGN.md §9
planned events). Shared by the API (`/plans/{id}/events`) and the coach's `plan_event` tool.

What the athlete says about their days goes to the week writer (app/coach/week_writer.py),
which writes the weeks again from the programme and every note; the card it makes is saved
with Undo.
"""

from __future__ import annotations

import logging
from datetime import date

from app import clock
from app.coach import events, plan_service, week_writer
from app.coach.schemas import AdaptPreviewOut, RescheduleOptionOut
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import (
    Plan,
    PlannedEvent,
    ProfileTrait,
    TraitSource,
    TraitStatus,
)
from app.models.common import utcnow

logger = logging.getLogger(__name__)


class GaveUp(Exception):
    """The week writer couldn't write the weeks: nothing was saved."""


def write_days(repo: Repository, catalog: ExerciseCatalog, gateway, turns, user_id: str,
               plan: Plan, said: str, *, through: date | None = None,
               today: date | None = None, add: list[PlannedEvent] | None = None,
               drop: set[str] | None = None) -> tuple[Plan, week_writer.Reschedule]:
    """The weeks written again by the week writer (app/coach/week_writer.py) with `said` as
    the newest note about their days: the plan with its notes and days saved, and the card
    (not applied yet). Raises GaveUp (nothing saved; also when no model can answer now:
    keyless install, allowance used up), TurnRefusedError, PlanVersionConflict."""
    from app.llm.gateway import LLMNotConfiguredError, LLMUnusableError

    if not week_writer.available(repo, gateway, user_id):
        raise GaveUp("no model can write the weeks now")
    try:
        with turns.turn(user_id):
            w = week_writer.write(repo, catalog, gateway, plan, said,
                                  today=today or clock.today(), through=through, add=add,
                                  drop=drop)
    except week_writer.WriterGaveUp as exc:
        logger.warning("week writer gave up, week left as it was: %s", exc)
        raise GaveUp(str(exc)) from exc
    except (LLMUnusableError, LLMNotConfiguredError) as exc:
        raise GaveUp(str(exc)) from exc
    keep_weekly(repo, user_id, plan, w.plan, add, drop)
    return w.plan, w.reschedule


def keep_weekly(repo: Repository, user_id: str, before: Plan, after: Plan,
                add: list[PlannedEvent] | None, drop: set[str] | None) -> None:
    """A weekly sport put on or taken off is also kept for the next plan, or forgotten
    (the planner builds around the `recurring_events` trait)."""
    if add and add[0].series:
        remember_recurring(repo, user_id, add[0])
    for series in {e.series for e in before.events if drop and e.id in drop and e.series}:
        if not any(e.series == series for e in after.events):
            forget_recurring(repo, user_id, series)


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


def preview_out(plan: Plan, r: week_writer.Reschedule) -> AdaptPreviewOut:
    """The written weeks as the card the client applies."""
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
            changes=[c.model_dump(mode="json") for c in o.changes],
            accepted=list(o.accepted),
        ) for o in r.options],
        note=r.note,
    )
