"""A strong model writes the whole programme for one person; code does the sums and checks it.

The planner (app/coach/planner.py) builds from the fields it knows, so two people who want
different things can get the same workouts. Here the model reads everything known about the
person, in their own words, with the research findings and the exercises they can do, and
writes the programme: exercises, sets, reps, effort, order, days and how it changes over
the weeks. The planner's programme is its first draft.

It starts from needs: what the goal asks of this person, with amounts. Each exercise says which
needs it serves, so the code can hold the programme to its own targets.

The code then:
* works out what a model shouldn't: starting weights, rests, warm-ups, the easy first
  weeks, the ramp-up after a break, the lighter last week, dates and programme length;
* does the sums (`settled`): the model says what matters, in order; sets are added and taken
  until the workouts fit the person's time and the most important need gets its amount;
* checks it (what this person can and should do, the workout length, the plan checks); a
  problem goes back to the model, up to `ATTEMPTS` answers.

On the way, `learned` first turns what they did and said into facts (how many workouts they
manage, how long one really takes, what to leave out, or nothing to change), so that the weeks
ahead are written, summed and checked for the life they turned out to have.

`write` saves nothing. It raises `WriterGaveUp` when no answer passes: the draft stands.
"""

from __future__ import annotations

import difflib
import json
import logging
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import date as date_
from datetime import timedelta

from pydantic import BaseModel, Field

from app.coach import (
    coach_notes,
    lighter_day,
    mobility,
    next_plan,
    novelty,
    output_guard,
    plan_brief,
    planner,
    reply_language,
    rest,
    safety,
    session_length,
)
from app.coach.chat_traits import safe_text
from app.coach.session_edit import Screen
from app.coach.start_loads import planning_for, stamp_guesses
from app.data.exercise_db import ExerciseCatalog
from app.models import (
    Exercise,
    Plan,
    PlannedEvent,
    Prescription,
    Session,
    SessionStatus,
    UserModel,
    Week,
)
from app.models.plan import IntensityType, ShownWorkout, Why, estimate_session_seconds, groups
from app.models.profile import PlanningInputs
from app.models.usage import Feature
from app.rulebook import findings

logger = logging.getLogger("alpeak.programme_writer")

ATTEMPTS = 3
MAX_PHASES = 3
#: What the list says about an exercise, next to its name.
STEP_UP, HELD = "(a step up)", "(held)"
#: The least reps left at the end of a set in a lighter week.
LIGHTER_RESERVE = 2
#: The share of its own target a need must get.
NEED_REACHED = 0.85
#: How much of the added sets a week gives back at a time when they don't fit.
BUILD_UP_STEP = 0.25
MAX_WORDS_CHARS = 4000
#: A reason in the coach's own words: no rule of the book stands behind it.
COACH_WORDS, MAX_WHY = "coach.words", 200
#: Below this many reps a barbell squat or hinge is heavy: never in a group (claims
#: load_strength_heavy, time_efficient_supersets).
HEAVY_REPS = 8
#: The code's own sums (`settled`): how many changes at most, how many cuts to make room for
#: one addition, and the most sets it gives an exercise.
MAX_EDITS, MAX_SWAPS, MOST_SETS = 40, 4, 5
#: Cardio is not made shorter than this to fit their time.
LEAST_MINUTES = 5
#: What the plan checks (safety.validate_plan) find that is a coach's call, not a danger: no
#: finding forbids it, so the model reads the advice and decides for this person.
COACHS_CALL = {"recovery", "jump"}
#: Exercises shown per muscle, the best known first; any other they can do is still accepted.
SHOWN_PER_MUSCLE = 30
#: How much variety they asked for (Coaching style: New exercises), as the model reads it.
_VARIETY = {
    "low": "- They want few changes: the same well-known exercises week after week are fine.\n",
    "moderate": "- An exercise, or one that looks like it, comes up at most twice a week.\n",
    "high": ("- They asked for a lot of variety: every workout of the week has its own "
             "exercises, and a new phase brings new small ones.\n"),
}


class Dose(BaseModel):
    sets: int = Field(description="working sets (rounds, inside a group)")
    rep_low: int | None = Field(default=None, description="for work counted in reps")
    rep_high: int | None = None
    seconds: int | None = Field(default=None, description="for holds and timed work instead "
                                "of reps: how long one set lasts (per side if one-sided)")
    minutes: int | None = Field(default=None, description="for cardio instead of reps or "
                                "seconds: how long in all, with sets 1")

    @property
    def given(self) -> list[str]:
        """How its work is counted: one of these, in a sound answer."""
        return [k for k in ("rep_low", "seconds", "minutes") if getattr(self, k)]


class WrittenExercise(Dose):
    exercise: str = Field(description="its name, exactly as in the list")
    serves: list[str] = Field(description="the needs it works on, named exactly as in needs")
    lower_seconds: int | None = Field(default=None, description="only when lowering slowly is "
                                      "part of what helps: seconds on the way down, 2 to 6")
    by_the_end: Dose | None = Field(default=None, description="the dose in this phase's last "
                                    "normal week, when more sets, reps or time is how it "
                                    "should grow; the app builds up to it week by week")
    hard_seconds: int | None = Field(default=None, description="with minutes, for intervals "
                                     "instead of a steady pace: how long each hard effort "
                                     "lasts, 20 to 480; easy moving fills the rest")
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


class Need(BaseModel):
    name: str = Field(description="a few plain words: something exercises build, not how the "
                      "programme should feel")
    because: str = Field(description="how it follows from this person's goal, body or life")
    sets_a_week: int | None = Field(default=None, description="working sets a normal week "
                                    "reaches for it by the end of the programme")
    minutes_a_week: int | None = Field(default=None, description="minutes of cardio a normal "
                                       "week reaches for it, when that is how it is built")
    days_a_week: int = Field(description="on how many days")


class WrittenProgramme(BaseModel):
    needs: list[Need] = Field(description="think first: what has to change in this person for "
                              "them to get what they want, the most important first, 2 to 6; "
                              "the last one keeps the rest of the body balanced")
    idea: str = Field(description="to them: what this programme is built around, in one or "
                      "two plain sentences; when they answered questions, what their answers "
                      "decided in it")
    other_days: str | None = Field(default=None, description="to them, one plain line: only "
                                   "when the findings ask for more than their workouts can "
                                   "hold, the small thing to do on days without one")
    phases: list[WrittenPhase]


class Question(BaseModel):
    ask: str = Field(description="the question, in their language")
    answers: list[str] = Field(description="2 to 4 short answers to tap")
    decides: str = Field(description="what in the programme the answer changes")


class Questions(BaseModel):
    questions: list[Question] = Field(default_factory=list)


