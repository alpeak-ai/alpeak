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


def _recap(s: Scenario) -> dict[str, str]:
    """What the answers say, as the recap words them (the plan is built already)."""
    repo = s.container.repo
    user = repo.get_user_model(SINGLE_USER_ID)
    r = onboarding.recap(user, onboarding.prepare(repo, user), repo)
    return {i.step: i.value for i in r.items}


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
    # The last answer is in: the plan is built on this message, from what it said.
    assert body["created_plan"] is True, body["reply"]
    recap = _recap(s)
    assert recap["activity"] == "Some walking"
    assert "dumbbells up to 3 kg" in recap["equipment"]
    assert "knee" in recap["injuries"].lower()

    profile = s.profile()
    assert [n["text"] for n in profile["coach_notes"]] == ["Yoga on Sundays"]

    plan = s.plan(body["plan_id"]) if body.get("plan_id") else None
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
        "updates": {"seated": True},
        "heard": [{"kind": "fact", "quote": "I use a wheelchair"}],
        "reply": "I'll make sure your workouts are accessible and seated.",
    })
    assert setup_turn.SEATED_LINE in body["reply"]
    assert "accessible" not in body["reply"]
    assert body["question"]["step"] == "injuries"
    assert body["question"]["text"] == setup_turn.REASK["injuries"]
    notes = s.profile()["coach_notes"]
    assert [n["text"] for n in notes] == [setup_turn.SEATED_NOTE]


EVERYTHING = ("I want to build muscle. I've lifted for a few years. I'm 34 and male. 3 days a "
              "week, Monday, Wednesday and Friday, 60 minutes, full gym, and nothing hurts, "
              "no injuries.")


def test_everything_in_one_message_is_not_asked_again(scenario):
    """Live test 2026-11-30: the model read "I've lifted for a few years" as "a few years"
    (not one of the app's level names), so right after "with a few years under your belt"
    the app asked "Have you done any strength training before?". The level is read from
    the model's wording, so the message is every answer, and the plan is built on it."""
    s: Scenario = scenario("home_light_kit")
    body = _typed(s, EVERYTHING, {
        "updates": {"goals": ["build muscle"], "experience_level": "a few years", "age": 34,
                    "sex": "male", "days_per_week": 3,
                    "training_days": ["Monday", "Wednesday", "Friday"],
                    "session_minutes": 60, "equipment": ["full gym"], "no_injuries": True},
        "heard": [{"kind": "all_clear", "quote": "nothing hurts, no injuries"}],
        "reply": "Great, a few years of lifting gives us a solid base.",
    })
    assert body["question"] is None, body["question"]
    assert body["created_plan"] is True, body["reply"]
    items = _recap(s)
    assert items["experience"] == "A few years"
    assert items["days_per_week"] == "3 a week (Mon, Wed and Fri)"


def test_the_models_words_for_a_level_map_to_the_apps_levels():
    from app.coach.intake import experience_level
    from app.models import ExperienceLevel as L

    assert experience_level("few_years") is L.intermediate
    assert experience_level("A few years") is L.intermediate
    assert experience_level("many years") is L.advanced
    assert experience_level("Coming back after a break") is L.returning
    assert experience_level("Not yet") is L.beginner
    assert experience_level("advanced") is L.advanced
    assert experience_level("a bit of everything") is None


def test_words_after_the_setup_card_are_read_then_the_plan_is_built(scenario):
    """The setup flow's own words (an injury, another sport) follow its answers as a
    message: the card's tap holds the build, the coach reads the words, and that message
    builds the plan with them in it (no recap to confirm)."""
    s: Scenario = scenario("home_light_kit")
    s.onboarding()
    answers = {"goal": ["lose_fat"], "experience": ["returning"], "activity": ["light"],
               "age": ["30_44"], "sex": ["unsaid"], "body": ["skip"],
               "days_per_week": ["2"], "training_days": ["monday", "thursday"],
               "session_minutes": ["30"], "kit": ["bands"], "injuries": ["none"]}
    r = s.client.post("/chat", json={"message": "Here are my answers", "onboarding": {
        "kind": "form", "answers": answers, "hold": True}})
    assert r.status_code == 200, r.text
    assert not r.json()["created_plan"]

    body = _typed(s, "I also do yoga on Sundays.", {
        "updates": {},
        "heard": [{"kind": "other_activity", "quote": "I also do yoga on Sundays",
                   "note": "Yoga on Sundays"}],
        "reply": "Yoga is a great complement.",
    })
    assert body["created_plan"] is True, body["reply"]
    from app.coach.orchestrator import _latest_plan

    plan = _latest_plan(s.container.repo, SINGLE_USER_ID).model_dump(mode="json")
    assert "yoga on Sundays" in " ".join(w["text"] for w in plan["blocks"][0]["why"])
