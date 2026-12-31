"""Sets that weren't all the same, logged as they were done, and a log put right later: the
new numbers take the place of the old ones everywhere (the plan, the coach's view, the
profile's evidence)."""

from __future__ import annotations

from app.coach import athlete_state, log_correction
from app.data.observation import ObservationQuery
from app.models import SINGLE_USER_ID, Actual, SetDone

from .harness import Scenario


def _sets(s: Scenario, session_id: str, presc_id: str) -> list[tuple]:
    """The sets the profile counts for one exercise of a workout."""
    return sorted(
        (o.payload["reps"], o.payload["weight_kg"])
        for o in s.container.repo.query_observations(
            ObservationQuery(user_id=SINGLE_USER_ID, source="manual"))
        if o.external_id.startswith(f"manual:{session_id}:{presc_id}:"))


def _log(s: Scenario, plan: dict, session: dict, **entry) -> list[Actual]:
    presc_id = session["prescriptions"][0]["id"]
    r = s.client.post(f"/plans/{plan['id']}/sessions/{session['id']}/log",
                      json={"entries": [{"prescription_id": presc_id, **entry}]})
    assert r.status_code == 200, r.text
    return [Actual(**a) for a in r.json()["prescriptions"][0]["actuals"]]


def test_each_set_keeps_its_own_reps_and_weight(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session = s.sessions(plan)[0]
    done = _log(s, plan, session, sets=3, reps=8, weight_kg=50, each_set=[
        {"reps": 10, "weight_kg": 45}, {"reps": 8, "weight_kg": 50}, {"reps": 6, "weight_kg": 50}])

    assert athlete_state._did(done) == "3 sets: 10, 8, 6 reps @45/50 kg"
    assert _sets(s, session["id"], session["prescriptions"][0]["id"]) == [(6, 50), (8, 50), (10, 45)]


def test_a_corrected_log_replaces_the_one_before(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session = s.sessions(plan)[0]
    first = _log(s, plan, session, sets=3, reps=10, weight_kg=50)
    done = _log(s, plan, session, sets=2, reps=9, weight_kg=40,
                each_set=[{"reps": 9, "weight_kg": 40}, {"reps": 7, "weight_kg": 40}])

    assert athlete_state._did(done) == "2 sets: 9, 7 reps @40 kg"
    assert done[0].performed_at == first[0].performed_at, "still done when it was done"
    assert _sets(s, session["id"], session["prescriptions"][0]["id"]) == [(7, 40), (9, 40)]


def test_the_athletes_sets_count_instead_of_the_watchs():
    watch = [Actual(sets=1, reps=n, weight_kg=30, source="garmin") for n in (10, 10)]
    mine = Actual(sets=2, reps=12, weight_kg=30)
    assert athlete_state._did([*watch, mine]) == "2 sets: 12 reps @30 kg"
    assert athlete_state._did(watch) == "2 sets: 10, 10 reps @30 kg"


def test_a_weight_put_right_in_chat_keeps_each_sets_reps():
    was = Actual(sets=2, reps=10, weight_kg=30, each_set=[
        SetDone(reps=10, weight_kg=30), SetDone(reps=7, weight_kg=30)])
    now, = log_correction.merged_numbers([was], Actual(weight_kg=35))
    assert [(x.reps, x.weight_kg) for x in now.every_set()] == [(10, 35), (7, 35)]
    assert was.every_set()[0].weight_kg == 30
