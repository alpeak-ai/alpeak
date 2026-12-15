"""The tailoring pass: "did we build what this person asked for?", once, at the first build.

Plan doc "Coach that acts on everything athletes say", PR 5. The planner builds from the
fields and notes it understands (PR 4's plan brief). What the athlete said in setup can
still ask for more than those fields hold: "I'd love a short core finisher", "more arm
work", "keep Mondays short". One model call reads the built plan, the athlete's setup words
and their notes, and proposes at most `MAX_CHANGES` changes as the same ops chat uses.

Code decides what happens to them (product decision, 2026-11-28: applied automatically and listed in
the ready message):

- each change goes through `propose_plan_change` (screening: equipment, injuries, never
  lists, capability) and the plan validator, one at a time, so one bad change doesn't
  block the rest;
- a change that passes is applied with the version check; one that doesn't is dropped
  (and logged), never half-applied;
- the ready message lists what was applied, in code, with the day it lands on.

No model, no allowance left, or a reply that isn't usable: the plan is the planner's, as
before. The pass never stops a build.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date

from pydantic import BaseModel, Field

from app import i18n
from app.coach import adaptation, coach_notes, output_guard, pending_proposal, reply_language
from app.coach import tools as chat_tools
from app.coach.chat_traits import safe_text
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.llm.gateway import LLMNotConfiguredError, LLMUnusableError
from app.models import ChatRole, Feature, Plan, PlanDiff, UserModel

logger = logging.getLogger(__name__)

MAX_CHANGES = 3
MAX_WHY = 90
#: The athlete's own setup words the pass reads (the latest ones, joined).
MAX_WORDS_CHARS = 4000


class TailorChange(BaseModel):
    why: str = Field(
        description="one short line for the athlete saying what this change does, e.g. "
        "'Added a 3-round core finisher' (no ids, no app words)")
    op: adaptation.ShortLoopOp


class TailorReply(BaseModel):
    changes: list[TailorChange] = Field(default_factory=list)


SYSTEM = (
    "You are an expert strength coach checking a training plan the app just built from an "
    "athlete's setup answers, before they see it. Read what the athlete said in setup and "
    "the notes the coach kept, then the plan. Did the plan build what this person asked "
    "for? Look for things they asked for that the plan doesn't do yet: an exercise or "
    "kind of work they want (a core finisher, more arm work, a lift they love), a session "
    "shape they described, something about a specific day. Propose at most "
    f"{MAX_CHANGES} changes, each as one op in the same format as propose_plan_change "
    "(set_exercises, add_exercise, adjust, remove, swap; use the session and "
    "prescription ids in the plan, catalog names for new exercises, work_seconds/"
    "rest_seconds and one superset letter for a timed circuit). For something that should "
    "hold every week, set apply_to='rest_of_block' and address the first session it "
    "applies to. Keep each workout within the athlete's length: to add work, swap or "
    "replace something rather than only adding. Don't undo what the plan does for safety, "
    "injuries, equipment or the session length, don't add things the athlete didn't ask for, and don't restate the "
    "plan's own choices. If the plan already fits what they said, return no changes: "
    "that is the usual answer."
)


@dataclass
class Tailored:
    plan: Plan
    #: One line per applied change, for the ready message ("**Monday**: Added …").
    lines: list[str] = field(default_factory=list)
    cost_usd: float = 0.0


def _setup_words(memory, conversation_id: str, user_id: str, plan: Plan) -> str:
    bundle = memory.assemble_context(conversation_id, user_id, plan)
    mine = [m.content for m in bundle.recent_turns if m.role == ChatRole.user]
    text = "\n".join(f"- {m}" for m in mine)
    return text[-MAX_WORDS_CHARS:]


def _day(plan: Plan, session_id: str | None) -> str | None:
    s = next((x for x in plan.all_sessions() if x.id == session_id), None)
    return s.date.strftime("%A") if s is not None else None


def _every_week(op: adaptation.ShortLoopOp) -> bool:
    return getattr(op, "apply_to", None) == "rest_of_block"


def tailor(
    *,
    gateway,
    repo: Repository,
    catalog: ExerciseCatalog,
    memory,
    user: UserModel,
    conversation_id: str,
    plan: Plan,
) -> Tailored:
    """Check the just-built `plan` against what the athlete said; apply what passes."""
    words = _setup_words(memory, conversation_id, user.user_id, plan)
    notes = coach_notes.prompt_lines(user)
    if not words.strip() and not notes:
        return Tailored(plan)

    ctx = context(repo, catalog, memory, user, conversation_id, plan.id, words)
    seen = chat_tools.for_model("get_plan", chat_tools.execute_tool("get_plan", {}, ctx))
    prompt = (
        f"Today is {date.today().strftime('%A')} {date.today().isoformat()}.\n\n"
        f"What the athlete said in setup:\n{words or '(nothing typed)'}\n\n"
        + ("\n".join(notes) + "\n\n" if notes else "")
        + "The plan the app built (JSON):\n"
        + json.dumps(seen, default=str)
    )
    try:
        reply, usage = gateway.complete_json(
            schema=TailorReply,
            messages=[{"role": "user", "content": prompt}],
            system=reply_language.add(SYSTEM),
            feature=Feature.plan_generation,
            max_tokens=2048,
            retry_unusable=False,
        )
    except (LLMNotConfiguredError, LLMUnusableError) as exc:
        logger.info("tailoring pass skipped: %s", exc)
        return Tailored(plan)
    except Exception as exc:  # noqa: BLE001 - any provider failure
        # A timeout or an error at the provider: the plan is already
        # saved, so the build goes on with the planner's plan instead of failing.
        logger.warning("tailoring pass failed, plan kept as built: %s", type(exc).__name__)
        return Tailored(plan)
    try:
        out = apply_changes(ctx, repo, catalog, user, plan, reply)
    except Exception:
        # Whatever a change did, the stored plan is the one that passed the checks.
        logger.warning("tailoring changes could not be applied", exc_info=True)
        return Tailored(repo.get_plan(plan.id) or plan)
    out.cost_usd = float(getattr(usage, "cost_usd", 0.0) or 0.0)
    return out


def context(repo: Repository, catalog: ExerciseCatalog, memory, user: UserModel,
            conversation_id: str, plan_id: str, athlete_words: str = ""):
    """The tool context the pass proposes through (the plan is re-read on each call)."""
    ctx = chat_tools.ToolContext(
        repo=repo, catalog=catalog, memory=memory, user_id=user.user_id,
        conversation_id=conversation_id,
        plan_provider=lambda: repo.get_plan(plan_id),
    )
    # An exercise two capability rungs up passes only when the athlete named it.
    ctx.athlete_words = athlete_words
    return ctx


def apply_changes(ctx, repo: Repository, catalog: ExerciseCatalog, user: UserModel,
                  plan: Plan, reply: TailorReply | None) -> Tailored:
    """Apply the model's changes that pass the checks, one at a time; the lines say what."""
    out = Tailored(plan)
    if reply is None:
        return out
    for change in reply.changes[:MAX_CHANGES]:
        done = _apply_one(ctx, repo, catalog, user, change)
        if done is None:
            continue
        applied, made_room = done
        out.plan = applied
        # Shown to the athlete: the same health check as any model-written line (fourth
        # audit L2).
        why = output_guard.clean(safe_text(change.why, MAX_WHY))
        if not why:
            continue
        why = why.rstrip(".")
        if made_room:
            why += i18n._(" (in place of {exercise}, so the workout keeps its length)",
                          exercise=made_room)
        day = _day(applied, change.op.session_id)
        when = (f"from **{day}** on" if _every_week(change.op) else f"**{day}**") if day else ""
        out.lines.append(f"{when}: {why}" if when else why)
    return out


