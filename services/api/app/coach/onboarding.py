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

from app.coach import goal_copy, planner
from app.coach.profile import ProfileService
from app.data.repository import Repository
from app.models import ExperienceLevel, ProfileTrait, TraitSource, TraitStatus, UserModel
from app.models.body import ActivityLevel, LifeStage, parse_measurements
from app.models.goal import GOAL_TEXT, GoalKind
from app.models.profile import WEEKDAYS, PlanningInputs, concrete_steerable_value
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
    this step's answer, e.g. "170 cm, 80 kg")."""

    value: str
    label: str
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
    done_label: str = "Done"
    number: int = 1  # this question's place in the onboarding (1-based)
    total: int = 1


class RecapItem(BaseModel):
    """One line of the recap card; tapping it asks `step` again."""

    step: str
    label: str
    value: str


class Recap(BaseModel):
    title: str = "Your plan"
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
    """

    kind: str = "answer"  # answer | ask | build | form
    step: str | None = None
    values: list[str] = Field(default_factory=list)
    answers: dict[str, list[str]] = Field(default_factory=dict)
    dumbbell_max_kg: float | None = None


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
    "build_muscle": (GOAL_TEXT[GoalKind.muscle], "Build muscle"),
    "get_stronger": (GOAL_TEXT[GoalKind.strength], "Get stronger"),
    "lose_fat": (GOAL_TEXT[GoalKind.fat_loss], "Lose fat"),
    "get_fitter": (GOAL_TEXT[GoalKind.fitness], "Get fitter overall"),
    # Not only lifters (product decision, 2026-11-28): everyday strength at any age, and a return
    # after having a baby.
    "feel_healthier": (GOAL_TEXT[GoalKind.health], "Feel healthier, move better"),
    "after_baby": (GOAL_TEXT[GoalKind.after_birth], "Get back in shape after a baby"),
    # The setup flow's tile in its place (Thib, 2026-11-29: "after a baby" was oddly
    # specific): a general fitness start; a return after birth is heard from their words.
    "get_back": (GOAL_TEXT[GoalKind.fitness], "Get back in shape"),
}

ACTIVITY: dict[str, tuple[ActivityLevel, str]] = {
    # choice value -> (stored level, label)
    "inactive": (ActivityLevel.inactive, "Mostly sitting"),
    "light": (ActivityLevel.light, "Some walking"),
    "active": (ActivityLevel.active, "Active most days"),
}
ACTIVITY_LABEL: dict[ActivityLevel, str] = {level: label for level, label in ACTIVITY.values()}

EXPERIENCE: dict[str, tuple[ExperienceLevel, str]] = {
    "new": (ExperienceLevel.beginner, "Not yet"),
    "some": (ExperienceLevel.beginner, "Some, under a year"),
    "few_years": (ExperienceLevel.intermediate, "A few years"),
    # Without it, someone with ten years of training could only say "A few years" and was
    # planned as an intermediate (2026-11-27).
    "many_years": (ExperienceLevel.advanced, "Many years"),
    "returning": (ExperienceLevel.returning, "Coming back after a break"),
}

# The recap's words for a level: "Not yet" and "Some, under a year" both read as
# beginner, so the card says what is true of both (coach eval onboarding_home, 2026-11-27).
EXPERIENCE_LABEL: dict[ExperienceLevel, str] = {
    ExperienceLevel.beginner: "Under a year",
    ExperienceLevel.intermediate: "A few years",
    ExperienceLevel.returning: "Coming back after a break",
    ExperienceLevel.advanced: "Many years",
}

MINUTES: dict[str, int] = {"30": 30, "45": 45, "60": 60, "75": 75}

SEX: dict[str, tuple[str | None, str]] = {
    # choice value -> (stored sex, label)
    "male": ("male", "Male"),
    "female": ("female", "Female"),
    "unsaid": (None, "Prefer not to say"),
}

EQUIPMENT: dict[str, tuple[str, str]] = {
    # choice value -> (gym preset, label)
    "full_gym": ("full_gym", "Full gym"),
    "dumbbells": ("dumbbells_only", "Home with dumbbells"),
    "barbell": ("home_gym", "Home with a barbell"),
    # Bands are where many people start at home (beyond lifting, 2026-11-28).
    "bands": ("bands_home", "Home with resistance bands"),
    "none": ("bodyweight_only", "No equipment"),
}
PRESET_LABEL: dict[str, str] = {
    **{preset: label for preset, label in EQUIPMENT.values()},
    "travel": "Travel kit",
}

_SHORT_DAY = {d: d[:3] for d in WEEKDAYS}

STEPS: tuple[Step, ...] = (
    Step(
        "goal",
        "What do you want from training right now?",
        (
            *(Choice(value=v, label=label) for v, (_, label) in GOALS.items() if v != "get_back"),
            Choice(value="other", label="Something else", keyboard=True,
                   prompt="Tell me what you want from training"),
        ),
        acks={
            "build_muscle": "Building muscle, got it.",
            "get_stronger": "Getting stronger, got it.",
            "lose_fat": "Losing fat, got it.",
            "get_fitter": "Getting fitter overall, got it.",
            "feel_healthier": "Feeling healthier and moving better, got it.",
            "after_baby": "Congratulations! We'll start gently and build from there.",
            "get_back": "Getting back in shape, got it.",
        },
    ),
    Step(
        "experience",
        # Neutral for every goal: "How much lifting have you done?" put off people who came
        # to lose fat or get fitter, who mostly don't think of themselves as lifters
        # (product decision, 2026-11-27; coach eval onboarding_goal_lose_fat).
        "Have you done any strength training before?",
        tuple(Choice(value=v, label=label) for v, (_, label) in EXPERIENCE.items()),
        acks={
            "new": "No problem, we'll start with the basics.",
            "some": "Good, you have a base to build on.",
            "few_years": "Nice, you know your way around.",
            "many_years": "Great, we'll make it worth your while.",
            "returning": "Welcome back. We'll ease you in.",
        },
    ),
    Step(
        "activity",
        # Where they start from, beyond lifting: someone who sits most of the day starts
        # lower than someone who walks or plays sport (product decision, 2026-11-28).
        "Outside of workouts, how active are you most weeks?",
        tuple(Choice(value=v, label=label) for v, (_, label) in ACTIVITY.items()),
        acks={
            "inactive": "Thanks, we'll start easy and build up.",
            "light": "Good, that's a base to build on.",
            "active": "Great, you already move a lot.",
        },
    ),
    Step(
        "age",
        # Asked because it changes the plan (rule book age.*): the first weeks' pace and,
        # from 60, joint-friendly picks and balance work.
        "To pace your first weeks, how old are you?",
        tuple(Choice(value=k, label=label) for k, (label, _, _) in AGE_BANDS.items()),
    ),
    Step(
        "sex",
        "Which sex should I plan for?",
        tuple(Choice(value=v, label=label) for v, (_, label) in SEX.items()),
    ),
    Step(
        "body",
        # Optional (product decision, 2026-11-28): asked because it changes where the plan starts,
        # with a plain reason and a skip.
        "Your height and weight help me pick a good starting point. It's optional: want "
        "to add them?",
        (
            # Fields under the question, not the keyboard: a tap that only focused the
            # message box looked dead (seen in prod, 2026-11-29).
            Choice(value="add", label="Add them", opens="body"),
            Choice(value="skip", label="Skip"),
        ),
        acks={"skip": "No problem."},
    ),
    Step(
        "days_per_week",
        "How many days a week can you train?",
        tuple(Choice(value=str(n), label=str(n)) for n in (2, 3, 4, 5)),
    ),
    Step(
        "training_days",
        "Which days suit you best?",
        (
            *(Choice(value=d.lower(), label=_SHORT_DAY[d]) for d in WEEKDAYS),
            Choice(value="any", label="Any days"),
        ),
        multi=True,
    ),
    Step(
        "session_minutes",
        "How long can a workout be?",
        tuple(Choice(value=v, label=f"{v}+ min" if v == "75" else f"{v} min") for v in MINUTES),
    ),
    Step(
        "equipment",
        "Where do you train?",
        (
            *(Choice(value=v, label=label) for v, (_, label) in EQUIPMENT.items()),
            Choice(value="pick", label="Let me pick", opens="equipment"),
        ),
        acks={
            "full_gym": "Full gym, noted.",
            "dumbbells": "Dumbbells at home, noted.",
            "barbell": "A barbell at home, noted.",
            "bands": "Resistance bands at home, noted.",
            "none": "No equipment, no problem.",
        },
    ),
    Step(
        "injuries",
        "Anything that hurts or that I should work around?",
        (
            Choice(value="none", label="Nothing to note"),
            Choice(value="explain", label="Yes, let me explain", keyboard=True,
                   prompt="What hurts, or what should I work around?"),
        ),
        acks={"none": "Good to hear."},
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
    "full_gym": (EQUIPMENT_PRESETS["full_gym"], "A full gym"),
    "dumbbells": (("dumbbell",), "Dumbbells"),
    "bands": (("bands",), "Resistance bands"),
    "bench": (("bench",), "A bench"),
    "pull_up_bar": (("pull-up bar",), "A pull-up bar"),
    "kettlebells": (("kettlebell",), "Kettlebells"),
    "barbell": (("barbell",), "A barbell"),
    "machines": (("machine", "cable"), "Machines"),
    "none": ((), "Nothing yet"),
}
# Where it hurts, tapped in the setup flow (stored as the athlete's injuries, in their words).
INJURY_AREAS: tuple[str, ...] = (
    "neck", "shoulder", "elbow", "wrist", "upper back", "lower back", "hip", "knee", "ankle",
)

KIT_STEP = Step(
    "kit", "What can you train with? Pick everything you have.",
    tuple(Choice(value=v, label=label) for v, (_, label) in KIT.items()),
    multi=True,
)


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
        "goal": bool(user.goals),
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
        "injuries": user.constraints_asked,
    }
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
    core_done = all(s.key in done for s in STEPS if s.key not in SOFT_STEPS)
    return next((s for s in STEPS if s.key not in done
                 and not (core_done and s.key in SOFT_STEPS)), None)


def complete(user: UserModel, inputs: PlanningInputs) -> bool:
    return current_step(user, inputs) is None and user.intake_complete()


def question(s: Step, user: UserModel, inputs: PlanningInputs) -> Question:
    preselected: list[str] = []
    if s.key == "training_days":
        # The days they train on when those add up to the days a week (a new count
        # after a conflict no longer does); else a sensible spread for that number.
        n = user.days_per_week or 3
        days = (inputs.training_days if len(inputs.training_days or []) == n
                else [WEEKDAYS[i] for i in planner.default_weekdays(n)])
        preselected = [d.lower() for d in days if d in WEEKDAYS]
    number = (STEP_KEYS.index(s.key) + 1 if s.key in _BY_KEY
              else min(len(known(user, inputs)) + 1, len(STEPS)))
    return Question(
        step=s.key, text=s.text, choices=list(s.choices), multi=s.multi,
        preselected=preselected, number=number, total=len(STEPS),
    )


def state(repo: Repository, user: UserModel, *, welcome: bool = False) -> State:
    """Where onboarding stands for `user` (no writes besides the in-memory `prepare`)."""
    inputs = prepare(repo, user)
    s = current_step(user, inputs)
    answered = len(known(user, inputs))
    card = form(user, inputs)
    if s is not None:
        return State(question=question(s, user, inputs), answered=answered, welcome=welcome,
                     form=card)
    if user.intake_complete():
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
    head = f"{n} a week"
    if inputs.training_days:
        return f"{head} ({_join([_SHORT_DAY[d] for d in inputs.training_days if d in WEEKDAYS])})"
    return f"{head}, any days"


_KIT_WORDS_RECAP = {"dumbbell": "dumbbells", "bands": "bands", "bench": "a bench",
                    "pull-up bar": "a pull-up bar", "kettlebell": "kettlebells",
                    "barbell": "a barbell", "machine": "machines", "cable": "cables"}


def equipment_label(repo: Repository, user: UserModel) -> str:
    """What they train with, in plain words ("Bands and dumbbells up to 3 kg", "Full
    gym", "Body weight only"): the kit itself, not the place it was tapped as."""
    # Everything a full gym has (and maybe more) reads as one, whatever preset was saved.
    if set(EQUIPMENT_PRESETS["full_gym"]) <= set(user.equipment) | {"body only"}:
        extra = [_KIT_WORDS_RECAP[k] for k in user.equipment
                 if k in ("bands", "bench", "pull-up bar")]
        return "Full gym" + (f", plus {_join(extra)}" if extra else "")
    weight = (f" up to {user.dumbbell_max_kg:g} kg"
              if user.dumbbell_max_kg and "dumbbell" in user.equipment else "")
    words = [_KIT_WORDS_RECAP[k] + (weight if k == "dumbbell" else "")
             for k in user.equipment if k in _KIT_WORDS_RECAP]
    return _join(words).capitalize() if words else "Body weight only"


def age_label(user: UserModel) -> str:
    if user.age is not None:
        return str(user.age)
    band = user.age_group()
    return AGE_BANDS[band][0] if band else "Not said"


def body_label(user: UserModel) -> str:
    parts = [f"{user.height_cm:g} cm" if user.height_cm else "",
             f"{user.body_mass_kg:g} kg" if user.body_mass_kg else ""]
    return ", ".join(p for p in parts if p) or "Not said"


def goal_label(user: UserModel) -> str:
    goal = (user.goals[0] if user.goals else "").replace("_", " ").strip()
    for text, label in GOALS.values():
        if goal == text:
            return label
    return goal[:1].upper() + goal[1:]


def recap(user: UserModel, inputs: PlanningInputs, repo: Repository | None = None) -> Recap:
    weeks = user.plan_weeks or 4
    days = user.days_per_week or 3
    split = planner.splits_upper_lower(days)
    kind = "upper-body and lower-body workouts" if split else "whole-body workouts"
    lead = (f"Upper-body and lower-body days on your {days} days mean" if split
            else f"Whole-body workouts on your {days} days mean")
    exp = EXPERIENCE_LABEL.get(user.experience_level) if user.experience_level else None
    items = [
        RecapItem(step="goal", label="Goal", value=goal_label(user)),
        RecapItem(step="experience", label="Experience", value=exp or "Not sure"),
        RecapItem(step="activity", label="Day to day",
                  value=ACTIVITY_LABEL[user.activity_level] if user.activity_level
                  else "Not said"),
        RecapItem(step="age", label="Age", value=age_label(user)),
        RecapItem(step="sex", label="Sex",
                  value={"male": "Male", "female": "Female"}.get(
                      user.sex or "",
                      "Prefer not to say" if "sex" in user.onboarding_answered else "Not said")),
        RecapItem(step="body", label="Height and weight", value=body_label(user)),
        RecapItem(step="days_per_week", label="Days", value=_days_text(user, inputs)),
        RecapItem(step="session_minutes", label="Workout length",
                  value=f"{user.session_minutes} min" if user.session_minutes else "Any"),
        RecapItem(step="equipment", label="Equipment",
                  value=equipment_label(repo, user) if repo is not None
                  else PRESET_LABEL.get(preset_for(user.equipment), "Your equipment")),
        RecapItem(step="injuries", label="Take care of",
                  value=_join(user.injuries).capitalize() if user.injuries else "Nothing to note"),
    ]
    return Recap(
        items=items,
        plan=f"{weeks} weeks, {kind}, the last week lighter",
        why=f"{lead} {goal_copy.twice_a_week(user.goals[0] if user.goals else None)}. "
            f"{goal_copy.goal_reason(user.goals[0] if user.goals else None)}",
    )


def recap_text(r: Recap) -> str:
    """The recap as plain text, for the transcript (the card is drawn from `Recap`)."""
    lines = [f"**{r.title}**"] + [f"- {i.label}: {i.value}" for i in r.items]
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
        if v not in GOALS:
            return None
        user.goals = [GOALS[v][0]]
        note_life_stage(user)
        ack = s.acks[v]
    elif key == "experience":
        if v not in EXPERIENCE:
            return None
        user.experience_level = EXPERIENCE[v][0]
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
            ack = "Thanks, that helps."
    elif key == "age":
        if v.isdigit() and MIN_AGE <= int(v) <= 100:  # an age typed instead of a range
            user.age, user.age_band = int(v), None
        elif v in AGE_BANDS:
            user.age, user.age_band = None, v
        else:
            return None
        ack = "Thanks."
    elif key == "sex":
        if v not in SEX:
            return None
        user.sex = SEX[v][0]
        ack = "Thanks."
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
            return f"{n} days a week works."
        ack = f"{n} days a week works."
    elif key == "training_days":
        if "any" in vals:
            repo.delete_trait(user.user_id, TRAINING_DAYS_KEY)
            ack = "Any days, fine. I'll spread them out."
        else:
            days = concrete_steerable_value(TRAINING_DAYS_KEY, [x.capitalize() for x in vals])
            if not isinstance(days, list) or not days:
                return None
            save_training_days(repo, user, [str(d) for d in days])
            ack = f"{_join([str(d) for d in days])} it is."
    elif key == "session_minutes":
        if v.rstrip("+") not in MINUTES:
            return None
        user.session_minutes = MINUTES[v.rstrip("+")]
        ack = f"{user.session_minutes} minutes{' or more' if v.startswith('75') else ''} it is."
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
    return ack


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
        return [v for v, (text, _) in GOALS.items() if user.goals and user.goals[0] == text][:1]
    if key == "experience" and user.experience_level is not None:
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


def form(user: UserModel, inputs: PlanningInputs) -> list[Question]:
    """Every setup question for the one setup card, each with what is answered so far
    (`preselected`). The kit is one multi-pick of kinds, not a place."""
    out: list[Question] = []
    for s in STEPS:
        if s.key == "equipment":
            q = Question(step=KIT_STEP.key, text=KIT_STEP.text,
                         choices=list(KIT_STEP.choices), multi=True,
                         preselected=kit_values(user))
        else:
            q = question(s, user, inputs)
            # "Get back in shape" instead of "… after a baby", too specific for a tile
            # (Thib, 2026-11-29): a return after birth is heard from their own words.
            if s.key == "goal" and _current(user, inputs, "goal") != ["after_baby"]:
                q.choices = [Choice(value="get_back", label=GOALS["get_back"][1])
                             if c.value == "after_baby" else c for c in q.choices]
            if s.key == "injuries":
                q.choices = [Choice(value="none", label="Nothing to note"),
                             Choice(value="explain", label="Yes, I'll say below")]
            # Only what they answered: no suggested days before they've picked any.
            q.preselected = _current(user, inputs, s.key)
        q.number, q.total = len(out) + 1, len(STEPS)
        out.append(q)
    return out


def apply_injury_areas(user: UserModel, values: list[str]) -> bool:
    """The setup flow's "Where?" taps (body areas) as injuries to plan around. Their words
    about it come next as a typed message. False when no known area was tapped."""
    areas = [v for v in values if v in INJURY_AREAS]
    if not areas:
        return False
    for a in areas:
        if a not in user.injuries and len(user.injuries) < 8:  # intake.MAX_INJURIES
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
        vals = [v for v in answers.get(key, []) if isinstance(v, str)][:8]
        if key == "injuries" and apply_injury_areas(user, vals):
            applied.append(key)
            continue
        if not vals or (key == "injuries" and vals[0] == "explain"):
            continue
        if key == "body" and vals[0] == "add":
            continue  # "Add them" with no numbers: not an answer
        if key == "kit":
            if apply_kit(repo, user, vals, dumbbell_max_kg):
                applied.append("equipment")
            continue
        if apply_answer(repo, user, key, vals) is not None:
            applied.append(key)
    user.onboarding_asking = None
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
    "experience": "Experience",
    "days_per_week": "Days a week",
    "training_days": "Which days",
    "session_minutes": "Workout length",
    "equipment": "Where you train",
}
# How far a declared answer and the data must differ to be a real conflict worth a question.
CONFLICT_GAP: dict[str, int] = {"days_per_week": 2, "session_minutes": 20}
# Experience the data can tell apart only with enough of it (the extractor needs ~16 weeks
# to tell a few years of lifting from under a year).
_MIN_SPAN_WEEKS_FOR_EXPERIENCE = 16
# The data's equipment words (extractors.SessionHabitsExtractor) as the catalog's kinds.
_KIT_KIND = {"kettlebells": "kettlebell"}
_KIT_WORDS = (("barbell", "barbell"), ("dumbbell", "dumbbell"), ("machine", "machine"),
              ("cable", "cable"), ("kettlebell", "kettlebell"))

