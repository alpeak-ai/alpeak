"""Chat spine endpoints (DESIGN.md §8).

Chat is LLM-only — no model, no chat answer:

* POST /chat — one tool-driven turn. No LLM key configured ⇒ 503 `no_llm_key` (there is no
  deterministic fallback). At the monthly budget cap ⇒ 429 budget-reached and the UI pauses
  chat; non-chat features are unaffected (§2.10).
* Onboarding taps (POST /chat with `onboarding`: an answer chip, a recap item, "Build my
  plan") and a typed "build it" at the recap card need no model, so they work with no key
  and past the budget cap; GET /onboarding is the question to ask now (or the recap card).
* The coaching allowance (app.coach.allowance) pauses chat for someone (not on Included) who used
  this month's share, or is on Free: 429 with the athlete's own words in `message`.
* GET /chat/progress — what the coach is doing on the message being answered, in plain
  words, for the line under the typing dots (app/coach/turn_status.py).
* GET /chat/status — is the coach available right now? Keyless or at the cap ⇒
  available=false with an explicit reason, so the UI shows the "coach offline" / "budget
  reached" state and pauses the composer (§2.9, §8).
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app import clock, features, i18n, push, roles
from app.auth import get_user_id
from app.coach import allowance, app_use, budget, photo_log, timing, turn_status
from app.coach.feed import MAIN_CONVERSATION_ID
from app.coach.schemas import (
    AllowanceOut,
    BudgetOut,
    ChatProgressOut,
    ChatRequest,
    ChatResponse,
    ChatStatusOut,
    OnboardingStateOut,
    UsageOut,
    WelcomeIn,
)
from app.coach.turn_limits import TurnRefusedError
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free, member
from app.llm.gateway import (
    AllowanceReachedError,
    LLMNotConfiguredError,
    LLMUnusableError,
    is_timeout,
)
from app.models import ChatMessage, ChatRole, Feature
from app.tenancy import SEPARATOR, conversation_key, public_conversation_id

logger = logging.getLogger(__name__)

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


@router.get("/chat/messages", response_model=list[ChatMessage])
def chat_messages(
    conversation_id: str = MAIN_CONVERSATION_ID,
    limit: int = Query(default=200, ge=1, le=200),
    before: str | None = None,
    user_id: str = Depends(get_user_id),
) -> list[ChatMessage]:
    """The main conversation's transcript — including coach-initiated messages the scheduler
    and the Garmin sync post (post-pull review, analysis-done), so the chat UI can show
    them (DESIGN.md §3, §11).

    Always paged: the latest `limit` messages (200 when not given), or the `limit` just
    before message id `before` (oldest first either way). A page shorter than `limit`
    means the start of the conversation."""
    repo = get_container().repo
    key = _conversation(user_id, conversation_id)
    admin = roles.is_admin(user_id, repo)
    return [_for_client(m, user_id, admin) for m in repo.get_messages_page(key, limit, before)]


def _for_client(m: ChatMessage, user_id: str, admin: bool) -> ChatMessage:
    """A stored message as its owner's client sees it: the public conversation id (a
    member's stored key carries their user id, which the client must never send back:
    `_conversation` refuses it), and token counts for an admin only."""
    update: dict = {"conversation_id": public_conversation_id(user_id, m.conversation_id)}
    if not admin:
        update |= {"tokens_in": None, "tokens_out": None}
    if m.quick_replies:
        # Suggested replies were stored in the language of their day: shown in today's.
        update["quick_replies"] = [{**q, "label": i18n.now_in_current(q["label"])}
                                   if q.get("label") else q for q in m.quick_replies]
    return m.model_copy(update=update)


def _last_id(repo, key: str) -> str | None:
    last = repo.get_messages_page(key, 1)
    return last[0].id if last else None


def _since(repo, key: str, last_id: str | None, user_id: str) -> list[ChatMessage]:
    """The messages stored after `last_id` (this turn's), oldest first, as the client sees
    them: the client swaps its own copies for these, so it shows the server's order."""
    page = repo.get_messages_page(key, 20)
    ids = [m.id for m in page]
    new = page[ids.index(last_id) + 1:] if last_id in ids else page
    admin = roles.is_admin(user_id, repo)
    return [_for_client(m, user_id, admin) for m in new]


def _conversation(user_id: str, conversation_id: str | None) -> str:
    """This user's storage key for a client-given conversation id. A client never sends
    a scoped key: one with the separator is refused, so no id can reach another user's
    conversation."""
    conversation_id = conversation_id or MAIN_CONVERSATION_ID
    # Their own stored key, as an older web build sent it back after reading history
    # (first-user feedback F1): it can only name their own conversation, so it's taken.
    conversation_id = conversation_id.removeprefix(f"{user_id}{SEPARATOR}")
    if SEPARATOR in conversation_id:
        raise HTTPException(status_code=400, detail="invalid conversation id")
    return conversation_key(user_id, conversation_id)


@router.get("/chat/status", response_model=ChatStatusOut)
def chat_status(user_id: str = Depends(get_user_id)) -> ChatStatusOut:
    c = get_container()
    b = budget.budget_status(c.repo, user_id, c.settings)
    a = allowance.status(c.repo, user_id, c.settings)
    if a.state == "not_included":
        reason = "not_included"
    elif b.reached or a.reached:
        reason = "budget_reached"
    elif c.settings.llm_offline:
        reason = "no_llm_key"
    else:
        reason = "ok"
    admin = roles.is_admin(user_id, c.repo)
    return ChatStatusOut(
        available=reason == "ok",
        reason=reason,
        llm_offline=c.settings.llm_offline,
        # Dollars are for admins: everyone else reads their allowance in plain words.
        budget=BudgetOut(
            monthly_budget_usd=b.monthly_budget_usd if admin else 0.0,
            month=b.month,
            spent_usd=b.spent_usd if admin else 0.0,
            remaining_usd=b.remaining_usd if admin else 0.0,
            reached=b.reached,
        ),
        allowance=allowance_out(a),
    )


def allowance_out(a: allowance.AllowanceStatus) -> AllowanceOut:
    return AllowanceOut(
        tier=a.tier.value, state=a.state, percent_used=round(a.fraction * 100),
        resets_on=a.resets_on.isoformat(),
        trial_ends_on=a.trial_ends_on.isoformat() if a.trial_ends_on else None,
        message=a.message(),
    )


def for_client(resp: ChatResponse, admin: bool) -> ChatResponse:
    """What a member's client gets: no dollars, models or tool trace (those are for
    admins and the eval suite)."""
    if admin:
        return resp
    resp.usage = UsageOut(feature=resp.usage.feature, offline=resp.usage.offline,
                          truncated=resp.usage.truncated)
    resp.tool_calls = []
    return resp


# Typed text during onboarding with no model key: the athlete can still tap the answers.
OFFLINE_ONBOARDING = i18n.N_("The coach is offline right now. Tap an answer instead.")
OFFLINE = i18n.N_("The coach is offline right now. You can still log workouts.")


@router.get("/onboarding", response_model=OnboardingStateOut)
def onboarding_state(user_id: str = Depends(get_user_id)) -> OnboardingStateOut:
    """The onboarding question to ask now (with its tap answers) or the recap card; both
    empty once a plan exists. No model, no writes."""
    c = get_container()
    return _state_out(c, user_id, c.orchestrator.onboarding_state(user_id))


def _state_out(c, user_id: str, st) -> OnboardingStateOut:
    return OnboardingStateOut(
        question=st.question, recap=st.recap,
        has_plan=bool(c.repo.list_plans(user_id)),
        answered=st.answered, total=st.total, welcome=st.welcome, tour=st.tour,
        form=st.form,
    )


@router.post("/onboarding/welcome", response_model=OnboardingStateOut)
def onboarding_welcome(req: WelcomeIn, user_id: str = Depends(get_user_id)) -> OnboardingStateOut:
    """The first-open welcome's choice (a health app connected, or "Skip for now"),
    remembered so the welcome isn't shown again. No model."""
    c = get_container()
    return _state_out(c, user_id, c.orchestrator.choose_welcome(user_id, req.choice))


@router.post("/onboarding/tour", response_model=OnboardingStateOut)
def onboarding_tour(user_id: str = Depends(get_user_id)) -> OnboardingStateOut:
    """The first-run tour of the tabs was finished or skipped: remembered so it isn't
    shown again. No model."""
    c = get_container()
    return _state_out(c, user_id, c.orchestrator.finish_tour(user_id))


@router.post("/onboarding/restart", dependencies=[member(E.new_programme)], response_model=OnboardingStateOut)
def onboarding_restart(user_id: str = Depends(get_user_id)) -> OnboardingStateOut:
    """Settings → Reset plan: removes the plan and the onboarding answers and asks
    the questions again; logged workouts, measured history, connections and the chat
    stay. No model. (Start over, everything gone: POST /me/start-over.)"""
    c = get_container()
    return _state_out(c, user_id, c.orchestrator.start_over(user_id))


@router.get("/chat/progress", response_model=ChatProgressOut)
def chat_progress(user_id: str = Depends(get_user_id)) -> ChatProgressOut:
    """What the coach is doing on this person's message right now ("Reading your plan"),
    for the line under the typing dots, and its reply as far as it is written; null
    between turns. No model, nothing metered."""
    from app.coach import week_jobs
    return ChatProgressOut(status=turn_status.current(user_id),
                           draft=turn_status.current_draft(user_id),
                           writing_week=week_jobs.busy(user_id))


@router.post("/chat", dependencies=[member(E.coach)], response_model=ChatResponse)
def chat(
    req: ChatRequest,
    response: Response,
    user_id: str = Depends(get_user_id),
) -> ChatResponse:
    c = get_container()
    key = _conversation(user_id, req.conversation_id)
    last_id = _last_id(c.repo, key)
    # Where the time goes (app.coach.timing): logged once per turn, and sent back as
    # Server-Timing for the latency probe (scripts/coach_latency.py).
    started = clock.now()
    with timing.turn("tap" if req.onboarding else "message") as t:
        try:
            resp = _chat(req, user_id)
        finally:
            turn_status.clear(user_id)
        if not c.settings.is_production or roles.is_admin(user_id, c.repo):
            # The breakdown names the models and their token counts: an admin's, like
            # the usage numbers (`for_client`). A member of a production server gets
            # none; previews and tests keep it for the latency probe.
            response.headers["Server-Timing"] = timing.server_timing(t)
    # They left the app while the coach worked on it: a notification says it's done
    # (app/push.py). Best-effort.
    try:
        push.reply_ready(c.settings, c.repo, user_id, started=started,
                         plan_changed=resp.plan_diff is not None or resp.created_plan)
    except Exception:
        logger.exception("the reply-ready notification failed")
    # What this turn stored (their message and the replies), with ids and server order,
    # so the client never shows its own copies out of order (first-user feedback F2).
    resp.messages = _since(c.repo, key, last_id, user_id)
    return resp


def _chat(req: ChatRequest, user_id: str) -> ChatResponse:
    c = get_container()
    # An answer typed exactly as one of the question's own is its tap.
    tap = req.onboarding or c.orchestrator.typed_tap(user_id, req.message)
    if tap is not None or c.orchestrator.safety_answers(user_id, req.message):
        # Applied in code (app/coach/onboarding.py), or answered by safety with fixed
        # words (app/coach/red_flags.py: a red flag, a minor, a pause lifted): no model
        # call, nothing metered.
        key = _conversation(user_id, req.conversation_id)
        building = tap is not None and tap.kind == "build"
        if not building:
            resp = c.orchestrator.handle_message(user_id, req.message, key, tap=tap)
        else:
            # "Build my plan" has the model write the programme next
            # (app/coach/programme_jobs.py), so it runs under the same guard as a typed
            # message: one at a time per person, and the rolling limit.
            try:
                with c.turns.turn(user_id):
                    resp = c.orchestrator.handle_message(user_id, req.message, key, tap=tap)
            except TurnRefusedError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail(),
                                    headers=exc.headers()) from exc
        resp.conversation_id = public_conversation_id(user_id, resp.conversation_id)
        return for_client(resp, roles.is_admin(user_id, c.repo))
    if req.photo and not features.is_on(photo_log.FEATURE, user_id):
        raise HTTPException(status_code=404, detail="Not found")
    if not req.message.strip() and not req.photo:
        raise HTTPException(status_code=422, detail=i18n._("Write a message first."))
    try:
        with c.turns.turn(user_id):
            out = _model_turn(c, req, user_id)
    except TurnRefusedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail(),
                            headers=exc.headers()) from exc
    if req.photo:
        app_use.count(c.repo, user_id, app_use.of_feature(photo_log.FEATURE))
    return out


