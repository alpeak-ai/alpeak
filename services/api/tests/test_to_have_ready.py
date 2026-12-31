"""What to have at hand before an exercise (Exercise.to_have_ready), said in the live workout
before two exercises done back to back."""

import re
from pathlib import Path

import pytest

from app.data.exercise_db import get_catalog
from app.models import Prescription

#: Never in a workout the planner builds, or nothing to fetch: the app says nothing for them.
_UNSAID = {"strongman kit", "sled", "cones or hurdles", "rope", "training partner", "neck harness",
           "pool", "balance board", "wrist roller"}


@pytest.mark.parametrize(("exercise_id", "ready"), [
    ("dumbbell_bench_press", ["dumbbell", "bench"]),
    ("bulgarian_split_squat", ["dumbbell", "bench"]),  # the bench is only in its steps
    ("hip_thrust", ["barbell", "bench"]),
    ("step_up", ["dumbbell", "bench"]),  # "a box or bench": one of them is enough
    ("ez_bar_skullcrusher", ["ez bar", "bench"]),
    ("seated_cable_row", ["cable"]),
    ("wall_sit", []),  # "no lower than a chair seat" is not a chair to fetch
    ("not_in_the_catalog", []),
])
def test_what_an_exercise_takes(exercise_id, ready):
    assert Prescription(exercise_id=exercise_id, display_name="x").model_dump()["equipment"] == ready


def test_the_app_has_a_word_for_all_of_it():
    words = (Path(__file__).parents[3] / "apps/web/src/lib/equipment.ts").read_text(encoding="utf-8")
    said = set(re.findall(r"^  '?([a-z -]+)'?: t`", words, re.MULTILINE)) | {"dumbbell", "kettlebell"}
    kinds = {k for ex in get_catalog().all() for k in ex.to_have_ready}
    assert kinds - said == _UNSAID
