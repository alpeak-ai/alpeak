"""The slim coach: one model call per chat turn, with the research findings in its prompt.

An experiment (setting `COACH_SLIM`), to compare by hand against the full chat spine in
orchestrator.py. Once a plan exists, a chat message goes to one tool loop with:

- a short coaching prompt, plus the rule book's reviewed findings and safety limits as text
  (app/rulebook/claims.json), instead of retrieval and citations;
- the athlete's profile, notes, recovery, recent training and plan summary in context;
- the same plan tools as today (proposals are still validated and shown as a card the
  athlete applies), and one `save_to_profile` tool: the model itself keeps what the athlete
  says that should shape later coaching (an injury, a healed knee, new equipment, less
  time, a dislike), in the same profile the planner and the safety checks read.

What it leaves out: the per-message reading pass (conversation analysis on the mid-tier
model), the reply guards and their nudges, the output screen, knowledge retrieval. What
stays in code: red-flag screening before any model call, onboarding, the planner, the plan
validator and the Apply card.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from app.coach import (
    athlete_state,
    check_ins,
    coach_notes,
    output_guard,
    pending_proposal,
    quick_replies,
    red_flags,
    reply_guard,
    reply_language,
    session_length,
)
from app.coach.schemas import AdaptPreviewOut, ChatResponse, ToolCallOut, UsageOut
from app.models import ChatMessage, ChatRole, Feature

if TYPE_CHECKING:
    from app.coach.orchestrator import Orchestrator
    from app.data.repository import Repository
    from app.models import Plan, UserModel

logger = logging.getLogger(__name__)

MAX_ROUNDS = 6

#: Every app tool except the research lookup (the findings are in the prompt instead).
DROPPED_TOOLS = ("search_knowledge",)
SYSTEM = """You are the coach inside a strength and fitness coaching app. The athlete chats with you on their phone.

How you coach:
- Talk like a great personal trainer: short, plain, warm, specific to this athlete. No jargon, no lectures, no markdown headings. Don't quote studies unless they ask for evidence.
- Respect what they want, can do and have (equipment, days, time, injuries, likes and dislikes). You may advise against something in a sentence with the reason, but don't refuse or moralise.
- Coach from the research guidelines below, adapted to this person, and from their own data: progress what they hit easily, hold or ease off when they are tired, sore, ill or slept badly.
- Pain or injury: save it with save_to_profile, and when it affects coming workouts, call propose_plan_change in the same turn to keep load off the painful area (a change you only describe never happens); suggest seeing a professional when it is sharp, swelling, numb or lasting, never diagnose.
- When something is unclear (which day, which exercise, how bad), ask one short question instead of guessing.
- When they ask why, explain from their own plan, data and goal.

Check-ins: when your last message asked how the plan is going and the athlete answers it, record the answer with answer_check_in.

Remembering: whenever the athlete tells you something about themselves that should shape coaching later (an injury or one that healed, new or lost equipment, days or time available, an event or a new sport, likes and dislikes, life changes), save it with save_to_profile in the same turn, before you answer. Passing remarks (tired today, the weather, one meal) are not saved.

