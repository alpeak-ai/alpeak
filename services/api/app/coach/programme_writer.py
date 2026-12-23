"""A strong model writes the whole programme for one person; code does the sums and checks it.

The planner (app/coach/planner.py) builds from the fields it knows, so two people who want
different things can get the same workouts. Here the model reads everything known about the
person, in their own words, with the research findings and the exercises they can do, and
writes the programme: exercises, sets, reps, effort, order, days and how it changes over
the weeks. The planner's programme is its first draft.

The code then:
* works out what a model shouldn't: starting weights, rests, warm-ups, the easy first
  weeks, the ramp-up after a break, the lighter last week, dates and programme length;
* checks it (what this person can and should do, the workout length, the plan checks); a
  problem goes back to the model, up to `ATTEMPTS` answers.

`write` saves nothing. It raises `WriterGaveUp` when no answer passes: the draft stands.
"""

from __future__ import annotations

import difflib
import json
import logging
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import timedelta

from pydantic import BaseModel, Field

from app.coach import (
    coach_notes,
    lighter_day,
    mobility,
    next_plan,
    novelty,
    plan_brief,
    planner,
    reply_language,
    rest,
    safety,
    session_length,
)
from app.coach.session_edit import Screen
from app.coach.start_loads import planning_for, stamp_guesses
from app.data.exercise_db import ExerciseCatalog
from app.models import (
    Exercise,
    Plan,
    Prescription,
    Session,
    SessionStatus,
    UserModel,
    Week,
)
from app.models.plan import IntensityType
from app.models.profile import PlanningInputs
from app.models.usage import Feature
from app.rulebook import findings

logger = logging.getLogger("alpeak.programme_writer")

ATTEMPTS = 3
MAX_PHASES = 3
MAX_WORDS_CHARS = 4000
#: Exercises shown per muscle, the best known first; any other they can do is still accepted.
SHOWN_PER_MUSCLE = 30


class WrittenExercise(BaseModel):
    exercise: str = Field(description="its name, exactly as in the list")
    sets: int = Field(description="working sets (rounds, inside a group)")
    rep_low: int | None = Field(default=None, description="for work counted in reps")
    rep_high: int | None = None
    seconds: int | None = Field(default=None, description="for holds and timed work instead "
                                "of reps: how long one set lasts (per side if one-sided)")
    minutes: int | None = Field(default=None, description="for cardio instead of reps or "
                                "seconds: how long in all, with sets 1")
    intervals: bool = Field(default=False, description="with minutes: short hard efforts "
                            "with easy moving between them, instead of a steady pace")
    reps_in_reserve: float | None = Field(default=None, description="reps left in the tank "
                                          "at the end of a set, in a normal week")
    group: str | None = Field(default=None, description="the same letter on neighbouring "
                              "exercises does them back to back, a set of each per round")
    why: str = Field(description="why this person gets it: one short plain line, to them")


class WrittenWorkout(BaseModel):
    day: str = Field(description="weekday in English")
    exercises: list[WrittenExercise]


class WrittenPhase(BaseModel):
    from_week: int = Field(description="the first week it covers; it lasts until the next")
    purpose: str = Field(description="what these weeks are for: one short line, to them")
    workouts: list[WrittenWorkout] = Field(description="one full week, in order of days")


class WrittenProgramme(BaseModel):
    needs: str = Field(description="think first: what this person's goal, body and life ask "
                       "of a programme, and what the draft gets wrong or misses for them")
    idea: str = Field(description="to them: what this programme is built around, in one or "
                      "two plain sentences")
    phases: list[WrittenPhase]


class WriterGaveUp(Exception):
    """No answer passed the checks."""


@dataclass
class Written:
    plan: Plan
    programme: WrittenProgramme
    #: How many answers it took, and what was wrong with the earlier ones.
    tries: int
    problems: list[list[str]]
    cost_usd: float


@dataclass
class _Brief:
    """Everything the answer is built and checked with."""

    user: UserModel
    inputs: PlanningInputs | None
    constraints: planner._Constraints
    catalog: ExerciseCatalog
    draft: Plan
    #: The exercises they can be given, by lower-case name.
    names: dict[str, Exercise]
    window: int | None
    #: The draft's training weekdays (0 = Monday), and the ones a workout may go on.
    schedule: list[int]
    allowed: list[int]

    @property
    def goal(self) -> str | None:
        return self.user.training_goal()


