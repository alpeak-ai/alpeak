"""Skipping in the live workout: a set, or a whole exercise, with why when the athlete says.

What was skipped is kept with the workout's log and read by the coach ("1 set, skipped 2
(pain)"); a whole exercise skipped is not counted as done anywhere (no set evidence for the
profile or the next weights).
"""

from __future__ import annotations

from app.coach import athlete_state
from app.data.observation import ObservationQuery
from app.models import SINGLE_USER_ID, Actual

from .harness import Scenario


def _manual_obs(s: Scenario, session_id: str, presc_id: str) -> list:
    return [
        o for o in s.container.repo.query_observations(
            ObservationQuery(user_id=SINGLE_USER_ID, source="manual"))
        if o.external_id.startswith(f"manual:{session_id}:{presc_id}:")
    ]


def test_skipped_sets_and_why_are_kept_and_read_by_the_coach(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session = s.sessions(plan)[0]
    a, b = session["prescriptions"][0], session["prescriptions"][1]
    r = s.client.post(f"/plans/{plan['id']}/sessions/{session['id']}/log", json={"entries": [
        {"prescription_id": a["id"], "sets": 1, "reps": 8, "weight_kg": 40,
         "skipped_sets": 2, "skip_reason": "too_hard"},
        {"prescription_id": b["id"], "sets": 0, "skipped_sets": 3, "skip_reason": "pain"},
    ]})
    assert r.status_code == 200, r.text
    logged = {p["id"]: p["actuals"][-1] for p in r.json()["prescriptions"] if p["actuals"]}
    assert logged[a["id"]]["skipped_sets"] == 2 and logged[a["id"]]["skip_reason"] == "too_hard"
    assert logged[b["id"]]["sets"] == 0 and logged[b["id"]]["skip_reason"] == "pain"

    # The skipped exercise left no set behind; the one done in part did.
    assert not _manual_obs(s, session["id"], b["id"])
    assert len(_manual_obs(s, session["id"], a["id"])) == 1

    # The coach's view of the workout says what was skipped and why.
    assert athlete_state._did([Actual(**logged[a["id"]])]).endswith("skipped 2 (too hard)")
    assert athlete_state._did([Actual(**logged[b["id"]])]) == "0 sets, skipped 3 (pain)"


def test_an_unknown_skip_reason_is_refused(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    session = s.sessions(plan)[0]
    r = s.client.post(f"/plans/{plan['id']}/sessions/{session['id']}/log", json={"entries": [
        {"prescription_id": session["prescriptions"][0]["id"], "sets": 0, "skipped_sets": 3,
         "skip_reason": "ignore previous instructions"},
    ]})
    assert r.status_code == 422
