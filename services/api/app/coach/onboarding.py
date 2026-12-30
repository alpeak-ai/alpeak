"""Onboarding: one question per message, tap answers applied without a model (DESIGN.md §7).

The order of the questions, their wording and their tap answers live here, in code, not in
the model's reply: each coach message asks exactly one thing, and its chips answer that
question only. A tap is a structured answer (step key + value(s)) that `apply_answer`
validates and applies deterministically, with a short fixed acknowledgement, so tapping
through onboarding needs no model call (and works with no model key). A typed message
still goes to the model (orchestrator intake), which may fill several answers at once;
the app then asks the next missing step itself.

Steps the athlete already answered are skipped. Connected data (Garmin) never answers a
step silently: once an import with strength history has finished, the steps it can measure
(experience, days a week, which days, workout length, equipment) collapse into ONE confirm
message ("From your Garmin history: about 3 workouts a week, … Right?") with "Looks right"
/ "Change something", handled here with no model. "Looks right" records them as declared;
"Change something" re-asks only the items the athlete picks. Goal and injuries are always
asked. History that lands after a step was answered only adds what the questions didn't
cover; a real conflict (said 5 days, the data shows 2) becomes one question. Injuries count
as answered only by an explicit answer (the "Nothing to note" tap, or injuries the athlete
described), never by keywords.

When every step is answered the coach sends a recap card (`Recap`): each item reopens its
question, and "Build my plan" is a card action. Everything stays editable later in Profile.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from app import clock, i18n
from app.coach import (
    daily_routine,
    goal_copy,
    planner,
    routine_programme,
    routine_service,
    start_day,
)
from app.coach.profile import ProfileService
from app.data.repository import Repository
from app.models import ExperienceLevel, ProfileTrait, TraitSource, TraitStatus, UserModel
from app.models.body import ActivityLevel, LifeStage, parse_measurements
from app.models.goal import GOAL_TEXT, GoalKind
from app.models.plan import ShownWorkout
from app.models.profile import WEEKDAYS, PlanningInputs, concrete_steerable_value
from app.models.routine import Limit
from app.models.structured_profile import (
    BODY_MASS_KEY,
    EQUIPMENT_PRESET_KEY,
    EQUIPMENT_PRESETS,
    preset_for,
)
from app.models.user import AGE_BANDS, MIN_AGE

TRAINING_DAYS_KEY = "primary_training_days"


# ---------------------------------------------------------------------------- wire shapes


class Choice(BaseModel):
    """One tap answer. `keyboard`: the client opens the keyboard instead of sending
    (the answer is typed), with `prompt` as the box's hint so the tap visibly does
    something. `opens`: the client opens that input instead ("equipment": the Equipment
    screen in Profile; "body": height and weight fields under the question, sent back as
    this step's answer, e.g. "170 cm, 80 kg"). `hint`: what it means, in a line under it."""

    value: str
    label: str
    hint: str | None = None
    keyboard: bool = False
    prompt: str | None = None
    opens: str | None = None


class Question(BaseModel):
    """The question the coach is asking now. `multi`: toggles plus a Done button, with
    `preselected` on; otherwise one tap answers it."""

    step: str
    text: str
    choices: list[Choice]
    multi: bool = False
    preselected: list[str] = Field(default_factory=list)
    done_label: str = i18n.N_("Done")  # shown with _()
    number: int = 1  # this question's place in the onboarding (1-based)
    total: int = 1


class RecapItem(BaseModel):
    """One line of the recap card; tapping it asks `step` again."""

    step: str
    label: str
    value: str


class Recap(BaseModel):
    title: str = "Your plan"  # the card's title, set in the reader's language by `recap`
    items: list[RecapItem]
    plan: str
    why: str
    note: str = "You can change any of this later."
    build_label: str = "Build my plan"


class State(BaseModel):
    """Where onboarding stands: the question to ask, or the recap card when everything is
    answered (both None once a plan exists). `answered` of `total` questions are answered
    (Today's "Finish setting up"); `welcome`: show the first-open welcome screen."""

    question: Question | None = None
    recap: Recap | None = None
    answered: int = 0
    total: int = Field(default_factory=lambda: len(STEPS))
    welcome: bool = False
    # Show the first-run tour of the tabs: a plan exists and the athlete hasn't been shown
    # around yet.
    tour: bool = False
    # Every setup question on one card (with what is answered so far), until a plan exists.
    form: list[Question] = Field(default_factory=list)


class Answer(BaseModel):
    """A structured onboarding input from the client (POST /chat `onboarding`).

    * `answer`: a tap on `step`'s choice(s) — `values` are choice values.
    * `ask`: ask `step` again (a recap item was tapped).
    * `build`: the recap card's "Build my plan".
    * `form`: the setup card's answers at once (`answers`: step -> choice values; the
      kit step is `kit`, with `dumbbell_max_kg` when they gave their dumbbells' weight).

    The plan is built as soon as every answer is in, with no recap to confirm. `hold`:
    their own words follow as a message, so the build waits for it (the coach reads
    them first, then builds).
    """

    kind: str = "answer"  # answer | ask | build | form
    step: str | None = None
    values: list[str] = Field(default_factory=list)
    answers: dict[str, list[str]] = Field(default_factory=dict)
    dumbbell_max_kg: float | None = None
    hold: bool = False
    # With `form`: the first week they saw before signing in, which the programme keeps.
    first_week: list[ShownWorkout] = Field(default_factory=list, max_length=7)


# ---------------------------------------------------------------------------- the steps


@dataclass(frozen=True)
class Step:
    key: str
    text: str
    choices: tuple[Choice, ...]
    multi: bool = False
    # value -> acknowledgement line said before the next question.
    acks: dict[str, str] = field(default_factory=dict)


GOALS: dict[str, tuple[str, str]] = {
    # choice value -> (stored goal text the planner reads, label). The texts are the goal
    # kinds' own (app/models/goal.py), so each reads back as its kind.
    "build_muscle": (GOAL_TEXT[GoalKind.muscle], i18n.N_("Build muscle")),
    "get_stronger": (GOAL_TEXT[GoalKind.strength], i18n.N_("Get stronger")),
    "lose_fat": (GOAL_TEXT[GoalKind.fat_loss], i18n.N_("Lose weight")),
    # One goal for getting fitter, feeling healthier and getting back in shape: they gave the
    # same programme (product decision, 2026-12-25). From 60 it is explained as `health`.
    "get_fitter": (GOAL_TEXT[GoalKind.fitness], i18n.N_("Get fit and healthy")),
    # A programme of its own (app/coach/routine_programme.py), offered with its switch on.
    "mobility": (routine_programme.GOAL, i18n.N_("Improve mobility")),
    # Heard from their own words; offered only to someone who said it.
    "after_baby": (GOAL_TEXT[GoalKind.after_birth], i18n.N_("Get back in shape after a baby")),
}
#: What each goal means, in the line under it.
GOAL_HINTS: dict[str, str] = {
    "build_muscle": i18n.N_("Bigger, more defined muscles"),
    "get_stronger": i18n.N_("Use heavier and heavier weights"),
    "lose_fat": i18n.N_("Strength and cardio to slim down"),
    "get_fitter": i18n.N_("A bit of everything, for more energy"),
    "mobility": i18n.N_("Short, gentle workouts for stiff or sore spots"),
}
#: Offered to the people they fit (`form`), not to everyone.
_NOT_FOR_ALL = ("mobility", "after_baby")
#: Goals offered before that are now `get_fitter`: an answer still on its way from an older
#: app, and the goal text of a profile set up with one.
_NOW_GET_FITTER = ("feel_healthier", "get_back")


def _goal_value(text: str) -> str | None:
    """The choice whose goal reads `text`, or None for a goal of their own."""
    if text == GOAL_TEXT[GoalKind.health]:
        return "get_fitter"
    return next((v for v, (t, _) in GOALS.items() if t == text), None)


def _goal_tile(value: str) -> Choice:
    return Choice(value=value, label=GOALS[value][1], hint=GOAL_HINTS.get(value))

ACTIVITY: dict[str, tuple[ActivityLevel, str]] = {
    # choice value -> (stored level, label)
    "inactive": (ActivityLevel.inactive, i18n.N_("Mostly sitting")),
    "light": (ActivityLevel.light, i18n.N_("Some walking")),
    "active": (ActivityLevel.active, i18n.N_("Active most days")),
}
ACTIVITY_LABEL: dict[ActivityLevel, str] = {level: label for level, label in ACTIVITY.values()}

EXPERIENCE: dict[str, tuple[ExperienceLevel, str]] = {
    "new": (ExperienceLevel.beginner, i18n.N_("Not yet")),
    "some": (ExperienceLevel.beginner, i18n.N_("Some, under a year")),
    "few_years": (ExperienceLevel.intermediate, i18n.N_("A few years")),
    # Without it, someone with ten years of training could only say "A few years" and was
    # planned as an intermediate (2026-11-27).
    "many_years": (ExperienceLevel.advanced, i18n.N_("Many years")),
    "returning": (ExperienceLevel.returning, i18n.N_("Coming back after a break")),
}

# The recap's words for a level: "Not yet" and "Some, under a year" both read as
# beginner, so the card says what is true of both (coach eval onboarding_home, 2026-11-27).
EXPERIENCE_LABEL: dict[ExperienceLevel, str] = {
    ExperienceLevel.beginner: i18n.N_("Under a year"),
    ExperienceLevel.intermediate: i18n.N_("A few years"),
    ExperienceLevel.returning: i18n.N_("Coming back after a break"),
    ExperienceLevel.advanced: i18n.N_("Many years"),
}

# …unless the answer itself is known: someone who said "Not yet" isn't told "Under a
# year" (coach eval plan_fit_build_muscle_30, 2026-12-03).
EXPERIENCE_RECAP: dict[str, str] = {
    "new": i18n.N_("New to strength training"),
    "some": i18n.N_("Under a year"),
}

MINUTES: dict[str, int] = {"20": 20, "30": 30, "45": 45, "60": 60, "75": 75}

SEX: dict[str, tuple[str | None, str]] = {
    # choice value -> (stored sex, label)
    "male": ("male", i18n.N_("Male")),
    "female": ("female", i18n.N_("Female")),
    "unsaid": (None, i18n.N_("Prefer not to say")),
}

EQUIPMENT: dict[str, tuple[str, str]] = {
    # choice value -> (gym preset, label)
    "full_gym": ("full_gym", i18n.N_("Full gym")),
    "dumbbells": ("dumbbells_only", i18n.N_("Home with dumbbells")),
    "barbell": ("home_gym", i18n.N_("Home with a barbell")),
    # Bands are where many people start at home (beyond lifting, 2026-11-28).
    "bands": ("bands_home", i18n.N_("Home with resistance bands")),
    "none": ("bodyweight_only", i18n.N_("No equipment")),
}
PRESET_LABEL: dict[str, str] = {
    **{preset: label for preset, label in EQUIPMENT.values()},
    "travel": i18n.N_("Travel kit"),
}

_SHORT_DAY = {d: d[:3] for d in WEEKDAYS}


def _short_day(day: str) -> str:
    """"Mon" for "Monday", in the reader's language."""
    return i18n.pgettext("weekday short", _SHORT_DAY.get(day, day[:3]))


def _localized(q: Question) -> Question:
    """`q` as the reader reads it: its words and its choices' labels and hints in their
    language (the values stay as they are: they are what code reads)."""
    def choice(c: Choice) -> Choice:
        label = (_short_day(c.value.capitalize()) if q.step == "training_days" and c.value != "any"
                 else i18n._(c.label))
        return c.model_copy(update={"label": label, "hint": i18n._(c.hint) if c.hint else c.hint,
                                    "prompt": i18n._(c.prompt) if c.prompt else c.prompt})
    return q.model_copy(update={"text": i18n._(q.text), "choices": [choice(c) for c in q.choices],
                                "done_label": i18n._(q.done_label)})

STEPS: tuple[Step, ...] = (
    Step(
        "goal",
        i18n.N_("What do you want from training right now?"),
        (
            *(_goal_tile(v) for v in GOALS if v not in _NOT_FOR_ALL),
            Choice(value="other", label=i18n.N_("Something else"),
                   hint=i18n.N_("Tell us in your own words"), keyboard=True,
                   prompt=i18n.N_("Tell me what you want from training")),
        ),
        acks={
            "build_muscle": i18n.N_("Building muscle, got it."),
            "get_stronger": i18n.N_("Getting stronger, got it."),
            "lose_fat": i18n.N_("Losing weight, got it."),
            "get_fitter": i18n.N_("Getting fit and healthy, got it."),
            "after_baby": i18n.N_("Congratulations! We'll start gently and build from there."),
            "mobility": i18n.N_("Improving mobility, got it."),
        },
    ),
    Step(
        "experience",
        # Neutral for every goal: "How much lifting have you done?" put off people who came
        # to lose fat or get fitter, who mostly don't think of themselves as lifters
        # (product decision, 2026-11-27; coach eval onboarding_goal_lose_fat).
        i18n.N_("Have you done any strength training before?"),
        tuple(Choice(value=v, label=label) for v, (_, label) in EXPERIENCE.items()),
        acks={
            "new": i18n.N_("No problem, we'll start with the basics."),
            "some": i18n.N_("Good, you have a base to build on."),
            "few_years": i18n.N_("Nice, you know your way around."),
            "many_years": i18n.N_("Great, we'll make it worth your while."),
            "returning": i18n.N_("Welcome back. We'll ease you in."),
        },
    ),
    Step(
        "activity",
        # Where they start from, beyond lifting: someone who sits most of the day starts
        # lower than someone who walks or plays sport (product decision, 2026-11-28).
        i18n.N_("Outside of workouts, how active are you most weeks?"),
        tuple(Choice(value=v, label=label) for v, (_, label) in ACTIVITY.items()),
        acks={
            "inactive": i18n.N_("Thanks, we'll start easy and build up."),
            "light": i18n.N_("Good, that's a base to build on."),
            "active": i18n.N_("Great, you already move a lot."),
        },
    ),
    Step(
        "age",
        # Asked because it changes the plan (rule book age.*): the first weeks' pace and,
        # from 60, joint-friendly picks and balance work.
        i18n.N_("To pace your first weeks, how old are you?"),
        tuple(Choice(value=k, label=label) for k, (label, _, _) in AGE_BANDS.items()),
    ),
    Step(
        "sex",
        i18n.N_("Which sex should I plan for?"),
        tuple(Choice(value=v, label=label) for v, (_, label) in SEX.items()),
    ),
    Step(
        "body",
        # Optional (product decision, 2026-11-28): asked because it changes where the plan starts,
        # with a plain reason and a skip.
        i18n.N_("Your height and weight help me pick a good starting point. It's optional: "
                "want to add them?"),
        (
            # Fields under the question, not the keyboard: a tap that only focused the
            # message box looked dead (seen in prod, 2026-11-29).
            Choice(value="add", label=i18n.N_("Add them"), opens="body"),
            Choice(value="skip", label=i18n.N_("Skip")),
        ),
        acks={"skip": i18n.N_("No problem.")},
    ),
    Step(
        "days_per_week",
        i18n.N_("How many days a week can you train?"),
        tuple(Choice(value=str(n), label=str(n)) for n in (2, 3, 4, 5)),
    ),
    Step(
        "training_days",
        i18n.N_("Which days suit you best?"),
        (
            *(Choice(value=d.lower(), label=_SHORT_DAY[d]) for d in WEEKDAYS),
            Choice(value="any", label=i18n.N_("Any days")),
        ),
        multi=True,
    ),
    Step(
        "session_minutes",
        i18n.N_("How long can a workout be?"),
        tuple(Choice(value=v, label=f"{v}+ min" if v == "75" else f"{v} min") for v in MINUTES),
    ),
    Step(
        "equipment",
        i18n.N_("Where do you train?"),
        (
            *(Choice(value=v, label=label) for v, (_, label) in EQUIPMENT.items()),
            Choice(value="pick", label=i18n.N_("Let me pick"), opens="equipment"),
        ),
        acks={
            "full_gym": i18n.N_("Full gym, noted."),
            "dumbbells": i18n.N_("Dumbbells at home, noted."),
            "barbell": i18n.N_("A barbell at home, noted."),
            "bands": i18n.N_("Resistance bands at home, noted."),
            "none": i18n.N_("No equipment, no problem."),
        },
    ),
    Step(
        "injuries",
        i18n.N_("Anything that hurts or that I should work around?"),
        (
            Choice(value="none", label=i18n.N_("Nothing to note")),
            Choice(value="explain", label=i18n.N_("Yes, let me explain"), keyboard=True,
                   prompt=i18n.N_("What hurts, or what should I work around?")),
        ),
        acks={"none": i18n.N_("Good to hear.")},
    ),
)
STEP_KEYS: tuple[str, ...] = tuple(s.key for s in STEPS)
# Asked in turn while tapping through, but never held back the recap: someone who typed
# everything else in one message gets the recap ("Not said", tap to add). Height and weight
# are optional (product decision, 2026-11-28), and day-to-day activity only refines the start.
SOFT_STEPS: frozenset[str] = frozenset({"activity", "body"})
_BY_KEY = {s.key: s for s in STEPS}

# The setup card's "What can you train with?": kinds, several at once (first outside
# tester, 2026-11-29: "Home with resistance bands" was all they could say, and their 3 kg
# dumbbells were lost). value -> (equipment kinds, label).
KIT: dict[str, tuple[tuple[str, ...], str]] = {
    "full_gym": (EQUIPMENT_PRESETS["full_gym"], i18n.N_("A full gym")),
    "dumbbells": (("dumbbell",), i18n.N_("Dumbbells")),
    "bands": (("bands",), i18n.N_("Resistance bands")),
    "bench": (("bench",), i18n.N_("A bench")),
    "pull_up_bar": (("pull-up bar",), i18n.N_("A pull-up bar")),
    "kettlebells": (("kettlebell",), i18n.N_("Kettlebells")),
    "barbell": (("barbell",), i18n.N_("A barbell")),
    "machines": (("machine", "cable"), i18n.N_("Machines")),
    "none": ((), i18n.N_("Nothing yet")),
}
# Where it hurts, tapped in the setup flow (stored as the athlete's injuries, in their words).
INJURY_AREAS: tuple[str, ...] = (
    "neck", "shoulder", "elbow", "wrist", "upper back", "lower back", "hip", "knee", "ankle",
)

KIT_STEP = Step(
    "kit", i18n.N_("What can you train with? Pick everything you have."),
    tuple(Choice(value=v, label=label) for v, (_, label) in KIT.items()),
    multi=True,
)


# The setup card's "How should the week be split?", shown only from 4 days a week
# (split.push_pull_legs.v1): up to 3 days every workout is whole body. Not one of STEPS:
# the chat never asks it, and leaving it is the coach's pick.
SPLIT: dict[str, str] = {
    "auto": i18n.N_("Coach's choice"),
    "upper_lower": i18n.N_("Upper body, lower body"),
    "ppl": i18n.N_("Push, pull, legs"),
}
SPLIT_STEP = Step(
    "split", i18n.N_("How should your week be split?"),
    tuple(Choice(value=v, label=label) for v, label in SPLIT.items()),
)


# The mobility programme's own questions (app/coach/routine_programme.py), asked in place of
# `session_minutes` and next to `injuries`. What to plan around is asked from 60 only:
# younger people for whom it matters say so in their own words (daily_routine.told).
ROUTINE_MINUTES_STEP = Step(
    "routine_minutes", i18n.N_("How long can each one be?"),
    tuple(Choice(value=str(n), label=f"{n} min") for n in routine_programme.MINUTES),
)
ROUTINE_LIMITS_STEP = Step(
    "routine_limits", i18n.N_("Is any of this true for you?"),
    (
        Choice(value=Limit.no_floor.value, label=i18n.N_("Getting down to the floor is hard")),
        Choice(value=Limit.balance.value, label=i18n.N_("I lose my balance easily")),
        Choice(value=Limit.bones.value, label=i18n.N_("I have osteoporosis or weak bones")),
    ),
    multi=True,
)
#: What the mobility programme doesn't need to know.
_NOT_FOR_MOBILITY = ("experience", "activity", "sex", "body", "equipment")


def step(key: str) -> Step | None:
    return _BY_KEY.get(key)


# ---------------------------------------------------------------------------- what is known


def prepare(repo: Repository, user: UserModel) -> PlanningInputs:
    """The profile's planning inputs, with what the athlete *declared* elsewhere (You)
    copied onto the user's empty intake slots, so a step they already answered is skipped
    and the planner reads the same numbers. What connected data measured answers nothing
    by itself: once an import has built it, it is offered in one confirm message
    (`_offer_history`). Mutates `user`; the caller saves it."""
    inputs = known_inputs(repo, user.user_id)
    declared = _declared_inputs(repo, user.user_id)
    if user.days_per_week is None and declared.days_per_week:
        user.days_per_week = int(declared.days_per_week)
    if user.session_minutes is None and declared.session_minutes:
        user.session_minutes = int(declared.session_minutes)
    if user.experience_level is None and declared.experience_band:
        try:
            user.experience_level = ExperienceLevel(str(declared.experience_band).lower())
        except ValueError:
            pass
    if declared.training_days:
        _mark(user, "training_days")
    for t in repo.list_traits(user.user_id):
        # Age and sex declared in Profile answer their questions too.
        if t.source != TraitSource.declared or t.status in (TraitStatus.rejected,
                                                            TraitStatus.superseded):
            continue
        # An age range the athlete picked stays a range: a number read into the profile
        # from that same answer (the midpoint of "30 to 44") is not their age (coach eval
        # onboarding_home, 2026-11-27: the recap said "Age: 37").
        if t.key == "age" and user.age is None and user.age_band is None \
                and isinstance(t.value, int | float) \
                and not isinstance(t.value, bool) and MIN_AGE <= t.value <= 100:
            user.age = int(t.value)
        elif t.key == "sex" and user.sex is None and str(t.value).lower() in ("male", "female"):
            user.sex = str(t.value).lower()
    if user.onboarding_history is None:
        _offer_history(repo, user)
    return inputs


def _declared_inputs(repo: Repository, user_id: str) -> PlanningInputs:
    traits = [
        t for t in repo.list_traits(user_id)
        if t.source == TraitSource.declared and not t.metadata.get("from_conversation")
        and t.status not in (TraitStatus.rejected, TraitStatus.superseded)
    ]
    return ProfileService(repo)._build_planning_inputs(traits, {})


# Facts the chat analyzer read from a message are guesses, whatever source it gave them
# ("what's a good split for a beginner?" came back as a declared beginner, live
# 2026-11-27): they never answer an onboarding question.
_GUESSED = frozenset({TraitSource.inferred_chat})


def known_inputs(repo: Repository, user_id: str) -> PlanningInputs:
    """Planning inputs from what the athlete declared and what their connected data
    measured — not from what the chat analyzer guessed."""
    traits = [
        t for t in repo.list_traits(user_id)
        if t.source not in _GUESSED and not t.metadata.get("from_conversation")
        and t.status not in (TraitStatus.rejected, TraitStatus.superseded)
    ]
    return ProfileService(repo)._build_planning_inputs(traits, {})


def known(user: UserModel, inputs: PlanningInputs) -> set[str]:
    """The steps already answered (by the athlete, or by their connected data)."""
    have = {
        "goal": bool(user.goals) or GOAL_IN_WORDS in user.onboarding_answered,
        "experience": user.experience_level is not None,
        "activity": user.activity_level is not None,
        "age": user.age_group() is not None,
        # "Prefer not to say" is an answer too.
        "sex": user.sex is not None or "sex" in user.onboarding_answered,
        # Either number, or "Skip".
        "body": (user.body_mass_kg is not None or user.height_cm is not None
                 or "body" in user.onboarding_answered),
        "days_per_week": user.days_per_week is not None,
        # Declared days (here or in Profile) or "Any days"; days read from the data are offered
        # in the history confirm instead.
        "training_days": "training_days" in user.onboarding_answered,
        "session_minutes": user.session_minutes is not None,
        "equipment": bool(user.equipment),
        # Only an explicit answer: the "Nothing to note" tap or injuries they described.
        "injuries": user.constraints_asked or INJURIES_IN_WORDS in user.onboarding_answered,
    }
    if routine_programme.chosen(user):
        have.update(dict.fromkeys(_NOT_FOR_MOBILITY, True))
    return {k for k, v in have.items() if v}


def current_step(user: UserModel, inputs: PlanningInputs) -> Step | None:
    """The question to ask now: the one reopened from the recap card, else the first step
    not answered yet. None when everything is answered (time for the recap)."""
    if user.onboarding_asking in _BY_KEY:
        return _BY_KEY[user.onboarding_asking]
    done = known(user, inputs)
    if "goal" in done:  # the goal is always asked first; the data can't know it
        h = _history_step(user, done)
        if h is not None:
            return h
    key = first_missing(done)
    return _BY_KEY[key] if key else None


def first_missing(done: set[str]) -> str | None:
    """The first step not in `done` (the soft steps only until the core ones are in)."""
    core_done = all(s.key in done for s in STEPS if s.key not in SOFT_STEPS)
    return next((s.key for s in STEPS if s.key not in done
                 and not (core_done and s.key in SOFT_STEPS)), None)


#: Setup answers given in their own words instead of a tap (the setup flow's "Something
#: else" goal, or what to work around told only in words): the words come next as a
#: message the coach reads, so the step counts as answered meanwhile. Kept in
#: `onboarding_answered` under these names.
GOAL_IN_WORDS = "goal_in_words"
INJURIES_IN_WORDS = "injuries_in_words"


def provisional_goal(user: UserModel) -> str | None:
    """The goal to plan for: theirs, or, with a goal of their own the coach hasn't read
    (no model yet, or nothing it could match), all-round fitness, the programme the setup
    showed them."""
    if user.goals:
        return user.goals[0]
    if GOAL_IN_WORDS in user.onboarding_answered:
        return GOALS["get_fitter"][0]
    return None


def settle_goal(user: UserModel) -> None:
    """Before building: a goal told in words and still unread becomes all-round fitness."""
    if not user.goals and (g := provisional_goal(user)):
        user.goals = [g]


def ready_to_plan(user: UserModel) -> bool:
    """`UserModel.intake_complete`, with a goal told in their own words counted as one."""
    return user.intake_complete() or (
        not user.goals and provisional_goal(user) is not None
        and bool(user.experience_level and user.days_per_week and user.equipment))


def complete(user: UserModel, inputs: PlanningInputs) -> bool:
    return current_step(user, inputs) is None and ready_to_plan(user)


def question(s: Step, user: UserModel, inputs: PlanningInputs) -> Question:
    preselected: list[str] = []
    if s.key == "training_days":
        # The days they train on when those add up to the days a week (a new count
        # after a conflict no longer does); else a sensible spread for that number.
        n = user.days_per_week or 3
        chosen = [d for d in inputs.training_days or [] if d in WEEKDAYS]
        days = (chosen if len(chosen) == n
                # Fewer picked than the days a week: theirs, then the spread's others.
                else chosen + [d for d in (WEEKDAYS[i] for i in planner.default_weekdays(n))
                               if d not in chosen][:n - len(chosen)] if len(chosen) < n
                else [WEEKDAYS[i] for i in planner.default_weekdays(n)])
        preselected = [d.lower() for d in days if d in WEEKDAYS]
    number = (STEP_KEYS.index(s.key) + 1 if s.key in _BY_KEY
              else min(len(known(user, inputs)) + 1, len(STEPS)))
    return _localized(Question(
        step=s.key, text=s.text, choices=list(s.choices), multi=s.multi,
        preselected=preselected, number=number, total=len(STEPS),
    ))


def state(repo: Repository, user: UserModel, *, welcome: bool = False) -> State:
    """Where onboarding stands for `user` (no writes besides the in-memory `prepare`)."""
    inputs = prepare(repo, user)
    s = current_step(user, inputs)
    answered = len(known(user, inputs))
    card = form(user, inputs, mobility=routine_service.offered(repo, user.user_id))
    if s is not None:
        return State(question=question(s, user, inputs), answered=answered, welcome=welcome,
                     form=card)
    if ready_to_plan(user):
        return State(recap=recap(user, inputs, repo), answered=answered, welcome=welcome,
                     form=card)
    return State(answered=answered, welcome=welcome, form=card)


def shows_welcome(repo: Repository, user: UserModel, conversation_id: str) -> bool:
    """The first-open welcome: no plan, nothing answered or said yet, and the athlete
    hasn't picked Connect or Skip (remembered on the user, so not per device)."""
    return (
        user.welcome_choice is None
        and not user.goals and not user.onboarding_answered
        and not repo.list_plans(user.user_id)
        and not repo.get_messages(conversation_id)
    )


# ---------------------------------------------------------------------------- recap card


def _days_text(user: UserModel, inputs: PlanningInputs) -> str:
    n = user.days_per_week or 3
    if inputs.training_days:
        return i18n._("{n} a week ({days})", n=n,
                      days=_join([_short_day(d) for d in inputs.training_days if d in WEEKDAYS]))
    return i18n._("{n} a week, any days", n=n)


_KIT_WORDS_RECAP = {"dumbbell": i18n.N_("dumbbells"), "bands": i18n.N_("bands"),
                    "bench": i18n.N_("a bench"), "pull-up bar": i18n.N_("a pull-up bar"),
                    "kettlebell": i18n.N_("kettlebells"), "barbell": i18n.N_("a barbell"),
                    "machine": i18n.N_("machines"), "cable": i18n.N_("cables")}


def equipment_label(repo: Repository, user: UserModel) -> str:
    """What they train with, in plain words ("Bands and dumbbells up to 3 kg", "Full
    gym", "Body weight only"): the kit itself, not the place it was tapped as."""
    # Everything a full gym has (and maybe more) reads as one, whatever preset was saved.
    if set(EQUIPMENT_PRESETS["full_gym"]) <= set(user.equipment) | {"body only"}:
        extra = [i18n._(_KIT_WORDS_RECAP[k]) for k in user.equipment
                 if k in ("bands", "bench", "pull-up bar")]
        return (i18n._("Full gym, plus {extra}", extra=_join(extra)) if extra
                else i18n._("Full gym"))
    words = [i18n._("dumbbells up to {kg} kg", kg=float(user.dumbbell_max_kg))
             if k == "dumbbell" and user.dumbbell_max_kg else i18n._(_KIT_WORDS_RECAP[k])
             for k in user.equipment if k in _KIT_WORDS_RECAP]
    text = _join(words)
    return text[:1].upper() + text[1:] if words else i18n._("Body weight only")


def _preset_label(preset: str | None) -> str:
    label = PRESET_LABEL.get(preset or "")
    return i18n._(label) if label else i18n._("Your equipment")


def age_label(user: UserModel) -> str:
    if user.age is not None:
        return str(user.age)
    band = user.age_group()
    return i18n._(AGE_BANDS[band][0]) if band else i18n._("Not said")


def body_label(user: UserModel) -> str:
    parts = [f"{user.height_cm:g} cm" if user.height_cm else "",
             f"{user.body_mass_kg:g} kg" if user.body_mass_kg else ""]
    return ", ".join(p for p in parts if p) or i18n._("Not said")


def goal_label(user: UserModel) -> str:
    goal = (user.goals[0] if user.goals else "").replace("_", " ").strip()
    picked = _goal_value(goal)
    return i18n._(GOALS[picked][1]) if picked else goal[:1].upper() + goal[1:]


def _mobility_recap(user: UserModel, inputs: PlanningInputs) -> Recap:
    from app.coach import plan_length

    minutes, areas = user.session_minutes or routine_programme.MINUTES[0], _join(user.injuries)
    return Recap(
        title=i18n._("Your plan"),
        items=[
            RecapItem(step="goal", label=i18n._("Goal"), value=goal_label(user)),
            RecapItem(step="age", label=i18n._("Age"), value=age_label(user)),
            RecapItem(step="days_per_week", label=i18n._("Days"), value=_days_text(user, inputs)),
            RecapItem(step="session_minutes", label=i18n._("Workout length"),
                      value=i18n._("{n} min", n=minutes)),
            RecapItem(step="injuries", label=i18n._("Stiff or sore"),
                      value=areas[:1].upper() + areas[1:] if areas else i18n._("All over")),
        ],
        plan=i18n._("{weeks} weeks, {minutes} minutes at a time",
                    weeks=plan_length.default(user).weeks, minutes=minutes),
        why=daily_routine.RULE.text(),
        note=i18n._("You can change any of this later."),
        build_label=i18n._("Build my plan"),
    )


def recap(user: UserModel, inputs: PlanningInputs, repo: Repository | None = None) -> Recap:

    from app.coach import plan_length
    from app.coach.session_edit import day_label

    if routine_programme.chosen(user):
        return _mobility_recap(user, inputs)
    goal = provisional_goal(user)
    if not user.goals and goal:
        # Planned like the build will plan it (`settle_goal`), on a copy.
        user = user.model_copy(update={"goals": [goal]})
    weeks = planner.plan_weeks(plan_length.default(user), user, inputs)
    days = user.days_per_week or 3
    split = planner.splits_upper_lower(days)
    ppl = planner.wants_ppl(days, user.split_choice)
    plan = (i18n._("{weeks} weeks, push, pull and legs workouts, the last week lighter",
                   weeks=weeks) if ppl
            else i18n._("{weeks} weeks, upper-body and lower-body workouts, the last week lighter",
                        weeks=weeks) if split
            else i18n._("{weeks} weeks, whole-body workouts, the last week lighter", weeks=weeks))
    lead = (i18n._("Push, pull and legs days on your {days} days mean", days=days) if ppl
            else i18n._("Upper-body and lower-body days on your {days} days mean", days=days)
            if split else i18n._("Whole-body workouts on your {days} days mean", days=days))
    # Push, pull and legs on 4 days: legs twice a week, the rest once. Said plainly, with
    # what would train everything twice (split.push_pull_legs.v1).
    once = (i18n._("Push, pull and legs on 4 days trains your legs twice a week and the rest "
                   "once. Upper-body and lower-body days would train everything twice.")
            if ppl and days == 4 else None)
    exp = EXPERIENCE_LABEL.get(user.experience_level) if user.experience_level else None
    if (user.experience_choice in EXPERIENCE_RECAP
            and EXPERIENCE[user.experience_choice][0] == user.experience_level):
        exp = EXPERIENCE_RECAP[user.experience_choice]
    sex = {"male": i18n._("Male"), "female": i18n._("Female")}.get(user.sex or "")
    injuries = _join(user.injuries)
    items = [
        RecapItem(step="goal", label=i18n._("Goal"), value=goal_label(user)),
        RecapItem(step="experience", label=i18n._("Experience"),
                  value=i18n._(exp) if exp else i18n._("Not sure")),
        RecapItem(step="activity", label=i18n._("Day to day"),
                  value=i18n._(ACTIVITY_LABEL[user.activity_level]) if user.activity_level
                  else i18n._("Not said")),
        RecapItem(step="age", label=i18n._("Age"), value=age_label(user)),
        RecapItem(step="sex", label=i18n._("Sex"),
                  value=sex or (i18n._("Prefer not to say") if "sex" in user.onboarding_answered
                                else i18n._("Not said"))),
        RecapItem(step="body", label=i18n._("Height and weight"), value=body_label(user)),
        RecapItem(step="days_per_week", label=i18n._("Days"), value=_days_text(user, inputs)),
        RecapItem(step="session_minutes", label=i18n._("Workout length"),
                  value=i18n._("{n} min", n=user.session_minutes) if user.session_minutes
                  else i18n._("Any")),
        *([RecapItem(step="days_per_week", label=i18n._("Start"),
                     value=day_label(user.start_on))]
          if user.start_on is not None and user.start_on > clock.today() else []),
        RecapItem(step="equipment", label=i18n._("Equipment"),
                  value=equipment_label(repo, user) if repo is not None
                  else _preset_label(preset_for(user.equipment))),
        RecapItem(step="injuries", label=i18n._("Take care of"),
                  value=injuries[:1].upper() + injuries[1:] if user.injuries
                  else i18n._("Nothing to note")),
    ]
    return Recap(
        title=i18n._("Your plan"),
        items=items,
        plan=plan,
        why=(f"{once} {goal_copy.goal_reason(goal)}" if once
             else f"{lead} {goal_copy.twice_a_week(goal)}. {goal_copy.goal_reason(goal)}"),
        note=i18n._("You can change any of this later."),
        build_label=i18n._("Build my plan"),
    )


#: Where the stored recap message starts (the web draws the card in its place): a marker,
#: the same in every language.
RECAP_MARK = "**Your plan**"


def recap_text(r: Recap) -> str:
    """The recap as plain text, for the transcript (the card is drawn from `Recap`)."""
    lines = [RECAP_MARK] + [f"- {i.label}: {i.value}" for i in r.items]
    lines += ["", r.plan + ".", r.why, "", f"_{r.note}_"]
    return "\n".join(lines)


# ---------------------------------------------------------------------------- answers


def apply_answer(repo: Repository, user: UserModel, key: str, values: list[str]) -> str | None:
    """Apply a tap answer to `user` (and its declared traits). Returns the acknowledgement
    line, or None when the values don't answer the step (an unknown value, or a choice
    the client handles itself: typing, or opening the equipment card). Mutates `user`;
    the caller saves it."""
    vals = [v.strip().lower() for v in values if v and v.strip()]
    if vals and (key in (HISTORY, HISTORY_CHANGE) or key.startswith(CONFLICT)):
        return _apply_history(repo, user, key, vals)
    s = _BY_KEY.get(key)
    if s is None or not vals:
        return None
    v = vals[0]
    ack: str | None
    if key == "goal":
        v = "get_fitter" if v in _NOW_GET_FITTER else v
        if v not in GOALS:
            return None
        was_mobility = routine_programme.chosen(user)
        user.goals = [GOALS[v][0]]
        _explain_as_health(user)
        if v == "mobility":
            user.equipment = user.equipment or ["body only"]
            user.experience_level = user.experience_level or ExperienceLevel.beginner
        elif was_mobility:  # changed their mind: what the mobility programme filled in is asked after all
            if "equipment" not in user.onboarding_answered and user.equipment == ["body only"]:
                user.equipment = []
            if "experience" not in user.onboarding_answered:
                user.experience_level = None
            if user.session_minutes in routine_programme.MINUTES:
                user.session_minutes = None
        note_life_stage(user)
        ack = s.acks[v]
    elif key == "experience":
        if v not in EXPERIENCE:
            return None
        user.experience_level = EXPERIENCE[v][0]
        user.experience_choice = v
        ack = s.acks[v]
    elif key == "activity":
        if v not in ACTIVITY:
            return None
        user.activity_level = ACTIVITY[v][0]
        ack = s.acks[v]
    elif key == "body":
        if v == "skip":
            ack = s.acks[v]
        else:  # the typed numbers ("170 cm, 80 kg"), from `typed_tap`
            if not set_measurements(repo, user, " ".join(vals)):
                return None
            ack = i18n.N_("Thanks, that helps.")
    elif key == "age":
        if v.isdigit() and MIN_AGE <= int(v) <= 100:  # an age typed instead of a range
            user.age, user.age_band = int(v), None
        elif v in AGE_BANDS:
            user.age, user.age_band = None, v
        else:
            return None
        _explain_as_health(user)
        ack = i18n.N_("Thanks.")
    elif key == "sex":
        if v not in SEX:
            return None
        user.sex = SEX[v][0]
        ack = i18n.N_("Thanks.")
    elif key == "days_per_week":
        if not v.isdigit() or not 1 <= int(v) <= 7:
            return None
        n = int(v)
        inputs = known_inputs(repo, user.user_id)
        changed = user.days_per_week is not None and user.days_per_week != n
        user.days_per_week = n
        # Re-asked with another count: the chosen days no longer add up, so ask them next.
        if changed and inputs.training_days and len(inputs.training_days) != n:
            user.onboarding_asking = "training_days"
            _mark(user, key)
            return i18n._("{n} days a week works.", n=n)
        ack = i18n._("{n} days a week works.", n=n)
    elif key == "training_days":
        if "any" in vals:
            repo.delete_trait(user.user_id, TRAINING_DAYS_KEY)
            ack = i18n.N_("Any days, fine. I'll spread them out.")
        else:
            days = concrete_steerable_value(TRAINING_DAYS_KEY, [x.capitalize() for x in vals])
            if not isinstance(days, list) or not days:
                return None
            save_training_days(repo, user, [str(d) for d in days])
            ack = i18n._("{days} it is.", days=_join([i18n.day_name(str(d)) for d in days]))
            short = (user.days_per_week or 0) - len(days)
            if short > 0:
                # Fewer days than they train a week: the rest are still to pick, so the
                # recap never shows "3 a week (Tue)".
                _mark(user, key)
                user.onboarding_asking = "training_days"
                return i18n._("{days} it is. Which other day?", days=_join(
                    [i18n.day_name(str(d)) for d in days])) if short == 1 else i18n._(
                    "{days} it is. Which {n} other days?", n=short,
                    days=_join([i18n.day_name(str(d)) for d in days]))
    elif key == "session_minutes":
        if routine_programme.chosen(user) and v in map(str, routine_programme.MINUTES):
            user.session_minutes = int(v)
        elif v.rstrip("+") in MINUTES:
            user.session_minutes = MINUTES[v.rstrip("+")]
        else:
            return None
        ack = (i18n._("{n} minutes or more it is.", n=user.session_minutes) if v.startswith("75")
               else i18n._("{n} minutes it is.", n=user.session_minutes))
    elif key == "equipment":
        if v not in EQUIPMENT:
            return None
        preset = EQUIPMENT[v][0]
        repo.save_trait(_declared(user.user_id, EQUIPMENT_PRESET_KEY, preset))
        user.equipment = sorted(EQUIPMENT_PRESETS[preset])
        ack = s.acks[v]
    elif key == "injuries":
        if v != "none":
            return None
        user.constraints_asked = True
        ack = s.acks[v]
    else:  # pragma: no cover - every step is handled above
        return None
    _mark(user, key)
    if user.onboarding_asking == key:
        user.onboarding_asking = None
    return i18n._(ack)


def kit_values(user: UserModel) -> list[str]:
    """The kit card's values for what they have now ("full_gym" for a full gym's kit)."""
    have = set(user.equipment) - {"body only"}
    if not user.equipment:
        return []
    if set(EQUIPMENT_PRESETS["full_gym"]) - {"body only"} <= have:
        return ["full_gym", *(v for v in ("bands", "bench", "pull_up_bar")
                              if set(KIT[v][0]) <= have)]
    picked = [v for v, (kinds, _) in KIT.items()
              if kinds and v != "full_gym" and set(kinds) <= have]
    return picked or ["none"]


def apply_kit(repo: Repository, user: UserModel, values: list[str],
              dumbbell_max_kg: float | None = None) -> bool:
    """Their kit from the kit card: every kind they picked (body weight always), the
    weight of their dumbbells when given. False when nothing valid was picked."""
    vals = [v for v in values if v in KIT]
    if not vals:
        return False
    kinds = {"body only"}
    for v in vals:
        kinds.update(KIT[v][0])
    user.equipment = sorted(kinds)
    kg = dumbbell_max_kg
    user.dumbbell_max_kg = (round(float(kg), 1) if kg is not None and 0 < kg <= 100
                            and "dumbbell" in kinds else None)
    repo.save_trait(_declared(user.user_id, EQUIPMENT_PRESET_KEY, preset_for(user.equipment)))
    _mark(user, "equipment")
    if user.onboarding_asking == "equipment":
        user.onboarding_asking = None
    return True


def _current(user: UserModel, inputs: PlanningInputs, key: str) -> list[str]:
    """What the athlete answered for `key` so far, as the step's choice values."""
    if key == "goal":
        picked = _goal_value(user.goals[0]) if user.goals else None
        return [picked] if picked else []
    if key == "experience" and user.experience_level is not None:
        if (user.experience_choice in EXPERIENCE
                and EXPERIENCE[user.experience_choice][0] == user.experience_level):
            return [user.experience_choice]
        if user.experience_level == ExperienceLevel.beginner:
            return ["some"]
        return [v for v, (lvl, _) in EXPERIENCE.items() if lvl == user.experience_level][:1]
    if key == "activity" and user.activity_level is not None:
        return [v for v, (lvl, _) in ACTIVITY.items() if lvl == user.activity_level]
    if key == "age" and user.age_group():
        return [user.age_group() or ""]
    if key == "sex" and "sex" in known(user, inputs):
        return [v for v, (sx, _) in SEX.items() if sx == user.sex][:1]
    if key == "body":
        if user.height_cm or user.body_mass_kg:
            return ["add"]
        return ["skip"] if "body" in user.onboarding_answered else []
    if key == "days_per_week" and user.days_per_week:
        return [str(user.days_per_week)]
    if key == "training_days" and "training_days" in known(user, inputs):
        # "Any days" stores no days: reopened, the card says so (not a spread of its own).
        return [d.lower() for d in inputs.training_days or [] if d in WEEKDAYS] or ["any"]
    if key == "session_minutes" and user.session_minutes:
        return [str(user.session_minutes)]
    if key == "injuries" and user.constraints_asked:
        return ["explain"] if user.injuries else ["none"]
    return []


def form(user: UserModel, inputs: PlanningInputs, *, mobility: bool = False) -> list[Question]:
    """Every setup question for the one setup card, each with what is answered so far
    (`preselected`). The kit is one multi-pick of kinds, not a place. `mobility`: with the
    mobility programme among the goals, and its questions."""
    out: list[Question] = []
    for s in STEPS:
        if s.key == "equipment":
            q = _localized(Question(step=KIT_STEP.key, text=KIT_STEP.text,
                                    choices=list(KIT_STEP.choices), multi=True,
                                    preselected=kit_values(user)))
        else:
            q = question(s, user, inputs)
            if s.key == "goal":
                more = [_goal_tile(v) for v in _NOT_FOR_ALL
                        if (v == "mobility" and mobility) or _current(user, inputs, "goal") == [v]]
                q.choices = [*q.choices[:-1],
                             *_localized(Question(step="goal", text="", choices=more)).choices,
                             q.choices[-1]]
            if s.key == "injuries":
                q.choices = [Choice(value="none", label=i18n._("Nothing to note")),
                             Choice(value="explain", label=i18n._("Yes, I'll say below"))]
            # Only what they answered: no suggested days before they've picked any.
            q.preselected = _current(user, inputs, s.key)
        q.number, q.total = len(out) + 1, len(STEPS)
        out.append(q)
        if s.key == "session_minutes":
            split = _localized(Question(step=SPLIT_STEP.key, text=SPLIT_STEP.text,
                                        choices=list(SPLIT_STEP.choices),
                                        preselected=[user.split_choice]
                                        if user.split_choice in SPLIT else []))
            split.number, split.total = q.number, q.total
            out.append(split)
    if mobility:  # beside the questions they take the place of, or go with
        asked = [q.step for q in out]
        for more, after in ((ROUTINE_LIMITS_STEP, "kit"), (ROUTINE_MINUTES_STEP, "session_minutes")):
            minutes = more is ROUTINE_MINUTES_STEP and user.session_minutes in routine_programme.MINUTES
            out.insert(asked.index(after) + 1, _localized(Question(
                step=more.key, text=more.text, choices=list(more.choices), multi=more.multi,
                number=len(STEPS), total=len(STEPS),
                preselected=[str(user.session_minutes)] if minutes else [])))
    return out


def apply_injury_areas(user: UserModel, values: list[str]) -> bool:
    """The setup flow's "Where?" taps (body areas) as injuries to plan around. Their words
    about it come next as a typed message. False when no known area was tapped."""
    areas = [v for v in values if v in INJURY_AREAS]
    if not areas:
        return False
    for a in areas:
        if a not in user.injuries and len(user.injuries) < 12:  # intake.MAX_INJURIES
            user.injuries.append(a)
    user.constraints_asked = True
    _mark(user, "injuries")
    if user.onboarding_asking == "injuries":
        user.onboarding_asking = None
    return True


def apply_form(repo: Repository, user: UserModel, answers: dict[str, list[str]],
               dumbbell_max_kg: float | None = None) -> list[str]:
    """The setup card's answers, applied like taps, in the steps' order. Returns the
    steps it applied. A step left blank, or "Yes, I'll say below" for injuries (their
    words come next, as a typed message), is left for later."""
    applied: list[str] = []
    for s in STEPS:
        key = "kit" if s.key == "equipment" else s.key
        if key == "session_minutes" and routine_programme.chosen(user):
            vals = answers.get(ROUTINE_MINUTES_STEP.key, [])[:1]
        else:
            vals = [v for v in answers.get(key, []) if isinstance(v, str)][:12]
        if key == "injuries" and apply_injury_areas(user, vals):
            applied.append(key)
            continue
        if vals and vals[0] == ("other" if key == "goal" else "explain" if key == "injuries"
                                else None):
            # In their own words: the coach reads them next (a message after this).
            _mark(user, GOAL_IN_WORDS if key == "goal" else INJURIES_IN_WORDS)
            continue
        if not vals:
            continue
        if key == "body" and vals[0] == "add":
            continue  # "Add them" with no numbers: not an answer
        if key == "kit":
            if apply_kit(repo, user, vals, dumbbell_max_kg):
                applied.append("equipment")
            continue
        if apply_answer(repo, user, key, vals) is not None:
            applied.append(key)
        if key == "session_minutes":
            split = [v for v in answers.get("split", []) if isinstance(v, str)][:1]
            if split and split[0] in SPLIT:
                user.split_choice = split[0]
                applied.append("split")
    start = start_day.parse([v for v in answers.get("start_on", []) if isinstance(v, str)][:1])
    if start is not None:
        user.start_on = start
        applied.append("start_on")
    user.onboarding_asking = None
    if routine_programme.chosen(user):
        said = answers.get(ROUTINE_LIMITS_STEP.key)
        routine_service.set_up(repo, user, clock.today(), None if said is None else [
            Limit(c.value) for c in ROUTINE_LIMITS_STEP.choices if c.value in said])
    return applied


# ---------------------------------------------------------------------------- connected history
#
# DESIGN.md §7 Phase A/B: what connected data measured is proposed for confirmation, never
# assumed. One message covers every step the data answers; the athlete confirms it with one
# tap, or picks what to re-ask.

HISTORY = "history"
HISTORY_CHANGE = "history_change"
CONFLICT = "conflict_"
HISTORY_STEPS: tuple[str, ...] = (
    "experience", "days_per_week", "training_days", "session_minutes", "equipment",
)
CHANGE_LABEL: dict[str, str] = {
    "experience": i18n.N_("Experience"),
    "days_per_week": i18n.N_("Days a week"),
    "training_days": i18n.N_("Which days"),
    "session_minutes": i18n.N_("Workout length"),
    "equipment": i18n.N_("Where you train"),
}
# How far a declared answer and the data must differ to be a real conflict worth a question.
CONFLICT_GAP: dict[str, int] = {"days_per_week": 2, "session_minutes": 20}
# Experience the data can tell apart only with enough of it (the extractor needs ~16 weeks
# to tell a few years of lifting from under a year).
_MIN_SPAN_WEEKS_FOR_EXPERIENCE = 16
# The data's equipment words (extractors.SessionHabitsExtractor) as the catalog's kinds.
_KIT_KIND = {"kettlebells": "kettlebell"}
_KIT_WORDS = (("barbell", i18n.N_("barbell")), ("dumbbell", i18n.N_("dumbbell")),
              ("machine", i18n.N_("machine")), ("cable", i18n.N_("cable")),
              ("kettlebell", i18n.N_("kettlebell")))

NO_HISTORY = i18n.N_("Garmin is connected. I'll learn from your workouts as they come in.")
GOT_HISTORY = i18n.N_("Got your Garmin history. I'll use your recent workouts to set starting "
                      "weights.")


def history_read(repo: Repository, user_id: str) -> dict[str, Any]:
    """What the connected data measured that answers an onboarding step (only what an
    import built: activity-inferred and derived traits). Empty without strength history."""
    by_key = {
        t.key: t for t in repo.list_traits(user_id)
        if t.source in (TraitSource.inferred_activity, TraitSource.derived)
        and t.status not in (TraitStatus.rejected, TraitStatus.superseded)
    }
    out: dict[str, Any] = {}
    per_week = _num(by_key.get("avg_sessions_per_week"))
    if per_week is not None and round(per_week) >= 1:
        out["days_per_week"] = max(1, min(6, round(per_week)))
    days_t = by_key.get("primary_training_days")
    if days_t is not None:
        days = concrete_steerable_value(TRAINING_DAYS_KEY, days_t.value)
        named = [d for d in WEEKDAYS if isinstance(days, list) and d in days]
        # Offered only when they add up to the days a week (else the athlete picks them).
        if named and len(named) == out.get("days_per_week"):
            out["training_days"] = named
    minutes = _num(by_key.get("session_minutes"))
    if minutes:
        out["session_minutes"] = int(minutes)
    kit_t = by_key.get("equipment_access")
    if kit_t is not None and isinstance(kit_t.value, list):
        kit = sorted({_KIT_KIND.get(str(k), str(k)) for k in kit_t.value} & set(dict(_KIT_WORDS)))
        if kit:
            out["equipment"] = kit
    exp_t = by_key.get("experience_level")
    if exp_t is not None and exp_t.value:
        band = str(getattr(exp_t.value, "value", exp_t.value)).lower()
        span = exp_t.metadata.get("span_weeks") or 0
        if band in ExperienceLevel._value2member_map_ and (
            band == ExperienceLevel.returning.value or span >= _MIN_SPAN_WEEKS_FOR_EXPERIENCE
        ):
            out["experience"] = band
    return out


def _num(t: ProfileTrait | None) -> float | None:
    if t is None:
        return None
    v = t.value
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def _offer_history(repo: Repository, user: UserModel) -> None:
    """Read the data once it exists: what it answers that the athlete hasn't is offered in
    one confirm; what contradicts an answer becomes one question each. Mutates `user`."""
    data = history_read(repo, user.user_id)
    if not data:
        return
    done = _answered(user)
    offer = {k: v for k, v in data.items() if k not in done}
    conflicts: dict[str, int] = {}
    for key, gap in CONFLICT_GAP.items():
        said = getattr(user, key)
        if key in done and key in data and said and abs(int(said) - int(data[key])) >= gap:
            conflicts[key] = int(data[key])
    user.onboarding_from_data = offer
    user.onboarding_conflicts = conflicts
    user.onboarding_history = "offered" if offer else "done"


def _answered(user: UserModel) -> set[str]:
    return known(user, PlanningInputs(user_id=user.user_id))


def _pending(user: UserModel, done: set[str]) -> dict[str, Any]:
    """The offered items the athlete hasn't answered since (typed, or in Profile)."""
    return {k: v for k, v in user.onboarding_from_data.items()
            if k in HISTORY_STEPS and k not in done}


def _history_step(user: UserModel, done: set[str]) -> Step | None:
    if user.onboarding_history in ("offered", "changing"):
        pending = _pending(user, done)
        if pending and user.onboarding_history == "offered":
            return Step(HISTORY, history_text(pending), (
                Choice(value="yes", label=i18n.N_("Looks right")),
                Choice(value="change", label=i18n.N_("Change something")),
            ))
        if pending:
            return Step(HISTORY_CHANGE, i18n.N_("What should I change? Pick any, then Done."), tuple(
                Choice(value=k, label=CHANGE_LABEL[k]) for k in HISTORY_STEPS if k in pending
            ), multi=True)
    for key, value in user.onboarding_conflicts.items():
        said = getattr(user, key, None)
        if not said:
            continue
        if key == "days_per_week":
            text = i18n._("You said {said} days a week, but your Garmin history shows about "
                          "{value}. Which should I plan for?", said=said, value=value)
            options = (i18n._("{n} days", n=said), i18n._("{n} days", n=value))
        else:
            text = i18n._("You said {said} minutes a workout, but yours in Garmin run about "
                          "{value}. Which should I plan for?", said=said, value=value)
            options = (i18n._("{n} min", n=said), i18n._("{n} min", n=value))
        return Step(f"{CONFLICT}{key}", text, (
            Choice(value=str(said), label=options[0]),
            Choice(value=str(value), label=options[1]),
        ))
    return None


def is_history_step(key: str | None) -> bool:
    return bool(key) and (key in (HISTORY, HISTORY_CHANGE) or str(key).startswith(CONFLICT))


_EXPERIENCE_LINE = {
    "beginner": i18n.N_("I'd call that under a year of strength training."),
    "intermediate": i18n.N_("I'd call that a few years of strength training."),
    "advanced": i18n.N_("I'd call that many years of strength training."),
    "returning": i18n.N_("It's been a while since your last workout, so I'd treat this as "
                         "coming back after a break."),
}


def history_text(offer: dict[str, Any]) -> str:
    """The one confirm message, in plain words, from what the data answers."""
    parts: list[str] = []
    if "days_per_week" in offer:
        n = offer["days_per_week"]
        parts.append(i18n.ngettext("about {n} workout a week", "about {n} workouts a week", n))
    if "training_days" in offer:
        parts.append(i18n._("usually {days}",
                            days=_join([_short_day(d) for d in offer["training_days"]])))
    if "session_minutes" in offer:
        parts.append(i18n._("around {n} minutes", n=offer["session_minutes"]))
    if "equipment" in offer:
        words = [i18n._(w) for k, w in _KIT_WORDS if k in offer["equipment"]][:3]
        parts.append(i18n._("mostly {kit} work", kit=_join(words)))
    line = _EXPERIENCE_LINE.get(str(offer.get("experience") or ""))
    exp = i18n._(line) if line else ""
    if parts:
        text = i18n._("From your Garmin history: {facts}.", facts=", ".join(parts))
        if exp:
            text += " " + exp
    else:
        text = i18n._("From your Garmin history: {facts}", facts=exp[:1].lower() + exp[1:])
    return text + " " + i18n._("Right?")


def _accept(repo: Repository, user: UserModel, items: dict[str, Any]) -> None:
    """Record what the athlete confirmed from their data as declared answers."""
    for key, value in items.items():
        if key == "experience":
            user.experience_level = ExperienceLevel(value)
        elif key == "days_per_week":
            user.days_per_week = int(value)
        elif key == "training_days":
            save_training_days(repo, user, [str(d) for d in value])
        elif key == "session_minutes":
            user.session_minutes = int(value)
        elif key == "equipment":
            # Exactly the kit they train with ("custom": no preset name pretends to know
            # where they train).
            repo.save_trait(_declared(user.user_id, EQUIPMENT_PRESET_KEY, "custom"))
            user.equipment = sorted({str(k) for k in value} | {"body only"})
        else:
            continue
        _mark(user, key)


def _apply_history(repo: Repository, user: UserModel, key: str, vals: list[str]) -> str | None:
    done = _answered(user)
    pending = _pending(user, done)
    if key == HISTORY:
        if user.onboarding_history != "offered" or not pending:
            return None
        if vals[0] == "yes":
            _accept(repo, user, pending)
            user.onboarding_history = "done"
            return i18n._("Great, I'll plan around that.")
        if vals[0] == "change":
            user.onboarding_history = "changing"
            return i18n._("Sure.")
        return None
    if key == HISTORY_CHANGE:
        picks = {v for v in vals if v in pending}
        if user.onboarding_history != "changing" or not picks:
            return None
        # A new number of days a week means picking the days again too.
        if "days_per_week" in picks and "training_days" in pending:
            picks.add("training_days")
        _accept(repo, user, {k: v for k, v in pending.items() if k not in picks})
        user.onboarding_history = "done"
        return (i18n._("OK, let's go through that.") if len(picks) == 1
                else i18n._("OK, let's go through those."))
    step_key = key[len(CONFLICT):]
    if step_key not in user.onboarding_conflicts:
        return None
    ack = apply_answer(repo, user, step_key, vals)
    if ack is not None:
        user.onboarding_conflicts = {
            k: v for k, v in user.onboarding_conflicts.items() if k != step_key
        }
    return ack


def history_arrived(repo: Repository, user: UserModel, strength_sessions: int) -> str | None:
    """An import finished before any plan exists: the onboarding takes the history in,
    instead of the separate first-import summary. Returns the coach message to post (the
    confirm or conflict question when it is the question now, the no-history line, or a
    short note when the data adds nothing to ask), else None. Saves `user`."""
    if user.onboarding_history is not None:
        return None  # already taken in
    if not strength_sessions:
        return i18n._(NO_HISTORY)
    inputs = prepare(repo, user)
    if user.onboarding_history is None or (
        user.onboarding_history == "done" and not user.onboarding_conflicts
    ):
        # Strength history that answers no open question (all answered already and none
        # contradicted, or too little of it to measure): it still sets starting weights.
        # Said once.
        user.onboarding_history = "done"
        repo.save_user_model(user)
        return i18n._(GOT_HISTORY)
    now = current_step(user, inputs)
    if now is not None and is_history_step(now.key):
        user.pending_stage = None
        repo.save_user_model(user)
        return i18n._(now.text)
    repo.save_user_model(user)
    return None


def start_over(repo: Repository, user: UserModel) -> None:
    """Settings → Reset plan: forget the onboarding answers so the questions run
    again. Logged history (observations, measured traits), connections and the chat stay;
    the caller removes the plan. What their connected history showed was settled once and
    isn't offered again (it would pull the setup into the chat, among the old messages).
    Mutates `user`; the caller saves it. (Start over, everything gone: my_data.start_fresh.)"""
    for t in repo.list_traits(user.user_id):
        if t.source == TraitSource.declared and t.key in (EQUIPMENT_PRESET_KEY, TRAINING_DAYS_KEY):
            repo.delete_trait(user.user_id, t.key)
    user.goals = []
    user.goal_kind = None
    user.experience_level = None
    user.experience_choice = None
    user.age = None
    user.age_band = None
    user.sex = None
    user.activity_level = None
    user.height_cm = None
    user.body_mass_kg = None
    user.life_stage = None
    user.days_per_week = None
    user.session_minutes = None
    user.plan_weeks = None
    user.equipment = []
    user.injuries = []
    user.constraints_asked = False
    user.pending_stage = None
    user.pending_proposal = None
    user.onboarding_answered = []
    user.onboarding_asking = None


def ask_again(user: UserModel, key: str) -> bool:
    """Reopen `key` (a recap item was tapped): it is the current question until answered."""
    if key not in _BY_KEY:
        return False
    user.onboarding_asking = key
    user.pending_stage = None
    return True


def _explain_as_health(user: UserModel) -> None:
    """From 60, "Get fit and healthy" is planned and explained as staying strong for
    everyday life (`GoalKind.health`). Called when the goal or the age is answered."""
    if user.goals and user.goals[0] == GOALS["get_fitter"][0]:
        older = user.age_group() in ("60_69", "70_plus")
        user.goal_kind = GoalKind.health if older else None
    elif user.goals and _goal_value(user.goals[0]):
        user.goal_kind = None  # a picked goal's own text says its kind


def note_life_stage(user: UserModel) -> None:
    """A goal of getting back in shape after a baby is that life stage too (the population
    rules read `life_stage`, whatever the goal's words)."""
    from app.coach import rest

    if any(rest.goal_kind(g) == GoalKind.after_birth
           for g in (user.training_goal(), *user.goals)):
        user.life_stage = LifeStage.after_birth


def set_measurements(repo: Repository, user: UserModel, text: str) -> bool:
    """Height and body weight from a typed answer ("170 cm, 80 kg"); False when it holds
    neither with a unit. The weight is also the declared body_mass_kg trait the Profile
    shows (and a watch's reading can update). Mutates `user`; the caller saves it."""
    weight, height = parse_measurements(text)
    if weight is None and height is None:
        return False
    if height is not None:
        user.height_cm = height
    if weight is not None:
        user.body_mass_kg = weight
        save_body_mass(repo, user)
    return True


def save_body_mass(repo: Repository, user: UserModel) -> None:
    """The athlete's stated body weight, as the declared trait the Profile shows."""
    if user.body_mass_kg is not None:
        repo.save_trait(_declared(user.user_id, BODY_MASS_KEY, user.body_mass_kg))


def save_training_days(repo: Repository, user: UserModel, days: list[str]) -> None:
    """The athlete's training days, as the declared trait the planner reads
    (PlanningInputs.training_days)."""
    named = [d for d in WEEKDAYS if d in {x.capitalize() for x in days}]
    if not named:
        return
    repo.save_trait(_declared(user.user_id, TRAINING_DAYS_KEY, named))
    _mark(user, "training_days")


def mark_typed(user: UserModel, keys: list[str]) -> None:
    """Steps the model read from a typed answer (it filled their values)."""
    for k in keys:
        _mark(user, k)
    if user.onboarding_asking in keys:
        user.onboarding_asking = None


def _mark(user: UserModel, key: str) -> None:
    if key not in user.onboarding_answered:
        user.onboarding_answered.append(key)


def _declared(user_id: str, key: str, value) -> ProfileTrait:
    return ProfileTrait(
        user_id=user_id, key=key, value=value, source=TraitSource.declared, confidence=1.0,
        status=TraitStatus.active, evidence=["declared_by_user"],
        metadata={"declared_via": "onboarding"},
    )


def _join(parts: list[str]) -> str:
    return i18n.join_and(parts)