class Learned(BaseModel):
    """What the first weeks showed that the programme was built without."""

    different: list[str] = Field(default_factory=list, description="what the weeks ahead "
                                 "should do differently, one short line each with the words or "
                                 "the record that ask for it; empty when nothing does: being "
                                 "happy with it, or getting stronger, asks for no change")
    workouts_a_week: int | None = Field(default=None, description="how many workouts they "
                                        "really manage in a week, when that is fewer than "
                                        "planned and likely to stay so; null when one was "
                                        "missed in passing, or because of what was in it")
    minutes_taken: int | None = Field(default=None, description="how many minutes a workout "
                                      "really takes them, when they said it")
    leave_out: list[str] = Field(default_factory=list, description="exercises of the programme "
                                 "that hurt them or that they won't do, and the ones in it that "
                                 "load the same sore spot the same way; names as in the list")

    @property
    def change(self) -> bool:
        """False: they are fine with it and it fits their life, so it stays as it is."""
        return bool(self.different or self.workouts_a_week or self.minutes_taken
                    or self.leave_out)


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
    #: The programme before its weeks ahead were written again.
    before: Plan | None = None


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
    #: The first week to write; the ones before are done.
    first: int = 1
    #: The weeks ahead already fitted around their life, by index: left as they are.
    fitted: frozenset[int] = frozenset()
    #: What the weeks before showed.
    learned: Learned | None = None
    #: The first week they saw before signing in, by weekday: the exercises to keep, and how
    #: many the workout had.
    shown: dict[int, tuple[list[str], int]] = field(default_factory=dict)
    #: The exercises they were told are coming (next_plan.preview): somewhere in the programme.
    promised: list[str] = field(default_factory=list)

    @property
    def goal(self) -> str | None:
        return self.user.training_goal()


def write(gateway, catalog: ExerciseCatalog, user: UserModel, draft: Plan, *,
          inputs: PlanningInputs | None = None, plans: list[Plan] | None = None,
          words: str = "", from_week: int = 1, learned: Learned | None = None,
          shown: list[ShownWorkout] | None = None, promised: list[str] | None = None) -> Written:
    """Write `draft` again for `user`. `words`: what they typed in setup, with their answers
    to `questions`; `plans`: their earlier programmes. `from_week` past 1: `draft` is the
    programme they are on, and only the weeks from there are written, from what they did and
    said so far and what that taught us (`learned`). `shown`: the first week they saw before
    signing in, which the first phase keeps. `promised`: the exercises (ids) they saw coming."""
    earlier = [p for p in plans or [] if p.id != draft.id]
    b = _brief(catalog, user, draft, inputs, earlier, from_week, learned)
    if shown:
        keep_shown(b, shown)
    b.promised = [ex.name for ex in b.names.values() if ex.id in (promised or [])]
    if not _ahead(b, b.draft):
        raise WriterGaveUp("every week ahead is fitted around their life already")
    person = _person(b, earlier, words)
    ask = [{"role": "user", "content": person + "\n\n" + _draft_text(b)}]
    log = _Log(gateway)
    plan, out = log.answer(b, ask)
    if out is None or plan is None:
        raise WriterGaveUp("; ".join(log.problems[-1]))
    return Written(plan, out, log.tries, log.problems, log.cost)


def learned(gateway, catalog: ExerciseCatalog, user: UserModel, plan: Plan, *,
            from_week: int, inputs: PlanningInputs | None = None, words: str = "") -> Learned:
    """What the weeks before `from_week` of the programme they are on say about their life and
    body. `change` false: the weeks ahead stay as they are, and nothing needs writing."""
    b = _brief(catalog, user, plan, inputs, [], from_week)
    out = _Log(gateway).complete(Learned, (
        "Someone is on a training programme. From what they did and what they said, work out "
        "what is different from what it was built on. Only what they said or what their record "
        "shows: one missed workout proves little, their own words prove the most."),
        [{"role": "user", "content": f"{_person(b, [], words)}\n\n{_draft_text(b)}"}])
    return out or Learned()


def _with_learned(b: _Brief, learned: Learned) -> None:
    """The weeks ahead cut to what they showed: their number of workouts (the ones they did
    most), their real minutes, without what is to be left out."""
    done = [s for w in b.draft.blocks[0].weeks if w.index < b.first for s in w.sessions
            if s.status == SessionStatus.done]
    b.learned, b.draft = learned, b.draft.model_copy(deep=True)
    out = {name.replace(STEP_UP, "").replace(HELD, "").strip().lower()
           for name in learned.leave_out}
    b.names = {n: ex for n, ex in b.names.items() if n not in out}
    left = {ex.id for ex in b.names.values()}
    n = max(1, min(learned.workouts_a_week or len(b.schedule), len(b.schedule)))
    kept = sorted(b.schedule, key=lambda d: -sum(s.date.weekday() == d for s in done))[:n]
    for w in _ahead(b, b.draft):
        if n < len(b.schedule):
            w.sessions = [s for s in w.sessions if s.date.weekday() in kept] or w.sessions[:n]
        for s in w.sessions:
            s.prescriptions = [p for p in s.prescriptions if p.exercise_id in left]
    b.schedule = sorted(kept)
    planned = sum(s.estimated_minutes for s in done) / len(done) if done else 0
    if b.window and learned.minutes_taken and planned:
        # In the app's own minutes: what fills their time at the pace they really go.
        pace = min(2.0, max(0.8, learned.minutes_taken / planned))
        b.window = round(b.window / pace)
        b.constraints = replace(b.constraints, window=b.window)


class BigDay(BaseModel):
    what: str | None = Field(default=None, description="a race, a season, a trip or a test "
                             "they want to be ready for, in a few words; null when none")
    date: date_ | None = Field(default=None, description="the day it starts, worked out from "
                               "their words and today's date; null when they gave no time")


def big_day(gateway, words: str, today: date_) -> PlannedEvent | None:
    """The day they said they want to be ready for: the programme's length follows it
    (plan_length, block.length.event.v1)."""
    out = _Log(gateway).complete(BigDay, (
        "Someone says what they want from training. Is there a day they want to be ready for, "
        "and when? Only what they said: a month without a day is its first day, and no time "
        "given is no date."),
        [{"role": "user", "content": f"Today is {today:%A %d %B %Y}.\n\n{words.strip()}"}])
    if out is None or not out.what or out.date is None or out.date <= today:
        return None
    return PlannedEvent(date=out.date, activity=out.what, peak=True)


def questions(gateway, catalog: ExerciseCatalog, user: UserModel, draft: Plan, *,
              inputs: PlanningInputs | None = None, words: str = "") -> list[Question]:
    """The few things to ask this person before their programme is written: only what would
    change it, and nothing when nothing would."""
    b = _brief(catalog, user, draft, inputs, [])
    out = _Log(gateway).complete(Questions, (
        "You are one of the best coaches there is, about to write a training programme for one "
        "person. Before you do, you may ask up to 3 questions. Think of the programmes you "
        "could write for them: ask what decides between them.\n"
        "- Only what they haven't told you, that they can answer without looking anything up, "
        "and that would change the work, not details. If two answers lead to the same "
        "programme, don't ask.\n"
        "- One thing per question, short, plain and friendly, with 2 to 4 short answers to "
        "tap that cover most people. No jargon, nothing medical beyond what they brought up.\n"
        "- No question is a good answer when you know enough."),
        [{"role": "user", "content": _person(b, [], words)}])
    return out.questions[:3] if out else []


def _said(out: WrittenProgramme) -> dict:
    return {"role": "assistant", "content": out.model_dump_json(exclude_none=True)}


