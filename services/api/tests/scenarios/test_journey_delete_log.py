"""Journey 7 — "delete that workout, I logged it by mistake" (DESIGN.md §5, §7, §8).

The athlete logs a session by hand (from the Plan screen, or through the coach's
log_extra_workout tool) and then deletes it from the session menu. The plan forgets it and
so does the profile: its set observations go, traits it alone produced go, and the rest
are recomputed without it. Garmin-pulled data is not touched.
"""

from __future__ import annotations

from datetime import timedelta

from app import clock
from app.data.observation import ObservationQuery
from app.models import SINGLE_USER_ID

from .harness import Scenario

ODD_WORKOUT = [
    {"name": "cable lateral raises", "sets": 4, "reps": 15, "weight_kg": 7.5},
    {"name": "hip thrust", "sets": 3, "reps": 10, "weight_kg": 180},
]


def _manual_obs(s: Scenario, session_id: str) -> list:
    return [
        o for o in s.container.repo.query_observations(
            ObservationQuery(user_id=SINGLE_USER_ID, source="manual")
        )
        if o.external_id.startswith(f"manual:{session_id}:")
    ]


def _delete(s: Scenario, plan_id: str, session_id: str):
    return s.client.delete(f"/plans/{plan_id}/sessions/{session_id}/log")


def test_deleting_an_outside_workout_removes_it_and_its_profile_evidence(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(starts_in_weeks=2)
    before_traits = set(s.traits())

    out = s.coach_tool(
        "log_extra_workout",
        {"date": (clock.today() - timedelta(days=1)).isoformat(), "exercises": ODD_WORKOUT},
    )
    assert out["ok"], out
    sid = out["session_id"]
    assert _manual_obs(s, sid)
    new_traits = set(s.traits()) - before_traits
    assert new_traits, "the logged workout should have produced traits of its own"

    r = _delete(s, plan["id"], sid)

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["removed"] and body["session"] is None and body["observations_removed"] > 0
    after = s.plan(plan["id"])
    assert sid not in {x["id"] for x in s.sessions(after)}
    # The lead-in week it created went with it: the plan is back to what was built.
    assert s.weeks(after) == s.weeks(plan)
    assert _manual_obs(s, sid) == []
    assert not (set(s.traits()) & new_traits), set(s.traits()) & new_traits
    # Garmin-derived traits survive.
    assert before_traits <= set(s.traits())


def test_deleting_a_planned_session_log_reopens_it(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()
    session = s.sessions(plan)[0]
    s.log_session(plan["id"], session)
    assert _manual_obs(s, session["id"])

    r = _delete(s, plan["id"], session["id"])

    assert r.status_code == 200, r.text
    body = r.json()
    assert not body["removed"]
    assert body["session"]["status"] == "planned"
    assert all(p["actuals"] == [] for p in body["session"]["prescriptions"])
    after = s.plan(plan["id"])
    (kept,) = [x for x in s.sessions(after) if x["id"] == session["id"]]
    assert kept["status"] == "planned"
    assert _manual_obs(s, session["id"]) == []


def test_a_session_with_nothing_logged_by_hand_cannot_be_deleted(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()
    session = s.sessions(plan)[0]

    r = _delete(s, plan["id"], session["id"])

    assert r.status_code == 404
    assert "no manually logged" in r.json()["detail"]
    assert s.plan(plan["id"])["version"] == plan["version"]


def test_deleting_a_log_keeps_what_garmin_recorded(scenario):
    """A session the watch recorded and the athlete then also logged by hand: only the
    hand-entered records go, and the session stays done."""
    from app.coach import session_log
    from app.models import Actual, SessionStatus

    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.container.repo.get_plan(s.build_plan()["id"])
    assert plan is not None
    session = plan.all_sessions()[0]
    first, second = session.prescriptions[0], session.prescriptions[1]
    first.actuals = [Actual(sets=3, reps=8, weight_kg=60, source="garmin")]
    second.actuals = [Actual(sets=3, reps=8, weight_kg=20, source="manual")]
    session.status = SessionStatus.done

    kept = session_log.delete_manual_log(plan, session.id)

    assert kept is session
    assert [a.source for a in first.actuals] == ["garmin"] and second.actuals == []
    assert session.status == SessionStatus.done