def _propose(ctx, ops: list[dict], rationale: str) -> dict:
    return chat_tools.execute_tool("propose_plan_change",
                                   {"ops": ops, "rationale": rationale}, ctx)


def _making_room(proposed: dict, op: adaptation.ShortLoopOp) -> tuple[dict, str] | None:
    """A change that makes a workout run past the athlete's length
    (time.session_window.v1): the remove op for the accessory that brings it back in
    (`session_length` drop options; never the main lift or what the change adds), and that
    exercise's name. None when nothing does."""
    over = proposed.get("over_time") or []
    first = over[0] if over else None
    option = next((o for o in (first or {}).get("drop_options") or []
                   if o.get("minutes_after", 10**6) <= first.get("window_minutes", 0)), None) \
        if first else None
    if option is None:
        return None
    remove = {"action": "remove", "session_id": first["session_id"],
              "prescription_id": option["prescription_id"]}
    if _every_week(op):
        remove["apply_to"] = "rest_of_block"
    return remove, str(option["exercise"])


def _apply_one(ctx, repo: Repository, catalog: ExerciseCatalog, user: UserModel,
               change: TailorChange) -> tuple[Plan, str | None] | None:
    """The plan with `change` applied, and the exercise taken out to make room for it."""
    from app.coach import plan_service

    ops = [change.op.model_dump(exclude_none=True)]
    proposed = _propose(ctx, ops, change.why)
    if not (proposed.get("ok") and proposed.get("ops") and proposed.get("applicable")):
        logger.info("tailoring change dropped: %s", proposed.get("rejected_reason")
                    or proposed.get("dropped") or proposed.get("detail"))
        return None
    made_room = None
    if proposed.get("over_time"):
        # Nobody asked for a longer workout: the change makes room for itself, or it is
        # dropped (time.session_window.v1; the athlete can still ask for it in chat, where
        # a longer workout is said and theirs to keep).
        room = _making_room(proposed, change.op)
        if room is not None:
            proposed = _propose(ctx, [*ops, room[0]], change.why)
            made_room = room[1]
        if room is None or not (proposed.get("ok") and proposed.get("applicable")) \
                or proposed.get("over_time"):
            logger.info("tailoring change dropped: the workout would run past its length")
            return None
    diff = PlanDiff.model_validate({"ops": proposed["ops"], "scope": proposed.get("scope",
                                    "session"), "rationale": proposed.get("rationale", "")})
    result = plan_service.apply_diff_versioned(
        repo, catalog, proposed["plan_id"], diff,
        expected_version=proposed.get("expected_version"))
    fresh = repo.get_user_model(user.user_id)
    if pending_proposal.clear(fresh, proposed["plan_id"]):
        repo.save_user_model(fresh)  # applied, or not: nothing waits on a card
    if not result.applied:
        logger.info("tailoring change not applied: %s", result.rejected_reason)
        return None
    return result.plan, made_room