@dataclass
class _Log:
    """The calls for one programme: what they cost and what was wrong with the answers."""

    gateway: object
    tries: int = 0
    cost: float = 0.0
    problems: list[list[str]] = field(default_factory=list)

    def complete(self, schema, system: str, messages: list[dict]):
        out, res = self.gateway.complete_json(  # type: ignore[attr-defined]
            schema=schema, messages=messages, system=reply_language.add(system),
            feature=Feature.plan_generation, max_tokens=12000, retry_unusable=False)
        self.cost += float(getattr(res, "cost_usd", 0.0) or 0.0)
        return out

    def answer(self, b: _Brief, ask: list[dict]
               ) -> tuple[Plan, WrittenProgramme] | tuple[None, None]:
        """The first answer that passes the checks, out of `ATTEMPTS`. One that is only too
        much alike goes back too, but stands when nothing better comes."""
        messages, system = ask, _system(b)
        sound = None
        for _ in range(ATTEMPTS):
            self.tries += 1
            out = self.complete(WrittenProgramme, system, messages)
            if out is None:
                self.problems.append(["the answer could not be read as the JSON asked for"])
                continue
            out = settled(b, out)
            plan, problems = build(b, out)
            if plan is not None and not problems:
                sound = plan, out
                if not (problems := _alike(b, out)):
                    return sound
            self.problems.append(problems)
            logger.info("programme answer %d sent back: %d problems", self.tries, len(problems))
            messages = [*ask, _said(out), {"role": "user", "content": (
                "The app checked it and can't use it yet:\n"
                + "\n".join(f"- {p}" for p in problems)
                + "\nFix these, keep the rest, and answer with the whole programme again.")}]
        return sound or (None, None)


# ---------------------------------------------------------------- what the model is given
def _brief(catalog: ExerciseCatalog, user: UserModel, draft: Plan,
           inputs: PlanningInputs | None, earlier: list[Plan], first: int = 1,
           learned: Learned | None = None) -> _Brief:
    window = session_length.window_minutes(user, inputs)
    user, constraints = planner.for_build(
        user, catalog, inputs=inputs, history=novelty.history_for(earlier, user, catalog),
        brief=plan_brief.from_notes(user.coach_notes))
    said = next_plan.variety(next_plan.feedback(draft)) if first > 1 else None  # their last check-in's answer
    constraints = replace(constraints, window=window, appetite=said or constraints.appetite)
    full = max((w for w in draft.blocks[0].weeks if w.index >= max(first, 1)), key=lambda w: len(w.sessions))
    schedule = sorted(s.date.weekday() for s in full.sessions)
    said = {planner.WEEKDAYS.index(d) for d in (inputs.training_days if inputs else [])
            if d in planner.WEEKDAYS}
    # Their own days when they named enough of them, else the days nothing else sits on.
    taken = constraints.busy_days | {m.date.weekday() for w in draft.blocks[0].weeks
                                     for m in w.mobility}
    allowed = next((d for d in (said, set(range(7)) - taken) if len(d) >= len(schedule)),
                   set(schedule))
    b = _Brief(user, inputs, constraints, catalog, draft,
               _choices(catalog, user, inputs, constraints, draft), window, schedule,
               sorted(allowed), first,
               frozenset(w.index for w in draft.blocks[0].weeks
                         if first > 1 and _fitted(draft, w, schedule)))
    if learned:
        _with_learned(b, learned)
    return b


def keep_shown(b: _Brief, shown: list[ShownWorkout]) -> None:
    """The first week they saw is what they signed up for: held to by `_shape_problems`. An
    exercise they can't be given after all (their own words named an injury) is replaced."""
    can = {ex.id: ex.name for ex in b.names.values()}
    b.shown = {w.weekday: (names, len(w.exercises)) for w in shown if w.weekday in b.allowed
               and (names := [can[x] for x in w.exercises if x in can])}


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
        marks = [m for m, on in ((STEP_UP, b.constraints.verdict(ex).gap == 1),
                                 (HELD, ex.force == "static")) if on]
        groups[key].append(" ".join([ex.name, *marks]))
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
        out.append("Their last programme: " + _so_far(max(earlier, key=lambda p: p.created_at)))
    if b.first > 1:
        out.append("The programme they are on: " + _so_far(b.draft, before=b.first))
        if b.learned and b.learned.different:
            out.append("What the weeks ahead should do differently; the rest works, so it stays "
                       "as it is:\n" + "\n".join(f"- {x}" for x in b.learned.different))
    return "\n\n".join(out)


def _so_far(plan: Plan, before: int | None = None) -> str:
    """A programme they did (its weeks `before` one): what was in it, how much of it they did,
    what they said."""
    sessions = [s for w in plan.blocks[0].weeks if before is None or w.index < before
                for s in w.sessions]
    done = [s for s in sessions if s.status == SessionStatus.done]
    kept: dict[str, int] = defaultdict(int)
    for s in done:
        for p in s.prescriptions:
            kept[p.display_name] += 1
    lines = [(f"{len(done)} of {len(sessions)} workouts done. "
              "Exercises, with the workouts they did them in: "
              + ("; ".join(f"{n} ({c})" for n, c in kept.items()) or "none"))]
    if missed := [s for s in sessions if s.status == SessionStatus.skipped]:
        lines.append("Not done: " + "; ".join(
            f"{s.date:%A} ({', '.join(p.display_name for p in s.prescriptions)})" for s in missed))
    if stalled := novelty.stalled_ids([plan]):
        lines.append("No longer progressing: " + "; ".join(sorted(
            {p.display_name for s in sessions for p in s.prescriptions
             if p.exercise_id in stalled})))
    if said := next_plan.feedback(plan):
        lines.append("How they said it went: " + json.dumps(said, ensure_ascii=False))
    lines += [f'In their words: "{c.said}"' for c in plan.blocks[0].check_ins
              if c.said and c.kind != "setup"]
    return "\n".join(lines)


def _dose_text(p: Prescription) -> str:
    if p.work_seconds:
        return f"{p.sets} x {p.work_seconds} s"
    return f"{p.sets} x {p.rep_low}-{p.rep_high}" if p.rep_low else f"{p.sets} sets"


def _minutes(session: Session) -> dict[str, int]:
    """What each exercise of a workout takes, its rests included, by its id in the workout: a
    group's minutes stand with its last exercise."""
    return {g[-1].id: max(1, round(estimate_session_seconds(g) / 60))
            for g in groups(session.prescriptions)}


def _week_text(week: Week, *, effort: bool = False) -> str:
    lines = []
    for s in week.sessions:
        takes = _minutes(s)
        items = "; ".join(
            f"{p.display_name} {_dose_text(p)}"
            + (f", {p.intensity_value:g} in reserve" if effort and p.intensity_value is not None
               and p.intensity_type == IntensityType.rir else "")
            + (f", tempo {p.tempo}" if effort and p.tempo else "")
            + (f" [{p.superset_group}]" if p.superset_group else "")
            + (f" ({takes[p.id]} min)" if p.id in takes else "")
            for p in s.prescriptions)
        sets = sum(p.sets for p in s.prescriptions if p.rep_low)
        lines.append(f"- {s.date:%A} ({s.estimated_minutes} min, {sets} sets of reps): {items}")
    return "\n".join(lines)


