"""Plan mutation service — the single write path for the versioned Plan
(DESIGN.md §2.1, §4).

Every plan mutation (chat proposal, adaptation apply, manual session log, scheduler
pull, calendar slide) goes through here so two invariants hold mechanically:

1. **Validate-then-persist.** A diff is applied to a *copy*, re-validated by the full
   safety validator, and persisted only if it introduces no new hard violation
   (delegated to `adaptation.validate_and_apply`).
2. **Version check (compare-and-set).** Persist happens via
   `repo.save_plan_versioned(plan_id, expected_version, …)` so a concurrent writer
   (chat / scheduler / manual logging) can't clobber the change — the loser gets a
   `conflict` verdict (HTTP 409 at the API) instead of silently overwriting.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import date

from app import clock, features
from app.coach import adaptation, change_log, safety, walks
from app.coach.adaptation import DiffResult
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import PlanNotFoundError, PlanVersionConflict, Repository
from app.models import Plan, PlanDiff, PlannedEvent, UserModel


def apply_diff_versioned(
    repo: Repository,
    catalog: ExerciseCatalog,
    plan_id: str,
    diff: PlanDiff,
    *,
    expected_version: int | None = None,
    today: date | None = None,
    accepted: Collection[str] = (),
) -> DiffResult:
    """Apply `diff` to a copy of the stored plan, re-validate, and — only if clean —
    persist with a version check.

    * `expected_version` given and stale → `DiffResult(applied=False, conflict=True)`.
    * Diff introduces a new hard violation → `applied=False` with `new_issues`.
    * Otherwise the version-bumped plan is persisted via `save_plan_versioned` (a
      race between read and write still lands as `conflict=True`).
    Raises PlanNotFoundError when the plan doesn't exist.
    """
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise PlanNotFoundError(plan_id)
    if expected_version is not None and plan.version != expected_version:
        return DiffResult(
            plan=plan, diff=diff, applied=False, conflict=True,
            rejected_reason="version_conflict", version=plan.version,
        )
    result = adaptation.validate_and_apply(plan, diff, catalog, today=today, accepted=accepted)
    result.version = plan.version
    if not result.applied:
        return result
    walks.follow(plan, result.plan, today or clock.today())
    try:
        repo.save_plan_versioned(plan.id, plan.version, result.plan)
    except PlanVersionConflict as exc:
        current = repo.get_plan(plan_id) or plan
        return DiffResult(
            plan=current, diff=diff, applied=False, conflict=True,
            rejected_reason="version_conflict", version=exc.current_version,
        )
    result.conflict = False
    result.version = result.plan.version
    return result


def update_plan(
    repo: Repository,
    plan_id: str,
    mutator: Callable[[Plan], object],
    *,
    retries: int = 1,
) -> Plan:
    """Read-modify-write a plan with a version check: load, run `mutator(plan)` in
    place, persist via `save_plan_versioned`. On conflict, reload and retry (bounded),
    so concurrent writers converge instead of clobbering each other. Returns the
    persisted plan. Raises PlanNotFoundError / PlanVersionConflict (after retries)."""
    last_exc: PlanVersionConflict | None = None
    for _ in range(max(0, retries) + 1):
        stored = repo.get_plan(plan_id)
        if stored is None:
            raise PlanNotFoundError(plan_id)
        # Mutate a copy: some Repository implementations (in-memory) return the live
        # stored object, and mutating it in place would make the compare-and-set below
        # see the already-bumped version and always conflict.
        plan = stored.model_copy(deep=True)
        expected = plan.version
        mutator(plan)
        # Whatever changed a workout (an automatic ease, a swap ahead, a level step), the
        # workout says what changed (app/coach/change_log.py).
        change_log.mark(stored, plan, {s.id for s in plan.all_sessions()})
        walks.follow(stored, plan, clock.today())
        try:
            repo.save_plan_versioned(plan.id, expected, plan)
            return plan
        except PlanVersionConflict as exc:
            last_exc = exc
    assert last_exc is not None
    raise last_exc


def create_plan(repo: Repository, catalog: ExerciseCatalog, user: UserModel, **kw) -> Plan:
    """`draft_plan`, saved as their programme."""
    plan = draft_plan(repo, catalog, user, **kw)
    repo.save_plan(plan)
    return plan


def draft_plan(
    repo: Repository,
    catalog: ExerciseCatalog,
    user: UserModel,
    *,
    weeks: int | None = None,
    start: date | None = None,
    from_day: date | None = None,
    ahead: tuple[PlannedEvent, ...] = (),
    asked: str = "",
    instead_of: Plan | None = None,
    look_ahead: bool = False,
) -> Plan:
    """Build a new block for `user`, calibrated by their current profile
    (DESIGN.md §9 bridge: layoff ramp, starting loads from active e1RMs, avoided exercises,
    measured frequency), their earlier blocks (novelty budget) and their planned events.
    Declared intake on `user` always wins; the planner's validator is still the single
    verdict. `from_day` starts training this week (a short lead-in week; the first plan).
    `weeks` None: the plan-length rules pick it from the last plan, the readiness check-ins
    and the big days ahead (app/coach/plan_length.py), those in `ahead` included. `asked`:
    what they typed when they set up, kept from the last plan when empty. `instead_of`: the
    plan just built that this one replaces. `look_ahead`: the plan they are on isn't over yet
    (next_plan.preview): as if its workouts left were done, and nothing is stored."""
    from app.coach import events, forecast, next_plan, novelty, plan_length, planner
    from app.coach.profile import ProfileService

    inputs = ProfileService(repo).get_planning_inputs(user.user_id)
    plans = [p for p in repo.list_plans(user.user_id)
             if instead_of is None or p.id != instead_of.id]
    previous = max(plans, key=lambda p: p.created_at, default=None)
    if look_ahead and previous is not None:
        finished = next_plan.as_if_finished(previous)
        plans = [finished if p.id == previous.id else p for p in plans]
        previous = finished
    # Earlier blocks: last block's lifts stay, new exercises come in on the novelty budget
    # (DESIGN.md §10).
    history = novelty.history_for(plans, user, catalog)
    # What the athlete told the coach that shapes the plan (coach notes → plan brief):
    # the lift that matters most, a tired weekday, a focus area.
    from app.coach import plan_brief

    # What the athlete said about the last plan at its check-ins (app/coach/next_plan.py):
    # shorter workouts and the novelty budget go in, the dose comes out adjusted.
    said = next_plan.feedback(previous)
    user, inputs, said_why = next_plan.adjust_inputs(user, inputs, said, previous)
    if not look_ahead and user.session_minutes and user.session_minutes != repo.get_user_model(
            user.user_id).session_minutes:
        stored = repo.get_user_model(user.user_id)
        stored.session_minutes = user.session_minutes  # their answer, kept as their setting
        repo.save_user_model(stored)
    length = None
    if weeks is None:
        length = plan_length.for_build(repo, catalog, user, previous=previous,
                                       block_start=planner.block_start_for(start, from_day),
                                       today=start or from_day or clock.today(),
                                       said_worn_out=next_plan.worn_out(said), ahead=ahead)
    from app.coach import routine_programme, routine_service

    if routine_programme.chosen(user):
        plan = routine_programme.build(
            user, catalog, routine_service.routine_of(repo, user, from_day or start or clock.today()),
            inputs, weeks=weeks or (length.weeks if length else plan_length.FIRST_WEEKS),
            start=start, from_day=from_day,
            start_today=previous is None and from_day is not None)
    else:
        plan = planner.generate_plan(user, catalog, weeks=weeks, start=start, inputs=inputs,
                                     history=history, from_day=from_day,
                                     brief=plan_brief.from_notes(user.coach_notes), length=length,
                                     # A first plan with "any days work" starts today
                                     # (schedule.start_today.v1); later plans follow the spread.
                                     start_today=previous is None and from_day is not None,
                                     walk_from=walks.carried(repo, user.user_id, previous, catalog))
    adjusted = plan.model_copy(deep=True)
    dose_why = next_plan.adjust_plan(adjusted, catalog, said)
    if dose_why and not safety.validate_plan(adjusted, catalog):
        plan, said_why = adjusted, said_why + dose_why
    if said_why:
        plan.blocks[0].why.extend(said_why)
    # Planned events carry over (DESIGN.md §9): one-offs still ahead from the last plan,
    # and the weekly ones on every week of the new block.
    today = start or clock.today()
    if ahead:
        events.add_events(plan, list(ahead))
    if previous is not None:
        events.add_events(plan, [e.model_copy(deep=True) for e in previous.events
                                 if e.series is None and (e.end_date or e.date) >= today])
    span = events.plan_days(plan)
    if inputs.recurring_events and span is not None:
        events.add_events(plan, events.recurring_events_on(
            plan, inputs.recurring_events, start=max(span[0], today)))
    if features.is_on(walks.FEATURE, user.user_id, repo):
        walks.add(plan, catalog, from_day or today)
    # Expected progress on the block's key lifts, from the history before it (§9 forecasts).
    forecast.attach(plan, repo, catalog, user=user, inputs=inputs)
    kept = next((p.blocks[0] for p in (instead_of, previous) if p is not None and p.blocks), None)
    plan.blocks[0].asked = asked.strip() or (kept.asked if kept is not None else "")
    return plan
