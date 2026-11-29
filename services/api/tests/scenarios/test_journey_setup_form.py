"""Journey — "I answer the whole setup on one card" (DESIGN.md §7).

From the first outside tester's setup (2026-11-29): eleven questions one message at a
time, kit limited to one place, "Prefer not to say" read back as "Not said". Through the real API,
as the web's setup card sends it: one tap with every answer, then their own words.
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


def test_one_card_reaches_the_recap_and_a_plan_with_no_model(scenario):
    s: Scenario = scenario("home_light_kit")
    first = s.onboarding()
    form = first["form"]
    assert [q["step"] for q in form][-2:] == ["kit", "injuries"]
    # "Get back in shape", not "… after a baby": that is heard from their own words.
    goals = [c["value"] for c in form[0]["choices"]]
    assert "after_baby" not in goals and "get_back" in goals and "other" in goals

    body = _submit(s, ANSWERS, dumbbell_max_kg=3)
    assert body["question"] is None
    assert body["reply"].startswith("Thanks, that's everything I need.")
    # The coach takes over: anything else to add or ask before the plan is built.
    assert "anything else" in body["reply"] and "ask" in body["reply"]
    recap = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert recap["equipment"] == "Bands and dumbbells up to 3 kg"
    assert recap["sex"] == "Prefer not to say"
    assert recap["body"] == "172 cm, 81.5 kg"

    # The answers are stored once: one message from them, one reply, nothing asked again.
    mine = [m for m in s.coach_messages() if m["role"] == "user"]
    assert [m["content"] for m in mine] == ["Here are my answers"]

    # Reopening from the recap brings back the card with every answer picked.
    again = s.tap("goal", kind="ask")
    picked = {q["step"]: q["preselected"] for q in s.onboarding()["form"]}
    assert picked["kit"] == ["dumbbells", "bands"] and picked["sex"] == ["unsaid"]
    assert again["question"]["step"] == "goal"
    _submit(s, {**ANSWERS, "goal": ["get_fitter"]}, dumbbell_max_kg=3)

    # The setup flow reopened from the recap sends the whole form again, with no "ask".
    edited = _submit(s, {**ANSWERS, "goal": ["build_muscle"]}, dumbbell_max_kg=8)
    recap = {i["step"]: i["value"] for i in edited["recap"]["items"]}
    assert recap["goal"] == "Build muscle"
    assert recap["equipment"] == "Bands and dumbbells up to 8 kg"

    built = s.build_from_recap()
    _assert_plain(built)
    assert built.get("plan_id") or "plan" in built["reply"].lower()
    assert s.client.get("/usage").json()["event_count"] == 0  # no model call was made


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
                   dumbbell_max_kg=3)
    assert body["question"] is None
    recap = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert recap["injuries"] == "Knee and lower back"
    assert s.client.get("/usage").json()["event_count"] == 0