def _draft_text(b: _Brief) -> str:
    """One normal week of the draft: the shape and minutes to start from."""
    normal = _normal_weeks(b, b.draft)
    lines = [("The app's draft, a normal week (built from a few fields, so it can miss what "
              "is particular to this person):") if b.first == 1 else
             "The weeks ahead as they are now, a normal one:"]
    return "\n".join([*lines, _week_text(normal[-1], effort=b.first > 1)])


def walks_line(draft: Plan) -> str:
    """The walking the app asks for next to the workouts, when it does."""
    target = planner.walking_target(draft)
    if target is None or not planner.walks_wanted(draft):
        return ""
    return (f"- Outside the workouts the app already gives them brisk walks, {target[0]} minutes "
            f"a week growing to {target[1]}: that is their easy cardio.\n")


def _frame(b: _Brief) -> str:
    """What is fixed: what the app does itself, the weeks, the days and the minutes."""
    weeks = [w for w in b.draft.blocks[0].weeks if w.index > 0]
    light = [str(w.index) for w in weeks if w.is_deload]
    easy = planner.easy_weeks(b.constraints)
    days = ", ".join(planner.WEEKDAYS[d].capitalize() for d in b.allowed)
    return (
        "What the app does by itself: warm-ups, starting weights, raising the weights within a "
        "rep range as they get stronger, rests, an extra rep in reserve"
        + (f" in the first {easy} weeks" if easy else " when someone eases in")
        + ", fewer sets in the lighter week and on days they said they are tired.\n\n"
        "The frame:\n"
        f"- {len(weeks)} weeks" + (f"; {b.first - 1} done, you write from week {b.first}"
                                   if b.first > 1 else "") + (f"; week {', '.join(light)} is the lighter one" if light
                                   else "") + ".\n"
        f"- Up to {len(b.schedule)} workouts a week, on different days out of: {days}. That is "
        "what they asked for: give fewer only when it serves them better.\n"
        + walks_line(b.draft)
        + (f"- Each workout lasts at most {b.window} minutes, warm-up and rests included"
           + (", as the app counts them: at their own pace that fills the time they have"
              if b.learned and b.learned.minutes_taken else "") + ".\n"
           if b.window else "")
        + f"- At most {safety.MAX_WEEKLY_SETS_PER_MUSCLE} hard sets a week per muscle.\n\n"
        "Usually right, and yours to weigh for this person:\n"
        "- Every major muscle group gets some work, about 4 sets on 2 days a week. One the "
        "goal doesn't need stays near that, or below it when their time is short or they won't "
        "do it: a programme they keep doing beats a complete one.\n"
        + _VARIETY[b.constraints.appetite if b.constraints.appetite in _VARIETY else "moderate"]
        + "- A muscle worked hard rests a day before it is worked hard again.\n"
        f"- A muscle's weekly sets grow by about {safety.MAX_WEEKLY_SET_INCREASE_PER_MUSCLE} at "
        "most from one week to the next.\n"
        + ("- Balance work belongs in every workout at their age.\n" if _balance_matters(b) else "")
        + "\n")


def _system(b: _Brief) -> str:
    return (
        # The same for everyone, and first, so the provider can reuse it between calls.
        f"{findings.text()}\n\n"
        "You are one of the best coaches there is, writing a training programme for one "
        "person. Write the programme that gets this person where they want to go: what they "
        "said they want decides what the work is, their body, level, time and life decide "
        "how much and how hard. Someone with another goal should get a visibly different "
        "programme.\n\n"
        "How to think about it:\n"
        "- Start from the goal itself, not its category: which movements, muscles and "
        "qualities bring this person there, and which of them hold them back today. Those are "
        "the needs. Set for each the amount that would really change it, that fits in their "
        "week. Then give them the first places in the workouts and the most weekly work; keep "
        "enough of everything else to stay balanced and healthy.\n"
        "- Train the quality a need asks for, not only the muscle: strength, endurance, power, "
        "control, range and stamina each want their own reps, effort and speed.\n"
        "- Everything they told you shows in the programme, or has a good reason not to. "
        "Their other sports and tiring days count as training: keep those days free of "
        "workouts while the other days have room, and build what those sports don't.\n"
        "- Build only on what they told you: don't assume a condition, a sex or a past they "
        "didn't mention.\n"
        "- What they did and said about earlier weeks beats any plan on paper: more of what "
        "worked, effort included, and a real change where they said something didn't.\n"
        "- Build on the research findings above: they decide how much, how hard and how often, and "
        "what works for this goal. Where they say nothing, use what is well established. The "
        "person comes before the average when they differ.\n"
        "- Prefer exercises that are well known, stable and easy to add to over time, at "
        "their level. A special one earns its place by doing something for this goal a "
        "common one doesn't.\n"
        "- Train what matters several times a week, each time with another exercise: the same "
        "movement or muscle with other equipment or from another angle. Two that look alike "
        "(the same movement with the same equipment, like two dumbbell rows) don't belong in "
        "one workout. Repeating the very same exercise is for getting strong or skilled at "
        "it, or for someone who wants few changes.\n"
        "- Exercises and equipment they like come first, not alone: mix in the other kinds "
        "they have, barbells, dumbbells, machines, cables and their own body weight.\n"
        "- A set counts for every muscle that does a good share of the work, not only the "
        "main one. Add those up over the week before giving an area more: past what they can "
        "recover from, more work brings less.\n"
        "- In a workout, the lift that matters most comes first, then anything fast or "
        "jumping, the other big lifts, the small ones, and trunk work and stretches last.\n"
        "- Weeks go somewhere. Weights already grow by themselves; where the goal is reached "
        "by more reps, time or sets, say where the exercise ends up (by_the_end). Use a new "
        "phase only when changing exercises serves the goal, and keep the main ones through it "
        "so progress carries over. One phase is fine.\n"
        "- The draft is a safe start, not a target. Keep what already serves this person, "
        "change everything that doesn't.\n\n"
        "Words to them (idea, purpose, why): plain and warm, speaking to them as \"you\", about "
        "their goal, no jargon, no muscle Latin, no promises about health. Say only what the "
        "programme really holds, and only what they told you about themselves: never guess at "
        "their body, health or family.\n\n"
        + _frame(b)
        + ("- They have seen their first week and signed up for it, so the first phase holds "
           "those exercises and no more, on those days: " + "; ".join(
               f"{planner.WEEKDAYS[d].capitalize()}: {', '.join(names)}"
               + (f", and {n - len(names)} you choose" if n > len(names) else "")
               for d, (names, n) in sorted(b.shown.items()))
           + ". The order, sets, reps, effort and later phases are yours.\n" if b.shown else "")
        + (f"- They were told these are coming, so the first phase has them: "
           f"{', '.join(b.promised)}.\n" if b.promised else "") +
        "- You decide what matters, the app does the sums: it adds and takes sets until each "
        "workout fits their time, giving the needs their amounts in the order you list them. So "
        "put the needs in their true order, ask for the amounts this person should get, and "
        "stay close to their time: the draft shows what each exercise takes. Pairs (group) save "
        "rest.\n"
        f"- The first phase starts in week {b.first}; at most {MAX_PHASES} phases.\n"
        "- Only exercises from the list, each once per workout, named exactly as written. "
        "The best-known ones come first in each line.\n\n"
        f"The exercises this person can do, by what they mainly train:\n{_choices_text(b)}")


