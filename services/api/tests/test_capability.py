"""Capability ladders (DESIGN.md §5 capability model): the curated ladders, measuring a rung
from performed sets, what the athlete says, and the one-rung-up rule in every pick."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import capability, planner, session_edit
from app.coach.adaptation import _named_substitute
from app.data.exercise_db import get_catalog
from app.models import PlanningInputs, UserModel
from app.models.common import SINGLE_USER_ID

CATALOG = get_catalog()
TODAY = date(2026, 11, 26)


def ex(ex_id: str):
    found = CATALOG.get(ex_id)
    assert found is not None, ex_id
    return found


# ------------------------------------------------------------------ the ladders
def test_every_ladder_exercise_is_in_the_catalog_once():
    seen: dict[str, str] = {}
    assert 12 <= len(capability.FAMILIES) <= 18
    for fam in capability.FAMILIES:
        assert len(fam.rungs) == len(fam.rung_names) >= 3, fam.key
        assert all(fam.rungs), f"{fam.key} has an empty rung"
        assert all(0 <= r <= fam.top for r in fam.entry), fam.key
        assert fam.entry[0] <= fam.entry[1] <= fam.entry[2], fam.key
        for ids in fam.rungs:
            for ex_id in ids:
                assert CATALOG.get(ex_id) is not None, f"{fam.key}: {ex_id} not in catalog"
                assert ex_id not in seen, f"{ex_id} on {seen.get(ex_id)} and {fam.key}"
                seen[ex_id] = fam.key


def test_every_ladder_has_an_everyday_title():
    """The Level screen names each family in everyday words (TITLES), so a new family
    can't reach the athlete as "vertical pull" or "hinge"."""
    assert set(capability.TITLES) == {f.key for f in capability.FAMILIES}
    assert capability.title("vertical_pull") == "Pull-ups"


def test_vertical_pull_ladder_runs_from_scapular_pull_up_to_one_arm_chin_up():
    order = [capability.place(i).rung for i in (
        "scapular_pull_up", "band_assisted_pull_up", "chin_up", "pull_up",
        "weighted_pull_ups", "muscle_up", "one_arm_chin_up")]
    assert order == sorted(order) and len(set(order)) == 7


# ------------------------------------------------------------------ measuring
def _sets(name: str, weeks_ago: list[int], reps: int, weight: float | None = None):
    return [capability.PerformedSet(name, TODAY - timedelta(weeks=w), reps, weight)
            for w in weeks_ago for _ in range(3)]


def test_current_rung_is_the_highest_done_lately_with_best_reps_and_trend():
    sets = (_sets("Band Assisted Pull-Up", [40, 38, 36], 8)
            + _sets("Chin-Up", [6, 4, 2], 5) + _sets("Chin-Up", [1], 9)
            + _sets("Pull Up", [3], 1))  # one try at a pull-up is not their rung yet
    got = capability.measure(sets, TODAY)["vertical_pull"]
    assert got["rung_name"] == "chin-up"
    assert got["best_reps"] == 9 and got["sessions"] == 4
    assert got["trend"] == "up"  # band-assisted a year ago, chin-ups now
    assert got["ready"] is True


def test_older_history_counts_one_rung_down():
    got = capability.measure(_sets("Pull-Up", [30, 28, 26], 8), TODAY)["vertical_pull"]
    assert got["rung_name"] == "chin-up" and got["recent"] is False and not got["ready"]


def test_a_set_without_reps_on_the_same_day_does_not_crash():
    """Production (Bugsink, 2026-11-28): sorting (day, reps, ...) rows raised TypeError
    when one set that day had reps and another (a timed set, a watch row) had none."""
    sets = _sets("Chin-Up", [3, 2, 1], 6) + [
        capability.PerformedSet("Chin-Up", TODAY - timedelta(weeks=1), None, None)]
    got = capability.measure(sets, TODAY)["vertical_pull"]
    assert got["rung_name"] == "chin-up" and got["best_reps"] == 6


