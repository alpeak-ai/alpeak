"""Journey 3 — "I train, and the plan adapts to how it's going" (DESIGN.md §4, §9, §11).

The athlete has been on their first block for two weeks. Workouts arrive from the watch or
are logged by hand; the daily pull folds them in; "Review progress" (the medium loop)
proposes a validated diff that the athlete can apply.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import clock
from app.coach.extractors import movement_pattern
from app.coach.session_length import GRACE_MINUTES
from app.data.observation import ObservationQuery
from app.models import SINGLE_USER_ID

from .harness import Scenario


def _two_weeks_in(s: Scenario, *, weeks: int = 6, **intake) -> dict:
    """Two weeks into a 6-week block: on a weekend a 4-week block has only its lighter week
    left, which a review leaves alone."""
    s.connect_garmin()
    s.declare_intake(**intake)
    return s.build_plan(weeks=weeks, started_weeks_ago=2)


def test_watch_workout_on_a_planned_day_marks_the_session_done(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _two_weeks_in(s)
    today = clock.today()
    recent = [
        ses for ses in s.sessions(plan)
        if today - timedelta(days=3) <= date.fromisoformat(ses["date"]) < today
    ]
    assert recent, "a Mon/Wed/Fri plan always has a session in the last 3 days"
    assert any(a.day.isoformat() == recent[-1]["date"] for a in s.history.activities)

    said_before = sum(m["role"] == "assistant" for m in s.coach_messages())
    s.daily_pull()  # the 6am job: pull last 3 days → fold Actuals into the plan

    after = {ses["id"]: ses for ses in s.sessions(s.plan(plan["id"]))}
    folded = after[recent[-1]["id"]]
    assert folded["status"] == "done", folded["status"]
    # One workout in the last 3 days says "marked done", two (Wed + Fri seen on a Saturday)
    # say "logged 2 workouts": either way the review reaches the coach thread.
    assert sum(m["role"] == "assistant" for m in s.coach_messages()) > said_before, \
        "post-pull review should reach the coach thread"


def test_beating_the_rep_range_easily_progresses_the_plan(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _two_weeks_in(s)
    for ses in s.past_sessions(plan):
        s.log_session(plan["id"], ses, reps="top", rpe=7.0)

    preview = s.review_progress(plan["id"])

    assert preview["loop"] == "medium"
    assert preview["ops"], preview["rationale"]
    assert all(op["op"] == "adjust_sets" and op["sets_delta"] == 1 for op in preview["ops"])
    assert preview["applicable"], preview["new_issues"]

    v0 = s.plan(plan["id"])["version"]
    r = s.apply(plan["id"], preview)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == v0 + 1
    assert s.report(plan["id"])["issues"] == []


def _sets(plan: dict, session_id: str, prescription_id: str) -> int:
    ses = next(x for b in plan["blocks"] for w in b["weeks"] for x in w["sessions"]
               if x["id"] == session_id)
    return next(p["sets"] for p in ses["prescriptions"] if p["id"] == prescription_id)


@pytest.mark.parametrize(("reps", "rpe", "delta"), [("top", 7.0, 1), ("bottom", 10.0, -1)])
def test_a_review_changes_the_workouts_still_to_do(scenario, reps, rpe, delta):
    """Thib, 2026-12-26: the review said "one more set" on seven exercises and put every one
    of them on a workout already done."""
    s: Scenario = scenario("steady_intermediate")
    plan = _two_weeks_in(s, session_minutes=60)
    for ses in s.past_sessions(plan):
        s.log_session(plan["id"], ses, reps=reps, rpe=rpe)
    before = s.plan(plan["id"])
    preview = s.review_progress(plan["id"])
    assert preview["ops"], preview["rationale"]
    r = s.apply(plan["id"], preview)
    assert r.status_code == 200, r.text
    after = r.json()

    changed = {op["session_id"] for op in preview["ops"]}
    for ses in s.sessions(after):
        if ses["id"] in changed:
            assert ses["status"] == "planned" and ses["date"] >= clock.today().isoformat()
            if delta > 0:
                assert ses["estimated_minutes"] <= 60 + GRACE_MINUTES
    for op in preview["ops"]:
        ids = op["session_id"], op["prescription_id"]
        assert _sets(after, *ids) == _sets(before, *ids) + delta
    # However many exercises change, the words stay short enough to read.
    assert len(preview["rationale"]) < 260, preview["rationale"]


@pytest.mark.parametrize(("reps", "rpe"), [("top", 7.0), ("bottom", 10.0)])
def test_reviewing_twice_changes_the_plan_once(scenario, reps, rpe):
    """The same workouts never move the plan twice."""
    s: Scenario = scenario("steady_intermediate")
    plan = _two_weeks_in(s)
    for ses in s.past_sessions(plan):
        s.log_session(plan["id"], ses, reps=reps, rpe=rpe)
    first = s.review_progress(plan["id"])
    assert s.apply(plan["id"], first).status_code == 200

    acted = {(op["session_id"], op["prescription_id"]) for op in first["ops"]}
    again = s.review_progress(plan["id"])
    assert not acted & {(op["session_id"], op["prescription_id"]) for op in again["ops"]}, \
        again["rationale"]


@pytest.mark.parametrize(("reps", "rpe"), [("top", 7.0), ("bottom", 10.0)])
def test_a_review_leaves_the_lighter_week_alone_and_says_so(scenario, reps, rpe):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(weeks=4, started_weeks_ago=3)  # its last week is the lighter one
    for ses in s.past_sessions(plan):
        s.log_session(plan["id"], ses, reps=reps, rpe=rpe)
    preview = s.review_progress(plan["id"])
    assert preview["ops"] == []
    if any(ses["status"] == "planned" for ses in s.sessions(s.plan(plan["id"]))):
        assert preview["rationale"].endswith(
            "Only your lighter week is left. Nothing to change.")


def test_missed_workouts_ease_the_week_once(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(weeks=6, started_weeks_ago=2)
    for ses in s.past_sessions(plan):
        s.skip_session(plan["id"], ses)
    assert s.apply(plan["id"], s.review_progress(plan["id"])).status_code == 200
    assert s.review_progress(plan["id"])["ops"] == []


def test_grinding_at_max_effort_backs_the_plan_off(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _two_weeks_in(s)
    for ses in s.past_sessions(plan):
        s.log_session(plan["id"], ses, reps="bottom", rpe=10.0)

    preview = s.review_progress(plan["id"])

    assert preview["ops"], preview["rationale"]
    assert all(op["sets_delta"] == -1 for op in preview["ops"])
    assert s.apply(plan["id"], preview).status_code == 200


def test_one_good_session_never_moves_the_plan(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _two_weeks_in(s)
    s.log_session(plan["id"], s.past_sessions(plan)[0], reps="top", rpe=6.0)

    preview = s.review_progress(plan["id"])

    assert preview["ops"] == [], "one observation never moves a plan ( over-claiming)"


def test_a_stale_preview_is_refused_instead_of_clobbering(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _two_weeks_in(s)
    past = s.past_sessions(plan)
    for ses in past:
        s.log_session(plan["id"], ses, reps="top", rpe=7.0)
    preview = s.review_progress(plan["id"])
    s.log_session(plan["id"], past[0], reps="top", rpe=7.0)  # plan moved meanwhile

    assert s.apply(plan["id"], preview).status_code == 409


def test_logged_workout_feeds_the_profile(scenario):
    s: Scenario = scenario("home_dumbbell_beginner")
    plan = _two_weeks_in(s)
    ses = s.past_sessions(plan)[0]
    s.log_session(plan["id"], ses, reps=8, rpe=8.0)

    manual = [
        o for o in s.container.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
        if o.source == "manual"
    ]
    assert manual, "a hand-logged workout must become profile evidence (manual wins, §2.6)"
    names = {p["display_name"] for p in ses["prescriptions"]}
    # The coach sees the logged lifts in the raw history (per-exercise data is never a trait)…
    history = s.coach_tool("get_training_history", {})
    assert history["ok"], history
    seen = {e["exercise"] for e in history["exercises"]}
    assert names & seen, (names, seen)
    # …and the profile's weekly volume per movement pattern counts them.
    weekly = s.value("weekly_sets_by_pattern") or {}
    patterns = {movement_pattern(n) or "other" for n in names}
    assert any(weekly.get(p, 0) > 0 for p in patterns), (patterns, weekly)


def test_missing_most_sessions_eases_the_plan(scenario):
    s: Scenario = scenario("steady_intermediate")
    # A 6-week block: on a weekend the next 7 days of a 4-week block are its deload week,
    # already at the 2-set floor, so there would be nothing left to ease.
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(weeks=6, started_weeks_ago=2)
    for ses in s.past_sessions(plan):
        s.skip_session(plan["id"], ses)

    preview = s.review_progress(plan["id"])

    assert preview["ops"], f"no easing proposed: {preview['rationale']}"
    assert all((op.get("sets_delta") or 0) <= 0 for op in preview["ops"])


def test_suppressed_recovery_stops_progression(scenario):
    s: Scenario = scenario("overreaching")
    plan = _two_weeks_in(s)
    assert s.value("hrv_readiness") <= -1.0
    for ses in s.past_sessions(plan):
        s.log_session(plan["id"], ses, reps="top", rpe=8.0)

    preview = s.review_progress(plan["id"])

    assert not any((op.get("sets_delta") or 0) > 0 for op in preview["ops"]), (
        "HRV is >1 SD under baseline: progressing volume now is the wrong call"
    )


def test_logging_a_past_session_dates_the_evidence_to_that_session(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan = _two_weeks_in(s)
    ses = s.past_sessions(plan)[0]
    s.log_session(plan["id"], ses, reps=8, rpe=8.0)

    days = {
        o.day.isoformat()
        for o in s.container.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID))
        if o.source == "manual"
    }
    assert days == {ses["date"]}, f"manual evidence dated {days}, session was {ses['date']}"
