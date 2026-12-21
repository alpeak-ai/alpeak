"""Journey — "the coach knows how I am right now" (DESIGN.md §5, §8, §9).

When the coach proposed or edited a workout it saw the profile and the
upcoming plan, but not the athlete's state. Garmin sleep, body battery and readiness were
stored and never read; the Today check-in was saved and never read; HRV only reached the
weekly review; training outside the plan (a run, a sport, a watch workout that matched no
session) was invisible to the code that builds an extra session; the chat context said
"done Mon, Wed" with nothing about what was prescribed against what was done; and "my legs
are sore" became a permanent injury nothing could clear.

Now one builder (app/coach/athlete_state.py) reads all of it, every chat turn carries it,
extra sessions are built around it, and proposals that load a stretched or recently
trained athlete come back with an advisory the coach reports (the athlete still decides).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app import clock
from app.coach import athlete_state, safety
from app.data.observation import activity_to_observations
from app.models import ActivityKind, ActivitySummary
from app.models.user import SINGLE_USER_ID

from .harness import Scenario

LEGS = {"quadriceps", "hamstrings", "calves", "glutes"}


def _state(s: Scenario) -> athlete_state.AthleteState:
    from app.coach.orchestrator import _latest_plan

    c = s.container
    return athlete_state.build_for(c.repo, c.catalog, SINGLE_USER_ID,
                                   _latest_plan(c.repo, SINGLE_USER_ID))


def _muscles(s: Scenario, session: dict) -> set[str]:
    return {m for p in session["prescriptions"]
            for m in (s.exercise(p["exercise_id"]).primary_muscles or [])}


def _add_run(s: Scenario, day: date, minutes: int = 60) -> None:
    run = ActivitySummary(
        provider="garmin", external_id=f"run-{day.isoformat()}",
        start=datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=7),
        day=day, kind=ActivityKind.cardio, name="Morning Run", sport="running",
        duration_seconds=minutes * 60,
    )
    s.container.repo.add_observations(activity_to_observations(run, SINGLE_USER_ID))


def test_stretched_recovery_reaches_the_coach_and_eases_an_extra_session(scenario):
    s: Scenario = scenario("overreaching")
    s.connect_garmin()
    s.declare_intake()
    s.build_plan(starts_in_weeks=2)  # tomorrow stays free whatever weekday the test runs

    state = _state(s)
    assert state.recovery.status == "stretched", state.recovery
    assert any("HRV" in r for r in state.recovery.reasons), state.recovery.reasons
    block = state.prompt_block()
    assert "Recovery: stretched" in block and "HRV" in block

    out = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "day": "tomorrow"},
    ]})
    assert out["ok"] and out["ops"], out
    assert any("recovery reads stretched" in a for a in out["advisories"]), out["advisories"]
    added = out["ops"][0]["new_session"]["prescriptions"]
    rirs = [p["intensity_value"] for p in added if p["intensity_type"] == "rir"]
    assert rirs and min(rirs) >= 2, "a stretched day keeps an extra rep in reserve"


def test_todays_check_in_counts(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.build_plan()
    assert _state(s).recovery.status == "unknown"

    r = s.client.post("/readiness", json={
        "day": clock.today().isoformat(), "sleep": 2, "energy": 4, "soreness": 5, "stress": 2,
    })
    assert r.status_code == 200, r.text
    state = _state(s)
    assert state.recovery.status == "stretched"
    assert "rated sleep 2/5" in state.recovery.reasons
    assert "rated soreness 5/5" in state.recovery.reasons


def test_a_run_outside_the_plan_keeps_legs_out_of_the_next_day(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.build_plan(starts_in_weeks=2)  # tomorrow is free, even on a Sunday
    _add_run(s, clock.today())

    state = _state(s)
    runs = [e for e in state.recent if e.source == "off_plan"]
    assert runs and runs[0].muscles >= {"quadriceps", "hamstrings"}
    assert "Morning Run [outside the plan]" in state.prompt_block()

    out = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "day": "tomorrow"},
    ]})
    assert out["ok"] and out["ops"], out
    session = out["ops"][0]["new_session"]
    assert session["prescriptions"]
    assert not (_muscles(s, session) & {"quadriceps", "hamstrings"}), session


def test_coach_picked_leg_work_after_a_run_carries_an_advisory(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.build_plan(starts_in_weeks=2)
    _add_run(s, clock.today())
    squat = s.coach_tool("find_exercises", {"pattern": "squat", "limit": 1})["exercises"][0]
    bench = s.coach_tool("find_exercises", {"pattern": "horizontal_push", "limit": 1})
    out = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "day": "tomorrow",
         "exercises": [{"exercise": squat["exercise"]},
                       {"exercise": bench["exercises"][0]["exercise"]}]},
    ]})
    assert out["ok"] and out["ops"], out
    assert any("Morning Run" in a and "outside the plan" in a for a in out["advisories"]), out


def test_prescribed_vs_done_and_missed_sessions_are_in_the_context(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan(started_weeks_ago=1)
    past = s.past_sessions(plan)
    assert len(past) >= 2
    s.log_session(plan["id"], past[-1], reps="top", rpe=9.5)

    state = _state(s)
    by_day = {e.day.isoformat(): e for e in state.recent if e.source == "plan"}
    done = by_day[past[-1]["date"]]
    assert done.status == "done"
    first = past[-1]["prescriptions"][0]
    assert any(
        ln.startswith(first["display_name"] + ": planned ") and "→ did " in ln
        and "RPE 9.5" in ln and "@40 kg" in ln
        for ln in done.lines
    ), done.lines
    assert by_day[past[0]["date"]].status == "missed"
    block = state.prompt_block()
    assert "missed" in block and "→ did" in block


def test_sore_legs_are_protected_for_a_few_days_not_forever(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    s.build_plan()
    repo = s.container.repo

    flags = safety.screen_message("my legs are really sore from Sunday")
    assert [f.kind for f in flags] == ["soreness"] and flags[0].body_parts == ("legs",)
    user = repo.get_user_model(SINGLE_USER_ID)
    today = clock.today()
    athlete_state.record_soreness(user, list(flags[0].body_parts), today)
    repo.save_user_model(user)
    assert user.injuries == []
    assert athlete_state.protected_regions(user, today) == ["legs"]
    later = today + timedelta(days=athlete_state.SORENESS_DAYS)
    assert athlete_state.protected_regions(user, later) == []

    picks = s.coach_tool("find_exercises", {"pattern": "squat"})
    assert picks["exercises"] == [], "sore legs keep squats out of today's picks"


def test_an_injury_the_athlete_says_is_better_can_be_cleared(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake(injuries=["knee"])
    s.build_plan()
    repo = s.container.repo
    s.container.memory.crystallize(SINGLE_USER_ID, "main")
    s.container.memory.crystallize(SINGLE_USER_ID, "main")
    assert any(lr.key == "knee" and lr.status.value == "active"
               for lr in repo.list_learnings(SINGLE_USER_ID))

    fine = {"region": "knee", "said": "my knee is fine now"}
    out = s.coach_tool("clear_limitation", fine, message="my knee is fine now")
    assert out["ok"] and out["cleared"] == ["knee"], out
    assert repo.get_user_model(SINGLE_USER_ID).injuries == []
    assert not any(lr.key == "knee" and lr.status.value == "active"
                   for lr in repo.list_learnings(SINGLE_USER_ID))
    assert s.coach_tool("find_exercises", {"pattern": "squat"})["exercises"]
    assert not s.coach_tool("clear_limitation", fine, message="my knee is fine now")["ok"]


@pytest.mark.parametrize("said", [
    "My knee hurts on lunges",
    "I get a sharp pain in my knee when I squat",
    "knee still aches",
])
def test_a_pain_report_never_clears_that_limitation(scenario, said):
    """Live evals: on "my knee hurts on lunges" the coach called clear_limitation and told
    the athlete lunges were back in play, with no card."""
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake(injuries=["knee"])
    s.build_plan()
    out = s.coach_tool("clear_limitation", {"region": "knee", "said": said}, message=said)
    assert not out["ok"] and "stays protected" in out["detail"], out
    assert s.container.repo.get_user_model(SINGLE_USER_ID).injuries == ["knee"]
    # Pain somewhere else, or the knee is fine: clearing works.
    fine = "my knee doesn't hurt any more"
    assert s.coach_tool("clear_limitation", {"region": "knee", "said": fine}, message=fine)["ok"]


def test_a_rough_check_in_lightens_todays_workout_and_undo_puts_it_back(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan_id = s.build_plan(started_weeks_ago=1)["id"]
    repo, today = s.container.repo, clock.today()
    plan = repo.get_plan(plan_id)
    assert plan is not None
    ahead = sorted((x for x in plan.all_sessions() if x.date >= today), key=lambda x: x.date)
    if ahead[0].date != today:
        ahead[0].date = today  # the athlete trains today
        repo.save_plan(plan)
    before = s.plan(plan_id)

    r = s.client.post("/readiness", json={"day": today.isoformat(), "sleep": 1, "energy": 2})
    assert r.status_code == 200, r.text
    eased = r.json()["eased"]
    assert eased["note"].startswith("Rough day")
    todays = next(x for x in s.sessions(eased["plan"]) if x["date"] == today.isoformat())
    was = next(x for x in s.sessions(before) if x["id"] == todays["id"])
    assert sum(p["sets"] for p in todays["prescriptions"]) < sum(
        p["sets"] for p in was["prescriptions"])

    back = s.client.post(f"/plans/{plan_id}/undo?version={eased['undo_version']}")
    assert back.status_code == 200, back.text
    again = next(x for x in s.sessions(back.json()) if x["id"] == todays["id"])
    assert again["prescriptions"] == was["prescriptions"]
    # Checking in again the same day leaves the workout alone.
    r = s.client.post("/readiness", json={"day": today.isoformat(), "sleep": 1, "energy": 1})
    assert r.json()["eased"] is None
