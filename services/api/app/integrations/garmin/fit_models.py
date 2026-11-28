
from pydantic import BaseModel, Field, model_validator

from .catalog import categories, exercises_in


class StrengthExercise(BaseModel):
    display_name: str = Field(..., description="Exercise name as shown in the source app")
    category: str = Field(..., description="Garmin exercise_category enum value, e.g. 'squat'")
    exercise_name: str | None = Field(
        None,
        description="Garmin exercise_name within the category, e.g. 'barbell_back_squat'. "
                    "Leave null to prescribe the category alone (the watch shows the "
                    "category name) when no specific sub-exercise matches.",
    )
    sets: int = Field(..., ge=1, description="Number of working sets")
    reps: int | None = Field(
        None, description="Target reps per set; if a range is given, use the midpoint"
    )
    reps_low: int | None = None
    reps_high: int | None = None
    weight_kg: float | None = Field(
        None, description="Target weight in kilograms; null if bodyweight or unspecified"
    )
    duration_seconds: int | None = Field(
        None, description="For time-based sets (e.g. plank); leave null for rep-based sets"
    )
    rest_seconds: int | None = Field(
        None,
        description="Rest after each set, in seconds. Leave null unless the screenshot "
                    "explicitly shows a rest time \u2014 the downstream tool applies defaults.",
    )
    rest_after_seconds: int | None = Field(
        None,
        description="Rest after the exercise's last set, before the next exercise (inside "
                    "a superset/circuit: the pause before the next exercise of the round). "
                    "Leave null unless shown \u2014 the downstream tool applies a 2 min "
                    "default between exercises and none inside a round.",
    )
    per_side: bool = Field(
        False,
        description="True if the exercise is unilateral (one arm or one leg at a time, "
                    "doubled across both sides). Trigger words: 'per side', 'each side', "
                    "'one arm', 'single arm', 'single leg', 'split squat'.",
    )
    superset_with_next: bool = Field(
        False,
        description="True if this exercise is done back to back with the very NEXT "
                    "exercise in the list (a superset pair, or a circuit of 3+). Set it on "
                    "every exercise of the group except the last. Trigger: notes mention "
                    "'superset with <name of next exercise>' or a circuit.",
    )
    notes: str | None = None

    @model_validator(mode="after")
    def _validate_against_catalog(self) -> "StrengthExercise":
        if self.category not in categories():
            raise ValueError(
                f"category {self.category!r} not in Garmin catalog. "
                f"Allowed: {categories()}"
            )
        # exercise_name is optional: null => prescribe the category alone (valid on
        # Garmin, the watch shows the category label). Only validate it when provided.
        if self.exercise_name is not None:
            allowed = exercises_in(self.category)
            if allowed and self.exercise_name not in allowed:
                raise ValueError(
                    f"exercise_name {self.exercise_name!r} not in category {self.category!r}. "
                    f"Allowed: {allowed}"
                )
        return self


class Workout(BaseModel):
    name: str = Field(..., description="Workout name as shown in the source app")
    exercises: list[StrengthExercise]
