"""Forecast math (app/coach/forecast.py, DESIGN.md §9 forecasts): no mocks, real objects."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from app.coach import forecast
from app.models import Observation, ObservationKind, Plan

D0 = date(2026, 6, 1)  # a Monday


def test_weight_and_e1rm_are_inverse_and_match_the_planners_start_load():
    e = 120.0
    kg = forecast.weight_for(e, 6, 2)
    assert abs(forecast.set_e1rm(6, kg, 2) - e) < 1e-9
    # planner._starting_load: e1RM / (1 + (rep_low + RIR) / 30)
    assert abs(kg - e / (1 + 8 / 30)) < 1e-9


def test_rounding_by_equipment_step():
    assert forecast._round(83.7, 2.5) == 82.5
    assert forecast._round(83.7, 2.5, "up") == 85.0
    assert forecast._round(15.1, 2.0, "down") == 14.0


def _weekly(values: list[float]) -> list[tuple[date, float]]:
    return [(D0 + timedelta(weeks=i), v) for i, v in enumerate(values)]


def test_own_rate_takes_over_from_the_prior_as_weeks_accumulate():
    steady = [100 + 0.5 * i for i in range(20)]
    own = forecast._rate(_weekly(steady), "beginner", D0 + timedelta(weeks=20))
    assert own.basis == "own" and abs(own.pct - 0.5) < 0.1
    few = forecast._rate(_weekly(steady[:6]), "beginner", D0 + timedelta(weeks=6))
    assert few.basis == "blend" and own.pct < few.pct < 1.0  # pulled toward 1 %/week
    none = forecast._rate(_weekly(steady[:2]), "advanced", D0 + timedelta(weeks=2))
    assert none.basis == "prior" and none.pct == 0.25


def test_a_falling_line_holds_instead_of_forecasting_a_loss():
    falling = [120 - 0.5 * i for i in range(20)]
    r = forecast._rate(_weekly(falling), "intermediate", D0 + timedelta(weeks=20))
    assert r.pct == 0.0


def _activity(day: date, sport: str, minutes: int) -> Observation:
    return Observation(
        user_id="u", kind=ObservationKind.activity, source="garmin", external_id=f"{sport}-{day}",
        timestamp=datetime(day.year, day.month, day.day, 18, tzinfo=UTC), day=day,
        payload={"type": "activity", "kind": "other", "sport": sport, "name": sport,
                 "duration_seconds": minutes * 60},
    )


def test_sport_outside_the_plan_on_the_same_muscles_is_a_cause():
    obs = [_activity(D0 + timedelta(days=d), "bouldering", 90) for d in (1, 3, 8, 10)]
    found = forecast.causes(Plan(title="t"), obs, {"lats", "biceps"}, D0,
                            D0 + timedelta(days=13), as_of=D0 + timedelta(days=14))
    assert found and "bouldering" in found[0] and "lats" in found[0]
    # The same sport doesn't explain a squat falling behind.
    assert forecast.causes(Plan(title="t"), obs, {"quadriceps"}, D0, D0 + timedelta(days=13),
                           as_of=D0 + timedelta(days=14)) == []


def test_review_message_skips_lifts_with_nothing_to_compare():
    assert forecast.review_message([{"verdict": "no_data", "text": "x"}]) is None
    msg = forecast.review_message([{"verdict": "inside", "text": "Squat: on forecast."}])
    assert msg and "How your last plan went" in msg and "- Squat: on forecast." in msg
