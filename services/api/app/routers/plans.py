from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app import clock, features
from app.auth import get_user_id, plan_not_on_hold
from app.coach import next_plan, safety
from app.coach.next_plan import NextPlanPreview
from app.coach.schemas import PlanReportOut
from app.coach.sore_spots import Spot
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free, has
from app.models import Plan, Prescription

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


class SlideRequest(BaseModel):
    from_week: int
    days: int


@router.get("/plans", response_model=list[Plan])
def list_plans(user_id: str = Depends(get_user_id)) -> list[Plan]:
    return get_container().repo.list_plans(user_id)


@router.get("/plans/{plan_id}", response_model=Plan)
def get_plan(plan_id: str, user_id: str = Depends(get_user_id)) -> Plan:
    plan = get_container().repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(404, "plan not found")
    if plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    return plan


@router.post("/plans/{plan_id}/slide", dependencies=[free(E.your_edits)], response_model=Plan)
def slide_plan(
    plan_id: str,
    req: SlideRequest,
    user_id: str = Depends(get_user_id),
    _hold: None = Depends(plan_not_on_hold),
) -> Plan:
    """Slide all sessions from `from_week` onward by `days` days (e.g. for a planned
    break, travel, or recovery week). Returns the updated plan."""
    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(404, "plan not found")
    if plan.user_id != user_id:
        raise HTTPException(404, "plan not found")

    if not (1 <= abs(req.days) <= 365):
        raise HTTPException(422, "days must be between 1 and 365")
    if not (1 <= req.from_week <= len(plan.blocks[0].weeks) if plan.blocks else 0):
        raise HTTPException(422, f"from_week out of range (1-{len(plan.blocks[0].weeks) if plan.blocks else 0})")

    delta = timedelta(days=req.days)

    def _mut(p) -> None:
        for block in p.blocks:
            for week in block.weeks:
                if week.index >= req.from_week:
                    for session in [*week.sessions, *week.mobility, *week.walks]:
                        session.date += delta
        p.version += 1
        from app.models import utcnow
        p.updated_at = utcnow()

    from app.coach import plan_service
    from app.data.repository import PlanVersionConflict

    try:
        plan = plan_service.update_plan(c.repo, plan_id, _mut)
    except PlanVersionConflict as exc:
        raise HTTPException(
            409, {"reason": "version_conflict", "current_version": exc.current_version}
        ) from exc
    return plan


@router.get("/plans/{plan_id}/next", response_model=NextPlanPreview | None)
def next_plan_preview(plan_id: str, user_id: str = Depends(get_user_id)) -> NextPlanPreview | None:
    """In a plan's last week, what the next one looks like as things stand
    (app/coach/next_plan.py). Null before that, and on Free, where no next plan comes."""
    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    if not features.is_on(next_plan.FEATURE, user_id, c.repo) \
            or not has(c.repo, user_id, c.settings, E.new_programme):
        return None
    return next_plan.preview(c.repo, c.catalog, c.repo.get_user_model(user_id), plan,
                             clock.today())


@router.get("/plans/{plan_id}/report", response_model=PlanReportOut)
def plan_report(plan_id: str, user_id: str = Depends(get_user_id)) -> PlanReportOut:
    """Coherence/safety view of a plan — per-week per-muscle volume, hard issues (the
    validator's verdict; empty means coherent), and soft advisories. The deterministic
    validator that generation and the adaptation loop both run, exposed for inspection."""
    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(404, "plan not found")
    if plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    report = safety.volume_report(plan, c.catalog)
    return PlanReportOut(
        plan_id=plan.id,
        version=plan.version,
        by_week=report.by_week,
        issues=report.issues,
        advisories=report.advisories,
        completed_by_week=report.completed_by_week,
    )


class NoveltyAnswer(BaseModel):
    keep: bool


class NoveltyOut(BaseModel):
    plan: Plan
    message: str
    disliked: str | None = None


