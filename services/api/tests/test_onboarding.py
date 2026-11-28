"""Onboarding steps (app/coach/onboarding.py, DESIGN.md §7 cold start): one question per
message, tap answers applied in code, injuries answered only explicitly. Keyless."""

from __future__ import annotations

from app.coach import onboarding
from app.coach.intake import IntakeTurn, answers_injuries, apply_updates
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID, ExperienceLevel, UserModel
from app.models.body import ActivityLevel


def _fresh() -> tuple[InMemoryRepository, UserModel]:
    repo = InMemoryRepository()
    return repo, repo.get_user_model(SINGLE_USER_ID)


def test_steps_are_in_order_with_their_own_chips():
    assert onboarding.STEP_KEYS == (
        "goal", "experience", "activity", "age", "sex", "body", "days_per_week",
        "training_days", "session_minutes", "equipment", "injuries",
    )
    for s in onboarding.STEPS:
        assert s.text.endswith("?") and s.text.count("?") == 1
        assert 2 <= len(s.choices) <= 8
    assert onboarding.step("training_days").multi is True


def test_experience_taps_map_to_levels():
    repo, user = _fresh()
    expected = {"new": "beginner", "some": "beginner", "few_years": "intermediate",
                "many_years": "advanced", "returning": "returning"}
    for value, level in expected.items():
        assert onboarding.apply_answer(repo, user, "experience", [value])
        assert user.experience_level == ExperienceLevel(level)


def test_unknown_or_client_side_values_answer_nothing():
    repo, user = _fresh()
    assert onboarding.apply_answer(repo, user, "goal", ["other"]) is None
    assert onboarding.apply_answer(repo, user, "equipment", ["pick"]) is None
    assert onboarding.apply_answer(repo, user, "injuries", ["explain"]) is None
    assert onboarding.apply_answer(repo, user, "days_per_week", ["lots"]) is None
    assert onboarding.apply_answer(repo, user, "nope", ["x"]) is None
    assert user.goals == [] and not user.equipment and user.constraints_asked is False


def test_training_days_are_the_declared_trait_the_planner_reads():
    repo, user = _fresh()
    onboarding.apply_answer(repo, user, "days_per_week", ["3"])
    ack = onboarding.apply_answer(repo, user, "training_days", ["tuesday", "thursday", "saturday"])
    assert ack == "Tuesday, Thursday and Saturday it is."
    from app.coach.profile import ProfileService

    inputs = ProfileService(repo).get_planning_inputs(SINGLE_USER_ID)
    assert inputs.training_days == ["Tuesday", "Thursday", "Saturday"]


def test_equipment_tap_sets_the_gym_preset():
    repo, user = _fresh()
    onboarding.apply_answer(repo, user, "equipment", ["dumbbells"])
    assert user.equipment == ["body only", "dumbbell"]
    assert onboarding.equipment_label(repo, user) == "Home with dumbbells"


def test_typed_injury_words_never_answer_injuries_by_themselves():
    # The model read nothing about injuries: "none" in the message doesn't count.
    turn = IntakeTurn.model_validate({"reply": "None of that, I just want a plan.",
                                      "updates": {"goals": ["lose fat"]}})
    assert answers_injuries(turn.updates) is False
    assert answers_injuries(IntakeTurn.model_validate(
        {"updates": {"injuries": ["knee"]}}).updates)
    assert answers_injuries(IntakeTurn.model_validate(
        {"updates": {"no_injuries": "true"}}).updates)


def test_typed_answers_report_the_steps_they_fill():
    _, user = _fresh()
    turn = IntakeTurn.model_validate({"updates": {
        "goals": ["build muscle"], "experience_level": "beginner", "days_per_week": "3x",
        "session_minutes": "45 min", "equipment": ["dumbbells"],
    }})
    assert set(apply_updates(user, turn.updates)) == {
        "goal", "experience", "days_per_week", "session_minutes", "equipment",
    }


def test_current_step_skips_what_is_known_and_reopens_from_recap():
    repo, user = _fresh()
    user.goals = ["get stronger"]
    user.experience_level = ExperienceLevel.intermediate
    user.age, user.sex = 40, "female"
    user.activity_level = ActivityLevel.light
    onboarding.apply_answer(repo, user, "body", ["skip"])
    inputs = onboarding.prepare(repo, user)
    assert onboarding.current_step(user, inputs).key == "days_per_week"
    onboarding.ask_again(user, "goal")
    assert onboarding.current_step(user, inputs).key == "goal"
    onboarding.apply_answer(repo, user, "goal", ["build_muscle"])
    assert user.onboarding_asking is None
    assert onboarding.current_step(user, inputs).key == "days_per_week"