def _model_turn(c, req: ChatRequest, user_id: str) -> ChatResponse:
    """One typed message answered by the model (one at a time per user, see `turns`)."""
    a = allowance.status(c.repo, user_id, c.settings)
    b = budget.budget_status(c.repo, user_id, c.settings)
    if (not a.allows(Feature.chat) or b.reached) and not c.settings.llm_offline and (
            said := c.orchestrator.health_answer(user_id, req.message, req.conversation_id)):
        # The coach can't answer, but someone in danger still gets help (app/coach/red_flags.py).
        said.conversation_id = public_conversation_id(user_id, said.conversation_id)
        return for_client(said, roles.is_admin(user_id, c.repo))
    if not a.allows(Feature.chat):
        # The coaching allowance (app.coach.allowance): used up, or Free. Plain words for
        # the athlete; plan, logging and sync keep working.
        raise HTTPException(
            status_code=429,
            detail={"reason": "not_included" if a.state == "not_included" else "budget_reached",
                    "message": a.message(), "month": a.month},
        )
    if b.reached:
        # Hard monthly cap (DESIGN.md §2.10/§8): chat pauses with an explicit
        # budget-reached state; every non-chat endpoint keeps working. Dollars only for
        # admins.
        raise HTTPException(
            status_code=429,
            detail={
                "reason": "budget_reached",
                "month": b.month,
                **({"spent_usd": b.spent_usd, "monthly_budget_usd": b.monthly_budget_usd}
                   if roles.is_admin(user_id, c.repo) else {}),
            },
        )
    if c.settings.llm_offline:
        # No LLM key ⇒ no chat: there is no deterministic fallback answer.
        # The message is the athlete's copy (the reason is for admins, in Settings).
        onboarding = not c.repo.list_plans(user_id)
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "no_llm_key",
                "message": i18n._(OFFLINE_ONBOARDING if onboarding else OFFLINE),
            },
        )
    try:
        if req.photo:
            # Read once, then it's their words like any message (app/coach/photo_log.py).
            req = req.model_copy(update={
                "message": photo_log.with_photo(req.message, photo_log.read(c.gateway, req.photo)),
                "photo": None,
            })
        key = _conversation(user_id, req.conversation_id)
        resp = c.orchestrator.handle_message(user_id, req.message, key, live=req.live)
        resp.conversation_id = public_conversation_id(user_id, resp.conversation_id)
        return for_client(resp, roles.is_admin(user_id, c.repo))
    except AllowanceReachedError as exc:
        # Used up mid-turn (several model calls in one message).
        raise HTTPException(
            status_code=429, detail={"reason": "budget_reached", "message": str(exc)},
        ) from exc
    except LLMNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail={"reason": "no_llm_key", "message": str(exc)}) from exc
    except Exception as exc:  # noqa: BLE001 - every failure gets an answer in the thread
        return _turn_failed(c, req, user_id, exc)


