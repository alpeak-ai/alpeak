"""Journey — "Am I on track?": per-lift forecasts against what I lift (DESIGN.md §9).

A block forecasts its key lifts from the athlete's own rate of gain; as workouts land, each
lift reads ahead of, inside or below its band; below for 2+ weeks names a visible cause
before the medium loop eases it; a finished block gets a review in the coach chat.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app import clock
from app.models import SINGLE_USER_ID, Observation, ObservationKind

from .harness import Scenario


def _forecast(s: Scenario, plan_id: str) -> dict:
    r = s.client.get(f"/plans/{plan_id}/forecast")
    assert r.status_code == 200, r.text
    return r.json()


def _status(s: Scenario, plan_id: str) -> dict[str, dict]:
    return {st["exercise_id"]: st for st in _forecast(s, plan_id)["status"]}


def _log_past(s: Scenario, plan: dict, **kw) -> None:
    for ses in s.past_sessions(plan):
        s.log_session(plan["id"], ses, **kw)


def test_a_block_forecasts_its_key_lifts_from_my_own_rate(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()

    forecasts = plan["blocks"][0]["forecasts"]
    assert 3 <= len(forecasts) <= 5, [f["display_name"] for f in forecasts]
    by_id = {f["exercise_id"]: f for f in forecasts}
    squat = by_id["barbell_back_squat"]
    # A year of logs: the athlete's own line, ~0.5 kg/week on a ~135 kg e1RM squat.
    assert squat["basis"] == "own" and squat["points"] >= 12
    assert 0.2 <= squat["rate_pct_per_week"] <= 0.7, squat["rate_pct_per_week"]
    mids = [w["mid"] for w in squat["weeks"]]
    assert mids == sorted(mids) and mids[-1] > mids[0]
    for w in squat["weeks"]:
        assert w["low"] < w["mid"] < w["high"]
        assert w["weight_low"] <= w["weight_mid"] <= w["weight_high"]
    # The deload week holds: the week after it expects no more than the deload did.
    assert [w["index"] for w in squat["weeks"] if w["deload"]] == [4]

    # Week 1's weight is the load the plan starts the lift on.
    first = next(p for ses in s.sessions(plan) for p in ses["prescriptions"]
                 if p["exercise_id"] == "barbell_back_squat")
    assert first["start_kg"], first["cue"]
    assert abs(squat["weeks"][0]["weight_mid"] - first["start_kg"]) <= 2.5
    assert squat["reps"] == first["rep_low"]

    # Only lifts with logged weights: no bodyweight pull-ups, no timed core.
    assert all("pull up" not in f["display_name"].lower() for f in forecasts)
    texts = " ".join(w["text"] for w in squat["why"])
    assert "your own rate" in texts.lower() and "%" in texts


def test_thin_history_borrows_a_prior_and_widens_the_band(scenario):
    s: Scenario = scenario("home_dumbbell_beginner")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()

    forecasts = plan["blocks"][0]["forecasts"]
    assert forecasts
    f = forecasts[0]
    assert f["basis"] in ("blend", "prior")
    half = (f["weeks"][0]["high"] - f["weeks"][0]["mid"]) / f["weeks"][0]["mid"]
    assert half > 0.025
    assert any("your experience" in w["text"] for w in f["why"])


def test_after_a_layoff_the_forecast_starts_under_the_old_level(scenario):
    s: Scenario = scenario("returning_after_layoff")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()

    f = plan["blocks"][0]["forecasts"][0]
    assert f["weeks"][0]["mid"] < f["baseline_e1rm"]
    assert any("weeks before this plan" in w["text"] for w in f["why"])


def test_doing_what_the_plan_says_is_on_track(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(started_weeks_ago=2)
    _log_past(s, plan, reps="bottom", rpe=8.0)

    status = _status(s, plan["id"])
    assert status["barbell_back_squat"]["status"] == "inside", status["barbell_back_squat"]
    assert "on track" in status["barbell_back_squat"]["text"]
    assert " kg × " in status["barbell_back_squat"]["text"]


def test_falling_behind_names_the_cause_before_easing(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    # 6 weeks: on a weekend a 4-week block's next sessions are the deload week, already at
    # the 2-set floor, so the forecast has nothing to ease (the test failed on Saturdays).
    plan = s.build_plan(weeks=6, started_weeks_ago=2)
    _log_past(s, plan, reps="bottom", rpe=8.0, load=0.9)
    today = clock.today()
    for d in range(21):
        day = today - timedelta(days=d)
        s.container.repo.add_observation(Observation(
            user_id=SINGLE_USER_ID, kind=ObservationKind.health, source="test",
            external_id=f"sleep-{day.isoformat()}",
            timestamp=datetime(day.year, day.month, day.day, 7, tzinfo=UTC), day=day,
            payload={"metric": "sleep_hours", "value": 4.5},
        ))

    squat = _status(s, plan["id"])["barbell_back_squat"]
    assert squat["status"] == "below" and squat["weeks_below"] >= 2, squat
    assert any("sleep" in c for c in squat["causes"]), squat

    preview = s.review_progress(plan["id"])
    eased = [op for op in preview["ops"] if "forecast" in op["rationale"]
             and op["sets_delta"] == -1]
    assert eased, preview
    assert "sleep" in eased[0]["rationale"]
    assert preview["applicable"], preview["new_issues"]


def test_missed_sessions_are_named_not_eased(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(started_weeks_ago=2)
    past = s.past_sessions(plan)
    # Train only each week's first squat day, lighter; leave the rest unlogged (missed).
    squat_days = [ses for ses in past
                  if any(p["exercise_id"] == "barbell_back_squat" for p in ses["prescriptions"])]
    by_week = {date.fromisoformat(ses["date"]).isocalendar()[:2]: ses
               for ses in reversed(squat_days)}
    for ses in by_week.values():
        s.log_session(plan["id"], ses, reps="bottom", rpe=8.0, load=0.9)

    squat = _status(s, plan["id"])["barbell_back_squat"]
    assert any(c.startswith("you missed") for c in squat.get("causes", [])), squat
    preview = s.review_progress(plan["id"])
    assert not any(op["sets_delta"] == -1 and "Barbell Back Squat is" in op["rationale"]
                   for op in preview["ops"])
    assert "going slower than planned" in preview["rationale"]
    assert "you missed" in preview["rationale"]


def test_one_good_day_is_not_ahead_enough_to_move_the_plan(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(started_weeks_ago=2)
    first = next(ses for ses in s.past_sessions(plan)
                 if any(p["exercise_id"] == "barbell_back_squat" for p in ses["prescriptions"]))
    s.log_session(plan["id"], first, reps="top", rpe=6.0, load=1.1)

    assert _status(s, plan["id"])["barbell_back_squat"]["status"] == "ahead"
    preview = s.review_progress(plan["id"])
    assert not any("forecast" in op["rationale"] for op in preview["ops"])


def test_the_coach_reads_the_forecast(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(started_weeks_ago=1)
    _log_past(s, plan, reps="bottom", rpe=8.0)

    out = s.coach_tool("get_forecast", {})
    assert out["ok"] and out["current_week"] == 2
    squat = next(lf for lf in out["lifts"] if lf["lift"] == "Barbell Back Squat")
    assert squat["weeks"][0]["week"] == 2 and "kg ×" in squat["weeks"][0]["weight"]
    assert squat["now"]["status"] == "inside"


def test_a_finished_block_is_reviewed_once_in_the_coach_chat(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(weeks=4, started_weeks_ago=5)
    _log_past(s, plan, reps="top", rpe=8.0)

    review = _forecast(s, plan["id"])["review"]
    assert review, "a finished block has a review"
    squat = next(i for i in review if i["exercise_id"] == "barbell_back_squat")
    assert squat["verdict"] in ("ahead", "inside", "below")
    assert "forecast" in squat["text"] and "you reached about" in squat["text"]

    s.daily_pull()
    s.daily_pull()
    reviews = [m for m in s.coach_messages() if "How your last plan went" in m["content"]]
    assert len(reviews) == 1, reviews
    assert s.plan(plan["id"])["blocks"][0]["forecast_reviewed"] is True


def test_a_block_built_before_forecasts_gets_one(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan()
    stored = s.container.repo.get_plan(plan["id"])
    assert stored is not None
    stored.blocks[0].forecasts = []
    s.container.repo.save_plan(stored)

    assert _forecast(s, plan["id"])["forecasts"], "made on read for an old block"
    assert s.plan(plan["id"])["blocks"][0]["forecasts"] == []
    s.daily_pull()
    assert s.plan(plan["id"])["blocks"][0]["forecasts"], "persisted by the daily job"
