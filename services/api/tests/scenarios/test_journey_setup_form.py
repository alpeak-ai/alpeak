"""Journey — "I answer the whole setup on one card" (DESIGN.md §7).

From the first outside tester's setup (2026-11-29): eleven questions one message at a
time, kit limited to one place, "Prefer not to say" read back as "Not said". Through the real API,
as the web's setup card sends it: one tap with every answer, then their own words.
The plan is built as soon as every answer is in, with nothing to confirm.
"""

from __future__ import annotations

from .harness import Scenario
from .test_journey_onboarding import _assert_plain

ANSWERS = {
    "goal": ["lose_fat"], "experience": ["returning"], "activity": ["light"],
    "age": ["30_44"], "sex": ["unsaid"], "body": ["172 cm, 81.5 kg"],
    "days_per_week": ["2"], "training_days": ["monday", "thursday"],
    "session_minutes": ["30"], "kit": ["bands", "dumbbells"], "injuries": ["none"],
}


def _submit(s: Scenario, answers: dict, **extra) -> dict:
    r = s.client.post("/chat", json={
        "message": "Here are my answers",
        "onboarding": {"kind": "form", "answers": answers, **extra},
    })
    assert r.status_code == 200, r.text
    body = r.json()
    _assert_plain(body)
    return body


def test_one_card_builds_the_plan_with_no_model_and_no_recap_to_confirm(scenario):
    """Every answer on the card is in: the plan is built on that tap, with no "here's what
    I'd build" step to confirm."""
    s: Scenario = scenario("home_light_kit")
    first = s.onboarding()
    form = first["form"]
    assert [q["step"] for q in form if not q["step"].startswith("routine_")][-2:] == ["kit", "injuries"]
    # Few goals, each with a line on what it means ("after a baby" is heard from their words).
    assert [c["value"] for c in form[0]["choices"] if c["value"] != "mobility"] == [
        "build_muscle", "get_stronger", "lose_fat", "get_fitter", "other"]
    assert all(c["hint"] for c in form[0]["choices"])

    built = _submit(s, ANSWERS, dumbbell_max_kg=3)
    assert built["created_plan"] and built["plan_id"]
    assert built["question"] is None and built["recap"] is None
    assert built["reply"].startswith("Your plan is ready")
    assert "anything else" not in built["reply"]
    assert s.onboarding()["has_plan"] is True

    # The answers leave no message in their name (they never typed one, and older apps
    # still send a label) and no setup opener: the thread starts at "Your plan is ready".
    thread = s.coach_messages()
    assert [m for m in thread if m["role"] == "user"] == []
    assert [m["content"][:19] for m in thread] == ["Your plan is ready:"]
    profile = s.client.get("/profile").json()
    assert profile is not None
    assert s.client.get("/usage").json()["event_count"] == 0  # no model call was made


def test_words_after_the_card_hold_the_build_and_the_answers_are_kept(scenario):
    """`hold`: their own words follow as a message (the coach reads them, then builds), so
    the card's tap keeps the answers without building. Reopening the flow and sending the
    card again replaces them."""
    s: Scenario = scenario("home_light_kit")
    s.onboarding()
    body = _submit(s, ANSWERS, dumbbell_max_kg=3, hold=True)
    assert not body.get("created_plan") and body["question"] is None
    recap = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert recap["equipment"] == "Bands and dumbbells up to 3 kg"
    assert recap["sex"] == "Prefer not to say"
    assert recap["body"] == "172 cm, 81.5 kg"

    # Reopening a step brings back the card with every answer picked.
    again = s.tap("goal", kind="ask")
    picked = {q["step"]: q["preselected"] for q in s.onboarding()["form"]}
    assert picked["kit"] == ["dumbbells", "bands"] and picked["sex"] == ["unsaid"]
    assert again["question"]["step"] == "goal"

    edited = _submit(s, {**ANSWERS, "goal": ["build_muscle"]}, dumbbell_max_kg=8, hold=True)
    recap = {i["step"]: i["value"] for i in edited["recap"]["items"]}
    assert recap["goal"] == "Build muscle"
    assert recap["equipment"] == "Bands and dumbbells up to 8 kg"

    built = s.build_from_recap()
    _assert_plain(built)
    assert built["created_plan"]
    assert s.client.get("/usage").json()["event_count"] == 0


def test_a_half_filled_card_asks_only_what_is_left(scenario):
    s: Scenario = scenario("home_light_kit")
    body = _submit(s, {"goal": ["get_stronger"], "injuries": ["explain"]})
    assert body["reply"].startswith("Thanks.")
    assert body["question"]["step"] == "experience"
    left = {q["step"] for q in s.onboarding()["form"] if not q["preselected"]}
    assert "goal" not in left and "injuries" in left


def test_tapped_body_areas_are_planned_around_with_no_model(scenario):
    """The flow's "Where?" taps answer the injuries question by themselves (the coach can be
    offline); their words about it come after as a message."""
    s: Scenario = scenario("home_light_kit")
    s.onboarding()
    body = _submit(s, {**ANSWERS, "injuries": ["knee", "lower back", "not a body part"]},
                   dumbbell_max_kg=3, hold=True)
    assert body["question"] is None
    recap = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert recap["injuries"] == "Knee and lower back"
    assert s.client.get("/usage").json()["event_count"] == 0
