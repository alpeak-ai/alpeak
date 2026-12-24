"""The first week someone sees before signing in, and the one they keep.

Setup ends with a first week at a high level: the days, what each workout is for and its
exercises. The model picks those, in one short answer (a few seconds); the code gives them
their sets and minutes, so what is shown is a week that fits. The app keeps `Shown` on the
device and sends it back once they have an account: `kept` makes the programme from it with no
model, and the writer (app/coach/programme_writer.py) then writes the rest around that week.
"""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field

from app.coach import mobility, output_guard, planner, reply_language
from app.coach import programme_writer as pw
from app.coach.chat_traits import safe_text
from app.data.exercise_db import ExerciseCatalog
from app.llm.routing import ModelTier
from app.models import Exercise, Plan, UserModel
from app.models.plan import ShownWorkout
from app.models.profile import PlanningInputs
from app.models.usage import Feature
from app.rulebook import findings

logger = logging.getLogger("alpeak.first_week")

#: The answer is short, and nobody waits on a long one.
MAX_TOKENS = 1500
MAX_LINE = 240
#: What cardio and a hold get here, in minutes and seconds.
CARDIO_MINUTES, HOLD_SECONDS = 10, 30
WEEK = "the week"


class PickedWorkout(BaseModel):
    day: str = Field(description="weekday in English")
    builds: str = Field(description="its title: what this workout trains, 2 to 6 plain words")
    exercises: list[str] = Field(description="names exactly as in the list, in order")


class PickedWeek(BaseModel):
    idea: str = Field(description="to them: how this week starts them towards what they want, "
                      "one plain sentence of at most 25 words")
    workouts: list[PickedWorkout]


class FirstWeek(BaseModel):
    """What they see: `plan`'s first days hold these exercises."""

    idea: str
    #: What each workout builds, by the id of the workout in the plan (the first days don't
    #: always fall on the weekdays picked: someone starting midweek starts right away).
    builds: dict[str, str]
    workouts: list[ShownWorkout]


def pick(gateway, catalog: ExerciseCatalog, user: UserModel, draft: Plan, *,
         inputs: PlanningInputs | None = None, words: str = "") -> tuple[FirstWeek, Plan] | None:
    """The first week for this person, and the programme that starts with it. None when the
    answer can't be used: one try, nobody waits for a second."""
    b = pw._brief(catalog, user, draft, inputs, [])
    # A first week holds what they can do now: the harder steps come in the weeks after.
    b.names = {name: ex for name, ex in b.names.items() if b.constraints.verdict(ex).gap < 1}
    # The chat model: 2 s against 15 for the one that writes the programme, whose reasoning
    # often ran out of room before the answer (8 people, 2026-12-24).
    out, _ = gateway.complete_json(
        schema=PickedWeek, system=reply_language.add(_system(b)),
        feature=Feature.plan_generation, tier=ModelTier.cheap,
        messages=[{"role": "user", "content": f"{pw._person(b, [], words)}\n\n{pw._draft_text(b)}"}],
        max_tokens=MAX_TOKENS, retry_unusable=False)
    if out is None:
        return None
    picked = _sound(b, out)
    built = _built(b, {d: exs for d, (_, exs) in picked.items()})
    if built is None:
        return None
    plan, shown = built
    builds = {frozenset(w.exercises): _line(picked[w.weekday][0]) for w in shown}
    return FirstWeek(idea=_line(out.idea), workouts=shown, builds={
        s.id: said for s in plan.all_sessions()
        if (said := builds.get(frozenset(p.exercise_id for p in s.prescriptions)))}), plan


def kept(catalog: ExerciseCatalog, user: UserModel, draft: Plan, shown: list[ShownWorkout], *,
         inputs: PlanningInputs | None = None) -> Plan:
    """`draft` with the first week they saw, day for day; the draft itself when nothing in it
    can be given to them."""
    b = pw._brief(catalog, user, draft, inputs, [])
    can = {ex.id: ex for ex in b.names.values()}
    built = _built(b, {w.weekday: exs for w in shown if w.weekday in b.allowed
                       and (exs := [can[x] for x in w.exercises if x in can])})
    return built[0] if built else draft


