"""Journey — "I'd rather do that workout today" (any planned workout, from the app).

The athlete opens a later workout and taps "Do it today": it moves to today and the rest
of the plan follows (`/move` says in plain words what else moved). Older apps call
`/reschedule`, which now takes the same checked path instead of shifting a clashing
workout one day on, unchecked.
"""

from __future__ import annotations

from datetime import date

from .harness import Scenario


def test_do_next_week_s_first_workout_today(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan(starts_in_weeks=1)
    today = date.today()
    first = min(s.sessions(plan), key=lambda x: x["date"])

    r = s.client.post(f"/plans/{plan['id']}/sessions/{first['id']}/move",
                      json={"new_date": today.isoformat()})

    assert r.status_code == 200, r.text
    out = r.json()
    moved = next(x for x in s.sessions(out["plan"]) if x["id"] == first["id"])
    assert moved["date"] == today.isoformat()
    assert len(s.sessions(out["plan"])) == len(s.sessions(plan))
    stored = s.plan(plan["id"])
    assert next(x for x in s.sessions(stored) if x["id"] == first["id"])["date"] == today.isoformat()
    if out.get("undo_version") is not None:
        # The next workouts moved up a training day (app/coach/move_up.py): one tap on the
        # toast's Undo puts every one of them back.
        assert out["note"]
        u = s.client.post(f"/plans/{plan['id']}/undo",
                          params={"version": out["undo_version"]})
        assert u.status_code == 200, u.text
        back = {x["id"]: x["date"] for x in s.sessions(s.plan(plan["id"]))}
        assert back == {x["id"]: x["date"] for x in s.sessions(plan)}


def test_a_past_day_is_refused_with_words_to_read(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan(starts_in_weeks=1)
    first = min(s.sessions(plan), key=lambda x: x["date"])

    r = s.client.post(f"/plans/{plan['id']}/sessions/{first['id']}/move",
                      json={"new_date": "2020-01-01"})

    assert r.status_code == 422
    assert r.json()["detail"]["message"] == "Pick today or a later day."


def test_older_apps_reschedule_through_the_same_checks(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan(starts_in_weeks=1)
    first, second = sorted(s.sessions(plan), key=lambda x: x["date"])[:2]

    # Onto the next workout's day: the two trade days, nothing is pushed blindly.
    r = s.client.post(f"/plans/{plan['id']}/sessions/{first['id']}/reschedule",
                      json={"new_date": second["date"]})

    assert r.status_code == 200, r.text
    assert r.json()["date"] == second["date"]
    stored = {x["id"]: x["date"] for x in s.sessions(s.plan(plan["id"]))}
    assert stored[second["id"]] == first["date"]