@router.post("/plans/{plan_id}/novelty/{exercise_id}", dependencies=[free(E.your_edits)], response_model=NoveltyOut)
def answer_novelty(
    plan_id: str,
    exercise_id: str,
    req: NoveltyAnswer,
    user_id: str = Depends(get_user_id),
    _hold: None = Depends(plan_not_on_hold),
) -> NoveltyOut:
    """The block-start card (DESIGN.md §10 novelty budget): keep a new exercise, or veto it
    (swapped back in every session still to do; remembered, three in a family is a revealed
    dislike)."""

    from app.coach import novelty
    from app.data.repository import PlanVersionConflict

    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    try:
        d = novelty.decide(c.repo, c.catalog, plan_id, exercise_id, keep=req.keep,
                           today=clock.today())
    except novelty.NoveltyError as exc:
        raise HTTPException(422, str(exc)) from exc
    except PlanVersionConflict as exc:
        raise HTTPException(
            409, {"reason": "version_conflict", "current_version": exc.current_version}
        ) from exc
    return NoveltyOut(plan=d.plan, message=d.message, disliked=d.disliked)


class SwapOption(BaseModel):
    exercise_id: str
    display_name: str
    # How a weight on it is logged ("dumbbell": per implement; None: the whole load) and
    # whether it takes one at all, so a log screen that switches to it shows the right box.
    load_per: str | None = None
    # Done with one dumbbell or kettlebell: its weight reads "a 14 kg dumbbell".
    one_implement: bool = False
    weighted: bool = True
    # Bodyweight work also done with a weight (Russian twist): "Add weight" on the screens.
    can_add_weight: bool = False
    # The weight to try for this athlete at the slot's reps (start_loads.weight_to_try), so
    # a swap made mid-workout opens with a number; None when it takes no chosen load.
    guess_kg: float | None = None
    # What to lift, in words ("Try 10 kg per dumbbell · 2–3 reps in reserve").
    cue: str | None = None
    # Done at a shared station (machine, cable, barbell): "Taken?" stays on offer for it.
    needs_station: bool = False
    # What to have at hand before starting it ("dumbbell", "bench").
    equipment: list[str] = []


class SwapOptionsOut(BaseModel):
    options: list[SwapOption]
    # With no options: why, when something of the athlete's empties the list (an injury,
    # exercises they don't want, their equipment); None when nothing else fits at all.
    none_reason: str | None = None


class SwapRequest(BaseModel):
    exercise_id: str
    reason: Literal["not_for_me", "this_workout"]
    #: Where it hurts: this workout only, whatever the reason.
    sore: Spot | None = None


class SwapOut(BaseModel):
    plan: Plan
    message: str


_SWAP_PATH = "/plans/{plan_id}/sessions/{session_id}/prescriptions/{prescription_id}/swap"


def _owned(plan_id: str, user_id: str) -> Plan:
    plan = get_container().repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    return plan


def _option(e, plan: Plan, session_id: str, slot=None, user=None) -> SwapOption:
    """One choice; with the `slot` it would fill (and the athlete), the weight to try at
    that slot's reps and effort."""
    from app import i18n_content
    from app.coach import start_loads
    from app.models import Prescription

    # With no slot to fill, a set of reps (one with none would read as timed).
    as_slot = Prescription(exercise_id=e.id, display_name=e.name, rep_low=1, rep_high=1)
    guess = cue = None
    session = plan.find_session(session_id)
    if slot is not None and session is not None:
        as_slot = Prescription(exercise_id=e.id, display_name=e.name, sets=slot.sets,
                               rep_low=slot.rep_low, rep_high=slot.rep_high,
                               work_seconds=slot.work_seconds, per_side=slot.per_side,
                               intensity_type=slot.intensity_type,
                               intensity_value=slot.intensity_value)
        guess = as_slot.first_guess_kg = start_loads.weight_to_try(
            as_slot, user, start_loads.last_lifted(plan), session.date)
        cue = as_slot.cue
    return SwapOption(exercise_id=e.id, display_name=i18n_content.exercise_name(e.id, e.name),
                      load_per=as_slot.load_per, one_implement=as_slot.one_implement, weighted=as_slot.needs_weight,
                      can_add_weight=as_slot.can_add_weight, guess_kg=guess, cue=cue, needs_station=as_slot.needs_station,
                      equipment=as_slot.equipment)


