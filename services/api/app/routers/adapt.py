"""Adaptation + learnings endpoints (M2, Chunk 5).

Preview/apply the dual-loop diffs (DESIGN §7) and expose crystallized learnings (§8.4).
Previews are safe to call freely (no mutation); apply commits a client-approved diff,
bumping the plan version. Every diff is run through the safety validator before it can be
applied — a diff that would introduce a coherence/safety issue is reported non-applicable.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ValidationError

from app import clock, i18n
from app.auth import get_user_id
from app.coach import (
    adaptation,
    apply_screen,
    output_guard,
    pending_proposal,
    plan_service,
    red_flags,
    safety,
)
from app.coach.schemas import (
    AdaptApplyRequest,
    AdaptPreviewOut,
    AdaptPreviewRequest,
    LearningOut,
)
from app.coach.turn_limits import TurnRefusedError
from app.container import get_container
from app.data.repository import PlanNotFoundError
from app.entitlements import Entitlement as E
from app.entitlements import free, member
from app.llm.gateway import AllowanceReachedError
from app.models import Plan, PlanDiff

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


def _preview_out(plan_id: str, loop: str, result: adaptation.DiffResult, stored_version: int,
                 *, adjusted: str = "") -> AdaptPreviewOut:
    from app.coach import plan_fix

    # The short loop's reply and reasons are the model's words: screened like a chat
    # reply.
    rationale, _ = output_guard.screen(result.diff.rationale)
    for op in result.diff.ops:
        op.rationale = output_guard.clean(op.rationale)
    return AdaptPreviewOut(
        plan_id=plan_id,
        loop=loop,
        scope=result.diff.scope,
        rationale=rationale,
        ops=[op.model_dump() for op in result.diff.ops],
        applicable=result.applied,
        rejected_reason=result.rejected_reason,
        new_issues=result.new_issues or [],
        adjusted=adjusted,
        blocked_why=(plan_fix.blocked_words(result.new_issues or [])
                     if result.diff.ops and not result.applied else ""),
        # The preview is computed against the STORED version; the client passes it back
        # on apply so the persist is a compare-and-set.
        expected_version=stored_version,
    )


def known_injury_regions(injuries: list[str]) -> list[str]:
    """The regions the stored injuries name that the screens can route around."""
    return [i for i in safety.injury_regions(injuries) if i in adaptation._REGION_MUSCLES]


def _held(plan_id: str, version: int, reply: str) -> AdaptPreviewOut:
    """No change, with the fixed health words as the reply (nothing to apply)."""
    return AdaptPreviewOut(
        plan_id=plan_id, loop="short", scope="session", rationale=reply, ops=[],
        applicable=False, rejected_reason="health_hold", new_issues=[],
        expected_version=version,
    )


@router.post("/plans/{plan_id}/adapt/preview", dependencies=[member(E.adapting)], response_model=AdaptPreviewOut)
def adapt_preview(
    plan_id: str,
    req: AdaptPreviewRequest,
    user_id: str = Depends(get_user_id),
) -> AdaptPreviewOut:
    """Propose an adaptation without committing it. With `message` → short loop (a scoped,
    in-the-moment edit, e.g. working around pain). Without → medium loop (reads your logged
    Actuals and suggests block-level progression/regression). The returned `ops` are what
    you'd POST to /apply."""
    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(404, "plan not found")
    if plan.user_id != user_id:
        raise HTTPException(404, "plan not found")

    user = c.repo.get_user_model(user_id)
    red = red_flags.screen(req.message) if req.message else None
    if red is not None:
        # An age under 18 in so many words: asked about, before any model call.
        said = red_flags.raise_flag(user, red.kind)
        c.repo.save_user_model(user)
        return _held(plan_id, plan.version, said.reply)
    if (paused := red_flags.plan_pause(user)) is not None:
        return _held(plan_id, plan.version, paused)

    if req.message:
        loop = "short"
        # Pain in the chest is never worked around: in code, before any model.
        flags = safety.screen_message(req.message)
        if (red := red_flags.from_body_flags(flags)) is not None:
            said = red_flags.raise_flag(user, red.kind)
            c.repo.save_user_model(user)
            return _held(plan_id, plan.version, said.reply)
        if c.settings.llm_offline:
            # Message-driven short loop is LLM-only — no key ⇒ no proposal (503).
            raise HTTPException(
                status_code=503,
                detail={
                    "reason": "no_llm_key",
                    "message": "message-driven adaptations need a configured LLM "
                    "(LLM_PROVIDER + its API key)",
                },
            )
        # Injuries are stored as the athlete said them: read for the regions they name,
        # like the planner and the other screens.
        injuries = known_injury_regions(user.injuries)
        body_parts: tuple[str, ...] = tuple(
            dict.fromkeys([bp for f in flags for bp in f.body_parts] + injuries)
        )
        # The LLM resolves intent + proposes a scoped edit; the validator disposes below.
        from app.coach import structured_profile

        # The never-list is a hard exclusion here too ("no barbells ever").
        equipment = structured_profile.usable_equipment(
            user.equipment, structured_profile.never_equipment(c.repo.list_traits(user_id)),
        )
        from app.coach.profile import ProfileService

        try:
            with c.turns.turn(user_id):
                # The athlete's never-list, level and dislikes screen the picks here as
                # they do in chat.
                diff = adaptation.propose_short_loop(
                    plan, c.catalog, c.gateway, req.message, body_parts, equipment=equipment,
                    user=user, inputs=ProfileService(c.repo).get_planning_inputs(user_id),
                )
        except adaptation.HealthConcernError as exc:
            # The model read a red flag the keywords missed.
            said = red_flags.raise_flag(user, exc.kind)
            c.repo.save_user_model(user)
            return _held(plan_id, plan.version, said.reply)
        except TurnRefusedError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail(),
                                headers=exc.headers()) from exc
        except AllowanceReachedError as exc:
            # The coaching allowance is used up (it was a 500 before).
            raise HTTPException(
                status_code=429, detail={"reason": "budget_reached", "message": str(exc)},
            ) from exc
    else:
        loop = "medium"
        from app.coach.profile import ProfileService
        from app.models import TraitStatus

        profile = ProfileService(c.repo)
        hrv = profile.get_trait("hrv_readiness", user_id)
        hrv_z = (
            hrv.numeric_value()
            if hrv is not None and hrv.status == TraitStatus.active and hrv.is_numeric()
            else None
        )
        from app.coach import forecast, session_length

        diff = adaptation.propose_medium_loop(
            plan, c.catalog, hrv_readiness_z=hrv_z,
            forecast_status=forecast.statuses_for(plan, c.repo, c.catalog),
            window_minutes=session_length.window_minutes(
                user, profile.get_planning_inputs(user_id)),
        )

    result = adaptation.validate_and_apply(plan, diff, c.catalog, today=clock.today())
    adjusted = ""
    if diff.ops and not result.applied and not result.conflict:
        # Refused as asked: the closest version that passes (app/coach/plan_fix.py).
        from app.coach import plan_fix

        if fix := plan_fix.find(plan, diff, result, c.catalog, today=clock.today()):
            result, adjusted = fix.result, fix.words
    return _preview_out(plan_id, loop, result, plan.version, adjusted=adjusted)


