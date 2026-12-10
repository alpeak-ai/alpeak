"""Journey — "I did the barbell decline bench, not the dumbbell one" (DESIGN.md §5, §7).

Logging a workout in the app, the athlete taps an exercise's name and picks the one they
really did: from the same choices a swap offers, or any exercise found by name. The slot
then names what was done, so the history, the next weights and the coach follow it. Once
is a crowded gym; the second time the same exercise stands in for the same planned one,
the workouts still to do take it (with Undo) and it joins what they like.
"""

from __future__ import annotations

from datetime import date

from app.coach import training_history
from app.data.observation import ObservationQuery
from app.models import SINGLE_USER_ID, SessionStatus

from .harness import Scenario


def _plan_with_a_repeat(s: Scenario) -> tuple[dict, str, list[dict]]:
    """A plan and an exercise of its first workout that comes back in later ones; the
    workouts that have it, in date order."""
    s.history.activities = [a for a in s.history.activities if a.day < date.today()]
    s.declare_intake()
    plan = s.build_plan()
    sessions = sorted(s.sessions(plan), key=lambda x: x["date"])
    for p in sessions[0]["prescriptions"]:
        having = [x for x in sessions if any(q["exercise_id"] == p["exercise_id"]
                                            for q in x["prescriptions"])]
        if len(having) >= 3 and s.exercise(p["exercise_id"]).movement_pattern:
            return plan, p["exercise_id"], having
    raise AssertionError("no exercise of the first workout comes back three times")


def _slot(session: dict, exercise_id: str) -> dict:
    return next(p for p in session["prescriptions"] if p["exercise_id"] == exercise_id)


def _options(s: Scenario, plan_id: str, session: dict, presc_id: str, q: str = "") -> list[dict]:
    r = s.client.get(f"/plans/{plan_id}/sessions/{session['id']}/prescriptions/{presc_id}/swap",
                     params={"done": "true", **({"q": q} if q else {})})
    assert r.status_code == 200, r.text
    return r.json()["options"]


def _log_instead(s: Scenario, plan_id: str, session: dict, presc_id: str, done_id: str,
                 kg: float = 30.0) -> dict:
    entries = [{"prescription_id": p["id"], "sets": p["sets"], "reps": p["rep_low"] or 8,
                "weight_kg": kg, "rpe": 8.0,
                **({"exercise_id": done_id} if p["id"] == presc_id else {})}
               for p in session["prescriptions"]]
    r = s.client.post(f"/plans/{plan_id}/sessions/{session['id']}/log", json={"entries": entries})
    assert r.status_code == 200, r.text
    return r.json()


def _follow(s: Scenario, plan_id: str, session: dict):
    r = s.client.post(f"/plans/{plan_id}/sessions/{session['id']}/follow-done-instead")
    assert r.status_code == 200, r.text
    return r.json()


def test_log_another_exercise_then_the_plan_follows_the_second_time(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, planned_id, having = _plan_with_a_repeat(s)
    first = having[0]
    slot = _slot(first, planned_id)

    planned, *options = _options(s, plan["id"], first, slot["id"])
    assert planned["exercise_id"] == planned_id
    assert options and planned_id not in {o["exercise_id"] for o in options}
    others = {p["exercise_id"] for p in first["prescriptions"]} - {planned_id}
    assert not others & {o["exercise_id"] for o in options}
    done = options[0]
    assert {"load_per", "weighted"} <= set(done)

    logged = _log_instead(s, plan["id"], first, slot["id"], done["exercise_id"])
    row = next(p for p in logged["prescriptions"] if p["id"] == slot["id"])
    assert row["exercise_id"] == done["exercise_id"]
    assert row["planned_exercise_id"] == planned_id
    assert logged["status"] == SessionStatus.done.value
    # The sets count under what was done.
    obs = s.container.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
    hist = training_history.training_history(obs, as_of=date.today(), weeks=2)
    assert any(e["exercise"] == s.exercise(done["exercise_id"]).name for e in hist["exercises"])

    # Once is nothing to follow: the workouts ahead keep the planned exercise.
    assert _follow(s, plan["id"], first) is None
    assert all(_slot(x, planned_id) for x in s.sessions(s.plan(plan["id"]))
               if x["id"] in {h["id"] for h in having[1:]})

    # The second time, the workouts still to do take it.
    second = having[1]
    _log_instead(s, plan["id"], second, _slot(second, planned_id)["id"], done["exercise_id"])
    out = _follow(s, plan["id"], second)
    assert out and out["note"] and out["undo_version"] == out["plan"]["version"]
    later = [x for x in s.sessions(out["plan"]) if x["id"] in {h["id"] for h in having[2:]}]
    assert later and all(
        any(p["exercise_id"] == done["exercise_id"] for p in x["prescriptions"])
        and not any(p["exercise_id"] == planned_id for p in x["prescriptions"])
        for x in later)
    assert s.exercise(done["exercise_id"]).name in s.value("liked_exercises")

    # Undo puts the workouts ahead back.
    r = s.client.post(f"/plans/{plan['id']}/undo", params={"version": out["undo_version"]})
    assert r.status_code == 200, r.text
    back = [x for x in s.sessions(r.json()) if x["id"] in {h["id"] for h in having[2:]}]
    assert all(any(p["exercise_id"] == planned_id for p in x["prescriptions"]) for x in back)


def test_found_by_name_and_put_back(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, planned_id, having = _plan_with_a_repeat(s)
    first = having[0]
    slot = _slot(first, planned_id)

    found = _options(s, plan["id"], first, slot["id"], q="decline barbell bench")
    pick = next(o for o in found if o["exercise_id"] == "decline_barbell_bench_press")
    assert pick["load_per"] is None and pick["weighted"]
    _log_instead(s, plan["id"], first, slot["id"], pick["exercise_id"])

    # Logging it again as planned puts the planned exercise back in the slot.
    again = _log_instead(s, plan["id"], first, slot["id"], planned_id)
    row = next(p for p in again["prescriptions"] if p["id"] == slot["id"])
    assert row["exercise_id"] == planned_id and row["planned_exercise_id"] is None

    # An exercise the catalog doesn't know is refused, nothing saved.
    entries = [{"prescription_id": slot["id"], "sets": 3, "reps": 8, "exercise_id": "made_up"}]
    r = s.client.post(f"/plans/{plan['id']}/sessions/{first['id']}/log", json={"entries": entries})
    assert r.status_code == 422