def test_loaded_lifts_record_e1rm_and_never_lower_the_entry_rung():
    sets = _sets("Dumbbell Bench Press", [3, 2, 1], 10, 24.0)
    got = capability.measure(sets, TODAY)["bench_press"]
    assert got["rung"] == 0 and got["best_e1rm_kg"] == 32.0
    # Dumbbells by choice: a barbell bench is still within reach of an intermediate.
    levels = capability.levels_for({"bench_press": got}, "intermediate")
    assert levels["bench_press"].rung == 1
    # But bodyweight skills: a band on the pull-up says what they can do.
    pulls = capability.measure(_sets("Band Assisted Pull-Up", [3, 2, 1], 8), TODAY)
    assert capability.levels_for(pulls, "advanced")["vertical_pull"].rung == 1


# ------------------------------------------------------------------ what they say
@pytest.mark.parametrize("heard, family, rung_name, reps", [
    ([("pull-ups", 10)], "vertical_pull", "pull-up", 10),
    ([("pull-up", 0)], "vertical_pull", "chin-up", 0),
    ([("push ups", 20), ("pistol squat", 0)], "push_up", "push-up", 20),
    ([("dips", 3)], "dip", "parallel-bar dip", 3),
    ([("pull-ups", 10), ("muscle up", 0)], "vertical_pull", "pull-up", 10),
])
def test_stated_capabilities(heard, family, rung_name, reps):
    """What they can do, as the model read it ("I can do 10 pull-ups" -> can_do
    pull-ups, 10; "I can't do a pull-up yet" -> reps 0)."""
    from app.coach.heard import Heard

    items = [Heard(kind="can_do", exercise=ex, reps=n) for ex, n in heard]
    got = capability.stated_capabilities(items)[family]
    assert (got["rung_name"], got["reps"], got["source"]) == (rung_name, reps, "declared")


def test_only_can_do_items_with_a_ladder_exercise_count():
    from app.coach.heard import Heard

    assert capability.stated_capabilities([
        Heard(kind="like", exercise="pull-ups"), Heard(kind="can_do", exercise="squat"),
        Heard(kind="can_do")]) == {}


# ------------------------------------------------------------------ the rule
def _screen(experience="intermediate", caps=None, push="moderate", asked=()):
    user = UserModel(user_id=SINGLE_USER_ID, experience_level=experience,
                     equipment=["barbell", "dumbbell", "machine", "cable", "body only"])
    inputs = PlanningInputs(capabilities=caps or {}, coaching_push=push)
    return session_edit.Screen.for_user(user, inputs=inputs, asked=asked)


BAND = {"vertical_pull": {"rung": 1, "source": "measured", "ready": False}}
PULL_UP = {"vertical_pull": {"rung": 3, "source": "measured", "ready": True}}


def test_one_rung_up_is_a_flagged_stretch_two_needs_asking_three_never():
    s = _screen(caps=BAND)
    assert s.why_not(ex("chin_up")) is None
    assert "stretch" in (s.stretch_note(ex("chin_up")) or "")
    assert "only if they ask" in (s.why_not(ex("pull_up")) or "")
    assert "too far" in (s.why_not(ex("one_arm_chin_up")) or "")
    asked = _screen(caps=BAND, asked=["pull-ups"])
    assert asked.why_not(ex("pull_up")) is None
    assert "asked" in (asked.stretch_note(ex("pull_up")) or "")
    # Asking doesn't make a one-arm chin-up sensible for someone on a band.
    assert asked.why_not(ex("one_arm_chin_up")) is not None
    assert "too far" in (_screen(caps=BAND, asked=["one arm chin up"]).why_not(
        ex("one_arm_chin_up")) or "")


def test_push_low_holds_back_stretches_unless_asked():
    assert "hold back" in (_screen(caps=BAND, push="low").why_not(ex("chin_up")) or "")
    assert _screen(caps=BAND, push="low", asked=["chin ups"]).why_not(ex("chin_up")) is None


