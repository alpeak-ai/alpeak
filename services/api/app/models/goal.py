"""What the athlete is training for, as one list the whole app shares (DESIGN.md §5, §10).

`GoalKind` is the single goal vocabulary: onboarding's choices, the planner's goal
parameters and the coach's reasons all read it, and anything that reads a goal from the
athlete's own words (the intake model, the chat reader) picks one of these values rather
than inventing its own. The words that map free text onto a kind live in the rule book
(goal.bands.v1, read by `app.coach.rest.goal_kind`).

Each kind trains on one of three dose bands (strength | hypertrophy | conditioning); the
kind decides the reasons the athlete reads and, from the population rules, which
exercises and doses suit them.
"""

from __future__ import annotations

from enum import Enum

from app.i18n import N_


class GoalKind(str, Enum):
    muscle = "muscle"            # build muscle
    strength = "strength"        # get stronger, lift heavier
    fat_loss = "fat_loss"        # lose fat or weight (a 5 kg wedding cut and a 135 kg start)
    fitness = "fitness"          # all-round fitness and endurance
    health = "health"            # feel healthier, everyday strength, stay independent
    after_birth = "after_birth"  # get back in shape after having a baby


#: The dose band each kind trains on (app/coach/rest.py BANDS).
GOAL_BAND: dict[GoalKind, str] = {
    GoalKind.muscle: "hypertrophy",
    GoalKind.strength: "strength",
    GoalKind.fat_loss: "conditioning",
    GoalKind.fitness: "conditioning",
    GoalKind.health: "conditioning",
    GoalKind.after_birth: "conditioning",
}


#: What each kind is for, for a model reading a goal in the athlete's own words.
GOAL_MEANING: dict[GoalKind, str] = {
    GoalKind.muscle: "bigger muscles, or a more muscular look",
    GoalKind.strength: "lift heavier or get stronger, for its own sake",
    GoalKind.fat_loss: "lose weight or fat, slim down",
    GoalKind.fitness: "endurance, a sport, a run, a hike or another trip, or general fitness",
    GoalKind.health: "feel or age better: energy, stress, sleep, a health condition, aches, "
                     "bones, balance, moving easily",
    GoalKind.after_birth: "get back in shape after having a baby",
}


def parse_goal_kind(value: object) -> GoalKind | None:
    """A goal kind from its value ("fat_loss", "Fat loss"), or None. For readers that
    picked a kind; free text goes through `app.coach.rest.goal_kind`."""
    if isinstance(value, GoalKind):
        return value
    v = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    return GoalKind._value2member_map_.get(v)  # type: ignore[return-value]


#: The goal text stored for a kind when it was picked rather than typed (onboarding's
#: choices; a reader that picked a kind). `app.coach.rest.goal_kind` reads each back as
#: its kind.
GOAL_TEXT: dict[GoalKind, str] = {
    GoalKind.muscle: N_("build muscle"),
    GoalKind.strength: N_("get stronger"),
    GoalKind.fat_loss: N_("lose weight"),
    GoalKind.fitness: N_("general fitness"),
    GoalKind.health: N_("feel healthier and stay independent"),
    GoalKind.after_birth: N_("get back in shape after having a baby"),
}

#: A picked goal in the plan's title, where the stored text isn't the words they picked.
GOAL_TITLE: dict[str, str] = {
    GOAL_TEXT[k]: N_("Get fit and healthy") for k in (GoalKind.fitness, GoalKind.health)}
