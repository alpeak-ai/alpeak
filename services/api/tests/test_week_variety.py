"""A week isn't the same few exercises under other names, whoever it is for: what someone
likes comes first and not alone (selection.liked_first.v1), and exercises that look alike
come up as often as their taste for new exercises allows (novelty.week_mix.v1).

On 2026-12-28 a member who liked "Dumbbell", with new exercises on High, had rear lunges in
all three workouts, three dumbbell triceps extensions, two dumbbell rows in one workout and
next to no barbells, machines or cables. Keyless, in memory.
"""

from __future__ import annotations

import itertools
from collections import Counter
from datetime import date

import pytest

from app.coach import planner, programme_writer, taste_rework
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID, UserModel
from app.models.profile import PlanningInputs, ProfileTrait, TraitSource, TraitStatus
from app.models.structured_profile import EQUIPMENT_PRESETS
from app.models.user import ExperienceLevel
from tests.test_programme_writer import Scripted, _brief, _draft, _e, _programme

CATALOG = get_catalog()
START = date(2026, 12, 7)  # a Monday
BIG = {"squat", "hinge", "horizontal_push", "vertical_push", "horizontal_pull"}


def _user(goal="build muscle", level=ExperienceLevel.intermediate, days=3, minutes=60, **kw):
    return UserModel(user_id=SINGLE_USER_ID, goals=[goal], experience_level=level, age=35,
                     days_per_week=days, session_minutes=minutes, constraints_asked=True,
                     equipment=list(EQUIPMENT_PRESETS["full_gym"]), **kw)


def _week(user, **inputs):
    plan = planner.generate_plan(user, CATALOG, start=START, from_day=START,
                                 inputs=PlanningInputs(**inputs))
    week = next(w for w in plan.blocks[0].weeks if w.index == 2)
    return [[ex for p in s.prescriptions if (ex := CATALOG.get(p.exercise_id)) is not None
             and ex.category in planner.LIFTING] for s in week.sessions]


@pytest.mark.parametrize("gear", ["dumbbell", "barbell", "machine", "cable"])
def test_equipment_they_like_comes_first_and_not_alone(gear):
    for goal, level, days in itertools.product(
            ("build muscle", "general fitness", "lose weight"), ExperienceLevel, (3, 4)):
        week = _week(_user(goal, level, days), preferred_equipment=[gear])
        who = f"{goal} {level.value} {days} days, likes {gear}"
        kinds = {ex.equipment for day in week for ex in day}
        assert gear in kinds and len(kinds - {"body only"}) >= 3, f"{who}: {kinds}"
        by_movement: dict[str, list] = {}
        for ex in itertools.chain(*week):
            if ex.movement_pattern.value in BIG:
                by_movement.setdefault(ex.movement_pattern.value, []).append(ex)
        for movement, done in by_movement.items():
            if len(done) > 1:
                assert len({ex.equipment for ex in done}) > 1, \
                    f"{who}: {movement} is only {[ex.name for ex in done]}"


@pytest.mark.parametrize("appetite, most", [("moderate", 2), ("high", 1)])
def test_a_new_programme_does_not_repeat_what_looks_alike(appetite, most):
    likes = (["Arnold Dumbbell Press"], ["Decline Barbell Bench Press", "Wide-Grip Lat Pulldown"], [])
    for goal, level, days, liked, gear in itertools.product(
            ("build muscle", "general fitness"), ExperienceLevel, (2, 3), likes, ([], ["dumbbell"])):
        week = _week(_user(goal, level, days, preferred_exercises=liked),
                     preferred_equipment=gear, novelty_appetite=appetite)
        who = f"{goal} {level.value} {days} days, likes {liked} {gear}"
        if level == ExperienceLevel.beginner:
            most = 2  # fewer well-known exercises at their level
        # Pulldowns are all there is for someone who can't do pull-ups yet, and the well-known
        # lunges are done with dumbbells: those only have to be different exercises.
        looks = Counter(planner.looks_like(ex) for day in week for ex in day
                        if ex.movement_pattern.value not in ("vertical_pull", "lunge"))
        names = Counter(ex.name for day in week for ex in day
                        if ex.movement_pattern.value != "vertical_pull")
        assert max(names.values()) <= most, f"{who}: {names.most_common(2)}"
        assert max(looks.values()) <= most, f"{who}: {looks.most_common(2)}"
        for day in week:
            here = Counter(planner.looks_like(ex) for ex in day)
            assert max(here.values()) == 1, f"{who}: {[ex.name for ex in day]}"


def test_a_programme_for_getting_stronger_keeps_its_main_lifts():
    names = Counter(ex.id for day in _week(
        _user("get stronger", preferred_exercises=["Barbell Bench Press"]),
        novelty_appetite="high") for ex in day)
    assert names["barbell_bench_press"] >= 2


