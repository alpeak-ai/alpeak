from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import get_user_id, plan_not_on_hold
from app.coach import safety
from app.coach.schemas import PlanReportOut
from app.container import get_container
from app.models import Plan

router = APIRouter()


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


@router.post("/plans/{plan_id}/slide", response_model=Plan)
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
                    for session in week.sessions:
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


@router.post("/plans/{plan_id}/novelty/{exercise_id}", response_model=NoveltyOut)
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
    from datetime import date

    from app.coach import novelty
    from app.data.repository import PlanVersionConflict

    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    try:
        d = novelty.decide(c.repo, c.catalog, plan_id, exercise_id, keep=req.keep,
                           today=date.today())
    except novelty.NoveltyError as exc:
        raise HTTPException(422, str(exc)) from exc
    except PlanVersionConflict as exc:
        raise HTTPException(
            409, {"reason": "version_conflict", "current_version": exc.current_version}
        ) from exc
    return NoveltyOut(plan=d.plan, message=d.message, disliked=d.disliked)