NO_HISTORY = "Garmin is connected. I'll learn from your workouts as they come in."
GOT_HISTORY = "Got your Garmin history. I'll use your recent workouts to set starting weights."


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
                Choice(value="yes", label="Looks right"),
                Choice(value="change", label="Change something"),
            ))
        if pending:
            return Step(HISTORY_CHANGE, "What should I change? Pick any, then Done.", tuple(
                Choice(value=k, label=CHANGE_LABEL[k]) for k in HISTORY_STEPS if k in pending
            ), multi=True)
    for key, value in user.onboarding_conflicts.items():
        said = getattr(user, key, None)
        if not said:
            continue
        if key == "days_per_week":
            text = (f"You said {said} days a week, but your Garmin history shows about "
                    f"{value}. Which should I plan for?")
            unit = "days"
        else:
            text = (f"You said {said} minutes a workout, but yours in Garmin run about "
                    f"{value}. Which should I plan for?")
            unit = "min"
        return Step(f"{CONFLICT}{key}", text, (
            Choice(value=str(said), label=f"{said} {unit}"),
            Choice(value=str(value), label=f"{value} {unit}"),
        ))
    return None


def is_history_step(key: str | None) -> bool:
    return bool(key) and (key in (HISTORY, HISTORY_CHANGE) or str(key).startswith(CONFLICT))