def _system(b: pw._Brief) -> str:
    n = len(b.schedule)
    days = ", ".join(planner.WEEKDAYS[d].capitalize() for d in b.allowed)
    return (
        f"{findings.text()}\n\n"
        "You are one of the best coaches there is. Someone just told you what they want from "
        "training. Pick the first week of their programme: which exercises on which day. Sets, "
        "reps and weights come later.\n"
        "- What they said they want decides the exercises; their body, level, equipment and life "
        "decide which version. Someone with another goal should get a visibly different week.\n"
        "- Only what they can do today: when what they want is an exercise they can't do yet, "
        "the week holds the easier ones that lead to it.\n"
        "- Everything they told you shows in it, or has a good reason not to. Build only on "
        "what they told you.\n"
        "- What matters most comes first in a workout and more than once in the week; every "
        "major muscle group gets something. Prefer well-known, stable exercises.\n"
        f"- {n} workout{'s' if n > 1 else ''}, on different days out of: {days}.\n"
        "- As many exercises as the draft has in a workout, or one fewer: that is what fits "
        "their time.\n"
        + ("- Balance work belongs in every workout at their age.\n" if pw._balance_matters(b)
           else "")
        + "- Words to them: plain and warm, no jargon, no promises, no guesses about their body "
        "or health.\n\n"
        "The exercises this person can do, by what they mainly train, the best known first:\n"
        + pw._choices_text(b))


def _sound(b: pw._Brief, out: PickedWeek) -> dict[int, tuple[str, list[Exercise]]]:
    """The answer by weekday, without what they can't be given."""
    week: dict[int, tuple[str, list[Exercise]]] = {}
    for w in out.workouts:
        day = pw._weekday(w.day)
        named = [ex for name in w.exercises if (ex := pw._named(b, name))]
        exs = list({ex.id: ex for ex in named}.values())
        if day in b.allowed and day not in week and exs and len(week) < len(b.schedule):
            week[day] = (w.builds, exs)
    return week


def _built(b: pw._Brief, week: dict[int, list[Exercise]]) -> tuple[Plan, list[ShownWorkout]] | None:
    """The programme with these workouts every week, and the exercises that fit in it."""
    if not week:
        return None
    out = pw.WrittenProgramme(
        needs=[pw.Need(name=WEEK, because=WEEK, days_a_week=len(week))], idea="",
        phases=[pw.WrittenPhase(from_week=1, purpose="", workouts=[
            pw.WrittenWorkout(day=planner.WEEKDAYS[d], exercises=[_dosed(b, ex) for ex in exs])
            for d, exs in sorted(week.items())])])
    out = pw.settled(b, out)
    plan, problems = pw.build(b, out)
    if plan is None or problems:
        logger.warning("first week not used: %s", "; ".join(problems))
        return None
    return plan, [ShownWorkout(weekday=pw._weekday(w.day) or 0,
                               exercises=[ex.id for e in w.exercises if (ex := pw._named(b, e.exercise))])
                  for w in out.phases[0].workouts]


def _dosed(b: pw._Brief, ex: Exercise) -> pw.WrittenExercise:
    """The exercise with the usual sets and reps for their goal: the writer sets its own."""
    params = planner.params_for(b.goal, b.window)
    e = pw.WrittenExercise(exercise=ex.name, serves=[WEEK], why="", sets=params.sets)
    if ex.category == "cardio":
        e.sets, e.minutes = 1, CARDIO_MINUTES
    elif ex.id in mobility.stretch_ids():
        p = mobility.finish_prescription(ex)
        e.sets, e.seconds = p.sets, p.work_seconds
    elif ex.force == "static":
        e.seconds = HOLD_SECONDS
    else:
        alone = ex.mechanic == "isolation"
        e.rep_low = (params.isolation_rep_low if alone else None) or params.rep_low
        e.rep_high = (params.isolation_rep_high if alone else None) or params.rep_high
    return e


def _line(text: str) -> str:
    return output_guard.clean(safe_text(text, MAX_LINE))