def write(gateway, catalog: ExerciseCatalog, user: UserModel, draft: Plan, *,
          inputs: PlanningInputs | None = None, plans: list[Plan] | None = None,
          words: str = "") -> Written:
    """Write `draft` again for `user`. `words`: what they typed in setup; `plans`: their
    earlier programmes."""
    earlier = [p for p in plans or [] if p.id != draft.id]
    b = _brief(catalog, user, draft, inputs, earlier)
    system = reply_language.add(_system(b))
    ask = _person(b, earlier, words) + "\n\n" + _draft_text(b)
    messages = [{"role": "user", "content": ask}]
    found: list[list[str]] = []
    cost = 0.0
    for attempt in range(1, ATTEMPTS + 1):
        out, res = gateway.complete_json(
            schema=WrittenProgramme, messages=messages, system=system,
            feature=Feature.plan_generation, max_tokens=12000, retry_unusable=False)
        cost += float(getattr(res, "cost_usd", 0.0) or 0.0)
        if out is None:
            found.append(["the answer could not be read as the JSON asked for"])
            continue
        plan, problems = build(b, out)
        if plan is not None and not problems:
            return Written(plan, out, attempt, found, cost)
        found.append(problems)
        logger.info("programme answer %d sent back: %d problems", attempt, len(problems))
        messages = [
            {"role": "user", "content": ask},
            {"role": "assistant", "content": out.model_dump_json(exclude_none=True)},
            {"role": "user", "content": "The app checked it and can't use it yet:\n"
             + "\n".join(f"- {p}" for p in problems)
             + "\nFix these, keep the rest, and answer with the whole programme again."}]
    raise WriterGaveUp("; ".join(found[-1]))


# ---------------------------------------------------------------- what the model is given
def _brief(catalog: ExerciseCatalog, user: UserModel, draft: Plan,
           inputs: PlanningInputs | None, earlier: list[Plan]) -> _Brief:
    window = session_length.window_minutes(user, inputs)
    user, constraints = planner.for_build(
        user, catalog, inputs=inputs, history=novelty.history_for(earlier, user, catalog),
        brief=plan_brief.from_notes(user.coach_notes))
    constraints = replace(constraints, window=window)
    full = max((w for w in draft.blocks[0].weeks if w.index > 0), key=lambda w: len(w.sessions))
    schedule = sorted(s.date.weekday() for s in full.sessions)
    said = {planner.WEEKDAYS.index(d) for d in (inputs.training_days if inputs else [])
            if d in planner.WEEKDAYS}
    # Their own days when they named enough of them, else the days nothing else sits on.
    taken = constraints.busy_days | {m.date.weekday() for w in draft.blocks[0].weeks
                                     for m in w.mobility}
    allowed = next((d for d in (said, set(range(7)) - taken) if len(d) >= len(schedule)),
                   set(schedule))
    return _Brief(user, inputs, constraints, catalog, draft,
                  _choices(catalog, user, inputs, constraints, draft), window, schedule,
                  sorted(allowed))


def _choices(catalog: ExerciseCatalog, user: UserModel, inputs: PlanningInputs | None,
             constraints: planner._Constraints, draft: Plan) -> dict[str, Exercise]:
    """Every exercise this person can be given: their equipment, never-lists, injuries,
    age and level, one step up at most."""
    screen = replace(Screen.for_user(user, inputs=inputs), constraints=constraints)
    drafted = {p.exercise_id for s in draft.all_sessions() for p in s.prescriptions}

    def fine(ex: Exercise) -> bool:
        if ex.id in drafted:
            return True
        if ex.category == "warm_up" or constraints.below_level(ex):
            return False
        return (constraints.option_ok(ex) and screen.why_not(ex) is None
                and (constraints.capable(ex) or constraints.verdict(ex).gap == 1))

    picks = sorted((ex for ex in catalog.all() if fine(ex)), key=planner._selection_rank)
    return {ex.name.lower(): ex for ex in picks}


