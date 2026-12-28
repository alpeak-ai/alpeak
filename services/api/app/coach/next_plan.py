"""The next plan: built when a plan ends, from what the athlete said and what they did.

The coach adapting to the athlete is the point of the app, so a plan running out is not
the end of coaching:

- **What they said** at the plan's check-ins (app/coach/check_ins.py), the end-of-plan one
  first: too hard → one set fewer per exercise (`feedback.too_hard.v1`), too easy → a step
  harder (`feedback.too_easy.v1`), workouts too long → shorter ones (`feedback.shorter.v1`),
  something new / the same again → the novelty budget (`feedback.variety.v1`), worn out →
  the lighter week comes sooner (`block.length.response.v1`). Likes, dislikes, events and
  schedule changes they mentioned are already on their profile and plan.
- **What they did**: the plan-length rules, the novelty budget, the forecasts and starting
  weights read the last plan's logs as before.

The daily job (`maybe_build`) builds it the day after the last plan's last workout when
the athlete was still training (a workout in its last weeks, or an answer at its end) and
posts it with what changed; otherwise it asks once whether they want the next one.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import TYPE_CHECKING

from app import i18n, rulebook
from app.models import IntensityType, Plan, PlanningInputs, SessionStatus, UserModel
from app.models.plan import Why

if TYPE_CHECKING:
    from app.data.exercise_db import ExerciseCatalog
    from app.data.repository import Repository

logger = logging.getLogger(__name__)
BOOK = rulebook.get()
_HARD = BOOK.rule("feedback.too_hard.v1")
_EASY = BOOK.rule("feedback.too_easy.v1")
_VARIETY = BOOK.rule("feedback.variety.v1")
_SHORTER = BOOK.rule("feedback.shorter.v1")
_FINISHERS = frozenset({"cardio", "mobility", "balance"})

#: The athlete counts as still training when they did a workout this many days before the
#: plan's end (or answered its end-of-plan check-in).
ACTIVE_DAYS = 21

#: The tap under "your plan has ended" that builds the next one.
NEXT_PLAN_TAP = i18n.N_("Build my next plan")
NOT_NOW_TAP = i18n.N_("Not now")


def feedback(plan: Plan | None) -> dict[str, str]:
    """What the athlete said about `plan` at its check-ins, the latest answer winning (the
    end-of-plan one last)."""
    out: dict[str, str] = {}
    if plan is None or not plan.blocks:
        return out
    ordered = sorted((c for c in plan.blocks[0].check_ins if c.kind != "setup"), key=lambda c: (c.kind == "end_of_plan",
                                                               c.asked_on))
    for c in ordered:
        out.update(c.answer)
    return out


def worn_out(fb: dict[str, str]) -> bool:
    return fb.get("feeling") in ("worn_out", "run_down")


def variety(fb: dict[str, str]) -> str | None:
    """How many new exercises their answers ask for (feedback.variety.v1), None: as set."""
    if fb.get("variety") == "new_exercises" or fb.get("enjoyment") == "not_enjoying":
        return str(_VARIETY["more"])
    return str(_VARIETY["fewer"]) if fb.get("variety") == "same_exercises" else None


def adjust_inputs(user: UserModel, inputs: PlanningInputs, fb: dict[str, str],
                  previous: Plan | None) -> tuple[UserModel, PlanningInputs, list[Why]]:
    """The athlete's answers that change what the planner is given: their workout length
    and the novelty budget. Returns copies and the decisions for the plan's trace."""
    whys: list[Why] = []
    if fb.get("time_fit") == "too_long" or fb.get("schedule") == "shorter":
        before = user.session_minutes or _typical_minutes(previous)
        if before:
            minutes = max(int(_SHORTER["min_minutes"]), before - int(_SHORTER["minutes_minus"]))
            if minutes < before:
                user = user.model_copy(update={"session_minutes": minutes})
                whys.append(_SHORTER.trace(kind="feedback", minutes=minutes))
    if (asked := variety(fb)) is not None:
        inputs = inputs.model_copy(update={"novelty_appetite": asked})
        whys.append(_VARIETY.trace("more" if asked == _VARIETY["more"] else "fewer",
                                   kind="feedback"))
    return user, inputs, whys


