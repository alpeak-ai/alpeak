"""A strong model writes the whole programme for one person; code does the sums and checks it.

The planner (app/coach/planner.py) builds from the fields it knows, so two people who want
different things can get the same workouts. Here the model reads everything known about the
person, in their own words, with the research findings and the exercises they can do, and
writes the programme: exercises, sets, reps, effort, order, days and how it changes over
the weeks. The planner's programme is its first draft.

It starts from needs: what the goal asks of this person, with amounts. Each exercise says which
needs it serves, so the code can hold the programme to its own targets. Then the model reads
the finished programme as another coach would, and writes it again when something big is off.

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
from dataclasses import dataclass, field, replace
from datetime import date as date_
from datetime import timedelta
from typing import Literal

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
    PlannedEvent,
    Prescription,
    Session,
    SessionStatus,
    UserModel,
    Week,
)
from app.models.plan import IntensityType, estimate_session_seconds, groups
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
#: The major muscle groups and what each keeps in any programme, whatever its goal: sets a week
#: (claim volume_hypertrophy_dose_response) and days (health_minimum_twice_weekly).
MAJOR_GROUPS = {
    "chest and shoulders": {"chest", "shoulders"},
    "back": {"lats", "middle back"},
    "front of the legs": {"quadriceps"},
    "back of the legs": {"hamstrings", "glutes"},
    "trunk": {"abdominals"},
}
KEPT_SETS, KEPT_DAYS = 4, 2
#: Below this many reps a barbell squat or hinge is heavy: never in a group (claims
#: load_strength_heavy, time_efficient_supersets).
HEAVY_REPS = 8
#: Balance work, for those whose draft has it (claim older_adults_progressive).
BALANCE, BALANCE_DAYS = "balance", 3
#: Exercises shown per muscle, the best known first; any other they can do is still accepted.
SHOWN_PER_MUSCLE = 30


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
                      "two plain sentences")
    other_days: str | None = Field(default=None, description="to them, one plain line: only "
                                   "when the findings ask for more than their workouts can "
                                   "hold, the small thing to do on days without one")
    phases: list[WrittenPhase]


class Change(BaseModel):
    change: str = Field(description="what to change, and what it does for this person: one "
                        "line")
    basis: Literal["research", "person", "judgement"] = Field(description="research: one of the "
                        "findings asks for it; person: something they said, or safety for their "
                        "body; judgement: coaching habit or your own view")
    finding: str | None = Field(default=None, description="with research: the finding's title, "
                                "exactly as written")
    big: bool = Field(description="true when it clearly changes the result they get")

    @property
    def must(self) -> bool:
        """Worth writing the programme again: big, and it rests on more than a view."""
        return self.big and (self.basis == "person" or (
            self.basis == "research" and self.finding in findings.titles()))


class Claimed(BaseModel):
    """Something the programme says about the person, held next to what they said."""

    says: str = Field(description="what it says about them, quoted from the programme")
    they_said: str = Field(description="the closest thing they told us, copied; empty if none")
    about: Literal["condition", "past", "identity", "advice"] = Field(description="condition: a "
        "pain, illness or state of their body; past: something that happened to them; identity: "
        "who they are; advice: why an exercise helps, a target, or anything else")
    told: bool = Field(description="true when what they told us means the same or makes it "
                       "certain")

    @property
    def guessed(self) -> bool:
        return self.about != "advice" and not self.told


class Review(BaseModel):
    claimed: list[Claimed] = Field(default_factory=list, description="the conditions, past "
                                   "events and identities the programme gives this person")
    changes: list[Change] = Field(default_factory=list, description="the most important first, "
                                  "at most 5; empty when you would give it to them as it is")


class Question(BaseModel):
    ask: str = Field(description="the question, in their language")
    answers: list[str] = Field(description="2 to 4 short answers to tap")
    decides: str = Field(description="what in the programme the answer changes")


class Questions(BaseModel):
    questions: list[Question] = Field(default_factory=list)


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
    #: What the review asked to change.
    review: list[Change]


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

    @property
    def goal(self) -> str | None:
        return self.user.training_goal()


def write(gateway, catalog: ExerciseCatalog, user: UserModel, draft: Plan, *,
          inputs: PlanningInputs | None = None, plans: list[Plan] | None = None,
          words: str = "", from_week: int = 1) -> Written:
    """Write `draft` again for `user`. `words`: what they typed in setup, with their answers
    to `questions`; `plans`: their earlier programmes. `from_week` past 1: `draft` is the
    programme they are on, and only the weeks from there are written, from what they did and
    said so far."""
    earlier = [p for p in plans or [] if p.id != draft.id]
    b = _brief(catalog, user, draft, inputs, earlier, from_week)
    person = _person(b, earlier, words)
    ask = [{"role": "user", "content": person + "\n\n" + _draft_text(b)}]
    log = _Log(gateway)
    plan, out = log.answer(b, ask)
    if out is None or plan is None:
        raise WriterGaveUp("; ".join(log.problems[-1]))
    review = log.complete(Review, _review_system(b), [{"role": "user", "content": (
        f"{person}\n\n{_programme_text(plan, out)}")}])
    changes = review.changes if review else []
    assumed = [Change(change=f'They never told us this: "{c.says}". Leave it out, and the work '
                             "chosen because of it", basis="person", big=True)
               for c in (review.claimed if review else []) if c.guessed]
    changes = [*assumed, *changes]
    if any(c.must for c in changes):
        better, new = log.answer(b, [*ask, _said(out), {"role": "user", "content": (
            "Another coach read the finished programme and would change this:\n"
            + "\n".join(f"- {c.change}" + (f" (research: {c.finding})" if c.finding else "")
                        for c in changes if c.basis != "judgement")
            + "\nUse what is right for this person, needs included, keep what already works, "
            "and answer with the whole programme again.")}])
        if better is not None and new is not None:
            plan, out = better, new
    return Written(plan, out, log.tries, log.problems, log.cost, changes)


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
        """The first answer that passes the checks, out of `ATTEMPTS`. The last one read is
        made to fit: what is too long loses the work that matters least, and a target of its
        own it doesn't quite reach no longer sends it back."""
        kept: WrittenProgramme | None = None
        messages, system = ask, _system(b)
        for _ in range(ATTEMPTS):
            self.tries += 1
            out = self.complete(WrittenProgramme, system, messages)
            if out is None:
                self.problems.append(["the answer could not be read as the JSON asked for"])
                continue
            kept = out
            plan, problems = build(b, out)
            if plan is not None and not problems:
                return plan, out
            self.problems.append(problems)
            logger.info("programme answer %d sent back: %d problems", self.tries, len(problems))
            messages = [*ask, _said(out), {"role": "user", "content": (
                "The app checked it and can't use it yet:\n"
                + "\n".join(f"- {p}" for p in problems)
                + "\nFix these, keep the rest, and answer with the whole programme again.")}]
        if kept is not None:
            kept = _made_to_fit(b, kept)
            plan, problems = build(b, kept, targets=False)
            if plan is not None and not problems:
                return plan, kept
        return None, None