# -------------------------------------------------------------- from the answer to a plan
def build(b: _Brief, out: WrittenProgramme) -> tuple[Plan | None, list[str]]:
    """The programme as a plan, and what is wrong with it (in words for the model)."""
    problems = _shape_problems(b, out)
    if problems:
        return None, problems
    plan, _ = _compose(b, out)
    # Said once: the same workout is too long, or a muscle over its sets, in every week alike.
    said: dict[tuple, str] = {}
    for week in _ahead(b, plan):
        for s in week.sessions:
            if _over(b, s):
                said.setdefault((_phase(out, week.index).from_week, s.date.weekday()), (
                    f"{s.date:%A} in week {max(week.index, 1)} takes {s.estimated_minutes} "
                    f"minutes, over their {b.window}: " + _where_time_goes(s)))
            problems += rest.rest_issues(s)
    for issue in _unsafe(b, plan):
        said.setdefault((issue.kind, issue.muscle, issue.exercise), str(issue))
    problems += said.values()
    return plan, list(dict.fromkeys(problems))[:12]


def _unsafe(b: _Brief, plan: Plan) -> list[safety.Issue]:
    """What the plan checks refuse, less the coach's calls. The most sets of one exercise is
    about lifting: a run in twelve short efforts is fine."""
    return [i for i in safety.validate_plan(plan, b.catalog) if i.kind not in COACHS_CALL
            and not (i.kind == "session_sets" and (ex := b.catalog.get(i.exercise))
                     and ex.category == "cardio")]


def _ahead(b: _Brief, plan: Plan) -> list[Week]:
    """The weeks to write."""
    return [w for w in plan.blocks[0].weeks
            if b.first == 1 or w.index >= b.first and w.index not in b.fitted]


def _fitted(plan: Plan, week: Week, usual: list[int]) -> bool:
    """Is this week of the programme they are on already fitted around their life: days
    away, an extra workout, or one on another day than usual?"""
    if any(s.ad_hoc or s.base_prescriptions is not None or s.date.weekday() not in usual
           for s in week.sessions):
        return True
    away = [e for e in plan.events if e.unavailable or e.equipment is not None or e.max_minutes]
    days = [s.date for s in week.sessions]
    monday = min(days) - timedelta(days=min(days).weekday()) if days else None
    return monday is not None and any(
        e.date <= monday + timedelta(days=6) and (e.end_date or e.date) >= monday for e in away)


def _over(b: _Brief, s: Session) -> int:
    """The minutes a workout takes past their time, when it is too long."""
    return (s.estimated_minutes - b.window
            if b.window and session_length.is_over(s.estimated_minutes, b.window) else 0)


def _compose(b: _Brief, out: WrittenProgramme) -> tuple[Plan, dict[int, float]]:
    """The programme as a plan, and how far its last normal week is built up, by weekday."""
    plan = b.draft.model_copy(deep=True)
    block, ahead = plan.blocks[0], _ahead(b, plan)
    amounts: dict[int, dict[int, float]] = {}
    with planning_for(b.user):
        for week in ahead:
            # A lighter week follows what the weeks before it held, never past it.
            before = amounts.get(week.index - 1, {}) if week.is_deload else {}
            amounts[week.index] = _write_week(b, week, out, before)
    stamp_guesses(plan, b.user)
    if idea := output_guard.clean(safe_text(out.idea, MAX_WORDS_CHARS)):
        block.why = [Why(rule=COACH_WORDS, kind="goal", text=idea),
                     *(w for w in block.why if w.rule != COACH_WORDS)]
    block.novelty = planner.novelty_entries(block.weeks)
    last = next((w for w in reversed(ahead) if not w.is_deload), ahead[-1])
    return plan, amounts[last.index]


# ------------------------------------------------------------- the sums, done by the code
@dataclass(order=True)
class _Off:
    """How far a programme is from adding up, the worst first: smaller is better."""

    unsafe: int
    minutes: int
    #: What each need misses of its amount (0 to 1), the most important first.
    needs: list[float]
    #: How far the last normal week is built up, by weekday.
    amounts: dict[int, float] = field(compare=False)

    @property
    def any(self) -> bool:
        return bool(self.unsafe or self.minutes or any(self.needs))


def settled(b: _Brief, out: WrittenProgramme) -> WrittenProgramme:
    """The programme with its sums done. The model says what matters, in order, and with which
    exercises; the time is shared out here: sets are added where a need is short and taken
    where they matter least, one at a time, as long as it gets better."""
    out = _big_lift_first(b, _apart(b, out))
    if walks_line(b.draft):  # cardio no workout holds is what the walks are for
        served = _served(out)
        for n in out.needs:
            if n.name not in served:
                n.minutes_a_week = None
    if _shape_problems(b, out):
        return out
    off = _off(b, out)
    for _ in range(MAX_EDITS):
        if not off.any or (better := _better(b, out, off)) is None:
            break
        out, off = better
    got = _got(out, max(out.phases, key=lambda p: p.from_week), off.amounts)
    for n in out.needs:  # what it really reaches, when their time holds no more
        for kind in ("sets", "minutes", "days"):
            if 0 < got[n.name][kind] < (getattr(n, f"{kind}_a_week") or 0):
                setattr(n, f"{kind}_a_week", got[n.name][kind])
    return out


def _apart(b: _Brief, out: WrittenProgramme) -> WrittenProgramme:
    """A heavy barbell lift is done on its own, and so is what is left of its group."""
    out = out.model_copy(deep=True)
    for w in (w for p in out.phases for w in p.workouts):
        for e in w.exercises:
            ex = _named(b, e.exercise)
            if ex and (e.rep_low or HEAVY_REPS) < HEAVY_REPS and planner.heavy_barbell(ex):
                e.group = None
        _no_lone_groups(w)
    return out


def _big_lift_first(b: _Brief, out: WrittenProgramme) -> WrittenProgramme:
    out = out.model_copy(deep=True)
    for w in (w for p in out.phases for w in p.workouts):
        w.exercises = planner.big_lift_first(w.exercises, lambda e: _named(b, e.exercise),
                                             lambda e: e.group, b.constraints.priority_ids)
    return out


def _no_lone_groups(w: WrittenWorkout) -> None:
    letters = [e.group for e in w.exercises]
    for e in w.exercises:
        if letters.count(e.group) == 1:
            e.group = None


def _off(b: _Brief, out: WrittenProgramme) -> _Off:
    plan, amounts = _compose(b, out)
    volume = safety.weekly_volume(plan, b.catalog)
    excess = sum(max(0, n - safety.MAX_WEEKLY_SETS_PER_MUSCLE)
                 for muscles in volume.values() for n in muscles.values())
    return _Off(len(_unsafe(b, plan)) + round(excess),
                sum(_too_long(b, out, plan).values()), _short(out, amounts), amounts)


def _short(out: WrittenProgramme, amounts: dict[int, float]) -> list[float]:
    """What each need misses (see `_Off`)."""
    missing = [0.0] * len(out.needs)
    for phase in out.phases:
        got = _got(out, phase, amounts)
        for i, n in enumerate(out.needs):
            asked = {"sets": n.sets_a_week, "minutes": n.minutes_a_week}
            share = min((got[n.name][k] / v for k, v in asked.items() if v), default=1.0)
            if share < NEED_REACHED:
                missing[i] = max(missing[i], round(1 - share, 3))
    return missing