def _choices_text(b: _Brief) -> str:
    groups: dict[str, list[str]] = defaultdict(list)
    for ex in b.names.values():
        key = (ex.category if ex.category in ("cardio", "mobility")
               else (ex.primary_muscles or ["other"])[0])
        step_up = b.constraints.verdict(ex).gap == 1
        groups[key].append(ex.name + (" (a step up)" if step_up else ""))
    return "\n".join(f"{k}: {'; '.join(v[:SHOWN_PER_MUSCLE])}" for k, v in sorted(groups.items()))


_USER_FACTS = {
    "goals", "goal_kind", "experience_level", "days_per_week", "session_minutes",
    "split_choice", "equipment", "dumbbell_max_kg", "dislikes", "injuries",
    "preferred_exercises", "age", "age_band", "sex", "activity_level", "height_cm",
    "body_mass_kg", "life_stage", "lifetime_history"}
_RECORD_FACTS = {
    "days_per_week", "session_minutes", "experience_band", "avoid", "exercise_prior",
    "preferred_equipment", "training_days", "recurring_events", "weekly_sets_by_pattern",
    "undertrained_patterns", "e1rm_estimates"}


def _person(b: _Brief, earlier: list[Plan], words: str) -> str:
    def facts(model, keys: set[str]) -> str:
        data = model.model_dump(mode="json", include=keys, exclude_none=True)
        return json.dumps({k: v for k, v in data.items() if v not in ([], {}, "")},
                          ensure_ascii=False)

    out = [f"The person:\n{facts(b.user, _USER_FACTS)}"]
    if notes := coach_notes.prompt_lines(b.user):
        out.append("\n".join(notes))
    if words.strip():
        out.append(f"What they typed when they set up:\n{words.strip()[-MAX_WORDS_CHARS:]}")
    if b.inputs is not None:
        out.append(f"What their training record shows:\n{facts(b.inputs, _RECORD_FACTS)}")
    ahead = [e for e in b.draft.events if e.series is None]
    if ahead:
        out.append("Ahead of them: " + "; ".join(
            f"{e.activity} on {e.date.isoformat()}" for e in ahead))
    if earlier:
        out.append(_last_time(max(earlier, key=lambda p: p.created_at)))
    return "\n\n".join(out)


def _last_time(plan: Plan) -> str:
    """Their last programme: what was in it, how much of it they did, what they said."""
    sessions = plan.all_sessions()
    done = [s for s in sessions if s.status == SessionStatus.done]
    kept: dict[str, int] = defaultdict(int)
    for s in done:
        for p in s.prescriptions:
            kept[p.display_name] += 1
    lines = [(f"Their last programme: {len(done)} of {len(sessions)} workouts done. "
              "Exercises, with the workouts they did them in: "
              + ("; ".join(f"{n} ({c})" for n, c in kept.items()) or "none"))]
    if stalled := novelty.stalled_ids([plan]):
        lines.append("No longer progressing: " + "; ".join(sorted(
            {p.display_name for s in sessions for p in s.prescriptions
             if p.exercise_id in stalled})))
    if said := next_plan.feedback(plan):
        lines.append("How they said it went: " + json.dumps(said, ensure_ascii=False))
    lines += [f'In their words: "{c.said}"' for c in plan.blocks[0].check_ins if c.said]
    return "\n".join(lines)


def _dose_text(p: Prescription) -> str:
    if p.work_seconds:
        return f"{p.sets} x {p.work_seconds} s"
    return f"{p.sets} x {p.rep_low}-{p.rep_high}" if p.rep_low else f"{p.sets} sets"


def _draft_text(b: _Brief) -> str:
    """One normal week of the draft: the shape and minutes to start from."""
    weeks = [w for w in b.draft.blocks[0].weeks if w.index > 0]
    normal = [w for w in weeks if not w.is_deload] or weeks
    lines = [("The app's draft, a normal week (built from a few fields, so it can miss what "
              "is particular to this person):")]
    for s in normal[-1].sessions:
        items = "; ".join(f"{p.display_name} {_dose_text(p)}"
                          + (f" [{p.superset_group}]" if p.superset_group else "")
                          for p in s.prescriptions)
        lines.append(f"- {s.date:%A} ({s.estimated_minutes} min): {items}")
    return "\n".join(lines)