def test_no_history_uses_the_experience_entry_rung():
    beginner, advanced = _screen("beginner"), _screen("advanced")
    assert beginner.why_not(ex("band_assisted_pull_up")) is None
    assert beginner.why_not(ex("muscle_up")) is not None
    assert advanced.why_not(ex("muscle_up")) is None  # weighted pull-up rung + one
    assert advanced.why_not(ex("one_arm_chin_up")) is not None  # two up, not asked


def test_measured_rung_beats_the_experience_word():
    # An "advanced" lifter still on a band for pull-ups doesn't get muscle-ups.
    assert _screen("advanced", BAND).why_not(ex("muscle_up")) is not None
    # A "beginner" who does 8 strict pull-ups can stretch to weighted ones.
    assert _screen("beginner", PULL_UP).why_not(ex("weighted_pull_ups")) is None


def test_find_exercises_lists_within_rung_first_and_flags_the_stretch():
    found = session_edit.find_exercises(CATALOG, _screen(caps=BAND), pattern="vertical_pull",
                                        query="chin", limit=30)
    names = [f["exercise"] for f in found]
    assert "One Arm Chin-Up" not in names
    chin = next(f for f in found if f["exercise"] == "Chin-Up")
    assert chin["stretch"].startswith("one rung above their band-assisted pull-up")


def test_a_substitute_is_never_a_higher_rung():
    sub = _named_substitute(CATALOG, ex("chin_up"))
    assert sub is not None
    p = capability.place(sub)
    assert p is None or p.family.key != "vertical_pull" or p.rung <= 2


def test_planner_stretch_follows_push_and_readiness():
    user = UserModel(user_id=SINGLE_USER_ID, experience_level="intermediate", days_per_week=3,
                     equipment=["body only", "dumbbell"], goals=["get stronger"])
    for push, want in (("low", 0), ("moderate", 1), ("high", 1)):
        c = planner._constraints_for(user, PlanningInputs(capabilities=PULL_UP,
                                                          coaching_push=push))
        assert len(c.stretch_ids) == want, push
    # Not ready (few reps, or assumed): no stretch at all.
    c = planner._constraints_for(user, PlanningInputs(capabilities={
        "vertical_pull": {"rung": 3, "source": "measured", "ready": False}}))
    assert not c.stretch_ids
    plan = planner.generate_plan(user, CATALOG, inputs=PlanningInputs(capabilities=PULL_UP))
    stretched = [p for s in plan.all_sessions() for p in s.prescriptions
                 if p.notes and p.notes.startswith("A step harder than")]
    assert stretched and {p.exercise_id for p in stretched} == {"weighted_pull_ups"}
    levels = capability.levels_for(PULL_UP, "intermediate")
    for s in plan.all_sessions():
        for p in s.prescriptions:
            v = capability.judge(ex(p.exercise_id), levels)
            assert v.gap <= (1 if p.exercise_id == "weighted_pull_ups" else 0), p.display_name


def test_band_reads_what_they_can_do():
    assert capability.band(capability.levels_for(
        {"vertical_pull": {"rung": 4, "source": "measured"},
         "dip": {"rung": 3, "source": "declared"}}, None)) == "advanced"
    assert capability.band(capability.levels_for({}, "advanced")) is None


@pytest.mark.parametrize("who,kept_out,kept_in", [
    ({"injuries": ["my knees ache on descents"]}, "outdoor_run", "pike_push_up"),
    ({"injuries": ["wrist"]}, "wall_handstand_hold", "outdoor_run"),
    ({"body_mass_kg": 130, "height_cm": 175}, "run_walk", "brisk_walk"),
    ({"body_mass_kg": 130, "height_cm": 175}, "pike_push_up", "brisk_walk"),
    ({"life_stage": "after_birth"}, "outdoor_run", "brisk_walk"),
    ({"age": 72}, "wall_walk", "run_walk"),
])
def test_runs_and_handstands_stay_away_from_who_they_could_hurt(who, kept_out, kept_in):
    from app.coach import planner

    user = UserModel(user_id="u", equipment=["body only"], **who)
    constraints = planner._constraints_for(user, None)
    catalog = get_catalog()
    assert not constraints.option_ok(catalog.get(kept_out))
    assert constraints.option_ok(catalog.get(kept_in))