# ---------------------------------------------------------------- what the model is given
def _brief(catalog: ExerciseCatalog, user: UserModel, draft: Plan,
           inputs: PlanningInputs | None, earlier: list[Plan], first: int = 1) -> _Brief:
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
                  sorted(allowed), first)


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
            + (f" ({takes[p.id]} min)" if p.id in takes and not effort else "")
            for p in s.prescriptions)
        sets = sum(p.sets for p in s.prescriptions if p.rep_low)
        lines.append(f"- {s.date:%A} ({s.estimated_minutes} min, {sets} sets of reps): {items}")
    return "\n".join(lines)


def _programme_text(plan: Plan, out: WrittenProgramme) -> str:
    """The finished programme, each different week once."""
    said = {p.purpose: None for p in out.phases} | {
        f"{e.exercise}: {e.why}": None for p in out.phases for w in p.workouts for e in w.exercises}
    lines = ["What the programme is built for: " + "; ".join(
        f"{n.name} ({_target_text(n)}): {n.because}" for n in out.needs), "",
        "What they will read: " + " ".join([out.idea, *said, out.other_days or ""]), "",
        "The programme:"]
    before = None
    for w in plan.blocks[0].weeks:
        if w.index < 1:
            continue
        text = _week_text(w, effort=True)
        head = f"Week {w.index}" + (" (lighter)" if w.is_deload else "")
        lines.append(f"{head}: the same" if text == before else f"{head}\n{text}")
        before = text
    return "\n".join(lines)


def _target_text(n: Need) -> str:
    amounts = [f"{v} {k}" for v, k in ((n.sets_a_week, "sets"), (n.minutes_a_week, "minutes")) if v]
    return f"{' and '.join(amounts)} a week on {n.days_a_week} days"