def test_the_next_programme_does_not_keep_the_same_exercise_every_day():
    user, bench = _user(), "dumbbell_bench_press"
    history = planner.novelty.History(
        previous=frozenset({bench}), familiar=frozenset({bench}),
        slots={planner.novelty.slot_key(d, "horizontal_push"): bench for d in range(3)})
    for appetite, most in (("low", 3), ("high", 1)):
        plan = planner.generate_plan(user, CATALOG, start=START, from_day=START, history=history,
                                     inputs=PlanningInputs(novelty_appetite=appetite))
        week = next(w for w in plan.blocks[0].weeks if w.index == 2)
        assert sum(p.exercise_id == bench for s in week.sessions
                   for p in s.prescriptions) == most, appetite


@pytest.mark.parametrize("dislike, out, stays", [
    ("Dumbbell Incline Row", "Chest-Supported Dumbbell Row", "One-Arm Dumbbell Row"),
    ("Cable Crunch", "Cable Seated Crunch", "Pallof Press"),
])
def test_a_dislike_covers_the_same_exercise_under_another_name(dislike, out, stays):
    by_name = {ex.name: ex for ex in CATALOG.all()}
    rules = planner._constraints_for(_user(dislikes=[dislike]), None)
    assert not rules.option_ok(by_name[out]) and rules.option_ok(by_name[stays])
    # Unless they like that version.
    liked = planner._constraints_for(
        _user(dislikes=["Cable Crunch"], preferred_exercises=["Cable Seated Crunch"]), None)
    assert liked.option_ok(by_name["Cable Seated Crunch"])


# ------------------------------------------------------------- the programme the model writes
def _alike_days(row="One-Arm Dumbbell Row"):
    return [("Monday", [_e("Goblet Squat"), _e("Chest-Supported Dumbbell Row"), _e(row)]),
            ("Wednesday", [_e("Dumbbell Bench Press"), _e("Romanian Deadlift")]),
            ("Friday", [_e("Leg Press"), _e("Lat Pulldown")])]


def test_a_written_programme_with_lookalikes_goes_back_and_still_stands():
    user, sound = _user(), _programme(*_alike_days("Seated Cable Row"))
    draft = _draft(user)
    gw = Scripted(_programme(*_alike_days()), sound)
    out = programme_writer.write(gw, CATALOG, user, draft)
    said = gw.asked[1]["messages"][-1]["content"]
    assert out.tries == 2 and "One-Arm Dumbbell Row" in said and "feel the same" in said
    # Nothing better comes: it is a sound programme, so they get it.
    out = programme_writer.write(Scripted(*[_programme(*_alike_days())] * 3), CATALOG, user, draft)
    assert out.tries == 3


def test_the_model_knows_how_much_variety_they_asked_for():
    for appetite, says in (("high", "a lot of variety"), ("low", "few changes")):
        b = _brief(_user(), PlanningInputs(novelty_appetite=appetite))
        assert says in programme_writer._system(b)


# ----------------------------------------------------------------- the workouts already planned
def _rework(plan, **traits):
    repo = InMemoryRepository()
    repo.save_user_model(_user())
    repo.save_plan(plan)
    for key, value in traits.items():
        repo.save_trait(ProfileTrait(user_id=SINGLE_USER_ID, key=key, value=value, confidence=1.0,
                                     source=TraitSource.declared, status=TraitStatus.active))
    done = taste_rework.rework(repo, CATALOG, plan, START)
    week = next(w for w in (done.plan if done else plan).blocks[0].weeks if w.index == 2)
    return [CATALOG.get(p.exercise_id) for s in week.sessions for p in s.prescriptions]


def test_liking_equipment_does_not_swap_every_exercise_to_it():
    plan = planner.generate_plan(_user(), CATALOG, start=START, from_day=START)
    kinds = Counter(ex.equipment for ex in _rework(plan, preferred_equipment=["dumbbell"]) if ex)
    assert kinds["dumbbell"] and len(kinds) >= 4 and kinds["barbell"] >= 2, kinds


def test_asking_for_variety_changes_the_lookalikes_already_planned():
    plan = planner.generate_plan(_user(), CATALOG, start=START, from_day=START)
    rows = {"one_arm_dumbbell_row": "One-Arm Dumbbell Row"}
    for s in plan.all_sessions():  # the same row in every workout
        for p in s.prescriptions:
            if CATALOG.get(p.exercise_id).movement_pattern.value == "horizontal_pull":
                (p.exercise_id, p.display_name), = rows.items()
    before = [ex.id for ex in _rework(plan, novelty_appetite="moderate") if ex]
    after = [ex.id for ex in _rework(plan, novelty_appetite="high") if ex]
    assert before.count("one_arm_dumbbell_row") == 3 and after.count("one_arm_dumbbell_row") == 1