def test_an_injury_that_says_none_is_a_no_not_a_body_part():
    # Seen live (mistral): injuries=["Nothing hurts and no injuries"] for "nothing hurts".
    _, user = _fresh()
    turn = IntakeTurn.model_validate({"updates": {"injuries": ["Nothing hurts and no injuries"]}})
    apply_updates(user, turn.updates)
    assert user.injuries == []
    assert answers_injuries(turn.updates), "it still answers the question: explicitly no"
    turn = IntakeTurn.model_validate({"updates": {"injuries": ["left knee"]}})
    apply_updates(user, turn.updates)
    assert user.injuries == ["left knee"]


def test_recap_says_only_what_is_true_of_the_answer():
    # Coach eval onboarding_home (2026-11-27): "Some, under a year" showed as "New to it",
    # and a typed goal stored as "general_fitness" showed as "General_fitness".
    repo, user = _fresh()
    onboarding.apply_answer(repo, user, "experience", ["some"])
    user.goals = ["general_fitness"]
    user.days_per_week, user.session_minutes, user.equipment = 2, 45, ["dumbbell"]
    r = onboarding.recap(user, onboarding.prepare(repo, user), repo)
    items = {i.step: i.value for i in r.items}
    assert items["experience"] == "Under a year"
    assert items["goal"] == "Get fitter overall"


# ---------------------------------------------------------------- connected history


def _measured(repo: InMemoryRepository, key: str, value, **metadata) -> None:
    from app.models import ProfileTrait, TraitSource, TraitStatus

    repo.save_trait(ProfileTrait(
        user_id=SINGLE_USER_ID, key=key, value=value, source=TraitSource.inferred_activity,
        confidence=0.8, status=TraitStatus.active, metadata=metadata,
    ))


def test_history_text_says_only_what_the_data_answers():
    assert onboarding.history_text({"days_per_week": 3, "training_days": ["Monday", "Wednesday", "Friday"],
                                    "session_minutes": 55, "equipment": ["barbell", "dumbbell"],
                                    "experience": "intermediate"}) == (
        "From your Garmin history: about 3 workouts a week, usually Mon, Wed and Fri, around "
        "55 minutes, mostly barbell and dumbbell work. I'd call that a few years of strength training. Right?")
    assert onboarding.history_text({"session_minutes": 40}) == (
        "From your Garmin history: around 40 minutes. Right?")
    assert onboarding.history_text({"experience": "returning"}).startswith(
        "From your Garmin history: it's been a while since your last workout")


def test_history_read_needs_enough_data_and_matching_days():
    repo, _ = _fresh()
    _measured(repo, "avg_sessions_per_week", 2.6)
    _measured(repo, "primary_training_days", ["Monday", "Thursday"])  # 2 days for ~3 a week
    _measured(repo, "experience_level", "beginner", span_weeks=4)  # too short to tell
    _measured(repo, "equipment_access", ["kettlebells", "bands"])
    read = onboarding.history_read(repo, SINGLE_USER_ID)
    assert read == {"days_per_week": 3, "equipment": ["kettlebell"]}


def test_measured_history_answers_nothing_until_confirmed():
    repo, user = _fresh()
    _measured(repo, "avg_sessions_per_week", 3.0)
    _measured(repo, "session_minutes", 50)
    inputs = onboarding.prepare(repo, user)
    assert user.days_per_week is None and user.session_minutes is None
    assert onboarding.current_step(user, inputs).key == "goal"
    onboarding.apply_answer(repo, user, "goal", ["get_fitter"])
    assert onboarding.current_step(user, inputs).key == onboarding.HISTORY
    assert onboarding.apply_answer(repo, user, onboarding.HISTORY, ["yes"])
    assert (user.days_per_week, user.session_minutes) == (3, 50)
    assert onboarding.current_step(user, inputs).key == "experience"
    # A second "Looks right" answers nothing (the confirm is settled).
    assert onboarding.apply_answer(repo, user, onboarding.HISTORY, ["yes"]) is None


