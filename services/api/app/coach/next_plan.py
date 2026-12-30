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

In the last week they can already see what's coming (`preview`): the same build, not saved,
so it follows what they do and say until then. `promised` is what the model that writes the
plan afterwards has to keep of it.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import TYPE_CHECKING

from pydantic import BaseModel

from app import i18n, i18n_content, rulebook
from app.models import IntensityType, Plan, PlanningInputs, SessionStatus, UserModel
from app.models.plan import Why, load_per, one_implement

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
    out = []
    for w in plan.blocks[0].why:
        if w.kind == "feedback" or w.rule == "block.length.response.v1" \
                and w.variant in ("longer", "sooner_lifts", "sooner_tired"):
            out.append(i18n_content.why_text(w))
    return out


# ------------------------------------------------------------------ a look ahead

FEATURE = "next_plan_preview"
#: New exercises and main exercises shown: what someone reads at a glance.
MAX_SHOWN = 3
#: A gain in weight worth showing: about one more pair of small plates, or the next dumbbell.
WORTH_SHOWING_KG = 2.0


class ComingExercise(BaseModel):
    exercise_id: str
    name: str
    #: The weight it starts with; None without one (their own body, a timed hold).
    from_kg: float | None = None
    #: The weight is for each of two dumbbells or kettlebells.
    each: bool = False


class ComingLift(ComingExercise):
    """A main exercise that goes on, with its weight by its last hard week when that is a real
    step up."""

    to_kg: float | None = None


class NextPlanPreview(BaseModel):
    title: str
    first_workout: date
    weeks: int
    workouts_a_week: int
    minutes: int | None = None
    new: list[ComingExercise] = []
    lifts: list[ComingLift] = []
    #: Its last hard week, when the weights of `lifts` are reached; a lighter one may follow.
    hard_until: int
    #: What their answers about this plan change in the next one.
    because: list[str] = []


def as_if_finished(plan: Plan) -> Plan:
    """`plan` with the workouts still to do done: a week under way isn't a week missed."""
    plan = plan.model_copy(deep=True)
    for s in plan.all_sessions():
        if s.status in (SessionStatus.planned, SessionStatus.synced):
            s.status = SessionStatus.done
    return plan


def preview(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
            today: date) -> NextPlanPreview | None:
    """What the plan after `plan` looks like as things stand, from its last week on. None
    when it's too early, or when no next plan would be built by itself."""
    from app.coach import check_ins, plan_service, red_flags, routine_programme

    span = check_ins.last_week(plan)
    if span is None or today < span[0] or finished(plan, today) or not still_training(plan) \
            or plan.sick_since or routine_programme.is_one(plan) \
            or red_flags.plan_pause(user) is not None:
        return None
    last = max(s.date for s in plan.all_sessions() if not s.ad_hoc)
    nxt = plan_service.draft_plan(repo, catalog, user, from_day=last + timedelta(days=1),
                                  look_ahead=True)
    weeks = [w for w in nxt.blocks[0].weeks if w.index > 0]  # not the days before week 1
    return NextPlanPreview(
        title=nxt.title,
        first_workout=min(s.date for s in nxt.all_sessions()),
        weeks=len(weeks), workouts_a_week=len(weeks[0].sessions), minutes=_typical_minutes(nxt),
        new=[ComingExercise(**_starting(nxt, catalog, ex_id)) for ex_id in _new(nxt)],
        lifts=_lifts(nxt, catalog),
        hard_until=max((w.index for w in weeks if not w.is_deload), default=len(weeks)),
        because=ready_lines(nxt))


def promised(plan: Plan, catalog: ExerciseCatalog) -> list[str]:
    """The exercises `preview` names in `plan`, just built."""
    return [*_new(plan), *(x.exercise_id for x in _lifts(plan, catalog))]


def _name(catalog: ExerciseCatalog, exercise_id: str) -> str:
    ex = catalog.get(exercise_id)
    return i18n_content.exercise_name(exercise_id, ex.name if ex else exercise_id)


def _starting(plan: Plan, catalog: ExerciseCatalog, exercise_id: str) -> dict:
    """How an exercise opens the plan: its name and the weight of its first workout."""
    first = next((p for s in sorted(plan.all_sessions(), key=lambda s: s.date)
                  for p in s.prescriptions if p.exercise_id == exercise_id), None)
    return {"exercise_id": exercise_id, "name": _name(catalog, exercise_id),
            "from_kg": (first.start_kg or first.guess_kg) if first else None,
            "each": bool(load_per(exercise_id)) and not one_implement(exercise_id)}


def _new(plan: Plan) -> list[str]:
    return [e.exercise_id for e in plan.blocks[0].novelty][:MAX_SHOWN]


def _lifts(plan: Plan, catalog: ExerciseCatalog) -> list[ComingLift]:
    fresh, out = {e.exercise_id for e in plan.blocks[0].novelty}, []
    for f in plan.blocks[0].forecasts:
        if f.exercise_id in fresh:
            continue
        lift = ComingLift(**_starting(plan, catalog, f.exercise_id))
        hard = [w for w in f.weeks if not w.deload and w.index > 0]
        if hard and hard[-1].weight_mid - hard[0].weight_mid >= WORTH_SHOWING_KG:
            lift.from_kg, lift.to_kg = hard[0].weight_mid, hard[-1].weight_mid
        out.append(lift)
    return out[:MAX_SHOWN]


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
