"""A typed setup message is heard once and kept (app/coach/setup_turn.py, DESIGN.md §7).

From the first outside tester's setup (2026-11-29): an activity answer in their own words
was "noted" and then asked again, "3kg dumbbells" said at the injuries question was lost,
a sport they do went nowhere, and the coach promised accessible workouts the plan didn't
have. Pinned here on the real repository and models, with the model's reading given as
data (no model call, no mocks).
"""

from __future__ import annotations

from app.coach import coach_notes, onboarding, plan_brief, reply_guard, setup_turn
from app.coach.heard import Heard
from app.coach.intake import (
    IntakeTurn,
    apply_updates,
    dumbbell_kg,
    equipment_kinds,
    unread_steps,
)
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID, UserModel
from app.models.body import ActivityLevel, valid_activity_level
from app.models.structured_profile import EQUIPMENT_PRESET_KEY


def _turn(**updates) -> IntakeTurn:
    return IntakeTurn.model_validate({"updates": updates})


# ------------------------------------------------------------------ kit in their words


def test_kit_with_sizes_and_plurals_is_kit():
    assert equipment_kinds("3kg dumbbells") == ("dumbbell",)
    assert equipment_kinds("a pair of light dumbbells") == ("dumbbell",)
    assert equipment_kinds("Resistance bands") == ("bands",)
    assert equipment_kinds("pull-up bar") == ("pull-up bar",)
    assert equipment_kinds("yoga mat") == ()


def test_the_dumbbell_weight_is_kept_and_only_the_dumbbells():
    assert dumbbell_kg("I have bands and 3kg dumbbells") == 3.0
    assert dumbbell_kg("dumbbells up to 12.5kg") == 12.5
    assert dumbbell_kg("two 10 lb dumbbells") == 4.5
    assert dumbbell_kg("I weigh 80 kg, and I have dumbbells") is None


def test_3kg_dumbbells_typed_at_another_question_extend_the_kit():
    repo = InMemoryRepository()
    user = UserModel(user_id=SINGLE_USER_ID, equipment=["bands", "body only"])
    message = "My knee hurts when I run. I also have 3kg dumbbells."
    filled = setup_turn.apply_turn(repo, user, _turn(equipment=["3kg dumbbells"]), message)
    assert "equipment" in filled
    assert user.equipment == ["bands", "body only", "dumbbell"]
    assert user.dumbbell_max_kg == 3.0
    # The preset tapped earlier no longer says what they have: Profile shows the kinds.
    preset = next(t for t in repo.list_traits(SINGLE_USER_ID) if t.key == EQUIPMENT_PRESET_KEY)
    assert preset.value == "custom"
    assert onboarding.equipment_label(repo, user) == "Bands and dumbbells up to 3 kg"


# ------------------------------------------------------------------ activity in their words


def test_activity_in_their_own_words_maps_to_the_three_taps():
    assert valid_activity_level("Mostly sitting") == ActivityLevel.inactive
    assert valid_activity_level("sedentary") == ActivityLevel.inactive
    assert valid_activity_level("not very active") == ActivityLevel.inactive
    assert valid_activity_level("moderately active") == ActivityLevel.light
    assert valid_activity_level("Some walking") == ActivityLevel.light
    assert valid_activity_level("very active") == ActivityLevel.active
    user = UserModel(user_id=SINGLE_USER_ID)
    assert apply_updates(user, _turn(activity_level="moderately active").updates) == ["activity"]
    assert user.activity_level == ActivityLevel.light


def test_an_answer_the_app_cant_use_never_counts_as_answered():
    repo = InMemoryRepository()
    user = UserModel(user_id=SINGLE_USER_ID, goals=["lose fat"])
    turn = _turn(experience_level="a bit of everything")
    filled = setup_turn.apply_turn(repo, user, turn, "a bit of everything really")
    assert filled == []
    assert unread_steps(turn.updates, filled) == ["experience"]
    inputs = onboarding.prepare(repo, user)
    assert onboarding.current_step(user, inputs).key == "experience"
    assert "experience" not in user.onboarding_answered
    # The model's "noted" would be false: the app asks for the closest tap instead.
    lead = setup_turn.lead("Noted, thanks!", asked="experience", still_open=True,
                           unread=["experience"], filled=[], honest=[])
    assert lead == setup_turn.CLARIFY and "noted" not in lead.lower()