def _too_long(b: _Brief, out: WrittenProgramme, plan: Plan) -> dict[tuple[int, int], int]:
    """The minutes past their time, by phase and weekday, of the workouts that have any."""
    over: dict[tuple[int, int], int] = {}
    for week in _ahead(b, plan):
        for s in week.sessions:
            if minutes := _over(b, s):
                key = (_phase(out, week.index).from_week, s.date.weekday())
                over[key] = max(over.get(key, 0), minutes)
    return over


def _got(out: WrittenProgramme, phase: WrittenPhase, amounts: dict[int, float]
         ) -> dict[str, dict[str, int]]:
    """What each need gets a week in a phase, built up as far as it fits (`amounts`)."""
    work = [(w.day, e, _dose_in(e, 1.0, amounts.get(_weekday(w.day) or 0, 1.0)))
            for w in phase.workouts for e in w.exercises]
    got = {}
    for n in out.needs:
        mine = [(day, dose) for day, e, dose in work if n.name in e.serves]
        got[n.name] = {"sets": sum(d.sets for _, d in mine if not d.minutes),
                       "minutes": sum(d.minutes or 0 for _, d in mine),
                       "days": len({day for day, _ in mine})}
    return got


def _better(b: _Brief, out: WrittenProgramme, off: _Off, *, may_drop: bool = True
            ) -> tuple[WrittenProgramme, _Off] | None:
    """One change that brings it closer: work taken out where it is unsafe or too long, else
    some added where a need is short, in place of what matters least if it must. An exercise
    the coach chose is dropped only when less of the others isn't enough, never to add sets."""
    if off.unsafe or off.minutes:
        where = None if off.unsafe else set(_too_long(b, out, _compose(b, out)[0]))
        for options in (_less, _dropped) if may_drop else (_less,):
            # The cut that costs the goal least first, not the one that saves most.
            for less in sorted(options(b, out, where), key=lambda o: _short(o, off.amounts)):
                new = _off(b, less)
                if (new.unsafe, new.minutes) < (off.unsafe, off.minutes):
                    return less, new
        return None
    for more in _more(out, off):
        swap: tuple[WrittenProgramme, _Off] | None = (more, _off(b, more))
        for _ in range(MAX_SWAPS):
            if swap is None or not (swap[1].unsafe or swap[1].minutes):
                break
            swap = _better(b, *swap, may_drop=False)
        if swap is not None and swap[1] < off:
            return swap
    return None


def _workouts_in(out: WrittenProgramme, where: set[tuple[int, int]] | None
                 ) -> Iterator[tuple[int, int, WrittenWorkout]]:
    """The workouts of these phases and weekdays (None: all), with their place."""
    for pi, phase in enumerate(out.phases):
        for wi, w in enumerate(phase.workouts):
            if where is None or (phase.from_week, _weekday(w.day)) in where:
                yield pi, wi, w


def _less(b: _Brief, out: WrittenProgramme, where: set[tuple[int, int]] | None
          ) -> list[WrittenProgramme]:
    """The programme with one set (or five minutes) less somewhere, or one round less of a
    group (a single set out of a round saves no time)."""
    options = []
    for pi, wi, w in _workouts_in(out, where):
        for ei in reversed(range(len(w.exercises))):
            new = out.model_copy(deep=True)
            if _a_bit_less(new.phases[pi].workouts[wi].exercises[ei]):
                options.append(new)
        for group in sorted({e.group for e in w.exercises if e.group}):
            new = out.model_copy(deep=True)
            together = [e for e in new.phases[pi].workouts[wi].exercises if e.group == group]
            rounds = max(_most_sets(e) for e in together)
            if rounds > 2:
                for e in together:
                    if _most_sets(e) == rounds:
                        _a_bit_less(e)
                options.append(new)
    return options


def _dropped(b: _Brief, out: WrittenProgramme, where: set[tuple[int, int]] | None
             ) -> list[WrittenProgramme]:
    """The programme without one of its small exercises: never a workout's first, one they were
    told is coming, nor the balance work of someone it protects from falls."""
    options = []
    for pi, wi, w in _workouts_in(out, where):
        if b.shown and out.phases[pi].from_week == b.first:
            continue  # they have seen these
        for ei in reversed(range(1, len(w.exercises))):
            e = w.exercises[ei]
            ex = _named(b, e.exercise)
            if (not e.minutes and _most_sets(e) > 2) or (
                    ex and (ex.name in b.promised or safety.is_balance(ex) and _balance_matters(b))):
                continue
            new = out.model_copy(deep=True)
            there = new.phases[pi].workouts[wi]
            del there.exercises[ei]
            _no_lone_groups(there)
            options.append(new)
    return options


def _balance_matters(b: _Brief) -> bool:
    """Does the draft hold balance work, as it does at the age where falls matter?"""
    return any((ex := b.catalog.get(p.exercise_id)) and safety.is_balance(ex)
               for s in b.draft.all_sessions() for p in s.prescriptions)


def _most_sets(e: WrittenExercise) -> int:
    return max(e.sets, e.by_the_end.sets if e.by_the_end else 0)


def _a_bit_less(e: WrittenExercise) -> bool:
    """A set or five minutes less of `e`; False when it is small already."""
    if e.minutes:
        doses = [d for d in (e, e.by_the_end) if d and d.minutes]
        most = max(d.minutes or 0 for d in doses) - 5
        for d in doses:
            d.minutes = min(d.minutes or 0, most)
        return most >= LEAST_MINUTES
    if _most_sets(e) <= 2:
        return False
    if e.by_the_end:
        e.by_the_end.sets -= 1
    if not e.by_the_end or e.sets > e.by_the_end.sets:
        e.sets -= 1
    return True


def _more(out: WrittenProgramme, off: _Off) -> Iterator[WrittenProgramme]:
    """The programme with a little more for a need that is short, the first need first."""
    for n, miss in zip(out.needs, off.needs, strict=True):
        for pi in range(len(out.phases)) if miss else ():
            yield from _a_set_more(out, pi, lambda e, name=n.name: name in e.serves)


def _a_set_more(out: WrittenProgramme, phase: int, fits: Callable[[WrittenExercise], bool]
                ) -> Iterator[WrittenProgramme]:
    """The programme with a set (or five minutes) more on one of the exercises that fit."""
    for wi, w in enumerate(out.phases[phase].workouts):
        for ei, e in enumerate(w.exercises):
            if not fits(e) or (not e.minutes and (e.by_the_end or e).sets >= MOST_SETS):
                continue
            new = out.model_copy(deep=True)
            more = new.phases[phase].workouts[wi].exercises[ei]
            dose = more.by_the_end or more
            if dose.minutes:
                dose.minutes += 5
            else:
                dose.sets += 1
            yield new


def _where_time_goes(session: Session) -> str:
    takes = _minutes(session)
    parts = [f"{p.display_name}{' (with its group)' if p.superset_group else ''} {takes[p.id]}"
             for p in session.prescriptions if p.id in takes]
    warm_up = session.estimated_minutes - sum(takes.values())
    return ", ".join([f"warm-up {max(warm_up, 0)}", *parts])