The plan: get_plan shows it. Change it only through propose_plan_change: the app checks the change and shows it on a card with an Apply button the athlete presses, so say in a line or two what you propose and why, never that it is done, and don't list the changes again. Ask first when the change is big or unclear. Use find_exercises for real exercise names and never invent ids. When they say they trained outside the plan, log it with log_extra_workout; to fix a logged workout use correct_logged_workout. A planned trip, race or other event goes through plan_event. If the athlete describes a medical red flag (chest pain, fainting, numbness, signs of an eating disorder, pregnancy), call report_health_concern.
"""

#: The limits the plan validator enforces anyway, said up front so proposals fit them.
GUARDRAILS = (
    "Limits every plan keeps (the app checks them): at most 22 hard sets a week per "
    "muscle; at most 10 sets of one exercise in a workout; at most 4 more weekly sets per "
    "muscle from one week to the next; the same muscle not trained hard two days in a row; "
    "rests between 30 seconds and 5 minutes; nothing that loads an injured or painful area."
)

SAVE_TOOL = {
    "name": "save_to_profile",
    "description": (
        "Keep something the athlete said about themselves that should shape coaching from "
        "now on. Fill only what they said."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "injuries_add": {"type": "array", "items": {"type": "string"},
                             "description": "Body areas now injured or painful, e.g. 'left wrist'"},
            "injuries_clear": {"type": "array", "items": {"type": "string"},
                               "description": "Body areas the athlete says are fine again"},
            "equipment_add": {"type": "array", "items": {"type": "string"}},
            "equipment_remove": {"type": "array", "items": {"type": "string"}},
            "dislikes_add": {"type": "array", "items": {"type": "string"},
                             "description": "Exercises or kinds of training they don't want"},
            "likes_add": {"type": "array", "items": {"type": "string"},
                          "description": "Exercises they enjoy or want more of"},
            "days_per_week": {"type": "integer", "minimum": 1, "maximum": 7},
            "session_minutes": {"type": "integer", "minimum": 10, "maximum": 180},
            "note": {"type": "string",
                     "description": "Anything else to keep in mind, in one short sentence"},
        },
    },
}


NEW_PLAN_TOOL = {
    "name": "start_new_plan",
    "description": (
        "Build the athlete a whole new plan from scratch, replacing the current one. Only "
        "when they clearly ask for a new plan or to start over, never for a change to a "
        "day or an exercise (use propose_plan_change for those)."
    ),
    "input_schema": {"type": "object", "properties": {}},
}


def _check_in_tool() -> dict:
    from app.coach.check_ins import ANSWER_VALUES

    return {
        "name": "answer_check_in",
        "description": (
            "Record what the athlete's message answers to your open check-in question "
            "(only the fields it really answers, each from its list)."
        ),
        "input_schema": {"type": "object", "properties": {
            k: {"type": "string", "enum": list(v)} for k, v in ANSWER_VALUES.items()}},
    }


CHECK_IN_TOOL = _check_in_tool()

@cache
def findings() -> str:
    """The rule book's reviewed findings as plain text, with their certainty."""
    import app.rulebook as rb

    claims = json.loads((Path(rb.__file__).parent / "claims.json").read_text())["claims"]
    lines = [("Research guidelines (reviewed studies). Use them adapted to this athlete; "
              "keep the research behind the scenes unless they ask; don't present a "
              "low-certainty finding as settled."), GUARDRAILS]
    lines += [f"- {c['title']} ({c['certainty']} certainty): {c['statement']}" for c in claims]
    return "\n".join(lines)


def _profile_block(user: UserModel) -> str:
    keep = ("goals", "experience_level", "days_per_week", "session_minutes", "equipment",
            "dumbbell_max_kg", "dislikes", "injuries", "preferred_exercises", "age",
            "age_band", "sex", "activity_level", "height_cm", "body_mass_kg", "life_stage",
            "lifetime_history")
    data = {k: v for k, v in user.model_dump(mode="json").items()
            if k in keep and v not in (None, [], "")}
    lines = ["Athlete profile: " + json.dumps(data, ensure_ascii=False)]
    if user.sore_regions:
        lines.append("Sore lately: " + ", ".join(user.sore_regions))
    notes = coach_notes.prompt_lines(user)
    if notes:
        lines += ["Keep in mind:", *notes]
    if note := red_flags.prompt_note(user):
        lines.append(note)
    return "\n".join(lines)


def _clean(items) -> list[str]:
    return [str(x).strip() for x in (items or []) if str(x).strip()][:10]


def save_to_profile(repo: Repository, user_id: str, args: dict) -> dict:
    """Write what the model chose to keep into the athlete's profile."""
    from app.models.user import CoachNote

    user = repo.get_user_model(user_id)
    changed: list[str] = []
    for area in _clean(args.get("injuries_add")):
        if area.lower() not in (i.lower() for i in user.injuries):
            user.injuries.append(area)
            changed.append(f"injury: {area}")
    repo.save_user_model(user)
    cleared = _clean(args.get("injuries_clear"))
    if cleared:
        done = athlete_state.clear_limitations(repo, user_id, cleared)
        user = repo.get_user_model(user_id)
        changed += [f"cleared: {c}" for c in (done or cleared)]
    for item in _clean(args.get("equipment_add")):
        if item not in user.equipment:
            user.equipment.append(item)
            changed.append(f"equipment: {item}")
    for item in _clean(args.get("equipment_remove")):
        if item in user.equipment:
            user.equipment.remove(item)
            changed.append(f"no longer: {item}")
    for item in _clean(args.get("dislikes_add")):
        if item not in user.dislikes:
            user.dislikes.append(item)
            changed.append(f"dislikes: {item}")
    for item in _clean(args.get("likes_add")):
        if item not in user.preferred_exercises:
            user.preferred_exercises.append(item)
            changed.append(f"likes: {item}")
    if isinstance(args.get("days_per_week"), int) and 1 <= args["days_per_week"] <= 7:
        user.days_per_week = args["days_per_week"]
        changed.append(f"days per week: {user.days_per_week}")
    if isinstance(args.get("session_minutes"), int) and 10 <= args["session_minutes"] <= 180:
        user.session_minutes = args["session_minutes"]
        changed.append(f"minutes: {user.session_minutes}")
    note = str(args.get("note") or "").strip()[:200]
    if note:
        user.coach_notes.append(CoachNote(kind="life_context", text=note))
        changed.append(f"note: {note}")
    repo.save_user_model(user)
    return {"ok": True, "saved": changed or ["nothing new"]}