def _system(b: _Brief) -> str:
    weeks = [w for w in b.draft.blocks[0].weeks if w.index > 0]
    light = [str(w.index) for w in weeks if w.is_deload]
    easy = planner.easy_weeks(b.constraints)
    days = ", ".join(planner.WEEKDAYS[d].capitalize() for d in b.allowed)
    length = (f"- Each workout lasts at most {b.window} minutes, warm-up and rests included. "
              "Use the time they have: the draft shows how much work fits.\n"
              if b.window else "")
    return (
        "You are one of the best coaches there is, writing a training programme for one "
        "person. Write the programme that gets this person where they want to go: what they "
        "said they want decides what the work is, their body, level, time and life decide "
        "how much and how hard. Someone with another goal should get a visibly different "
        "programme.\n\n"
        "How to think about it:\n"
        "- Start from the goal itself, not its category: which movements, muscles and "
        "qualities bring this person there, and which of them hold them back today. Give "
        "those the first places in the workouts and the most weekly work; keep enough of "
        "everything else to stay balanced and healthy.\n"
        "- Everything they told you shows in the programme, or has a good reason not to. "
        "Their other sports and tiring days count as training: keep those days free of "
        "workouts while the other days have room, and build what those sports don't.\n"
        "- Respect the research findings below on how much, how hard and how often. The "
        "person comes before the average when they differ.\n"
        "- Prefer exercises that are well known, stable and easy to add to over time, at "
        "their level. A special one earns its place by doing something for this goal a "
        "common one doesn't. Repeating the important work across the week beats variety.\n"
        "- A set counts for every muscle that does a good share of the work, not only the "
        "main one. Add those up over the week before giving an area more: past what they can "
        "recover from, more work brings less.\n"
        "- In a workout, the lift that matters most comes first, then anything fast or "
        "jumping, the other big lifts, the small ones, and trunk work and stretches last.\n"
        "- Weeks go somewhere. Weights and reps already grow by themselves within a rep "
        "range; use a new phase only when changing exercises, sets or reps serves the goal, "
        "and keep the main exercises through it so progress carries over. One phase is "
        "fine.\n"
        "- The draft is a safe start, not a target. Keep what already serves this person, "
        "change everything that doesn't.\n\n"
        "Words to them (idea, purpose, why): plain and warm, speaking to them as \"you\", about "
        "their goal, no jargon, no muscle Latin, no promises about health. Say only what the "
        "programme really holds, and only what they told you about themselves: never guess at "
        "their body, health or family.\n\n"
        # The same for everyone up to here, so the provider can reuse it between people.
        f"{findings.text()}\n\n"
        "What the app does with your answer, so leave it out: warm-ups, weights, rests, an "
        "extra rep in reserve"
        + (f" in the first {easy} weeks" if easy else " when someone eases in")
        + ", fewer sets in the lighter week and on days they said they are tired.\n\n"
        "The frame:\n"
        f"- {len(weeks)} weeks" + (f"; week {', '.join(light)} is the lighter one" if light
                                   else "") + ". The first phase starts in week 1; "
        f"at most {MAX_PHASES} phases.\n"
        f"- {len(b.schedule)} workouts in every week, on different days out of: {days}.\n"
        + length +
        "- A muscle is not trained on two days in a row, Sunday to Monday included. At most "
        f"{safety.MAX_WEEKLY_SETS_PER_MUSCLE} hard sets a week per muscle, and at most "
        f"{safety.MAX_WEEKLY_SET_INCREASE_PER_MUSCLE} more than the week before.\n"
        "- Only exercises from the list, each once per workout, named exactly as written. "
        "The best-known ones come first in each line.\n\n"
        f"The exercises this person can do, by what they mainly train:\n{_choices_text(b)}")