def _normal_weeks(b: _Brief, plan: Plan) -> list[Week]:
    weeks = [w for w in plan.blocks[0].weeks if w.index >= max(b.first, 1)]
    return [w for w in weeks if not w.is_deload] or weeks


def _phase(out: WrittenProgramme, week: int) -> WrittenPhase:
    phases = sorted(out.phases, key=lambda p: p.from_week)
    return next((p for p in reversed(phases) if p.from_week <= max(week, 1)), phases[0])


def _weekday(name: str) -> int | None:
    n = name.strip().capitalize()
    return planner.WEEKDAYS.index(n) if n in planner.WEEKDAYS else None


def _served(out: WrittenProgramme) -> set[str]:
    return {n for p in out.phases for w in p.workouts for e in w.exercises for n in e.serves}


def _shape_problems(b: _Brief, out: WrittenProgramme) -> list[str]:
    bad: list[str] = []
    starts = [p.from_week for p in out.phases]
    last = max(w.index for w in b.draft.blocks[0].weeks)
    if not starts or len(starts) > MAX_PHASES or min(starts) != b.first \
            or len(set(starts)) != len(starts) or max(starts) > last:
        return [(f"phases: 1 to {MAX_PHASES}, the first from week {b.first}, each from another week, "
                 f"none after week {last}")]
    names = [n.name for n in out.needs]
    if not names or len(set(names)) != len(names):
        bad.append("needs: at least one, each with its own name")
    served = _served(out)
    bad += [f'no exercise serves the need "{n.name}"' for n in out.needs
            if (n.sets_a_week or n.minutes_a_week) and n.name not in served]
    for phase in out.phases:
        where = f"phase from week {phase.from_week}"
        days = [_weekday(w.day) for w in phase.workouts]
        if not 1 <= len(days) <= len(b.schedule):
            bad.append(f"{where}: {len(days)} workouts, it takes 1 to {len(b.schedule)}")
        if len(set(days)) != len(days) or any(d not in b.allowed for d in days):
            bad.append(f"{where}: put each workout on its own day, out of "
                       + ", ".join(planner.WEEKDAYS[d] for d in b.allowed))
        for w in phase.workouts:
            bad += [f"{where}, {w.day}: {p}" for p in _workout_problems(b, w, names)]
        if b.shown and phase.from_week == b.first:
            has = {_weekday(w.day): {ex.name for e in w.exercises if (ex := _named(b, e.exercise))}
                   for w in phase.workouts}
            bad += [f"{where}: they were shown {planner.WEEKDAYS[d]} with {n} exercises, among "
                    f"them {', '.join(names)}" for d, (names, n) in b.shown.items()
                    if not set(names) <= has.get(d, set()) or len(has[d]) > n]
        if phase.from_week == b.first:
            given = {ex.name for w in phase.workouts for e in w.exercises
                     if (ex := _named(b, e.exercise))}
            bad += [f"{where}: they were told {name} is coming, and it's missing"
                    for name in b.promised if name not in given]
    return list(dict.fromkeys(bad))[:12]


def _alike(b: _Brief, out: WrittenProgramme) -> list[str]:
    """Exercises that look alike (planner.looks_like) twice in a workout, or more often in a
    week than their taste for new exercises allows (novelty.week_mix.v1), where they can do
    something else for the same work. Not the main lifts of someone getting stronger, what
    matters most to them, the first week they saw, or what they already do."""
    most = planner.most_a_week(b.constraints.appetite)
    keeps = b.first > 1 and b.constraints.appetite != "high"
    has = {p.exercise_id for w in _ahead(b, b.draft) for s in w.sessions
           for p in s.prescriptions} if keeps else set()
    others: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for ex in b.names.values():
        others[planner.looks_like(ex)[0]].add(planner.looks_like(ex))
    bad: list[str] = []
    for phase in out.phases:
        if b.shown and phase.from_week == b.first:
            continue
        week: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        for w in phase.workouts:
            for e in w.exercises:
                ex = _named(b, e.exercise)
                if ex and ex.category in planner.LIFTING and ex.id not in b.constraints.priority_ids \
                        and not (planner.for_strength(b.goal) and ex.mechanic == "compound"):
                    week[planner.looks_like(ex)].append((w.day, ex.name))
        used = set(week)
        for look, there in week.items():
            days = [d for d, _ in there]
            names = list(dict.fromkeys(n for _, n in there))
            if all((ex := _named(b, n)) and ex.id in has for n in names) \
                    or not others[look[0]] - used:
                continue
            if len(set(days)) < len(days) or len(days) > most:
                bad.append(
                    f"phase from week {phase.from_week}: {', '.join(names)} "
                    f"({', '.join(dict.fromkeys(days))}) feel the same to do; keep "
                    f"{'one' if most == 1 or len(set(days)) < len(days) else 'two'} and train "
                    "the same thing with other equipment or another movement")
    return bad[:6]


def _workout_problems(b: _Brief, w: WrittenWorkout, needs: list[str]) -> list[str]:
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
        if unknown := [n for n in e.serves if n not in needs]:
            bad.append(f"{ex.name} serves {', '.join(unknown)}, which is not one of the needs")
        end = e.by_the_end
        if len(e.given) != 1:
            bad.append(f"{ex.name}: give reps, or seconds, or minutes, and only one of them")
        elif end and end.given != e.given:
            bad.append(f"{ex.name}: by_the_end counts the work the same way, all of it given")
        elif e.minutes and ex.category != "cardio":
            bad.append(f"{ex.name}: minutes are for cardio")
        elif e.rep_low and ex.force == "static":
            bad.append(f"{ex.name} is held: give seconds")
        elif not (all(_in_range(d) for d in (e, end) if d)
                  and (e.reps_in_reserve is None or 0 <= e.reps_in_reserve <= 5)
                  and (e.lower_seconds is None or 2 <= e.lower_seconds <= 6)
                  and (e.hard_seconds is None or 20 <= e.hard_seconds <= 480)):
            bad.append(f"{ex.name}: sets, reps, time, speed or reps in reserve out of range")
    return bad


def _in_range(d: Dose) -> bool:
    return (1 <= d.sets <= safety.MAX_SETS_PER_SESSION
            and (not d.rep_low or 1 <= d.rep_low <= (d.rep_high or d.rep_low) <= 50)
            and (not d.seconds or 5 <= d.seconds <= 300)
            and (not d.minutes or 2 <= d.minutes <= 90))


def _named(b: _Brief, name: str) -> Exercise | None:
    return b.names.get(name.replace(STEP_UP, "").replace(HELD, "").strip().lower())


def _built_up(b: _Brief, out: WrittenProgramme, week: int) -> float:
    """How far `week` is into its phase's build-up: 0 in its first week, 1 in its last normal
    one (and in a lighter week after it, which takes sets off)."""
    phase = _phase(out, week)
    normal = [w.index for w in b.draft.blocks[0].weeks
              if w.index >= b.first and not w.is_deload and _phase(out, w.index) is phase]
    if len(normal) < 2:
        return 1.0
    return min(1.0, max(0.0, (week - normal[0]) / (normal[-1] - normal[0])))


