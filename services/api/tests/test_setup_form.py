"""The one-screen setup card (app/coach/onboarding.py `form` / `apply_form`, DESIGN.md §7).

From the first outside tester's setup (2026-11-29): eleven questions one message at a
time felt long, "Home with resistance bands" was the only kit they could pick (their 3 kg
dumbbells were lost), and "Prefer not to say" came back as "Not said". Keyless, real
repository and models.
"""

from __future__ import annotations

from app.coach import onboarding
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID, UserModel
from app.models.structured_profile import EQUIPMENT_PRESET_KEY

ANSWERS = {
    "goal": ["lose_fat"], "experience": ["returning"], "activity": ["light"],
    "age": ["30_44"], "sex": ["unsaid"], "body": ["172 cm, 81.5 kg"],
    "days_per_week": ["2"], "training_days": ["monday", "thursday"],
    "session_minutes": ["30"], "kit": ["bands", "dumbbells"], "injuries": ["none"],
}


def _fresh() -> tuple[InMemoryRepository, UserModel]:
    repo = InMemoryRepository()
    return repo, repo.get_user_model(SINGLE_USER_ID)


def _preset(repo: InMemoryRepository) -> str:
    return next(t.value for t in repo.list_traits(SINGLE_USER_ID)
                if t.key == EQUIPMENT_PRESET_KEY)


def test_the_card_has_every_question_in_order_and_kit_is_several_kinds():
    repo, user = _fresh()
    qs = onboarding.form(user, onboarding.prepare(repo, user))
    steps = [q.step for q in qs]
    expected = [("kit" if k == "equipment" else k) for k in onboarding.STEP_KEYS]
    expected.insert(expected.index("session_minutes") + 1, "split")
    assert steps == expected
    kit = qs[steps.index("kit")]
    assert kit.multi and {"bands", "dumbbells", "none"} <= {c.value for c in kit.choices}
    injuries = qs[steps.index("injuries")]
    assert [c.label for c in injuries.choices] == ["Nothing to note", "Yes, I'll say below"]
    assert all(not q.preselected for q in qs)  # nothing guessed on a fresh card


def test_one_submit_answers_everything_and_the_recap_says_it_plainly():
    repo, user = _fresh()
    applied = onboarding.apply_form(repo, user, ANSWERS, dumbbell_max_kg=3)
    assert set(applied) == set(onboarding.STEP_KEYS)
    inputs = onboarding.prepare(repo, user)
    assert onboarding.complete(user, inputs)
    assert user.equipment == ["bands", "body only", "dumbbell"]
    assert user.dumbbell_max_kg == 3.0
    assert (user.height_cm, user.body_mass_kg) == (172, 81.5)
    recap = {i.step: i.value for i in onboarding.recap(user, inputs, repo).items}
    assert recap["equipment"] == "Bands and dumbbells up to 3 kg"
    assert recap["sex"] == "Prefer not to say"
    # Reopened, the card shows every answer as picked.
    again = {q.step: q.preselected for q in onboarding.form(user, inputs)}
    assert again["kit"] == ["dumbbells", "bands"]
    assert again["goal"] == ["lose_fat"] and again["sex"] == ["unsaid"]
    assert again["training_days"] == ["monday", "thursday"]


def test_any_days_stays_any_days_when_the_card_is_reopened():
    repo, user = _fresh()
    onboarding.apply_form(repo, user, {**ANSWERS, "training_days": ["any"]})
    inputs = onboarding.prepare(repo, user)
    picked = {q.step: q.preselected for q in onboarding.form(user, inputs)}
    assert picked["training_days"] == ["any"]
    recap = {i.step: i.value for i in onboarding.recap(user, inputs, repo).items}
    assert recap["days_per_week"].endswith("any days")


def test_blank_and_say_below_answers_are_left_for_later():
    repo, user = _fresh()
    partial = {"goal": ["get_stronger"], "injuries": ["explain"], "body": ["add"], "kit": []}
    assert onboarding.apply_form(repo, user, partial) == ["goal"]
    assert not user.constraints_asked
    assert "body" not in user.onboarding_answered
    assert onboarding.current_step(user, onboarding.prepare(repo, user)).key == "experience"


def test_dumbbell_weight_only_with_dumbbells_and_only_a_real_weight():
    repo, user = _fresh()
    assert onboarding.apply_kit(repo, user, ["bands"], dumbbell_max_kg=3)
    assert user.dumbbell_max_kg is None
    assert onboarding.apply_kit(repo, user, ["dumbbells"], dumbbell_max_kg=500)
    assert user.dumbbell_max_kg is None
    assert not onboarding.apply_kit(repo, user, ["a spaceship"])


def test_kit_kinds_read_back_as_the_card_values():
    repo, user = _fresh()
    onboarding.apply_kit(repo, user, ["full_gym", "bands"])
    assert onboarding.kit_values(user) == ["full_gym", "bands"]
    # Anything beyond a preset is the Profile's own kit list, never a wrong preset.
    assert _preset(repo) == "custom"
    assert onboarding.equipment_label(repo, user).startswith("Full gym")
    onboarding.apply_kit(repo, user, ["full_gym"])
    assert _preset(repo) == "full_gym"
    onboarding.apply_kit(repo, user, ["none"])
    assert user.equipment == ["body only"]
    assert onboarding.kit_values(user) == ["none"]
    assert onboarding.equipment_label(repo, user) == "Body weight only"
    assert UserModel(user_id="x").equipment == [] and onboarding.kit_values(UserModel(user_id="x")) == []
