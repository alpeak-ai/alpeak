"""Kit beyond the equipment kinds (`Exercise.needs`): a plan for someone with no kit never
asks for a sled, a bar, a box or a ball; a home athlete can say they have a pull-up bar or
a bench; a gym has everything."""

from __future__ import annotations

from app.data.exercise_db import fits, get_catalog, kit_for
from app.models.profile import equipment_kinds


def _ex(ex_id: str):
    ex = get_catalog().get(ex_id)
    assert ex is not None, ex_id
    return ex


def test_body_weight_alone_has_no_kit():
    for ex_id in ("sled_push", "pull_up", "front_box_jump", "medicine_ball_chest_pass",
                  "inverted_row_with_straps", "parallel_bar_dip", "battling_ropes"):
        assert not fits(_ex(ex_id), ["body only"]), ex_id
    for ex_id in ("push_up", "incline_push_up", "bodyweight_squat", "plank", "bench_dips"):
        assert fits(_ex(ex_id), ["body only"]), ex_id


def test_a_gym_has_every_kit():
    gym = ["barbell", "dumbbell", "machine", "cable", "kettlebell", "body only"]
    assert kit_for(gym) is None
    assert all(fits(_ex(i), gym) for i in ("sled_push", "pull_up", "front_box_jump"))


def test_home_kit_the_athlete_says_they_have():
    home = ["dumbbell", "body only"]
    assert not fits(_ex("pull_up"), home)
    assert fits(_ex("pull_up"), [*home, "pull-up bar"])
    assert not fits(_ex("sled_push"), [*home, "pull-up bar"])
    # A barbell set-up at home comes with a bench and plates.
    assert fits(_ex("one_arm_flat_bench_dumbbell_flye"), ["barbell", "dumbbell", "body only"])


def test_mislabelled_loaded_lifts_need_their_real_equipment():
    assert _ex("trap_bar_deadlift").equipment == "barbell"
    assert not any(fits(_ex(i), ["body only"])
                   for i in ("trap_bar_deadlift", "close_grip_push_up_off_of_a_dumbbell"))


def test_people_can_name_their_home_kit():
    assert equipment_kinds("Dumbbells, a pull-up bar and a bench") == [
        "dumbbell", "pull-up bar", "bench"]
    assert equipment_kinds("bench press at the gym") == []