@router.get(_SWAP_PATH, response_model=SwapOptionsOut)
def swap_options(plan_id: str, session_id: str, prescription_id: str,
                 done: bool = False, q: str = Query(default="", max_length=100),
                 sore: Spot | None = None,
                 user_id: str = Depends(get_user_id)) -> SwapOptionsOut:
    """What an exercise can be swapped for (app.coach.exercise_swap.options), best first.
    `sore`: where it hurts, for what spares it.
    `done`: what may have been done in its place, for the log, on any workout; with `q`,
    any exercise of the catalog whose name holds the words (they did what they did)."""
    from app.coach import exercise_swap, sore_spots
    from app.routers.profile import search_exercises

    c = get_container()
    plan = _owned(plan_id, user_id)
    try:
        if done and q.strip():
            exercise_swap.check_slot(plan, session_id, prescription_id)
            found = [e for e in (c.catalog.get(h.id) for h in search_exercises(q, 12, user_id))
                     if e is not None]
        else:
            found = exercise_swap.options(c.repo, c.catalog, plan, session_id, prescription_id,
                                          limit=6 if done else 4, done=done,
                                          sore=None if done else sore)
    except LookupError as exc:
        raise HTTPException(404, "exercise not found") from exc
    except exercise_swap.SwapError as exc:
        raise HTTPException(422, str(exc)) from exc
    slot = next((p for s in plan.all_sessions() if s.id == session_id
                 for p in s.prescriptions if p.id == prescription_id), None)
    user = c.repo.get_user_model(user_id)
    reason = exercise_swap.why_none(c.repo, c.catalog, plan, session_id, prescription_id) \
        if not found and not done else None
    # For a sore spot, often another kind of exercise: at its own reps.
    return SwapOptionsOut(options=[
        _option(e, plan, session_id, slot if sore is None or slot is None else sore_spots.fill(slot, e), user)
        for e in found], none_reason=reason)


@router.get("/plans/{plan_id}/sessions/{session_id}/more", response_model=list[Prescription])
def more_after(plan_id: str, session_id: str, q: str = Query(default="", max_length=100),
               user_id: str = Depends(get_user_id)) -> list[Prescription]:
    """Exercises to add once the workout is done and the athlete wants more
    (app.coach.ad_hoc.more_after), each ready to do: sets, reps, rest, weight to start at.
    With `q`, any exercise of the catalog whose name holds the words. Read-only: what they
    do is saved with the workout's log."""
    from app.coach import ad_hoc
    from app.coach.profile import ProfileService
    from app.routers.profile import search_exercises

    c = get_container()
    plan = _owned(plan_id, user_id)
    session = plan.find_session(session_id)
    if session is None:
        raise HTTPException(404, "session not found")
    query = [e for e in (c.catalog.get(h.id) for h in search_exercises(q, 12, user_id))
             if e is not None] if q.strip() else None
    return ad_hoc.more_after(plan, session, c.repo.get_user_model(user_id), c.catalog,
                             inputs=ProfileService(c.repo).get_planning_inputs(user_id),
                             query=query)


@router.post(_SWAP_PATH, dependencies=[free(E.your_edits)], response_model=SwapOut)
def swap_exercise(plan_id: str, session_id: str, prescription_id: str, req: SwapRequest,
                  user_id: str = Depends(get_user_id),
                  _hold: None = Depends(plan_not_on_hold)) -> SwapOut:
    """Swap one exercise: for every workout still to do and remembered as a dislike ("not
    for me"), or for this workout only (app.coach.exercise_swap.swap)."""

    from app.coach import exercise_swap

    c = get_container()
    plan = _owned(plan_id, user_id)
    try:
        out = exercise_swap.swap(c.repo, c.catalog, plan, session_id, prescription_id,
                                 req.exercise_id, req.reason, today=clock.today(),
                                 sore=req.sore)
    except LookupError as exc:
        raise HTTPException(404, "exercise not found") from exc
    except exercise_swap.SwapError as exc:
        raise HTTPException(422, str(exc)) from exc
    return SwapOut(plan=out.plan, message=out.message)