def _typical_minutes(plan: Plan | None) -> int | None:
    if plan is None:
        return None
    times = sorted(s.estimated_minutes for s in plan.all_sessions()
                   if not s.ad_hoc and s.estimated_minutes)
    return times[len(times) // 2] if times else None


def adjust_plan(plan: Plan, catalog: ExerciseCatalog, fb: dict[str, str]) -> list[Why]:
    """The answers that change the dose of the plan just built (its lighter week left as
    built). Returns the decisions for the plan's trace."""
    if not plan.blocks:
        return []
    sessions = [s for w in plan.blocks[0].weeks if not w.is_deload for s in w.sessions]

    def lifts(session):
        for p in session.prescriptions:
            ex = catalog.get(p.exercise_id)
            if ex is None or ex.category not in _FINISHERS:
                yield p

    if fb.get("difficulty") == "too_hard":
        floor = int(_HARD["min_sets"])
        for s in sessions:
            for p in lifts(s):
                if p.sets > floor:
                    p.sets -= int(_HARD["sets_minus"])
        return [_HARD.trace(kind="feedback")]
    if fb.get("difficulty") == "too_easy":
        floor, cap = float(_EASY["min_rir"]), int(_EASY["max_sets"])
        for s in sessions:
            eased = [p for p in lifts(s) if p.intensity_type == IntensityType.rir
                     and p.intensity_value is not None and p.intensity_value - 1 >= floor]
            for p in eased:
                p.intensity_value = float(p.intensity_value or 0) - float(_EASY["rir_minus"])
            if not eased and s.prescriptions and s.prescriptions[0].sets < cap:
                s.prescriptions[0].sets += int(_EASY["sets_plus"])
        return [_EASY.trace(kind="feedback")]
    return []


def ready_lines(plan: Plan) -> list[str]:
    """What the athlete's answers and their last plan changed in this one, for the plan's
    ready message (from its own trace, in the reader's language)."""
    if not plan.blocks:
        return []
    from app import i18n_content

    out = []
    for w in plan.blocks[0].why:
        if w.kind == "feedback" or w.rule == "block.length.response.v1" \
                and w.variant in ("longer", "sooner_lifts", "sooner_tired"):
            out.append(i18n_content.why_text(w))
    return out


# ------------------------------------------------------------------ the daily job

def finished(plan: Plan, today: date) -> bool:
    days = [s.date for s in plan.all_sessions() if not s.ad_hoc]
    return bool(days) and max(days) < today


def still_training(plan: Plan) -> bool:
    days = [s.date for s in plan.all_sessions() if not s.ad_hoc]
    if not days:
        return False
    since = max(days) - timedelta(days=ACTIVE_DAYS)
    if any(s.status == SessionStatus.done and s.date >= since for s in plan.all_sessions()):
        return True
    return any(c.kind == "end_of_plan" and c.answer for c in plan.blocks[0].check_ins) \
        if plan.blocks else False


def maybe_build(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
                today: date, *, writing: bool = False) -> Plan | None:
    """When `plan` (the athlete's latest) is over: build the next one and say so, or ask
    once whether they want it. Returns the new plan, if one was built. `writing`: the caller
    has the model write it around them next (app/coach/programme_jobs.py)."""
    from app.coach import plan_service, red_flags
    from app.coach.feed import post_assistant_message

    if not plan.blocks or plan.blocks[0].ended_noted or not finished(plan, today):
        return None
    if red_flags.plan_pause(user) is not None:
        return None  # on hold for a health reason: no new plan
    built = None
    with i18n.use(user.locale):
        if still_training(plan):
            built = plan_service.create_plan(repo, catalog, user, from_day=today)
            text = ready_message(built, writing=writing)
            from app.coach import quick_replies

            chips = [{"label": q.label, "action": q.action}
                     for q in quick_replies.build(created_plan=True)]
        else:
            text = i18n._("Your plan has ended. Want the next one?")
            chips = [{"label": i18n._(NEXT_PLAN_TAP), "action": "send"},
                     {"label": i18n._(NOT_NOW_TAP), "action": "send"}]

    def _note(p: Plan) -> None:
        p.blocks[0].ended_noted = True

    plan_service.update_plan(repo, plan.id, _note)
    post_assistant_message(repo, text, user_id=user.user_id, quick_replies=chips)
    if built is not None:
        logger.info("next plan %s built after plan %s", built.id, plan.id)
    return built


def ready_message(plan: Plan, *, writing: bool = False) -> str:
    from app.coach.orchestrator import plan_ready_message

    return plan_ready_message(plan, can_sync=False, tailored=ready_lines(plan), writing=writing)


def asks_for_next(message: str, plan: Plan | None, today: date) -> bool:
    """The "Build my next plan" tap, under an ended plan."""
    if plan is None or not finished(plan, today):
        return False
    said = " ".join(message.lower().split()).rstrip(".!")
    return said in {NEXT_PLAN_TAP.lower(), i18n._(NEXT_PLAN_TAP).lower()}