def _draft_text(b: _Brief) -> str:
    """One normal week of the draft: the shape and minutes to start from."""
    weeks = [w for w in b.draft.blocks[0].weeks if w.index > 0]
    normal = [w for w in weeks if not w.is_deload] or weeks
    lines = [("The app's draft, a normal week (built from a few fields, so it can miss what "
              "is particular to this person):") if b.first == 1 else
             "The weeks ahead as they are now, a normal one:"]
    return "\n".join([*lines, _week_text(normal[-1])])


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
        f"- {len(b.schedule)} workouts in every week, on different days out of: {days}.\n"
        + walks_line(b.draft)
        + (f"- Each workout lasts at most {b.window} minutes, warm-up and rests included.\n"
           if b.window else "")
        + "- A muscle is not trained on two days in a row, Sunday to Monday included. At most "
        f"{safety.MAX_WEEKLY_SETS_PER_MUSCLE} hard sets a week per muscle, and at most "
        f"{safety.MAX_WEEKLY_SET_INCREASE_PER_MUSCLE} more than the week before.\n"
        f"- Every major muscle group ({', '.join(MAJOR_GROUPS)}) keeps at least {KEPT_SETS} sets "
        f"on {KEPT_DAYS} days in every phase, as far as the draft gives it that. A group the goal "
        "doesn't need stays near that: little work keeps it, and the time and recovery go to "
        "the goal.\n")


def _review_system(b: _Brief) -> str:
    return (
        f"{findings.text()}\n\n"
        "You are one of the best coaches there is. A colleague wrote a training programme for "
        "one person; you read it before it goes to them. Picture this person at the end of it: "
        "did they get what they came for, and did they keep doing it? Say what you would change "
        "to make that likelier.\n"
        "- First hold what it says about them next to what they told us, their setup answers "
        "included: a fact about a life or a body often comes with others, but only what they "
        "said is known.\n"
        "- Check the needs first: are they the ones that really decide this goal, for this "
        "person, and are the amounts right? A missing need matters more than any exercise.\n"
        "- Then the work: does the most important need get the best of the time, does the work "
        "train the quality that is needed and not only the right muscle, does it build up "
        "over the weeks, is it right for their level, age, body and any pain, does it fit "
        "their days, other sports and life?\n"
        "- Hold it to the research findings above, not to habit. Say for each change what it "
        "rests on. Weights that grow are progress: sets don't have to go up every week, and "
        "spare minutes are fine when the needs are met.\n"
        "- Every change must fit in the frame below: when you add, say what goes. Name only "
        "changes you would really make. Not wording, not taste. No change is a good answer.\n\n"
        + _frame(b))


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
        "worked, a real change where they said something didn't.\n"
        "- Build on the research findings above: they decide how much, how hard and how often, and "
        "what works for this goal. Where they say nothing, use what is well established. The "
        "person comes before the average when they differ.\n"
        "- Prefer exercises that are well known, stable and easy to add to over time, at "
        "their level. A special one earns its place by doing something for this goal a "
        "common one doesn't. Repeating the important work across the week beats variety.\n"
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
        + _frame(b) +
        "- Use the time they have, and no more: the draft shows what each exercise takes, rests "
        "included. Add yours up before you answer. Pairs (group) save rest; every set you build up to has to fit too.\n"
        f"- The first phase starts in week {b.first}; at most {MAX_PHASES} phases.\n"
        "- Only exercises from the list, each once per workout, named exactly as written. "
        "The best-known ones come first in each line.\n\n"
        f"The exercises this person can do, by what they mainly train:\n{_choices_text(b)}")


# -------------------------------------------------------------- from the answer to a plan
def build(b: _Brief, out: WrittenProgramme, *, targets: bool = True
          ) -> tuple[Plan | None, list[str]]:
    """The programme as a plan, and what is wrong with it (in words for the model), its own
    `targets` included."""
    problems = _shape_problems(b, out)
    if problems:
        return None, problems
    plan = b.draft.model_copy(deep=True)
    block = plan.blocks[0]
    ahead = [w for w in block.weeks if b.first == 1 or w.index >= b.first]
    with planning_for(b.user):
        amounts: dict[int, dict[int, float]] = {}
        for week in ahead:
            # A lighter week follows what the weeks before it held, never past it.
            before = amounts.get(week.index - 1, {}) if week.is_deload else {}
            amounts[week.index] = _write_week(b, week, out, before)
    stamp_guesses(plan, b.user)
    block.novelty = planner.novelty_entries(block.weeks)
    # Said once: the same workout is too long, or a muscle over its sets, in every week alike.
    said: dict[tuple, str] = {}
    for week in ahead:
        for s in week.sessions:
            if b.window and session_length.is_over(s.estimated_minutes, b.window):
                said.setdefault((_phase(out, week.index).from_week, s.date.weekday()), (
                    f"{s.date:%A} in week {max(week.index, 1)} takes {s.estimated_minutes} "
                    f"minutes, over their {b.window}: " + _where_time_goes(s)))
            problems += rest.rest_issues(s)
    last = next((w for w in reversed(ahead) if not w.is_deload), ahead[-1])
    if targets:
        problems += _missed_needs(out, amounts[last.index])
    problems += _dropped_groups(b, out, plan)
    for issue in safety.validate_plan(plan, b.catalog):
        said.setdefault((issue.kind, issue.muscle, issue.exercise), str(issue))
    problems += said.values()
    return plan, list(dict.fromkeys(problems))[:12]


