"""Journey — "I feel good, a few more exercises" (DESIGN.md §5, §7).

The workout is done and the athlete wants more. The app offers a few exercises that fit
(selection.more_after.v1): smaller exercises and core work inside their equipment and
injuries, none already in the workout and none for a muscle tomorrow's workout trains,
each ready to do (sets, reps, rest, a weight to start at). Anything else is found by name.
What they do is saved with the workout: it joins the session, the history follows it, and
deleting the log takes it out again.
"""

from __future__ import annotations

from datetime import timedelta

from app import clock
from app.coach import plan_service, planner, training_history
from app.coach.profile import ProfileService
from app.data.observation import ObservationQuery
from app.models import SINGLE_USER_ID, MovementPattern

from .harness import Scenario, lay_out_days


def _today_and_tomorrow(s: Scenario) -> tuple[dict, dict, dict]:
    """A plan with a workout today and another tomorrow: (plan, today's, tomorrow's)."""
    s.history.activities = [a for a in s.history.activities if a.day < clock.today()]
    s.declare_intake()
    plan = s.build_plan(started_weeks_ago=1)
    today = clock.today()
    ids: list[str] = []

    def _mut(p) -> None:
        ids.extend(lay_out_days(p, [today, today + timedelta(days=1)], set()))

    plan_service.update_plan(s.container.repo, plan["id"], _mut)
    fresh = s.plan(plan["id"])
    by_id = {x["id"]: x for x in s.sessions(fresh)}
    return fresh, by_id[ids[0]], by_id[ids[1]]


def _more(s: Scenario, plan_id: str, session: dict, q: str = "") -> list[dict]:
    r = s.client.get(f"/plans/{plan_id}/sessions/{session['id']}/more",
                     params={"q": q} if q else {})
    assert r.status_code == 200, r.text
    return r.json()


def _muscles(s: Scenario, session: dict) -> set[str]:
    return {m for p in session["prescriptions"] for m in s.exercise(p["exercise_id"]).primary_muscles}


def test_more_after_fits_the_athlete_and_leaves_tomorrow_alone(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, today, tomorrow = _today_and_tomorrow(s)

    more = _more(s, plan["id"], today)
    assert 1 <= len(more) <= 5
    in_workout = {p["exercise_id"] for p in today["prescriptions"]}
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    rules = planner._constraints_for(user, ProfileService(s.container.repo).get_planning_inputs(SINGLE_USER_ID))
    smaller = {i for groups in planner._FILL.values() for g in groups for i in g}
    for p in more:
        ex = s.exercise(p["exercise_id"])
        assert ex.id not in in_workout
        assert ex.id in smaller or ex.movement_pattern == MovementPattern.core, ex.name
        assert rules.allows(ex), ex.name
        assert not set(ex.primary_muscles) & _muscles(s, tomorrow), ex.name
        # Ready to do: sets, reps or seconds, a rest, and the words that say how.
        assert p["sets"] >= 1 and (p["rep_low"] or p["work_seconds"])
        assert p["rest_seconds"] and p["cue"]
    assert sum(s.exercise(p["exercise_id"]).movement_pattern == MovementPattern.core for p in more) <= 1
    mains = [s.exercise(p["exercise_id"]).primary_muscles[0] for p in more]
    assert len(mains) == len(set(mains)), "one exercise per muscle"


def test_core_work_has_a_place(scenario):
    s: Scenario = scenario("older_beginner")
    plan, today, _ = _today_and_tomorrow(s)
    more = _more(s, plan["id"], today)
    assert any(s.exercise(p["exercise_id"]).movement_pattern == MovementPattern.core for p in more)


def test_anything_found_by_name_comes_ready_to_do(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, today, _ = _today_and_tomorrow(s)
    found = _more(s, plan["id"], today, q="curl")
    assert found and all("curl" in p["display_name"].lower() for p in found)
    assert all(p["sets"] >= 1 and p["rest_seconds"] for p in found)


def test_an_added_exercise_is_saved_with_the_workout_and_goes_with_its_log(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, today, _ = _today_and_tomorrow(s)
    extra = _more(s, plan["id"], today)[0]
    entries = [{"prescription_id": p["id"], "sets": p["sets"], "reps": p["rep_low"] or 8,
                "weight_kg": 30.0} for p in today["prescriptions"]]
    entries.append({"prescription_id": "added-1", "added": True, "exercise_id": extra["exercise_id"],
                    "sets": 2, "reps": 12, "weight_kg": 10.0, "rpe": 8.0})
    url = f"/plans/{plan['id']}/sessions/{today['id']}"

    # The summary counts it before the save, under its own name.
    r = s.client.post(f"{url}/bests", json={"entries": entries})
    assert r.status_code == 200, r.text

    r = s.client.post(f"{url}/log", json={"entries": entries})
    assert r.status_code == 200, r.text
    logged = r.json()
    (row,) = [p for p in logged["prescriptions"] if p["added_in_log"]]
    assert row["exercise_id"] == extra["exercise_id"] and row["id"] != "added-1"
    assert row["sets"] == 2 and row["rep_low"] == 12
    assert row["actuals"][-1]["weight_kg"] == 10.0
    obs = s.container.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
    hist = training_history.training_history(obs, as_of=clock.today(), weeks=2)
    assert any(e["exercise"] == s.exercise(extra["exercise_id"]).name for e in hist["exercises"])

    # Deleting the log takes it out with the rest.
    r = s.client.delete(f"{url}/log")
    assert r.status_code == 200, r.text
    assert not any(p.get("added_in_log") for p in r.json()["session"]["prescriptions"])


def test_an_added_exercise_needs_to_say_which(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, today, _ = _today_and_tomorrow(s)
    r = s.client.post(f"/plans/{plan['id']}/sessions/{today['id']}/log",
                      json={"entries": [{"prescription_id": "added-1", "added": True, "sets": 2}]})
    assert r.status_code == 422
