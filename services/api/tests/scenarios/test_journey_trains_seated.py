"""Journey — "I train from a wheelchair" (first-user feedback 2026-11-29, F9 and F19).

The first outside tester said they train seated; the coach promised accessible workouts
and the plan still had standing and floor exercises. Now "Trains seated" (kept from setup
or chat as a coach note) keeps every exercise one done from a chair, with seated cardio
(population.trains_seated.v1), and the plan says so. Invented persona `trains_seated`,
through the real planner and catalog.
"""

from __future__ import annotations

from datetime import date

from app.coach import setup_turn
from app.models import SINGLE_USER_ID

from .harness import Scenario


def _plan(scenario) -> tuple[Scenario, dict]:
    s: Scenario = scenario("trains_seated")
    s.declare_intake()
    return s, s.build_plan(from_day=date.today())


def test_every_exercise_in_every_workout_is_done_seated(scenario):
    s, plan = _plan(scenario)
    sessions = s.sessions(plan)
    assert sessions
    for session in sessions:
        names = [s.exercise(p["exercise_id"]).name for p in session["prescriptions"]]
        assert len(names) >= 4, (session["date"], names)
        for p in session["prescriptions"]:
            ex = s.exercise(p["exercise_id"])
            assert ex.seated, f"{ex.name} isn't done seated"
            for option in (p.get("easier"), p.get("harder")):
                if option:
                    assert s.exercise(option["exercise_id"]).seated, option


def test_cardio_is_seated_and_the_plan_says_what_it_does(scenario):
    s, plan = _plan(scenario)
    cardio = {s.exercise(p["exercise_id"]).id for session in s.sessions(plan)
              for p in session["prescriptions"]
              if s.exercise(p["exercise_id"]).category == "cardio"}
    assert cardio and cardio <= {"arm_ergometer", "seated_punches"}
    block_why = " ".join(w["text"] for w in plan["blocks"][0]["why"])
    assert "Every workout is done seated" in block_why
    assert "seated" in setup_turn.SEATED_LINE


def test_taking_the_note_off_brings_standing_work_back(scenario):
    s: Scenario = scenario("trains_seated")
    s.declare_intake()
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    user.coach_notes = []
    s.container.repo.save_user_model(user)
    plan = s.build_plan(from_day=date.today())
    assert any(not s.exercise(p["exercise_id"]).seated
               for session in s.sessions(plan) for p in session["prescriptions"])


def test_the_coachs_swaps_and_extra_workouts_stay_seated(scenario):
    from app.coach import planner
    from app.coach.session_edit import Screen

    s, _ = _plan(scenario)
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    # The extra-workout builder and every automatic pick read these constraints.
    assert planner._constraints_for(user, None).seated
    # The coach's own picks are screened the same way.
    screen = Screen.for_user(user)
    assert "seated" in (screen.why_not(s.exercise("goblet_squat")) or "")
    assert screen.why_not(s.exercise("seated_dumbbell_press")) is None