def _made_to_fit(b: _Brief, out: WrittenProgramme) -> WrittenProgramme:
    """The programme with work taken out of its workouts until they fit the person's time:
    first the exercises that serve the least important need, the later one of two, then sets
    where there are most. A workout's first exercise stays, and so does what keeps a major
    muscle group trained."""
    out = out.model_copy(deep=True)
    places = {n.name: i for i, n in enumerate(out.needs)}
    plan, _ = build(b, out)
    while plan is not None and (found := _too_long(b, out, plan)) is not None:
        workout, short = found, len(_dropped_groups(b, out, plan))
        everything = workout.exercises
        order = {e.exercise: (min((places[n] for n in e.serves), default=len(places)), i)
                 for i, e in enumerate(everything)}
        for gone in sorted(everything[1:], key=lambda e: order[e.exercise], reverse=True):
            workout.exercises = [e for e in everything if e is not gone]
            pairs = [e.group for e in workout.exercises]
            workout.exercises = [
                e.model_copy(update={"group": None}) if pairs.count(e.group) == 1 else e
                for e in workout.exercises]
            plan, _ = build(b, out)
            if plan is not None and len(_dropped_groups(b, out, plan)) <= short:
                break
        else:
            workout.exercises = everything
            most = max(everything, key=lambda e: (e.sets, order[e.exercise]))
            if most.sets <= 2:
                return out
            most.sets -= 1
            if most.by_the_end:
                most.by_the_end.sets = min(most.by_the_end.sets, most.sets)
            plan, _ = build(b, out)
    return out


def _too_long(b: _Brief, out: WrittenProgramme, plan: Plan) -> WrittenWorkout | None:
    """The first workout that takes more than their time in some week."""
    for week in plan.blocks[0].weeks:
        if week.index < b.first and b.first > 1:
            continue
        for s in week.sessions:
            if b.window and session_length.is_over(s.estimated_minutes, b.window):
                return next((w for w in _phase(out, week.index).workouts
                             if _weekday(w.day) == s.date.weekday()), None)
    return None


def _where_time_goes(session: Session) -> str:
    takes = _minutes(session)
    parts = [f"{p.display_name}{' (with its group)' if p.superset_group else ''} {takes[p.id]}"
             for p in session.prescriptions if p.id in takes]
    warm_up = session.estimated_minutes - sum(takes.values())
    return ", ".join([f"warm-up {max(warm_up, 0)}", *parts])


def _group_work(b: _Brief, week: Week) -> dict[str, tuple[int, int]]:
    """What each major muscle group gets in a week, and balance: (hard sets, days)."""
    sets: dict[str, int] = defaultdict(int)
    days: dict[str, set] = defaultdict(set)
    for s in week.sessions:
        for p in s.prescriptions:
            ex = b.catalog.get(p.exercise_id)
            if ex is None or ex.category == "cardio":
                continue
            if safety.is_drill(ex):
                hit = [BALANCE] if safety.is_balance(ex) else []
            else:
                hit = [g for g, muscles in MAJOR_GROUPS.items() if muscles & set(ex.primary_muscles)]
            for g in hit:
                sets[g] += p.sets
                days[g].add(s.date)
    return {g: (n, len(days[g])) for g, n in sets.items()}


def _normal_weeks(b: _Brief, plan: Plan) -> list[Week]:
    weeks = [w for w in plan.blocks[0].weeks if w.index >= max(b.first, 1)]
    return [w for w in weeks if not w.is_deload] or weeks


def _dropped_groups(b: _Brief, out: WrittenProgramme, plan: Plan) -> list[str]:
    """The major muscle groups, and balance work, a phase leaves with less than anyone keeps. The
    draft says what this person can be given: an injury, their equipment or a short week that
    keeps a group out of it doesn't count against the programme."""
    bad, seen = [], set()
    for week in _normal_weeks(b, plan):
        if (start := _phase(out, week.index).from_week) in seen:
            continue
        seen.add(start)
        bad += [f"from week {start}, {short}" for short in _short_groups(b, week)]
    return bad