# -------------------------------------------------------------- from the answer to a plan
def build(b: _Brief, out: WrittenProgramme) -> tuple[Plan | None, list[str]]:
    """The programme as a plan, and what is wrong with it (in words for the model)."""
    problems = _shape_problems(b, out)
    if problems:
        return None, problems
    plan = b.draft.model_copy(deep=True)
    block = plan.blocks[0]
    with planning_for(b.user):
        for week in block.weeks:
            _write_week(b, week, _phase(out, week.index))
    stamp_guesses(plan, b.user)
    block.novelty = planner.novelty_entries(block.weeks)
    # Said once: the same workout is too long, or a muscle over its sets, in every week alike.
    said: dict[tuple, str] = {}
    for week in block.weeks:
        for s in week.sessions:
            if b.window and session_length.is_over(s.estimated_minutes, b.window):
                said.setdefault((_phase(out, week.index).from_week, s.date.weekday()), (
                    f"{s.date:%A} in week {max(week.index, 1)} takes {s.estimated_minutes} "
                    f"minutes, over their {b.window}"))
            problems += rest.rest_issues(s)
    for issue in safety.validate_plan(plan, b.catalog):
        said.setdefault((issue.kind, issue.muscle, issue.exercise), str(issue))
    problems += said.values()
    return plan, list(dict.fromkeys(problems))[:12]


def _phase(out: WrittenProgramme, week: int) -> WrittenPhase:
    phases = sorted(out.phases, key=lambda p: p.from_week)
    return next((p for p in reversed(phases) if p.from_week <= max(week, 1)), phases[0])


def _weekday(name: str) -> int | None:
    n = name.strip().capitalize()
    return planner.WEEKDAYS.index(n) if n in planner.WEEKDAYS else None


def _shape_problems(b: _Brief, out: WrittenProgramme) -> list[str]:
    bad: list[str] = []
    starts = [p.from_week for p in out.phases]
    last = max(w.index for w in b.draft.blocks[0].weeks)
    if not starts or len(starts) > MAX_PHASES or min(starts) != 1 \
            or len(set(starts)) != len(starts) or max(starts) > last:
        return [(f"phases: 1 to {MAX_PHASES}, the first from week 1, each from another week, "
                 f"none after week {last}")]
    for phase in out.phases:
        where = f"phase from week {phase.from_week}"
        days = [_weekday(w.day) for w in phase.workouts]
        if len(days) != len(b.schedule):
            bad.append(f"{where}: {len(days)} workouts, it needs {len(b.schedule)}")
        if len(set(days)) != len(days) or any(d not in b.allowed for d in days):
            bad.append(f"{where}: put each workout on its own day, out of "
                       + ", ".join(planner.WEEKDAYS[d] for d in b.allowed))
        for w in phase.workouts:
            bad += [f"{where}, {w.day}: {p}" for p in _workout_problems(b, w)]
    return list(dict.fromkeys(bad))[:12]


def _workout_problems(b: _Brief, w: WrittenWorkout) -> list[str]:
    bad: list[str] = []
    if not w.exercises:
        bad.append("no exercises")
    names = [e.exercise.strip().lower() for e in w.exercises]
    bad += [f"{n} is there twice" for n in dict.fromkeys(names) if names.count(n) > 1]
    for e in w.exercises:
        ex = _named(b, e.exercise)
        if ex is None:
            near = difflib.get_close_matches(e.exercise.lower(), b.names, n=3, cutoff=0.5)
            bad.append(f"{e.exercise} is not in the list"
                       + (f" (close: {', '.join(b.names[n].name for n in near)})" if near
                          else ""))
            continue
        given = [x for x in (e.rep_low, e.seconds, e.minutes) if x]
        if len(given) != 1:
            bad.append(f"{ex.name}: give reps, or seconds, or minutes, and only one of them")
        elif e.minutes and ex.category != "cardio":
            bad.append(f"{ex.name}: minutes are for cardio")
        elif e.rep_low and ex.force == "static":
            bad.append(f"{ex.name} is held: give seconds")
        elif not (1 <= e.sets <= safety.MAX_SETS_PER_SESSION
                  and (not e.rep_low or 1 <= e.rep_low <= (e.rep_high or e.rep_low) <= 50)
                  and (not e.seconds or 5 <= e.seconds <= 300)
                  and (not e.minutes or 2 <= e.minutes <= 90)
                  and (e.reps_in_reserve is None or 0 <= e.reps_in_reserve <= 5)):
            bad.append(f"{ex.name}: sets, reps, time or reps in reserve out of range")
    return bad


def _named(b: _Brief, name: str) -> Exercise | None:
    return b.names.get(name.replace("(a step up)", "").strip().lower())


