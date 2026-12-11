"""Journey — "loved the goblet squat, not a fan of the lunges" (DESIGN.md §5, §7).

After a workout the athlete can say, per exercise, whether they liked doing it. A like
joins the exercises they like (picked first in the next programmes); a "not for me" joins
the ones they avoid and leaves the workouts still to do, swapped for the planner's next
pick, with Undo. The coach reads both in the workout's log.
"""

from __future__ import annotations

from datetime import date

from app.coach import athlete_state
from app.models import SINGLE_USER_ID

from .harness import Scenario


def _repeats(s: Scenario) -> tuple[dict, list[dict], str, str]:
    """A plan, its workouts in date order, and two exercises of the first workout that
    come back later (one to like, one to dislike)."""
    s.history.activities = [a for a in s.history.activities if a.day < date.today()]
    s.declare_intake()
    plan = s.build_plan()
    sessions = sorted(s.sessions(plan), key=lambda x: x["date"])
    back = [p["exercise_id"] for p in sessions[0]["prescriptions"]
            if s.exercise(p["exercise_id"]).movement_pattern
            and sum(any(q["exercise_id"] == p["exercise_id"] for q in x["prescriptions"])
                    for x in sessions[1:]) >= 1]
    assert len(back) >= 2, "the first workout needs two exercises that come back"
    return plan, sessions, back[0], back[1]


def _log(s: Scenario, plan_id: str, session: dict, liked: dict[str, bool]) -> dict:
    entries = [{"prescription_id": p["id"], "sets": p["sets"], "reps": p["rep_low"] or 8,
                "weight_kg": 20.0, "rpe": 8.0,
                **({"liked": liked[p["exercise_id"]]} if p["exercise_id"] in liked else {})}
               for p in session["prescriptions"]]
    r = s.client.post(f"/plans/{plan_id}/sessions/{session['id']}/log", json={"entries": entries})
    assert r.status_code == 200, r.text
    return r.json()


def _follow(s: Scenario, plan_id: str, session: dict):
    r = s.client.post(f"/plans/{plan_id}/sessions/{session['id']}/follow-taste")
    assert r.status_code == 200, r.text
    return r.json()


def test_liked_kept_disliked_swapped_out_with_undo(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, sessions, liked_id, disliked_id = _repeats(s)
    first = sessions[0]

    logged = _log(s, plan["id"], first, {liked_id: True, disliked_id: False})
    by_ex = {p["exercise_id"]: p for p in logged["prescriptions"]}
    assert by_ex[liked_id]["actuals"][-1]["liked"] is True
    assert by_ex[disliked_id]["actuals"][-1]["liked"] is False
    liked_name, disliked_name = s.exercise(liked_id).name, s.exercise(disliked_id).name
    assert liked_name in s.value("liked_exercises")
    assert disliked_name in s.value("avoided_exercises")
    assert disliked_name in s.container.repo.get_user_model(SINGLE_USER_ID).dislikes

    out = _follow(s, plan["id"], first)
    assert out and out["note"] and out["undo_version"] == out["plan"]["version"]
    ahead = [x for x in s.sessions(out["plan"]) if x["id"] != first["id"] and x["date"] >= str(date.today())
             and x["status"] in ("planned", "synced")]
    assert ahead and not any(p["exercise_id"] == disliked_id for x in ahead for p in x["prescriptions"])
    # The liked one stays where it was.
    assert any(p["exercise_id"] == liked_id for x in ahead for p in x["prescriptions"])
    # The workout just done keeps what was done.
    done = next(x for x in s.sessions(out["plan"]) if x["id"] == first["id"])
    assert any(p["exercise_id"] == disliked_id for p in done["prescriptions"])

    # Asking again changes nothing more.
    assert _follow(s, plan["id"], first) is None

    r = s.client.post(f"/plans/{plan['id']}/undo", params={"version": out["undo_version"]})
    assert r.status_code == 200, r.text
    assert any(p["exercise_id"] == disliked_id for x in s.sessions(r.json())
               if x["id"] != first["id"] for p in x["prescriptions"])


def test_the_coach_reads_it_and_a_change_of_mind_moves_it(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, sessions, _, disliked_id = _repeats(s)
    first = sessions[0]
    logged = _log(s, plan["id"], first, {disliked_id: False})
    slot = next(p for p in logged["prescriptions"] if p["exercise_id"] == disliked_id)
    from app.models import Actual

    assert "didn't like it" in athlete_state._did([Actual.model_validate(a) for a in slot["actuals"]])

    # Re-logged as liked: it moves from avoided to liked, never in both.
    _log(s, plan["id"], first, {disliked_id: True})
    name = s.exercise(disliked_id).name
    assert name in s.value("liked_exercises")
    assert name not in (s.value("avoided_exercises") or [])


def test_nothing_said_nothing_changes(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, sessions, _, _ = _repeats(s)
    _log(s, plan["id"], sessions[0], {})
    assert not s.value("liked_exercises")
    assert _follow(s, plan["id"], sessions[0]) is None


def test_switched_off_nothing_changes(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, sessions, liked_id, disliked_id = _repeats(s)
    r = s.client.put("/admin/features/exercise_likes", json={"mode": "off"})
    assert r.status_code == 200, r.text
    _log(s, plan["id"], sessions[0], {liked_id: True, disliked_id: False})
    assert s.exercise(liked_id).name not in (s.value("liked_exercises") or [])
    assert s.exercise(disliked_id).name not in (s.value("avoided_exercises") or [])
    assert _follow(s, plan["id"], sessions[0]) is None
