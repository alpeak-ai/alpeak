"""Journey — "I type some of my setup answers in my own words" (DESIGN.md §7).

From the first outside tester's setup (2026-11-29): typed answers were "noted" and then
asked again word for word, kit and a sport said at another question went nowhere, the
coach promised accessible workouts the plan didn't have, and the chat reader's guesses
came back as Quick questions after setup.

A typed message needs the model; here its reading is given as data (what the model
returns for the message) and everything after it runs for real: the checks, the
profile, the next question, the recap, the plan. The live eval cases grade the model's
own reading of the same messages.
"""

from __future__ import annotations

from typing import Any

from app.coach import onboarding, setup_turn
from app.coach.intake import IntakeTurn
from app.models import SINGLE_USER_ID, ChatMessage, ChatRole

from .harness import Scenario
from .test_journey_onboarding import _assert_plain


def _typed(s: Scenario, message: str, reading: dict[str, Any]) -> dict:
    """The athlete types `message`; the model read it as `reading`."""
    c = s.container
    c.memory.append_episodic(ChatMessage(conversation_id="main", role=ChatRole.user,
                                         content=message))
    user = c.repo.get_user_model(SINGLE_USER_ID)
    asking = onboarding.current_step(user, onboarding.prepare(c.repo, user))
    resp = c.orchestrator.setup_with_reading(
        user, "main", message, IntakeTurn.model_validate(reading), asking=asking,
        awaiting=user.pending_stage == "proposed",
    )
    body = resp.model_dump(mode="json")
    _assert_plain(body)
    return body


def _to(s: Scenario, step: str, taps: dict[str, tuple[str, ...]]) -> None:
    for _ in range(12):
        q = s.onboarding()["question"]
        if q is None or q["step"] == step:
            return
        s.tap(q["step"], *taps[q["step"]])


TAPS = {
    "goal": ("lose_fat",), "experience": ("returning",), "activity": ("light",),
    "age": ("30_44",), "sex": ("unsaid",), "body": ("skip",), "days_per_week": ("2",),
    "training_days": ("monday", "thursday"), "session_minutes": ("30",),
    "equipment": ("bands",), "injuries": ("none",),
}


def test_typed_answers_are_kept_once_and_the_recap_and_plan_use_them(scenario):
    s: Scenario = scenario("home_light_kit")
    _to(s, "experience", TAPS)

    # An answer the app can't match: no "noted", a pick-the-closest, other words.
    body = _typed(s, "a bit of everything really", {
        "updates": {"experience_level": "a bit of everything"}, "reply": "Noted, thanks!",
    })
    assert body["question"]["step"] == "experience"
    assert body["reply"].startswith(setup_turn.CLARIFY)
    assert "noted" not in body["reply"].lower()
    assert body["question"]["text"] == setup_turn.REASK["experience"]
    assert body["reply"].endswith(setup_turn.REASK["experience"])
    s.tap("experience", "returning")

    # Activity in their own words lands on one of the three taps.
    body = _typed(s, "Desk job, but I walk the dog every evening", {
        "updates": {"activity_level": "moderately active"}, "reply": "A daily walk helps.",
    })
    assert body["question"]["step"] == "age"
    _to(s, "injuries", TAPS)

    # At the injuries question: pain, extra kit and another sport in one message.
    message = ("My knee hurts a bit when I run. I also have two 3kg dumbbells, and I do "
               "yoga on Sundays.")
    body = _typed(s, message, {
        "updates": {"injuries": ["knee"], "equipment": ["3kg dumbbells"]},
        "heard": [
            {"kind": "pain", "quote": "My knee hurts a bit when I run", "region": "knee"},
            {"kind": "other_activity", "quote": "I do yoga on Sundays",
             "note": "Yoga on Sundays"},
        ],
        "reply": "Thanks, I'll keep that knee in mind.",
    })
    recap = {i["step"]: i["value"] for i in body["recap"]["items"]}
    assert recap["activity"] == "Some walking"
    assert "dumbbells up to 3 kg" in recap["equipment"]
    assert "knee" in recap["injuries"].lower()

    profile = s.profile()
    assert [n["text"] for n in profile["coach_notes"]] == ["Yoga on Sundays"]

    built = s.build_from_recap()
    plan = s.plan(built["plan_id"]) if built.get("plan_id") else None
    if plan is None:
        from app.coach.orchestrator import _latest_plan

        plan = _latest_plan(s.container.repo, SINGLE_USER_ID).model_dump(mode="json")
    block_why = " ".join(w["text"] for w in plan["blocks"][0]["why"])
    assert "yoga on Sundays" in block_why, block_why
    # Nothing typed in setup comes back as a question to confirm.
    assert s.profile()["to_confirm"] == []
    assert s.client.get("/usage").json()["event_count"] == 0  # no model call was made


def test_training_seated_gets_an_honest_line_not_a_promise(scenario):
    s: Scenario = scenario("home_light_kit")
    _to(s, "injuries", TAPS)
    body = _typed(s, "I use a wheelchair, so I train seated.", {
        "updates": {},
        "heard": [{"kind": "fact", "quote": "I use a wheelchair"}],
        "reply": "I'll make sure your workouts are accessible and seated.",
    })
    assert setup_turn.SEATED_LINE in body["reply"]
    assert "accessible" not in body["reply"]
    assert body["question"]["step"] == "injuries"
    assert body["question"]["text"] == setup_turn.REASK["injuries"]
    notes = s.profile()["coach_notes"]
    assert [n["text"] for n in notes] == [setup_turn.SEATED_NOTE]