def _dose_in(e: WrittenExercise, share: float, amount: float) -> Dose:
    """The dose that far into the build-up; `amount`: how far its sets and minutes are."""
    end = e.by_the_end
    if end is None:
        return e
    def between(a: int | None, z: int | None, share: float = share) -> int | None:
        return None if a is None or z is None else round(a + (z - a) * share)
    return Dose(sets=between(e.sets, end.sets, amount) or e.sets,
                rep_low=between(e.rep_low, end.rep_low),
                rep_high=between(e.rep_high or e.rep_low, end.rep_high or end.rep_low),
                seconds=between(e.seconds, end.seconds),
                minutes=between(e.minutes, end.minutes, amount))


def _write_week(b: _Brief, week: Week, out: WrittenProgramme,
                before: dict[int, float]) -> dict[int, float]:
    """`week` with the phase's workouts. A full week takes the days written; the days left
    before the first Monday are `_first_days`; the days before a big day
    keep their own. Reps and holds build up as written, sets and minutes as far as the
    person's time and a week's safe sets allow: returns how far, by weekday."""
    share = _built_up(b, out, week.index)
    workouts = sorted(_phase(out, week.index).workouts, key=lambda w: _weekday(w.day) or 0)
    c = b.constraints
    full = week.index > 0 and len(week.sessions) == len(b.schedule)
    opening = next(w.index for w in b.draft.blocks[0].weeks if w.index > 0)
    is_ramp = c.ramp and not week.is_deload and week.index <= opening
    age_easy = not week.is_deload and week.index <= planner.easy_weeks(c)
    week.sessions.sort(key=lambda s: s.date)
    if week.index == 0 and week.sessions:
        workouts = _first_days(week, workouts)
    elif full:  # they may get fewer workouts than the draft had
        week.sessions = week.sessions[:len(workouts)]
    written: list[tuple[Session, WrittenWorkout]] = []
    for i, session in enumerate(week.sessions):
        slot = i
        if not full and week.index > 0 and session.date.weekday() in b.schedule:
            slot = b.schedule.index(session.date.weekday())
        workout = workouts[min(slot, len(workouts) - 1)]
        if full:
            monday = session.date - timedelta(days=session.date.weekday())
            session.date = monday + timedelta(days=_weekday(workout.day) or 0)
        written.append((session, workout))
    days = [_weekday(w.day) or 0 for w in workouts]
    amounts = {day: min(share, before.get(day, share)) for day in days}
    todo = written
    while todo:
        for session, workout in todo:
            _write_session(b, session, workout, share, amounts[_weekday(workout.day) or 0],
                           is_deload=week.is_deload, is_ramp=is_ramp, age_easy=age_easy)
        too_much = written if _over_the_ceiling(b, week) else [
            (s, w) for s, w in written
            if b.window and session_length.is_over(s.estimated_minutes, b.window)]
        todo = [(s, w) for s, w in too_much if amounts[_weekday(w.day) or 0] > 0]
        for _, w in todo:
            day = _weekday(w.day) or 0
            amounts[day] = max(0.0, amounts[day] - BUILD_UP_STEP)
    week.sessions.sort(key=lambda s: s.date)
    return amounts


def _first_days(week: Week, workouts: list[WrittenWorkout]) -> list[WrittenWorkout]:
    """The days left before the first Monday, set on `week`, and the workout of each. The
    first one stays on the day the draft gave it (today, when they can start today); the
    others are on the days written."""
    first = week.sessions[0].date
    monday = first - timedelta(days=first.weekday())
    by_day = {monday + timedelta(days=_weekday(w.day) or 0): w for w in workouts}
    days = planner.lead_in_days([d.weekday() for d in by_day], monday + timedelta(days=7),
                                first, any_day=True) or [first]
    week.sessions = week.sessions[:len(days)]
    for session, day in zip(week.sessions, days, strict=False):
        session.date = day
    # A first day that isn't one of theirs takes the workout it stands in for, if any.
    instead = next((w for d, w in by_day.items() if d > first and d not in days), workouts[0])
    return [by_day.get(s.date, instead) for s in week.sessions]


def _over_the_ceiling(b: _Brief, week: Week) -> bool:
    """Does a muscle get more hard sets than a week may hold?"""
    block = b.draft.blocks[0].model_copy(update={"weeks": [week]})
    volume = safety.weekly_volume(b.draft.model_copy(update={"blocks": [block]}), b.catalog)
    return any(n > safety.MAX_WEEKLY_SETS_PER_MUSCLE
               for muscles in volume.values() for n in muscles.values())


def _write_session(b: _Brief, session: Session, workout: WrittenWorkout, share: float,
                   amount: float, *, is_deload: bool, is_ramp: bool, age_easy: bool) -> None:
    params = planner.params_for(b.goal, b.window)
    easy = is_deload or is_ramp or (age_easy and b.constraints.age_rule is not None)
    out: list[Prescription] = []
    for e in workout.exercises:
        ex = _named(b, e.exercise)
        assert ex is not None  # _shape_problems
        d = _dose_in(e, share, amount)
        if d.minutes:
            presc = planner.cardio_prescription(ex, d.minutes, b.goal, params=params,
                                                hard_seconds=None if easy else e.hard_seconds)
        elif ex.id in mobility.stretch_ids():
            presc = mobility.finish_prescription(ex)
            presc.sets, presc.work_seconds = d.sets, d.seconds
        else:
            dose = replace(params, sets=d.sets, rep_low=d.rep_low or 1,
                           rir=params.rir if e.reps_in_reserve is None else e.reps_in_reserve)
            presc = planner._prescribe(ex, dose, is_deload=is_deload, power=False)
            if is_deload:
                presc.sets = min(presc.sets, d.sets)
                # A lighter week is for recovering: nothing near the limit in it.
                if presc.intensity_type == IntensityType.rir and presc.intensity_value is not None:
                    presc.intensity_value = max(presc.intensity_value, LIGHTER_RESERVE)
            presc.rep_low, presc.rep_high = d.rep_low, d.rep_high or d.rep_low
            presc.work_seconds = d.seconds
            if e.lower_seconds and d.rep_low:
                presc.tempo = f"{e.lower_seconds}-0-1"
            if d.seconds:
                presc.intensity_type, presc.intensity_value = IntensityType.bodyweight, None
            presc.why = planner.dose_why(presc, params.band,
                                         isolation=ex.mechanic == "isolation")
            planner._for_week(presc, ex, params, b.constraints, lead=not out,
                              is_ramp=is_ramp, age_easy=age_easy)
        if said := output_guard.clean(safe_text(e.why, MAX_WHY)):
            # What the coach picked it for, in place of the planner's reasons for its own.
            presc.why = [Why(rule=COACH_WORDS, kind="selection", text=said),
                         *(w for w in presc.why if w.kind != "selection")]
        presc.superset_group = e.group
        out.append(presc)
    session.prescriptions = out
    session.focus = _focus(b, out)
    # The new workout is the programme's own version now, not what a day made of the old one.
    session.base_date = session.base_prescriptions = session.change = None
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
               for m in ex.primary_muscles if m not in ("abdominals", "obliques")}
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
