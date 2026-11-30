"""Journey — "Change my plan" (DESIGN.md §7 short loop: ask when the ask is unclear).

Coach eval change_my_plan (0% since 2026-11-27): a bare "Change my plan" came back as a
full rework card: a guess at what the athlete wanted, with an invented "you prefer
them", and squats for an athlete who never does squats. A change request that says
nothing about what to change gets one short question; nothing is proposed until the
athlete says what they want.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.coach.tools import says_nothing_to_change

from .harness import Scenario


@pytest.mark.parametrize("message", [
    "Change my plan", "Can you change my plan please?", "update my workouts",
    "I want something different", "change mon programme stp",
])
def test_a_bare_change_request_says_nothing_to_change(message):
    assert says_nothing_to_change(message)


@pytest.mark.parametrize("message", [
    "Change Monday", "Make my workouts shorter", "I want more variety in the upper body",
    "Change my plan, more upper body variety", "Mix it up a bit", "Yes, change it",
    "No barbells ever please. Can you rework my plan without them?", "",
])
def test_a_change_with_any_detail_is_a_real_ask(message):
    assert not says_nothing_to_change(message)


def test_change_my_plan_gets_a_question_not_a_guessed_card(scenario):
    s: Scenario = scenario("upper_body_gym_goer")
    s.declare_intake()
    plan = s.build_plan()
    today = date.today().isoformat()
    session = next(x for x in s.sessions(plan) if x["date"] >= today)
    first = session["prescriptions"][0]
    op = {"action": "swap", "session_id": session["id"], "prescription_id": first["id"]}

    out = s.coach_tool("propose_plan_change", {"ops": [op]}, message="Change my plan")
    assert out["ok"] is False and out["needs_detail"], out
    assert "ask" in out["detail"].lower()

    # Once they say what they want, the change is proposed as usual.
    out = s.coach_tool("propose_plan_change", {"ops": [op]},
                       message="More variety in the upper-body exercises please")
    assert out["ok"], out