def test_small_differences_are_not_conflicts():
    repo, user = _fresh()
    for key, value in (("days_per_week", ["4"]), ("session_minutes", ["60"])):
        onboarding.apply_answer(repo, user, key, value)
    _measured(repo, "avg_sessions_per_week", 3.0)
    _measured(repo, "session_minutes", 45)
    onboarding.prepare(repo, user)
    assert user.onboarding_conflicts == {}
    user2 = repo.get_user_model("other")
    user2.days_per_week, user2.session_minutes = 5, 90
    user2.onboarding_answered = ["days_per_week", "session_minutes"]
    for t in repo.list_traits(SINGLE_USER_ID):
        repo.save_trait(t.model_copy(update={"user_id": "other"}))
    onboarding.prepare(repo, user2)
    assert user2.onboarding_conflicts == {"days_per_week": 3, "session_minutes": 45}


def test_what_chat_read_from_a_message_answers_no_step():
    """"What's a good split for a beginner?" stored as a declared beginner by the chat
    analyzer (from_conversation, live 2026-11-27) must not skip the experience question."""
    from app.models import ProfileTrait, TraitSource, TraitStatus

    repo, user = _fresh()
    repo.save_trait(ProfileTrait(
        user_id=SINGLE_USER_ID, key="experience_level", value="beginner",
        source=TraitSource.declared, confidence=0.9, status=TraitStatus.active,
        metadata={"from_conversation": True},
    ))
    onboarding.apply_answer(repo, user, "goal", ["build_muscle"])
    inputs = onboarding.prepare(repo, user)
    assert user.experience_level is None
    assert onboarding.current_step(user, inputs).key == "experience"


def test_age_and_sex_taps_and_a_typed_age():
    repo, user = _fresh()
    assert onboarding.apply_answer(repo, user, "age", ["60_69"]) == "Thanks."
    assert (user.age, user.age_group()) == (None, "60_69")
    onboarding.apply_answer(repo, user, "age", ["47"])
    assert (user.age, user.age_group()) == (47, "45_59")
    assert onboarding.apply_answer(repo, user, "age", ["7"]) is None
    assert onboarding.apply_answer(repo, user, "sex", ["unsaid"]) == "Thanks."
    assert user.sex is None and "sex" in user.onboarding_answered, "not saying is an answer"
    onboarding.apply_answer(repo, user, "sex", ["female"])
    assert user.sex == "female"
    items = {i.step: i.value for i in onboarding.recap(user, onboarding.prepare(repo, user)).items}
    assert (items["age"], items["sex"]) == ("47", "Female")


def test_a_picked_age_range_stays_a_range():
    """Coach eval onboarding_home: the athlete picked "30 to 44", a later typed answer went
    to the model, which filled age 37 from it, and the recap said "Age: 37"."""
    from app.coach.intake import IntakeUpdates
    from app.models import ProfileTrait, TraitSource, TraitStatus

    repo, user = _fresh()
    onboarding.apply_answer(repo, user, "age", ["30_44"])
    apply_updates(user, IntakeUpdates(age=37))
    assert (user.age, user.age_band) == (None, "30_44")
    # A declared age trait inside the same answer doesn't turn it into a number either.
    repo.save_trait(ProfileTrait(key="age", value=37, source=TraitSource.declared,
                                 status=TraitStatus.active, confidence=1.0))
    items = {i.step: i.value for i in onboarding.recap(user, onboarding.prepare(repo, user)).items}
    assert items["age"] == "30 to 44"
    # A real correction outside the range is taken.
    apply_updates(user, IntakeUpdates(age=52))
    assert user.age == 52 and user.age_group() == "45_59"


def test_optional_steps_never_hold_back_the_recap():
    """Everything else typed in one message: the recap, not "how active are you?" (live
    test_everything_in_one_message_skips_to_the_recap, 2026-11-28)."""
    repo, user = _fresh()
    user.goals = ["get stronger"]
    user.experience_level = ExperienceLevel.intermediate
    user.age, user.sex = 40, "female"
    user.days_per_week, user.session_minutes = 3, 45
    user.equipment, user.constraints_asked = ["barbell"], True
    onboarding.save_training_days(repo, user, ["Monday", "Wednesday", "Friday"])
    inputs = onboarding.prepare(repo, user)
    assert onboarding.current_step(user, inputs) is None
    items = {i.step: i.value for i in onboarding.recap(user, inputs, repo).items}
    assert (items["activity"], items["body"]) == ("Not said", "Not said")
    onboarding.ask_again(user, "body")
    assert onboarding.current_step(user, inputs).key == "body", "tap the recap line to add"
