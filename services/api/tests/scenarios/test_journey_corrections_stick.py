"""Journey 4 — "When I correct the coach, it stays corrected" (DESIGN.md §2.6, §5, §13 You).

The athlete fixes, deletes or adds facts on the You screen; then life goes on — the daily
pull brings new workouts, they log sessions — and every rebuild of the profile must keep
their word over the data's.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app import clock
from app.models import ActivityKind, ActivitySummary, PerformedSet

from .harness import Scenario


def _new_squat_session(s: Scenario, ext: str = "new-1") -> None:
    """A fresh heavy squat session shows up on the watch today."""
    today = clock.today()
    s.add_watch_workout(ActivitySummary(
        provider="garmin", external_id=ext, day=today,
        start=datetime(today.year, today.month, today.day, 6, 0, tzinfo=UTC),
        kind=ActivityKind.strength, name="Strength", duration_seconds=3600,
        exercise_sets=[
            PerformedSet(exercise_name="Barbell Back Squat", reps=3, weight_kg=135.0, rpe=9.0)
            for _ in range(5)
        ],
    ))


def test_deleted_fact_is_never_resurrected_by_new_evidence(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    key = "e1rm:barbell_back_squat"
    assert s.trait(key)["status"] == "active"

    r = s.client.post(f"/profile/traits/{key}/reject", json={"reason": "old max, not true"})
    assert r.status_code == 200, r.text

    _new_squat_session(s)
    s.daily_pull()

    t = s.trait(key)
    assert t["status"] == "rejected", t
    assert key not in s.profile()["to_confirm"]


def test_deleted_fact_no_longer_feeds_the_planner(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    key = "e1rm:barbell_back_squat"
    assert s.client.post(f"/profile/traits/{key}/reject", json={}).status_code == 200

    s.daily_pull()

    assert key not in s.planning_inputs().get("e1rm_estimates", {})


def test_corrected_value_wins_over_inference_across_rebuilds(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    key = "primary_training_days"
    r = s.client.post(
        f"/profile/traits/{key}/correct", json={"value": ["Tuesday", "Thursday", "Saturday"]}
    )
    assert r.status_code == 200, r.text

    _new_squat_session(s)
    s.daily_pull()

    t = s.trait(key)
    assert t["source"] == "declared" and t["status"] == "active"
    assert t["value"] == ["Tuesday", "Thursday", "Saturday"]


def test_declared_fact_wins_over_the_same_inferred_fact(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    inferred = s.value("avg_sessions_per_week")
    assert inferred is not None

    r = s.client.post("/profile/traits", json={"key": "avg_sessions_per_week", "value": 2})
    assert r.status_code == 200, r.text
    _new_squat_session(s)
    s.daily_pull()

    t = s.trait("avg_sessions_per_week")
    assert t["source"] == "declared" and t["value"] == 2, t


def test_new_heavy_session_moves_the_estimate_up(scenario):
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    before = s.value("e1rm:barbell_back_squat")

    _new_squat_session(s)  # 5×3 @ 135 kg ≈ 148 kg e1RM, well above the current estimate
    s.daily_pull()

    after = s.value("e1rm:barbell_back_squat")
    assert after > before, f"e1RM did not respond to a heavier session: {before} → {after}"
