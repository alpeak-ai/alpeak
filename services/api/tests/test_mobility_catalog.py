"""The stretches and mobility moves mobility sessions are built from (packages/exercise-db,
category "mobility"): our own writing, enough for a whole session at home, from a chair
and for every region, and never offered as a swap for a lift. Real catalog, no mocks."""

from __future__ import annotations

from app.coach import novelty, planner
from app.data.exercise_db import get_catalog
from app.models import UserModel

STRETCHES = {
    "kneeling_hip_flexor_stretch", "standing_hip_flexor_stretch", "lying_figure_four_stretch",
    "seated_figure_four_stretch", "lying_hamstring_stretch", "seated_hamstring_stretch",
    "downward_dog", "wall_calf_stretch", "standing_quad_stretch", "doorway_chest_stretch",
    "seated_chest_opener", "childs_pose", "thread_the_needle", "cobra", "knee_hug",
    "lying_spinal_twist", "standing_side_bend", "seated_side_bend", "butterfly_stretch",
    "neck_side_stretch", "deep_squat_hold", "belly_breathing", "standing_forward_fold",
}


def test_every_stretch_is_a_body_weight_hold_for_beginners():
    catalog = get_catalog()
    for ex_id in STRETCHES:
        ex = catalog.get(ex_id)
        assert ex is not None, ex_id
        assert ex.category == "mobility" and ex.equipment == "body only" and not ex.needs, ex_id
        assert ex.level == "beginner" and ex.force == "static", ex_id
        assert ex.movement_pattern is not None and ex.movement_pattern.value == "other", ex_id


def test_enough_chair_stretches_for_a_seated_session():
    seated = {ex.id for ex in get_catalog().all() if ex.category == "mobility" and ex.seated}
    assert {"seated_figure_four_stretch", "seated_hamstring_stretch", "seated_chest_opener",
            "seated_side_bend", "neck_side_stretch", "belly_breathing"} <= seated


def test_a_stretch_swaps_for_a_stretch_and_a_lift_never_for_a_stretch():
    catalog = get_catalog()
    user = UserModel(user_id="u", equipment=["body only"])
    for ex_id, want_mobility in (("single_leg_balance", False), ("lying_hamstring_stretch", True)):
        found = planner.alternatives_for(catalog.get(ex_id), catalog, user, None,
                                         novelty.History(), taken=set(), focuses=set(), limit=5)
        assert found and all((c.category == "mobility") == want_mobility for c in found), (ex_id, found)