def _short_groups(b: _Brief, week: Week) -> list[str]:
    bad, got = [], _group_work(b, week)
    for g, (sets, days) in _group_work(b, _normal_weeks(b, b.draft)[-1]).items():
        keep = (1, min(days, BALANCE_DAYS)) if g == BALANCE else (
            min(sets, KEPT_SETS), min(days, KEPT_DAYS))
        has = got.get(g, (0, 0))
        if has[0] < keep[0] or has[1] < keep[1]:
            bad.append(f"{g} gets {has[0]} sets on {has[1]} days a week: "
                       f"everyone keeps at least {keep[0]} on {keep[1]}")
    return bad


def _missed_needs(out: WrittenProgramme, amounts: dict[int, float]) -> list[str]:
    """The needs the last phase, built up as far as it fits (`amounts`), does not reach: the
    programme against its own targets."""
    last = max(out.phases, key=lambda p: p.from_week)
    work = [(w.day, e, _dose_in(e, 1.0, amounts.get(_weekday(w.day) or 0, 1.0)))
            for w in last.workouts for e in w.exercises]
    bad = []
    for n in out.needs:
        mine = [(day, e, dose) for day, e, dose in work if n.name in e.serves]
        if not mine and not (n.sets_a_week or n.minutes_a_week):
            continue  # how the programme should feel: nothing to count
        got = {"sets": sum(d.sets for _, _, d in mine if not d.minutes),
               "minutes": sum(d.minutes or 0 for _, _, d in mine),
               "days": len({day for day, _, _ in mine})}
        asked = {"sets": n.sets_a_week, "minutes": n.minutes_a_week, "days": n.days_a_week}
        short = [f"{got[k]} of {v} {k}" for k, v in asked.items()
                 if v and got[k] < v * NEED_REACHED]
        if short:
            bad.append(f'the need "{n.name}" gets {", ".join(short)} a week by the end, as far as time allows: give it '
                       "more, or set the amount that is right in their week")
    return bad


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
    if not starts or len(starts) > MAX_PHASES or min(starts) != b.first \
            or len(set(starts)) != len(starts) or max(starts) > last:
        return [(f"phases: 1 to {MAX_PHASES}, the first from week {b.first}, each from another week, "
                 f"none after week {last}")]
    names = [n.name for n in out.needs]
    if not names or len(set(names)) != len(names):
        bad.append("needs: at least one, each with its own name")
    for phase in out.phases:
        where = f"phase from week {phase.from_week}"
        days = [_weekday(w.day) for w in phase.workouts]
        if len(days) != len(b.schedule):
            bad.append(f"{where}: {len(days)} workouts, it needs {len(b.schedule)}")
        if len(set(days)) != len(days) or any(d not in b.allowed for d in days):
            bad.append(f"{where}: put each workout on its own day, out of "
                       + ", ".join(planner.WEEKDAYS[d] for d in b.allowed))
        for w in phase.workouts:
            bad += [f"{where}, {w.day}: {p}" for p in _workout_problems(b, w, names)]
    return list(dict.fromkeys(bad))[:12]


def _workout_problems(b: _Brief, w: WrittenWorkout, needs: list[str]) -> list[str]:
    bad: list[str] = []
    if not w.exercises:
        bad.append("no exercises")
    names = [e.exercise.strip().lower() for e in w.exercises]
    bad += [f"{n} is there twice" for n in dict.fromkeys(names) if names.count(n) > 1]
    bad += [f"{e.exercise} is a heavy barbell lift: do it on its own, not in a group"
            for e in w.exercises if e.group and (e.rep_low or HEAVY_REPS) < HEAVY_REPS
            and planner.heavy_barbell(_named(b, e.exercise))]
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
    before the first Monday take what the programme has on them; the days before a big day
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
        start = week.sessions[0].date.weekday()
        if ahead := [w for w in workouts if (_weekday(w.day) or 0) >= start]:
            workouts, full = ahead, True
            week.sessions = week.sessions[:len(ahead)]
    written: list[tuple[Session, WrittenWorkout]] = []
    for i, session in enumerate(week.sessions):
        slot = i
        if week.index > 0 and session.date.weekday() in b.schedule:
            slot = b.schedule.index(session.date.weekday())
        workout = workouts[slot]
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