def turn(orch: Orchestrator, user: UserModel, user_id: str, conversation_id: str,
         message: str, plan: Plan, flags=()) -> ChatResponse:
    """One chat turn of the slim coach, once a plan exists."""
    from app.coach import tools as chat_tools
    from app.coach import turn_status
    from app.coach.orchestrator import (
        CHAT_TURN_MAX_TOKENS,
        TOOL_RESULT_MAX_CHARS,
        TOOL_RESULT_MAX_CHARS_BY_TOOL,
        _event_reply,
        _latest_plan,
        _schedule_reply,
        _schedules,
        _today_line,
    )
    from app.llm import messages as wire

    ctx = chat_tools.ToolContext(
        repo=orch.repo, catalog=orch.catalog, memory=orch.memory, user_id=user_id,
        conversation_id=conversation_id, garmin=orch.garmin,
        plan_provider=lambda: _latest_plan(orch.repo, user_id), knowledge=orch.knowledge,
    )
    bundle = orch.memory.assemble_context(conversation_id, user_id, plan)
    mine = [m.content for m in bundle.recent_turns if m.role == ChatRole.user][-3:]
    ctx.athlete_words = " ".join([*mine, message])
    ctx.message = message
    ctx.flags = tuple(flags)  # the keyword reading of pain etc., as in the full coach
    can_send = orch._can_sync(user_id)
    tools = [t for t in chat_tools.tool_dicts(can_send=can_send)
             if t["name"] not in DROPPED_TOOLS]
    tools += [SAVE_TOOL, NEW_PLAN_TOOL]
    asked = check_ins.open_check_in(plan, date.today())
    if asked is not None:
        tools.append(CHECK_IN_TOOL)

    def system_for(u: UserModel) -> str:
        return "\n\n".join(x for x in (
            SYSTEM, findings(), _today_line(), reply_language.prompt_line(),
            _profile_block(u)) if x)

    state = athlete_state.build(orch.repo, orch.catalog, user, plan)
    msgs = orch._working_messages(
        bundle, message, [], None,
        pending_note=pending_proposal.context_note(user, plan),
        state_note="\n\n".join(x for x in (
            state.prompt_block(), check_ins.context_note(plan, date.today(), orch.catalog)) if x),
    )
    total = UsageOut(feature=Feature.chat.value)
    preview: AdaptPreviewOut | None = None
    trace: list[ToolCallOut] = []
    preview_out: dict | None = None
    event_out: dict | None = None
    logged: list[dict] = []
    reply = ""
    held: list[str] = []
    nudged = False
    left_out: list[str] = []
    acted: set[str] = set()
    failures: list[dict] = []
    for round_no in range(MAX_ROUNDS):
        turn_status.set_step(user_id, turn_status.WRITING if trace or round_no
                             else turn_status.THINKING)
        if total.cost_usd >= orch.settings.chat_turn_max_usd > 0:
            break
        res = orch.gateway.complete_with_tools(
            messages=msgs, system=system_for(orch.repo.get_user_model(user_id)), tools=tools,
            feature=Feature.chat, max_tokens=CHAT_TURN_MAX_TOKENS,
        )
        total.model = res.model or total.model
        total.tokens_in += res.tokens_in
        total.tokens_out += res.tokens_out
        total.cost_usd += res.cost_usd
        total.offline = res.offline
        msgs.append(wire.assistant_turn(res.text, res.tool_calls))
        if not res.tool_calls:
            reply = res.text.strip()
            # A change exists only as a card: a reply that claims one without it gets one
            # more round to propose it, then is replaced (same check as the full coach;
            # Thib's preview test 2026-12-01: "I'll swap the goblet squat" with no card).
            step = reply_guard.next_step(
                reply, has_card=preview is not None, nudged=nudged, acted=acted,
                card_applicable=preview is None or preview.applicable,
                left_out=bool(left_out))
            if step == "left_out_nudge":
                nudged = True
                msgs.append({"role": "user", "content": reply_guard.left_out_nudge(left_out)})
                continue
            nudge = {"nudge": reply_guard.NUDGE, "blocked_nudge": reply_guard.BLOCKED_NUDGE,
                     "checks_nudge": reply_guard.CHECKS_NUDGE}.get(step)
            if nudge:
                logger.warning("slim coach reply needs another round: %s", step)
                nudged = True
                msgs.append({"role": "user", "content": nudge})
                continue
            if step == "blocked_replace" and preview_out is not None:
                reply = reply_guard.blocked_reply(preview_out)
            elif step == "checks_replace":
                reply = reply_guard.checks_reply(preview_out)
            elif step == "replace":
                reply = reply_guard.unbacked_reply(failures, pending=bool(
                    pending_proposal.extra_sessions(orch.repo.get_user_model(user_id), plan)))
            break
        for call in res.tool_calls:
            name = call.get("name", "")
            args = call.get("input") or {}
            turn_status.set_tool(user_id, name)
            if name == "start_new_plan":
                # A whole new plan, as the reading pass would route it in the full coach.
                return orch._setup_turn(orch.repo.get_user_model(user_id), conversation_id,
                                        message, None, new_plan=True, flags=list(flags))
            if name == "answer_check_in" and asked is not None:
                answer = check_ins.CheckInAnswer.model_validate(args).values()
                if answer:
                    check_ins.record(orch.repo, plan, asked.id, answer, message, date.today())
                out = {"ok": bool(answer), "recorded": answer}
            elif name == "save_to_profile":
                out = save_to_profile(orch.repo, user_id, args)
            else:
                out = chat_tools.execute_tool(name, args, ctx)
            ok = bool(out.get("ok", True))
            trace.append(ToolCallOut(name=name, ok=ok, error=None if ok else str(
                out.get("detail") or out.get("error") or "")[:300]))
            if not ok or (name == "propose_plan_change" and not out.get("ops")):
                failures.append({"tool": name, **out})
            elif name in reply_guard.ACTION_TOOLS:
                acted.add(name)
            if name == "propose_plan_change" and ok and out.get("ops"):
                preview = AdaptPreviewOut(
                    **{k: v for k, v in out.items() if k in AdaptPreviewOut.model_fields})
                preview_out = out
                left_out = list(out.get("named_but_unchanged") or [])
            if name == "log_extra_workout" and ok:
                logged.append(out)
            if name == "plan_event" and ok:
                event_out = out
            if name == "plan_event" and ok and out.get("options") and preview_out is None:
                preview = AdaptPreviewOut(
                    **{k: v for k, v in out.items() if k in AdaptPreviewOut.model_fields})
            content = json.dumps(chat_tools.for_model(name, out), default=str)
            limit = TOOL_RESULT_MAX_CHARS_BY_TOOL.get(name, TOOL_RESULT_MAX_CHARS)
            if len(content) > limit:
                content = content[:limit] + "…[truncated]"
            msgs.append(wire.tool_result_turn(call, content))
        if ctx.health_concern is not None:
            fresh = orch.repo.get_user_model(user_id)
            said = red_flags.raise_flag(fresh, ctx.health_concern)
            orch.repo.save_user_model(fresh)
            reply = said.reply
            held = list(said.chips)
            preview = None
            preview_out = event_out = None
            break
    if preview is None and reply_guard.claims_change(reply, acted):
        # Out of rounds or money with a promise still unbacked: say so honestly.
        reply = reply_guard.unbacked_reply(failures, pending=False)
    # Dates and options on a card are worded from the tool result, so the reply can't
    # contradict the card (same as the full coach).
    if event_out is not None and preview_out is None:
        reply = _event_reply(event_out, reply)
    elif preview_out is not None and _schedules(preview_out):
        reply = _schedule_reply(preview_out, logged)
    if preview is not None and not preview.applicable and not preview.options:
        preview = None  # a card that can't be applied is never shown
    if reply_guard.is_blank(reply):
        reply = (preview.rationale if preview is not None and preview.rationale
                 else "Sorry, I lost my train of thought there. Could you say that again?")
    reply, labels = quick_replies.split_trailer(reply)
    # The same finishing steps as the full coach: a check-in answer gets its card, every
    # reply is screened, and running over time is said.
    if not held:
        if preview is not None:
            orch._check_in_card(user_id, offer=False)
        elif (card := orch._check_in_card(user_id)) is not None:
            preview, why = card
            if why not in reply:
                reply = (reply.rstrip() + "\n\n" + why).strip()
        reply, caught = output_guard.screen_reply(orch.gateway, reply)
        if caught:
            logger.warning("slim coach reply screened: %s", caught)
        labels = output_guard.clean_labels(labels)
        if preview is not None and preview.over_time:
            reply = session_length.ensure_flagged(reply, preview.over_time)
    orch.memory.append_episodic(ChatMessage(
        conversation_id=conversation_id, role=ChatRole.assistant, content=reply,
        tokens_in=total.tokens_in, tokens_out=total.tokens_out))
    orch.memory.maybe_compact(conversation_id)
    orch.memory.prune(conversation_id)
    return ChatResponse(
        conversation_id=conversation_id, reply=reply, flags=[], plan_id=plan.id,
        created_plan=False, usage=total, plan_diff=preview, citations=[],
        quick_replies=([quick_replies.QuickReply(label=c) for c in held] if held
                       else quick_replies.build(model_labels=labels, plan_diff=preview)),
        tool_calls=trace, reasons=[],
    )