_EXPERIENCE_LINE = {
    "beginner": "I'd call that under a year of strength training.",
    "intermediate": "I'd call that a few years of strength training.",
    "advanced": "I'd call that many years of strength training.",
    "returning": "It's been a while since your last workout, so I'd treat this as coming "
                 "back after a break.",
}


def history_text(offer: dict[str, Any]) -> str:
    """The one confirm message, in plain words, from what the data answers."""
    parts: list[str] = []
    if "days_per_week" in offer:
        n = offer["days_per_week"]
        parts.append(f"about {n} workout{'s' if n != 1 else ''} a week")
    if "training_days" in offer:
        parts.append("usually " + _join([_SHORT_DAY[d] for d in offer["training_days"]]))
    if "session_minutes" in offer:
        parts.append(f"around {offer['session_minutes']} minutes")
    if "equipment" in offer:
        words = [w for k, w in _KIT_WORDS if k in offer["equipment"]][:3]
        parts.append(f"mostly {_join(words)} work")
    exp = _EXPERIENCE_LINE.get(str(offer.get("experience") or ""), "")
    if parts:
        text = "From your Garmin history: " + ", ".join(parts) + "."
        if exp:
            text += " " + exp
    else:
        text = "From your Garmin history: " + exp[:1].lower() + exp[1:]
    return text + " Right?"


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
            return "Great, I'll plan around that."
        if vals[0] == "change":
            user.onboarding_history = "changing"
            return "Sure."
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
        return "OK, let's go through " + ("that." if len(picks) == 1 else "those.")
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
        return NO_HISTORY
    inputs = prepare(repo, user)
    if user.onboarding_history is None or (
        user.onboarding_history == "done" and not user.onboarding_conflicts
    ):
        # Strength history that answers no open question (all answered already and none
        # contradicted, or too little of it to measure): it still sets starting weights.
        # Said once.
        user.onboarding_history = "done"
        repo.save_user_model(user)
        return GOT_HISTORY
    now = current_step(user, inputs)
    if now is not None and is_history_step(now.key):
        user.pending_stage = None
        repo.save_user_model(user)
        return now.text
    repo.save_user_model(user)
    return None


def start_over(repo: Repository, user: UserModel) -> None:
    """Settings → Start over: forget the onboarding answers so the questions run
    again. Logged history (observations, measured traits) and connections stay; the
    caller removes the plan. Mutates `user`; the caller saves it."""
    for t in repo.list_traits(user.user_id):
        if t.source == TraitSource.declared and t.key in (EQUIPMENT_PRESET_KEY, TRAINING_DAYS_KEY):
            repo.delete_trait(user.user_id, t.key)
    user.goals = []
    user.experience_level = None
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
    user.onboarding_history = None
    user.onboarding_from_data = {}
    user.onboarding_conflicts = {}


def ask_again(user: UserModel, key: str) -> bool:
    """Reopen `key` (a recap item was tapped): it is the current question until answered."""
    if key not in _BY_KEY:
        return False
    user.onboarding_asking = key
    user.pending_stage = None
    return True


def note_life_stage(user: UserModel) -> None:
    """A goal of getting back in shape after a baby is that life stage too (the population
    rules read `life_stage`, whatever the goal's words)."""
    from app.coach import rest

    if any(rest.goal_kind(g) == GoalKind.after_birth for g in user.goals):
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
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]