@router.post("/plans/{plan_id}/adapt/apply", dependencies=[member(E.adapting)], response_model=Plan)
def adapt_apply(
    plan_id: str,
    req: AdaptApplyRequest,
    user_id: str = Depends(get_user_id),
) -> Plan:
    """Commit a previewed diff (its `ops`). The diff is re-validated on a copy of the
    *current* plan (no new hard violation) and persisted via a compare-and-set on the
    plan version: a stale `expected_version` (a concurrent chat/scheduler/log writer
    moved the plan) is refused with 409, an unsafe diff with 422 (DESIGN.md §4
    step 4)."""
    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")

    if (paused := red_flags.plan_pause(c.repo.get_user_model(user_id))) is not None:
        # Nothing applies while a health flag pauses the plan.
        raise HTTPException(423, {"reason": "health_hold", "message": paused})
    try:
        diff = PlanDiff.model_validate(
            {"ops": req.ops, "scope": req.scope, "rationale": req.rationale,
             "loop_type": req.loop}
        )
    except ValidationError as exc:
        # A malformed change is the caller's error, not a server fault.
        raise HTTPException(422, i18n._("That change can't be read.")) from exc
    if not diff.ops:
        raise HTTPException(422, "no operations to apply")

    # The body comes from the client: every exercise it brings in is screened for this
    # athlete before anything is written.
    from app.coach.profile import ProfileService

    user = c.repo.get_user_model(user_id)
    refused = apply_screen.refusals(
        user, ProfileService(c.repo).get_planning_inputs(user_id), plan, diff, c.catalog)
    if refused:
        raise HTTPException(422, {
            "reason": "not_for_this_athlete",
            "message": i18n._("That change can't be applied. Ask your coach for another option."),
            "new_issues": refused,
        })
    try:
        result = plan_service.apply_diff_versioned(
            c.repo, c.catalog, plan_id, diff, expected_version=req.expected_version,
            today=clock.today(),
        )
    except PlanNotFoundError as exc:
        raise HTTPException(404, "plan not found") from exc
    if result.conflict:
        raise HTTPException(
            409,
            {"reason": "version_conflict", "current_version": result.version},
        )
    if not result.applied:
        from app.coach import plan_fix

        raise HTTPException(
            422,
            {"reason": result.rejected_reason, "new_issues": result.new_issues,
             # What the athlete reads (the web shows `message`): plain words only.
             "message": plan_fix.blocked_words(result.new_issues or [])},
        )
    user = c.repo.get_user_model(user_id)
    # The proposal is in the plan now, and the coach's next turn knows it was applied.
    pending_proposal.applied(user, plan_id, [op.rationale for op in diff.ops],
                             before=plan, after_version=result.plan.version)
    c.repo.save_user_model(user)
    return result.plan


