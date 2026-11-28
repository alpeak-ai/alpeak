"""Journey — "I did the row machine instead of the chest-supported row" (DESIGN.md §5, §7, §8).

The athlete trains today's planned session on the watch, but does one slot on another
machine, and tells the coach. The coach corrects the log through a tool: the session (matched
from Garmin) now says what was really done, the watch's sets count once under the exercise
actually done, numbers the athlete gives replace the watch's, a re-import changes nothing, the
preference ("I like it better, the other feels unstable") steers the next plan, and deleting
the log puts everything back as the watch recorded it.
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
    otherwise already hold a workout today, which the import would match instead."""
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


def _train_and_import(s: Scenario, plan: dict, session: dict) -> None:
    workout = s.garmin_preview(plan["id"], session)
    s.train_on_watch(session, workout)
    s.import_from_garmin(plan["id"], date.today(), date.today())


def _slot(s: Scenario, plan_id: str, presc_id: str):
    plan = s.container.repo.get_plan(plan_id)
    assert plan is not None
    return next(p for x in plan.all_sessions() for p in x.prescriptions if p.id == presc_id), plan


def test_coach_swaps_the_exercise_done_in_a_garmin_matched_session(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, session, row_id = _today_with_db_row(s)
    _train_and_import(s, plan, session)
    row, p = _slot(s, plan["id"], row_id)
    assert p.all_sessions()[0].status == SessionStatus.done
    watch_sets = len(row.actuals)
    assert watch_sets and all(a.source == "garmin" for a in row.actuals)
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
    # The watch's sets are what was done: they stay, now under the machine row.
    assert len(row.actuals) == watch_sets and all(a.source == "garmin" for a in row.actuals)
    hist = _history(s)
    assert hist[DONE]["sets"] == watch_sets
    # ... and count once: the watch's copy under the planned slot is superseded.
    assert sum(e["sets"] for e in hist.values()) == sum(e["sets"] for e in before.values())

    # A re-import of the same window changes nothing.
    version = s.plan(plan["id"])["version"]
    s.import_from_garmin(plan["id"], date.today(), date.today())
    row, _ = _slot(s, plan["id"], row_id)
    assert row.display_name == DONE and len(row.actuals) == watch_sets
    assert s.plan(plan["id"])["version"] == version

    # The preference is declared and steers the next plan.
    assert DONE in s.value("liked_exercises") and PLANNED in s.value("avoided_exercises")
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert PLANNED in user.dislikes
    nxt = s.build_plan()
    names = {p["display_name"] for x in s.sessions(nxt) for p in x["prescriptions"]}
    assert PLANNED not in names and DONE in names


def test_numbers_replace_the_watch_and_deleting_the_log_restores_it(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, session, row_id = _today_with_db_row(s)
    _train_and_import(s, plan, session)
    row, _ = _slot(s, plan["id"], row_id)
    watch = [a.model_copy() for a in row.actuals]
    total = sum(e["sets"] for e in _history(s).values())

    out = s.coach_tool("correct_logged_workout", {
        "exercise": PLANNED, "done_instead": "machine row", "sets": 4, "reps": 10,
        "weight_kg": 50,
    }, message="it was the machine row today, 4x10 at 50 kg")

    assert out["ok"], out
    row, _ = _slot(s, plan["id"], row_id)
    assert [(a.sets, a.reps, a.weight_kg, a.source) for a in row.actuals] == [(4, 10, 50, "manual")]
    assert len(row.replaced_actuals) == len(watch)
    hist = _history(s)
    assert hist[DONE]["sets"] == 4 and hist[DONE]["best_set"]["weight_kg"] == 50
    assert sum(e["sets"] for e in hist.values()) == total - len(watch) + 4

    # Just the weight: the sets and reps stay as they were corrected.
    out = s.coach_tool("correct_logged_workout", {"exercise": "row machine", "weight_kg": 55},
                       message="sorry, the row machine was 55 kg")
    assert out["ok"], out
    row, _ = _slot(s, plan["id"], row_id)
    assert [(a.sets, a.reps, a.weight_kg) for a in row.actuals] == [(4, 10, 55)]

    r = s.client.delete(f"/plans/{plan['id']}/sessions/{session['id']}/log")
    assert r.status_code == 200, r.text
    row, p = _slot(s, plan["id"], row_id)
    assert row.display_name == PLANNED and row.planned_exercise_id is None
    assert [(a.reps, a.weight_kg, a.source) for a in row.actuals] == [
        (a.reps, a.weight_kg, a.source) for a in watch]
    assert row.replaced_actuals == []
    assert p.all_sessions()[0].status == SessionStatus.done
    assert DONE not in _history(s)
    assert sum(e["sets"] for e in _history(s).values()) == total


def test_skipped_and_added_exercises(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, session, row_id = _today_with_db_row(s)
    _train_and_import(s, plan, session)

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
    assert row.actuals == [] and row.replaced_actuals
    added = today.prescriptions[-1]
    assert added.added_in_log and added.display_name == out["exercise"]
    assert out["exercise"] in _history(s)

    r = s.client.delete(f"/plans/{plan['id']}/sessions/{session['id']}/log")
    assert r.status_code == 200, r.text
    p = s.container.repo.get_plan(plan["id"])
    assert p is not None
    today = p.all_sessions()[0]
    assert not any(x.added_in_log for x in today.prescriptions)
    assert next(x for x in today.prescriptions if x.id == row_id).actuals


def test_a_correction_before_the_watch_syncs_still_counts_once(scenario):
    """The athlete tells the coach first, the Garmin import lands afterwards: the watch's
    sets go to the corrected slot and the profile counts them once."""
    s: Scenario = scenario("steady_intermediate")
    plan, session, row_id = _today_with_db_row(s)
    workout = s.garmin_preview(plan["id"], session)

    out = s.coach_tool("correct_logged_workout", {
        "exercise": PLANNED, "done_instead": "row machine", "sets": 3, "reps": 12,
        "weight_kg": 45})
    assert out["ok"], out
    s.train_on_watch(session, workout)
    s.import_from_garmin(plan["id"], date.today(), date.today())

    row, _ = _slot(s, plan["id"], row_id)
    assert row.display_name == DONE
    assert [(a.sets, a.reps, a.weight_kg) for a in row.actuals] == [(3, 12, 45)]
    assert _history(s)[DONE]["sets"] == 3
    assert PLANNED not in _history(s)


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