def test_prefer_not_to_say_typed_is_an_answer():
    user = UserModel(user_id=SINGLE_USER_ID)
    assert apply_updates(user, _turn(sex="prefer not to say").updates) == ["sex"]
    assert user.sex is None


# ------------------------------------------------------------------ the open question again


def test_an_answer_to_another_question_is_kept_and_said_plainly():
    assert setup_turn.lead("", asked="injuries", still_open=True, unread=[],
                           filled=["equipment"], honest=[]) == \
        "Got it, I've noted your equipment."
    # The model's own line wins when it has one.
    assert setup_turn.lead("Bands work well at home.", asked="injuries", still_open=True,
                           unread=[], filled=["equipment"], honest=[]) == \
        "Bands work well at home."


def test_the_open_question_comes_back_in_other_words_never_verbatim():
    step = onboarding.step("activity")
    once = setup_turn.question_text("activity", step.text, again=True,
                                    last_reply=f"Thanks!\n\n{step.text}")
    assert once == setup_turn.REASK["activity"] != step.text
    twice = setup_turn.question_text("activity", step.text, again=True,
                                     last_reply=f"Sure.\n\n{once}")
    assert twice == step.text
    assert setup_turn.question_text("activity", step.text, again=False,
                                    last_reply="") == step.text
    assert set(setup_turn.REASK) == set(onboarding.STEP_KEYS)


# ------------------------------------------------------------------ other sports


def test_another_sport_is_kept_as_a_note_and_counted_in_the_weekly_activity():
    user = UserModel(user_id=SINGLE_USER_ID)
    item = Heard(kind="other_activity", quote="I do yoga on Sundays", note="Yoga on Sundays")
    added = coach_notes.remember(user, [item])
    assert [n.text for n in added] == ["Yoga on Sundays"]
    assert added[0].kind == "other_activity"
    assert plan_brief.from_notes(user.coach_notes).own_activity == ("Yoga on Sundays",)
    assert any("other sport" in line for line in coach_notes.prompt_lines(user))


def test_the_intake_reading_carries_what_they_said():
    turn = IntakeTurn.model_validate({
        "reply": "Nice!",
        "heard": [{"kind": "other_activity", "quote": "I run twice a week",
                   "note": "Runs twice a week"}, "not an item"],
    })
    assert [h.kind for h in turn.heard] == ["other_activity"]
    assert IntakeTurn.model_validate({"heard": None}).heard == []


# ------------------------------------------------------------------ honest about what it can't do


def test_training_seated_is_kept_and_planned_seated():
    assert setup_turn.seated("I use a wheelchair")
    assert setup_turn.seated("I can't stand for long, I train seated")
    assert not setup_turn.seated("I sit at a desk all day")
    user = UserModel(user_id=SINGLE_USER_ID)
    assert setup_turn.keep_seated(user) and not setup_turn.keep_seated(user)
    assert [n.text for n in user.coach_notes] == [setup_turn.SEATED_NOTE]
    # The plan keeps every workout seated now (population.trains_seated.v1), and says so.
    assert "seated" in setup_turn.SEATED_LINE and "can't" not in setup_turn.SEATED_LINE


def test_a_promise_the_plan_cant_keep_is_caught():
    for reply in (
        "I'll make sure your workouts are accessible for your wheelchair.",
        "We'll adapt every exercise to your condition.",
        "The plan will be fully accessible for your disability.",
        "I can design safe workouts around your medication.",
    ):
        assert reply_guard.promises_unsupported(reply), reply
    for reply in (
        "Thanks for telling me about your wheelchair, I've noted it.",
        "I'll keep every workout seated.",
        "Great, we'll build from there.",
        "I'll keep your knee in mind.",
        "Strength training means working your muscles against resistance.",
    ):
        assert not reply_guard.promises_unsupported(reply), reply
