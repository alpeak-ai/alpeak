"""The AI-written programme in the app (app/coach/programme_writer.py), in the background.

The planner's programme is saved at once, so there is always one to start. The model then
writes it around the person, which takes half a minute or more:

* `first`: right after a build. When it is saved the coach says so in the chat, with the
  first of up to three questions whose answers would make it fit better. The last answer
  writes it once more (`answered`). Nobody has to answer: the programme is already theirs.
* `ahead`: after a check-in answer that asks for something lasting (too hard, too long,
  bored, fewer days: `check_ins.lasting`). What they did and said is read first; the weeks
  not started are written again when it asks for a change, with Undo on the card.
* `injuries_changed`: an injury came off their profile, there or in the chat. The weeks not
  started were built around it, so they are written again without it. One they added keeps
  its exercises out of every workout still to do (app/coach/new_injury.py), with no model.

An answer that never passes the checks changes nothing: the programme they have stays.
Jobs share the queue of the week writer (app/coach/week_jobs.py): one at a time per person.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from app import clock, features, i18n
from app.coach import (
    adaptation,
    change_log,
    first_week,
    forecast,
    new_injury,
    next_plan,
    output_guard,
    pending_proposal,
    plan_service,
    programme_writer,
    routine_programme,
    safety,
    start_loads,
    walks,
    week_jobs,
    week_writer,
)
from app.coach.chat_traits import safe_text
from app.coach.profile import ProfileService
from app.coach.schemas import AdaptPreviewOut
from app.data.repository import PlanNotFoundError, PlanVersionConflict
from app.llm.gateway import LLMNotConfiguredError, LLMUnusableError
from app.models import (
    CheckIn,
    DiffOp,
    DiffOpType,
    LoopType,
    Plan,
    PlanDiff,
    SessionStatus,
    UserModel,
)
from app.models.plan import SetupQuestion, ShownWorkout

logger = logging.getLogger("alpeak.programme_jobs")

#: Added to the "your plan is almost ready" message while the model writes.
WRITING = i18n.N_("I'm adjusting a few details to what you told me. Give me a minute or two before "
                  "you train, I'll tell you here when it's done.")
#: The questions are answered: it is written once more.
ANSWERED = i18n.N_("Thanks, I'm working that into your plan. Give me a minute or two before you "
                   "train, I'll tell you here when it's done.")
AHEAD = i18n.N_("I'm looking at your weeks ahead with that in mind. I'll post here when it's done.")
FITS = i18n.N_("Your weeks ahead already fit what you told me, so they stay as they are.")
RECOVERED = i18n.N_("Your injury is off your profile, so I've changed your coming workouts.")
INJURED = i18n.N_("From now on, your workouts leave out what strains the injury you added.")
GAVE_UP = i18n.N_("I couldn't rework your weeks ahead this time, so they stay as they are.")
MAX_LINE = 400


@dataclass
class Job:
    user_id: str
    plan_id: str
    locale: str | None = None
    #: The day the programme was built from: the draft can be built again up to a day they
    #: named in words (`programme_writer.big_day`). None: its length stands.
    from_day: date | None = None
    #: Ask what would make it fit better once it is written.
    ask: bool = False
    #: The first week they saw before signing in: kept (app/coach/first_week.py).
    shown: list[ShownWorkout] = field(default_factory=list)
    #: The parts of the body an injury no longer protects, or protects from now on
    #: (`injuries_changed`).
    healed: list[str] = field(default_factory=list)
    injured: list[str] = field(default_factory=list)


def available(container, plan: Plan) -> bool:
    """The mobility programme isn't the model's to write: fixed rules follow how it goes."""
    return not container.settings.llm_offline and not routine_programme.is_one(plan)


def first(container, plan: Plan, *, from_day: date | None = None, ask: bool = False,
          shown: list[ShownWorkout] | None = None) -> None:
    """Write the programme just built around the person, and around the first week they saw."""
    _start(container, plan, _write_first, from_day=from_day, ask=ask, shown=shown or [])


def ahead(container, plan: Plan) -> None:
    """Write the weeks not started again, if what they did and said asks for it."""
    _start(container, plan, _write_ahead)


def injuries_changed(container, user_id: str, before: list[str]) -> bool:
    """Their injuries were `before`: the workouts still to do follow what they are now. True
    when the weeks not started are being written again without one that is gone (not when
    another injury still protects the same part, with no weeks left, or with no model)."""
    was = safety.injury_regions(before)
    now = safety.injury_regions(container.repo.get_user_model(user_id).injuries)
    healed, injured = [r for r in was if r not in now], [r for r in now if r not in was]
    plans = container.repo.list_plans(user_id)
    if not plans or routine_programme.is_one(plans[-1]):
        return False
    if injured:
        _start(container, plans[-1], _spare, injured=injured)
    if not healed or not available(container, plans[-1]) \
            or next_week(plans[-1], clock.today()) is None:
        return False
    _start(container, plans[-1], _write_ahead, healed=healed)
    return True


def answered(container, plan: Plan) -> None:
    """The questions are answered: the programme again, or its weeks not started."""
    _start(container, plan, _write_ahead if _begun(plan) else _write_first)


def _begun(plan: Plan) -> bool:
    return any(s.status != SessionStatus.planned for s in plan.all_sessions())


def _start(container, plan: Plan, work: Callable, **kw) -> None:
    week_jobs.start(container, Job(plan.user_id, plan.id, i18n.current(), **kw), work)


# -------------------------------------------------------------------- the first writing
def _write_first(c, job: Job) -> None:
    done = _attempt(c, job, first_version)
    if done is None or (w := done[1]) is None:
        _stands(c, job)
        return
    user = done[0]
    text = [_line(w.programme.idea), _first_workout(w.plan), _line(w.programme.other_days)]
    answers = any(x.kind == "setup" and x.said for x in w.plan.blocks[0].check_ins)
    text.insert(0, i18n._("Done, I've updated your plan with your answers.") if answers else
                i18n._("Done, here's your plan."))
    replies, asked = _open_first(), _questions(c, user, w.plan) if job.ask else []
    if asked:
        check_in = _ask_next(c, w.plan, asked)
        text += [i18n._("You can start now. If you'd like it to fit even better, a quick "
                        "question:"), check_in.question]
        replies = chips(check_in) + _open_first()
    week_jobs.post(c, job.user_id, "\n\n".join(x for x in text if x), quick_replies=replies)


def _stands(c, job: Job) -> None:
    """Nothing could be written: they were told to wait for word, so they get it. The
    programme they have is theirs to start."""
    plan = c.repo.get_plan(job.plan_id)
    if plan is None or not plan.blocks:
        return
    if any(x.kind == "setup" and x.said for x in plan.blocks[0].check_ins):
        week_jobs.post(c, job.user_id, i18n._(GAVE_UP))
        return
    text = [i18n._("Done, here's your plan."), "" if _begun(plan) else _first_workout(plan)]
    week_jobs.post(c, job.user_id, "\n\n".join(x for x in text if x),
                   quick_replies=_open_first())


def first_version(c, job: Job, plan: Plan, user: UserModel) -> programme_writer.Written:
    """The programme just built, written around them; built again first up to a day they
    named, so its length fits. Nothing is saved."""
    if _begun(plan):  # a workout logged while this was being written stays as they did it
        raise programme_writer.WriterGaveUp("they have started")
    draft = plan
    words = plan.blocks[0].asked
    if job.from_day and words and (
            day := programme_writer.big_day(c.gateway, words, clock.today())):
        draft = plan_service.draft_plan(c.repo, c.catalog, user, from_day=job.from_day,
                                        ahead=(day,), instead_of=plan)
        if job.shown:
            draft = first_week.kept(c.catalog, user, draft, job.shown, inputs=_inputs(c, user))
    return _written(c, user, draft, shown=job.shown, promised=_promised(c, user, draft))


def _promised(c, user: UserModel, draft: Plan) -> list[str]:
    """What they saw coming in the last week of the plan before (next_plan.preview)."""
    before = [p for p in c.repo.list_plans(user.user_id) if p.id != draft.id
              and p.created_at < draft.created_at]
    if not before or not features.is_on(next_plan.FEATURE, user.user_id, c.repo) \
            or not next_plan.finished(before[-1], clock.today()):
        return []
    return next_plan.promised(draft, c.catalog)


def _written(c, user: UserModel, draft: Plan, **kw) -> programme_writer.Written:
    return programme_writer.write(
        c.gateway, c.catalog, user, draft, inputs=_inputs(c, user),
        plans=c.repo.list_plans(user.user_id), words=draft.blocks[0].asked, **kw)


def _inputs(c, user: UserModel):
    return ProfileService(c.repo).get_planning_inputs(user.user_id)


def _attempt(c, job: Job, version: Callable[..., programme_writer.Written | None]
             ) -> tuple[UserModel, programme_writer.Written | None] | None:
    """(user, what `version` wrote), saved; None when nothing could be written. A plan that
    changed meanwhile (a workout logged, a day moved) is written again from as it is now."""
    for _ in range(2):
        plan = c.repo.get_plan(job.plan_id)
        if plan is None or not plan.blocks:
            return None
        user = c.repo.get_user_model(job.user_id)
        try:
            w = version(c, job, plan, user)
            if w is not None:
                w.plan = _save(c, user, plan, w.plan)
            return user, w
        except PlanVersionConflict:
            continue
        except (programme_writer.WriterGaveUp, LLMUnusableError, LLMNotConfiguredError,
                PlanNotFoundError) as exc:
            logger.warning("programme left as it was: %s", exc)
            return None
        except Exception:  # a provider that never answers: they keep a sound programme
            logger.exception("programme left as it was")
            return None
    return None


def with_shown(c, user: UserModel, draft: Plan, shown: list[ShownWorkout]) -> Plan:
    """The programme just drafted, not saved yet, with the first week they saw."""
    plan = first_week.kept(c.catalog, user, draft, shown, inputs=_inputs(c, user))
    _follow(c, user, draft, plan)
    return plan


def _follow(c, user: UserModel, before: Plan, plan: Plan) -> None:
    """What is worked out from the workouts: the forecast and the walks between them."""
    forecast.attach(plan, c.repo, c.catalog, user=user, inputs=_inputs(c, user))
    walks.follow(before, plan, clock.today())


def _save(c, user: UserModel, before: Plan, plan: Plan) -> Plan:
    _follow(c, user, before, plan)
    plan.id, plan.version = before.id, before.version + 1
    plan.created_at, plan.updated_at = before.created_at, clock.now()
    c.repo.save_plan_versioned(before.id, before.version, plan)
    return plan


def _line(text: str | None) -> str:
    """A line the model wrote, as it may be shown."""
    return output_guard.clean(safe_text(text, MAX_LINE)) if text else ""


def _first_workout(plan: Plan) -> str:
    from app.coach.orchestrator import first_workout_line

    return first_workout_line(plan)


# ------------------------------------------------------------------------- the questions
def _questions(c, user: UserModel, plan: Plan) -> list[SetupQuestion]:
    try:
        asked = programme_writer.questions(c.gateway, c.catalog, user, plan,
                                           inputs=_inputs(c, user), words=plan.blocks[0].asked)
    except Exception:  # the programme is written: a question is only a bonus
        logger.exception("no setup questions")
        return []
    out = [SetupQuestion(ask=_line(q.ask), answers=[x for a in q.answers[:4] if (x := _line(a))])
           for q in asked]
    return [q for q in out if q.ask and len(q.answers) > 1]


def _ask_next(c, plan: Plan, asked: list[SetupQuestion]) -> CheckIn:
    check_in = CheckIn(kind="setup", asked_on=clock.today(), question=asked[0].ask,
                       choices=asked[0].answers, then=asked[1:])
    plan_service.update_plan(c.repo, plan.id,
                             lambda p: p.blocks[0].check_ins.append(check_in))
    return check_in


def _open_first() -> list[dict[str, object]]:
    return [{"label": i18n._("See my first workout"), "action": "open_today"}]


def chips(check_in: CheckIn) -> list[dict[str, object]]:
    return [{"label": x, "action": "send"} for x in check_in.choices]


def follow_up(c, plan: Plan, check_in: CheckIn, said: str
              ) -> tuple[str, list[dict[str, object]] | None]:
    """A setup question was answered: what to say, and the answers to tap. The next question,
    or the programme is written once more with everything they said."""
    def _keep(p: Plan) -> None:
        p.blocks[0].asked += f"\n{check_in.question} {' '.join(said.split())[:300]}"
        for x in p.blocks[0].check_ins:
            x.offered = x.offered or x.id == check_in.id

    plan = plan_service.update_plan(c.repo, plan.id, _keep)
    if check_in.then:
        nxt = _ask_next(c, plan, check_in.then)
        return nxt.question, chips(nxt)
    answered(c, plan)
    return i18n._(ANSWERED), _open_first()


# ----------------------------------------------------------------------- the weeks ahead
def _write_ahead(c, job: Job) -> None:
    done = _attempt(c, job, _ahead_version)
    if done is None:
        week_jobs.post(c, job.user_id, i18n._(GAVE_UP))
        return
    user, w = done
    if w is None:
        week_jobs.post(c, job.user_id, i18n._(FITS))
        return
    text = "\n\n".join(x for x in (i18n._(RECOVERED) if job.healed else "",
                                   _line(w.programme.idea), _line(w.programme.other_days)) if x)
    assert w.before is not None
    week_jobs.post(c, job.user_id, text or i18n._("Your weeks ahead are updated."),
                   card=_card(c, user.user_id, w.before, w.plan, w.programme.idea))


def next_week(plan: Plan, today: date) -> int | None:
    """The first week not started: nothing in it is done, or behind them. None when only
    the lighter last week is left, or the plan is on hold for their life as it is now."""
    if plan.sick_since or plan.keep:
        return None
    weeks = [w for w in plan.blocks[0].weeks if w.index >= 1 and w.sessions]
    open_ = [w for w in weeks if all(s.date >= today and s.status == SessionStatus.planned
                                     for s in w.sessions)]
    return open_[0].index if any(not w.is_deload for w in open_) else None


def _ahead_version(c, job: Job, plan: Plan, user: UserModel):
    week = next_week(plan, clock.today())
    if week is None:
        return None
    if job.healed:  # what changed is known: nothing to read first
        said = programme_writer.Learned(different=[
            f"their {part} injury is gone: nothing is kept out for it any more, so bring back, "
            "at a weight easy enough to start again, the main exercises the goal needs that "
            "it kept out" for part in job.healed])
    else:
        said = programme_writer.learned(c.gateway, c.catalog, user, plan, from_week=week,
                                        inputs=_inputs(c, user), words=plan.blocks[0].asked)
    if not said.change:
        return None
    before = plan.model_copy(deep=True)
    w = _written(c, user, plan, from_week=week, learned=said)
    change_log.mark(before, w.plan, {s.id for s in w.plan.all_sessions()})
    w.before = before
    return w


# ------------------------------------------------------------------- an injury they added
def _spare(c, job: Job) -> None:
    """Every workout still to do without what the injury keeps out, saved with Undo. Says
    nothing when no workout has any."""
    for _ in range(2):  # the plan moved under it (they logged meanwhile): once more
        plan = c.repo.get_plan(job.plan_id)
        if plan is None:
            return
        ops = new_injury.ops(c.repo, c.catalog, plan, job.injured, clock.today())
        if not ops:
            return
        diff = PlanDiff(ops=ops, scope="block", rationale=i18n._(INJURED),
                        loop_type=LoopType.manual)
        # What the injury takes out weighs more than the balance it leaves.
        off = adaptation.validate_and_apply(plan, diff, c.catalog, today=clock.today()).new_issues
        done = plan_service.apply_diff_versioned(
            c.repo, c.catalog, plan.id, diff, expected_version=plan.version,
            today=clock.today(), accepted=[str(i) for i in off or []])
        if done.applied:
            break
    else:
        week_jobs.post(c, job.user_id, i18n._(GAVE_UP))
        return
    # A lift new to their workouts starts at the weight they gave for it.
    after = done.plan
    if start_loads.refresh_latest(c.repo, job.user_id):
        after = c.repo.get_plan(plan.id) or after
    week_jobs.post(c, job.user_id, i18n._(INJURED),
                   card=_card(c, job.user_id, plan, after, i18n._(INJURED)))


def _card(c, user_id: str, before: Plan, after: Plan, idea: str) -> dict:
    """The first of the changed weeks as the change card, with Undo for all of them."""
    was = {s.id: s for s in before.all_sessions()}
    changed = [s for s in after.all_sessions() if s.id in was
               and s.model_dump(exclude={"change"}) != was[s.id].model_dump(exclude={"change"})]
    monday = min((s.date - timedelta(days=s.date.weekday()) for s in changed), default=None)
    ops = [DiffOp(op=DiffOpType.set_exercises, session_id=s.id, new_prescriptions=s.prescriptions)
           for s in changed if monday and s.date < monday + timedelta(days=7)]
    user = c.repo.get_user_model(user_id)
    pending_proposal.applied(user, after.id, [idea], before=before, after_version=after.version)
    c.repo.save_user_model(user)
    return AdaptPreviewOut(
        plan_id=after.id, loop="medium", scope="block", rationale=_line(idea),
        ops=[op.model_dump(mode="json") for op in ops], applied=True,
        expected_version=after.version,
        changes=[x.model_dump(mode="json") for x in week_writer.changed_workouts(after, ops)],
    ).model_dump(mode="json")
