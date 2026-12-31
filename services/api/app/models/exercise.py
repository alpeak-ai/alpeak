from __future__ import annotations

import re
from enum import Enum

from pydantic import Field

from .common import Base


class MovementPattern(str, Enum):
    squat = "squat"
    hinge = "hinge"
    horizontal_push = "horizontal_push"
    vertical_push = "vertical_push"
    horizontal_pull = "horizontal_pull"
    vertical_pull = "vertical_pull"
    lunge = "lunge"
    carry = "carry"
    rotation = "rotation"
    core = "core"
    isolation = "isolation"
    other = "other"


class Exercise(Base):
    """One exercise. Schema is a superset of free-exercise-db (public domain) plus the
    enrichment the Planner needs and the Garmin enum mapping used on push."""

    id: str
    name: str
    primary_muscles: list[str] = Field(default_factory=list)
    secondary_muscles: list[str] = Field(default_factory=list)
    equipment: str | None = None
    mechanic: str | None = None  # "compound" | "isolation"
    force: str | None = None  # "push" | "pull" | "static"
    level: str | None = None  # "beginner" | "intermediate" | "expert"
    category: str = "strength"
    # Up to three short steps, shown as the exercise's how-to (packages/exercise-db).
    instructions: list[str] = Field(default_factory=list)
    # One key cue for the how-to ("Keep your back flat"), when there is one.
    cue: str | None = None
    # The most common mistake on it ("Letting your knees cave in as you stand up").
    mistake: str | None = None
    # Which way the palms face on what is held ("over_away"), where it could be more than one
    # way (packages/exercise-db/grips.py); said in words by app.i18n_content.grip.
    grip: str | None = None

    # ---- enrichment (added by us) ----
    movement_pattern: MovementPattern | None = None
    # Its reps or seconds are for each side (one arm or leg, then the other).
    unilateral: bool = False
    # Unilateral, but the sides take turns rep by rep (a walking lunge): there is no moment to
    # switch, so a set done for time lasts that long in all.
    alternates: bool = False
    # Kit it takes beyond its equipment kind ("pull-up bar", "sled", "box"): the catalog
    # offers it only to athletes who have that kit (ExerciseCatalog.fits).
    needs: list[str] = Field(default_factory=list)
    # Done sitting in a chair or wheelchair: no standing, no getting onto a bench or the
    # floor (population.trains_seated.v1).
    seated: bool = False
    # Made for the daily mobility routine only (app/coach/daily_routine.py): a shelf to
    # reach, a sock to put on. Never picked for a workout, offered as a swap or found.
    routine_only: bool = False
    # Done with a single dumbbell or kettlebell (goblet squat, one-arm row, swing): its
    # weight is that one implement's ("a 14 kg dumbbell", not "14 kg per dumbbell").
    one_implement: bool = False
    # Bodyweight, but also done holding or wearing a weight (Russian twist, pull-up): the
    # workout and log screens offer "Add weight".
    can_add_weight: bool = False
    # Other names the catalog has this very exercise under ("Dumbbell Incline Row" is the
    # chest-supported row): a dislike of one covers them all.
    same_as: list[str] = Field(default_factory=list)
    # What the app called it before a rename, and what else gyms call it ("Butterfly" for the
    # pec deck): the search finds it by them, and what was saved under them still counts.
    also_called: list[str] = Field(default_factory=list)

    # ---- Garmin enum mapping (two-level); None → degrade to <category>_unknown on push ----
    garmin_category: str | None = None
    garmin_exercise_name: str | None = None

    @property
    def to_have_ready(self) -> list[str]:
        """The equipment to have at hand before starting: its kind, what it needs on top, and
        the bench, box, chair or plate its first step sets up with. Empty: none."""
        kind = "ez bar" if self.equipment == "barbell" and "EZ" in self.name else self.equipment
        out = [k for k in (kind, *self.needs) if k and k != "body only"]
        first = self.instructions[0] if self.instructions else ""
        seats = [k for k in ("bench", "box", "chair") if re.search(rf"\b{k}\b", first)]
        if seats and not any("bench" in n or n == "box" for n in self.needs):
            out.append(seats[0])  # "facing a box or bench": either will do
        if re.search(r"\bholding (?:a|two) weight plates?\b", first) and "weight plate" not in out:
            out.append("weight plate")
        return out
