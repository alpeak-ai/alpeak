"""Journey — "I did the row machine instead of the chest-supported row" (DESIGN.md §5, §7, §8).

The athlete logs today's planned session, but did one slot on another machine, and tells
the coach. The coach corrects the log through a tool: the session now says what was really
done, the sets count once under the exercise actually done, numbers the athlete gives
replace the logged ones, and the preference ("I like it better, the other feels unstable")
steers the next plan.
"""

from __future__ import annotations

from datetime import date

from app.coach import training_history
from app.data.observation import ObservationQuery
from app.models import SINGLE_USER_ID, SessionStatus

from .harness import Scenario, put_today_with

PLANNED = "Chest-Supported Dumbbell Row"
DONE = "Seated Machine Row"


def _today_with_db_row(s: Scenario) -> tuple[dict, dict, str]:
    """A plan whose session today has the chest-supported dumbbell row in its second slot.
    The persona's own history is cut before today: on its training weekdays it would
    otherwise already hold a workout today."""
    s.history.activities = [a for a in s.history.activities if a.day < date.today()]
    s.connect_garmin()
    s.declare_intake()
    s.build_plan()
    plan_id, row_id = put_today_with(s, "chest_supported_db_row")
    plan = s.plan(plan_id)
    return plan, s.sessions(plan)[0], row_id


def _history(s: Scenario) -> dict[str, dict]:
    obs = s.container.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
    out = training_history.training_history(obs, as_of=date.today(), weeks=1)
    return {e["exercise"]: e for e in out["exercises"] if e["last_done"] == date.today().isoformat()}


def _log(s: Scenario, plan: dict, session: dict) -> None:
    s.log_session(plan["id"], session)


def _slot(s: Scenario, plan_id: str, presc_id: str):
    plan = s.container.repo.get_plan(plan_id)
    assert plan is not None
    return next(p for x in plan.all_sessions() for p in x.prescriptions if p.id == presc_id), plan


def test_coach_swaps_the_exercise_done_in_a_logged_session(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, session, row_id = _today_with_db_row(s)
    _log(s, plan, session)
    row, p = _slot(s, plan["id"], row_id)
    assert p.all_sessions()[0].status == SessionStatus.done
    logged = sum(a.sets or 1 for a in row.actuals)
    assert logged and all(a.source == "manual" for a in row.actuals)
    before = _history(s)
    assert any("row" in n.lower() for n in before)

    out = s.coach_tool("correct_logged_workout", {
        "day": "today", "exercise": "chest-supported row", "done_instead": "row machine",
        "prefers_it": True, "reason": "the chest-supported row feels unstable",
    }, message="I did the row machine instead of the chest-supported row, it feels unstable")

    assert out["ok"], out
    assert out["exercise"] == DONE and out["instead_of"] == PLANNED
    row, p = _slot(s, plan["id"], row_id)
    assert (row.exercise_id, row.display_name) == ("seated_machine_row", DONE)
    assert (row.planned_exercise_id, row.planned_display_name) == ("chest_supported_db_row", PLANNED)
    # The logged sets are what was done: they now count under the machine row, once.
    hist = _history(s)
    assert hist[DONE]["sets"] == logged
    assert sum(e["sets"] for e in hist.values()) == sum(e["sets"] for e in before.values())

    # The preference is declared and steers the next plan.
    assert DONE in s.value("liked_exercises") and PLANNED in s.value("avoided_exercises")
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert PLANNED in user.dislikes
    nxt = s.build_plan()
    names = {p["display_name"] for x in s.sessions(nxt) for p in x["prescriptions"]}
    assert PLANNED not in names and DONE in names


def test_skipped_and_added_exercises(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, session, row_id = _today_with_db_row(s)
    _log(s, plan, session)

    out = s.coach_tool("correct_logged_workout", {"exercise": PLANNED, "not_done": True},
                       message="I skipped the dumbbell row and did face pulls instead")
    assert out["ok"] and out["logged"] == "not done", out
    out = s.coach_tool("correct_logged_workout", {
        "add": True, "done_instead": "face pulls", "sets": 3, "reps": 15, "weight_kg": 20},
        message="I skipped the dumbbell row and did face pulls instead")
    assert out["ok"], out
    p = s.container.repo.get_plan(plan["id"])
    assert p is not None
    today = p.all_sessions()[0]
    row = next(x for x in today.prescriptions if x.id == row_id)
    assert row.actuals == []
    added = today.prescriptions[-1]
    assert added.added_in_log and added.display_name == out["exercise"]
    assert out["exercise"] in _history(s)

    r = s.client.delete(f"/plans/{plan['id']}/sessions/{session['id']}/log")
    assert r.status_code == 200, r.text
    p = s.container.repo.get_plan(plan["id"])
    assert p is not None
    today = p.all_sessions()[0]
    assert not any(x.added_in_log for x in today.prescriptions)
    assert next(x for x in today.prescriptions if x.id == row_id).actuals == []


def test_a_correction_needs_a_session_that_happened(scenario):
    s: Scenario = scenario("steady_intermediate")
    _today_with_db_row(s)
    out = s.coach_tool("correct_logged_workout", {
        "day": "yesterday", "exercise": PLANNED, "done_instead": "row machine"})
    assert not out["ok"] and "no session on" in out["detail"]
    out = s.coach_tool("correct_logged_workout", {"exercise": PLANNED, "done_instead": "zorbing"})
    assert not out["ok"] and "no catalog exercise" in out["detail"]


def test_a_stated_preference_alone_steers_the_next_plan(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    out = s.coach_tool("record_exercise_preference", {
        "prefer": ["row machine"], "avoid": ["chest supported dumbbell row"],
        "reason": "feels unstable"})
    assert out["ok"] and out["liked"] == [DONE] and out["avoided"] == [PLANNED], out
    names = {p["display_name"] for x in s.sessions(s.build_plan()) for p in x["prescriptions"]}
    assert PLANNED not in names and DONE in names
    found = s.coach_tool("find_exercises", {"pattern": "horizontal_pull"})
    assert found["exercises"][0]["exercise"] == DONE