@router.post("/plans/{plan_id}/undo", dependencies=[free(E.your_edits)], response_model=Plan)
def undo_last_change(plan_id: str, version: int | None = None,
                     user_id: str = Depends(get_user_id)) -> Plan:
    """Put the plan back as it was before the coach's last change (the Undo on its card;
    `version`: the plan version the card's change left). 409 when the plan changed since
    (a logged workout, another change): the coach can still change it back in chat."""
    from app.coach import change_commit

    c = get_container()
    plan = c.repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    try:
        return change_commit.undo(c.repo, user_id, plan_id, version)
    except change_commit.UndoError as exc:
        raise HTTPException(409, {
            "reason": f"undo_{exc.reason}",
            "message": i18n._("Your plan has changed since. Ask your coach to change it back."),
        }) from exc


@router.post("/plans/{plan_id}/redo", dependencies=[free(E.your_edits)], response_model=Plan)
def redo_last_undo(plan_id: str, user_id: str = Depends(get_user_id)) -> Plan:
    """Take the last Undo back (the Undo on its toast): the change is in the plan again,
    and the returned plan's version is the one a new Undo takes. 409 when the plan changed
    since."""
    from app.coach import change_commit

    _own_plan(plan_id, user_id)
    try:
        return change_commit.redo(get_container().repo, user_id, plan_id)
    except change_commit.UndoError as exc:
        raise HTTPException(409, {
            "reason": f"undo_{exc.reason}",
            "message": i18n._("Your plan has changed since. Ask your coach to change it back."),
        }) from exc


class TasteReworkPreviewOut(BaseModel):
    """How many exercises a rework around the athlete's likes would swap (0: nothing)."""
    changes: int


class TasteReworkOut(BaseModel):
    note: str
    plan: Plan
    undo_version: int


def _own_plan(plan_id: str, user_id: str) -> Plan:
    plan = get_container().repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        raise HTTPException(404, "plan not found")
    return plan


@router.get("/plans/{plan_id}/taste-rework", dependencies=[member(E.adapting)], response_model=TasteReworkPreviewOut)
def taste_rework_preview(plan_id: str, user_id: str = Depends(get_user_id)) -> TasteReworkPreviewOut:
    """After a Profile change to what they like: would reworking the workouts still to do
    change anything? The app offers the rework only then (app/coach/taste_rework.py)."""
    from app.coach import taste_rework

    c = get_container()
    plan = _own_plan(plan_id, user_id)
    return TasteReworkPreviewOut(changes=len(taste_rework.swaps(c.repo, c.catalog, plan, clock.today())))


@router.post("/plans/{plan_id}/taste-rework", dependencies=[member(E.adapting)], response_model=TasteReworkOut)
def taste_rework_apply(plan_id: str, user_id: str = Depends(get_user_id)) -> TasteReworkOut:
    """Rework the workouts still to do around what the athlete likes, saved with Undo.
    409 when nothing changes (or the plan checks refuse the swaps)."""
    from app.coach import taste_rework

    c = get_container()
    plan = _own_plan(plan_id, user_id)
    done = taste_rework.rework(c.repo, c.catalog, plan, clock.today())
    if done is None:
        raise HTTPException(409, {
            "reason": "nothing_to_rework",
            "message": i18n._("Your workouts already fit what you like."),
        })
    return TasteReworkOut(note=done.note, plan=done.plan, undo_version=done.undo_version)


@router.post("/crystallize", dependencies=[member(E.learning)], response_model=list[LearningOut])
def crystallize(
    conversation_id: str | None = None,
    user_id: str = Depends(get_user_id),
) -> list[LearningOut]:
    """Run a crystallization pass (typed extraction → corroborated learnings). Normally
    triggered on a schedule/after a session; exposed here so it can be run on demand."""
    c = get_container()
    learnings = c.memory.crystallize(user_id, conversation_id or "manual")
    return [_learning_out(x) for x in learnings]


@router.get("/learnings", response_model=list[LearningOut])
def list_learnings(user_id: str = Depends(get_user_id)) -> list[LearningOut]:
    """"What the coach knows about me" — the crystallized durable facts (DESIGN §8.4)."""
    c = get_container()
    return [_learning_out(x) for x in c.memory.list_learnings(user_id)]


def _learning_out(x) -> LearningOut:
    return LearningOut(
        id=x.id,
        type=x.type.value,
        key=x.key,
        value=x.value,
        confidence=round(x.confidence, 3),
        status=x.status.value,
        first_seen=x.first_seen.isoformat(),
        last_seen=x.last_seen.isoformat(),
    )
