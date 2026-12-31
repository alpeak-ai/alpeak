"""Bodyweight exercises people also do with a weight (a Russian twist holding a plate, 2026-12-27):
the weight is offered, never asked for, and logging one never reads as the exercise being too hard."""

from datetime import date

from app.coach import calibration
from app.data.exercise_db import get_catalog
from app.models import Actual, Block, IntensityType, Plan, Prescription, Session, Week
from app.models.effort import is_bodyweight
from app.routers.plans import _option


def _p(exercise_id: str) -> Prescription:
    ex = get_catalog().get(exercise_id)
    assert ex is not None, exercise_id
    return Prescription(exercise_id=ex.id, display_name=ex.name, rep_low=8, rep_high=12,
                        intensity_type=IntensityType.bodyweight)


def test_the_weight_is_offered_and_stays_optional():
    for exercise_id in ("russian_twist", "pull_up", "push_up", "weighted_crunches"):
        p = _p(exercise_id)
        assert p.can_add_weight and not p.needs_weight and p.guess_kg is None, exercise_id
        ex = get_catalog().get(exercise_id)
        assert _option(ex, Plan(user_id="u", title="p", blocks=[]), "s1").can_add_weight
    for exercise_id in ("plank", "wall_push_up", "band_pull_apart", "barbell_back_squat"):
        assert not _p(exercise_id).can_add_weight, exercise_id


def test_timed_sets_take_a_weight_too():
    def timed(exercise_id: str) -> Prescription:
        return _p(exercise_id).model_copy(update={"rep_low": None, "rep_high": None, "work_seconds": 40})

    for exercise_id in ("russian_twist", "kettlebell_swing"):
        p = timed(exercise_id)
        assert p.can_add_weight and not p.needs_weight, exercise_id
    assert timed("russian_twist").cue == "Keep moving for 40 s"
    assert timed("plank").cue == "Hold steady for 40 s"
    for exercise_id in ("plank", "rowing_machine"):
        assert not timed(exercise_id).can_add_weight, exercise_id


def test_another_exercise_picked_takes_its_weight_from_the_slot():
    def picked(exercise_id: str, slot: Prescription):
        plan = Plan(user_id="u", title="p", blocks=[Block(name="b", goal="get fit", weeks=[Week(index=0, sessions=[
            Session(id="s1", date=date(2026, 12, 7), focus="core", prescriptions=[slot])])])])
        o = _option(get_catalog().get(exercise_id), plan, "s1", slot)
        return o.weighted, o.can_add_weight

    reps = _p("push_up")
    timed = reps.model_copy(update={"rep_low": None, "rep_high": None, "work_seconds": 40})
    # (asked for a weight, offered one)
    assert [picked(e, reps) for e in ("goblet_squat", "russian_twist", "plank")] == [(True, False), (False, True), (False, False)]
    assert [picked(e, timed) for e in ("goblet_squat", "russian_twist", "rowing_machine")] == [(False, True), (False, True), (False, False)]


def test_only_bodyweight_exercises_offer_it():
    offered = [e for e in get_catalog().everything() if e.can_add_weight]
    assert offered and all(is_bodyweight(_p(e.id)) for e in offered)


def test_fewer_reps_with_added_weight_keep_the_exercise():
    def moved(weight_kg: float | None) -> int:
        done, ahead = _p("push_up"), _p("push_up")
        plan = Plan(user_id="u", title="p", blocks=[
            Block(name="b", goal="get fit", weeks=[Week(index=0, sessions=[
                Session(id="s1", date=date(2026, 12, 7), focus="push", prescriptions=[done]),
                Session(id="s2", date=date(2026, 12, 9), focus="push", prescriptions=[ahead])])])])
        return calibration.calibrate(plan, "s1", {done.id: Actual(sets=3, reps=5, weight_kg=weight_kg)},
                                     get_catalog(), None)

    assert moved(None) == 1
    assert moved(10) == 0