def _write_week(b: _Brief, week: Week, phase: WrittenPhase) -> None:
    """`week` with the phase's workouts. A full week takes the days written; a short one (the
    days left before the first Monday, the days before a big day) keeps its own."""
    workouts = sorted(phase.workouts, key=lambda w: _weekday(w.day) or 0)
    c = b.constraints
    full = week.index > 0 and len(week.sessions) == len(b.schedule)
    opening = next(w.index for w in b.draft.blocks[0].weeks if w.index > 0)
    is_ramp = c.ramp and not week.is_deload and week.index <= opening
    age_easy = not week.is_deload and week.index <= planner.easy_weeks(c)
    for i, session in enumerate(sorted(week.sessions, key=lambda s: s.date)):
        slot = i
        if week.index > 0 and session.date.weekday() in b.schedule:
            slot = b.schedule.index(session.date.weekday())
        workout = workouts[slot]
        if full:
            monday = session.date - timedelta(days=session.date.weekday())
            session.date = monday + timedelta(days=_weekday(workout.day) or 0)
        _write_session(b, session, workout, is_deload=week.is_deload, is_ramp=is_ramp,
                       age_easy=age_easy)
    week.sessions.sort(key=lambda s: s.date)


def _write_session(b: _Brief, session: Session, workout: WrittenWorkout, *, is_deload: bool,
                   is_ramp: bool, age_easy: bool) -> None:
    params = planner.params_for(b.goal, b.window)
    easy = is_deload or is_ramp or (age_easy and b.constraints.age_rule is not None)
    out: list[Prescription] = []
    for e in workout.exercises:
        ex = _named(b, e.exercise)
        assert ex is not None  # _shape_problems
        if e.minutes:
            presc = planner.cardio_prescription(ex, e.minutes, b.goal, params=params,
                                                intervals=e.intervals and not easy)
        elif ex.id in mobility.stretch_ids():
            presc = mobility.finish_prescription(ex)
            presc.sets, presc.work_seconds = e.sets, e.seconds
        else:
            dose = replace(params, sets=e.sets, rep_low=e.rep_low or 1,
                           rir=params.rir if e.reps_in_reserve is None else e.reps_in_reserve)
            presc = planner._prescribe(ex, dose, is_deload=is_deload, power=False)
            if is_deload:
                presc.sets = min(presc.sets, e.sets)
            presc.rep_low, presc.rep_high = e.rep_low, e.rep_high or e.rep_low
            presc.work_seconds = e.seconds
            if e.seconds:
                presc.intensity_type, presc.intensity_value = IntensityType.bodyweight, None
            presc.why = planner.dose_why(presc, params.band,
                                         isolation=ex.mechanic == "isolation")
            planner._for_week(presc, ex, params, b.constraints, lead=not out,
                              is_ramp=is_ramp, age_easy=age_easy)
        presc.superset_group = e.group
        out.append(presc)
    session.prescriptions = out
    session.focus = _focus(b, out)
    # Why the draft split its days and paired its exercises: not this programme's reasons.
    session.why = [w for w in session.why if w.kind == "schedule"]
    if not is_deload and session.date.weekday() in b.constraints.lighter_days:
        lighter_day.lighten(session, b.catalog)
    rest.assign_rests(session, b.catalog, b.goal)
    session.warm_up_style = planner.warm_up_style(b.constraints, b.user.equipment, b.catalog)
    planner._fit_warm_up(session, b.constraints, b.catalog)
    _trim(session, b.window)


def _focus(b: _Brief, prescriptions: list[Prescription]) -> str:
    """The workout's name, from what its strength work mainly trains."""
    trained = {m for p in prescriptions if (ex := b.catalog.get(p.exercise_id)) is not None
               and ex.category not in ("cardio", "mobility")
               for m in ex.primary_muscles if m != "abdominals"}
    if trained and trained <= planner._UPPER_MUSCLES:
        return "upper_body"
    return "lower_body" if trained and trained <= planner._LOWER_MUSCLES else "full_body"


def _trim(session: Session, window: int | None) -> None:
    """A workout a few minutes too long gives a set back, from the last exercise, never
    below two. One far too long is the model's to rethink."""
    if not window or session.estimated_minutes > window * 1.1:
        return
    while session.estimated_minutes > window:
        tail = next((p for p in reversed(session.prescriptions[1:])
                     if p.sets > 2 and p.superset_group is None), None)
        if tail is None:
            return
        tail.sets -= 1