# A typed message the coach couldn't answer (the model timed out, failed, or sent
# something unusable): said in the thread, so no message is left without a reply and the
# athlete knows their words were kept (first-user feedback F3).
TURN_FAILED = (i18n.N_("Sorry, I couldn't answer that just now. Your message is saved: "
               "send it again in a moment."))
TURN_FAILED_ONBOARDING = (i18n.N_("Sorry, I couldn't read that just now. Your message is saved: "
                          "send it again in a moment, or tap an answer below."))


def _provider_failure(exc: BaseException) -> bool:
    """The model side failed (timeout, connection, unusable output), not the app."""
    if is_timeout(exc) or isinstance(exc, LLMUnusableError):
        return True
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        module = type(cur).__module__.split(".")[0]
        if isinstance(cur, ConnectionError) or module in (
                "httpx", "httpcore", "mistralai", "anthropic", "google"):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _turn_failed(c, req: ChatRequest, user_id: str, exc: Exception) -> ChatResponse:
    if _provider_failure(exc):
        logger.warning("chat turn failed at the model: %s", type(exc).__name__)
    else:
        logger.exception("chat turn failed")
    key = _conversation(user_id, req.conversation_id)
    if req.photo:  # not read: what they sent still shows as theirs
        req = req.model_copy(update={"message": photo_log.with_photo(req.message, "?"), "photo": None})
    recent = c.repo.get_messages_page(key, 1)
    if not (recent and recent[0].role == ChatRole.user and recent[0].content == req.message):
        c.memory.append_episodic(
            ChatMessage(conversation_id=key, role=ChatRole.user, content=req.message))
    state = c.orchestrator.onboarding_state(user_id)
    setup = state.question is not None or state.recap is not None
    reply = i18n._(TURN_FAILED_ONBOARDING if setup else TURN_FAILED)
    c.memory.append_episodic(
        ChatMessage(conversation_id=key, role=ChatRole.assistant, content=reply))
    return ChatResponse(
        conversation_id=public_conversation_id(user_id, key), reply=reply,
        question=state.question, recap=state.recap, flags=["turn_failed"],
    )
