"""When each athlete usually trains (app/coach/training_time.py).

Pins: the window comes from real start times only (live workouts with their UTC offset,
watch/phone strength workouts), weekdays and weekends apart, at least 4 workouts a part;
logs typed in later never count; the learned window is a Quick question in slot words and
a Profile field; what the athlete says wins over what was learned. No mocks: real
observations, real repository, real TestClient flow.
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.coach import training_time
from app.coach.confirm_questions import question
from app.coach.extractors import ExtractionContext, ProfileExtractor
from app.models import (
    SINGLE_USER_ID,
    Observation,
    ObservationKind,
    ProfileTrait,
    TraitSource,
    UserModel,
)
from app.models.user import ExperienceLevel

NOW = datetime(2026, 12, 10, 20, 0, tzinfo=UTC)  # a Thursday


def _day(back: int) -> date:
    return (NOW - timedelta(days=back)).date()


def _strength(back: int, hh: int, mm: int = 0, kind: str = "strength",
              source: str = "garmin") -> Observation:
    d = _day(back)
    return Observation(
        user_id=SINGLE_USER_ID, kind=ObservationKind.activity, source=source,
        external_id=f"{source}-{back}-{hh}-{kind}",
        timestamp=datetime(d.year, d.month, d.day, hh, mm, tzinfo=UTC), day=d,
        payload={"kind": kind, "duration_seconds": 3000},
    )


def _manual(back: int, hh: int | None, mm: int = 0) -> Observation:
    d = _day(back)
    payload: dict = {"type": "set", "exercise_name": "Back Squat", "reps": 5}
    if hh is not None:
        payload["local_start"] = datetime(d.year, d.month, d.day, hh, mm).isoformat(
            timespec="minutes")
    return Observation(
        user_id=SINGLE_USER_ID, kind=ObservationKind.activity, source="manual",
        external_id=f"manual-{back}", day=d,
        timestamp=datetime(d.year, d.month, d.day, 12, 0, tzinfo=UTC), payload=payload,
    )


def _weekdays_back(n: int) -> list[int]:
    """`n` day offsets back from NOW that fall on weekdays."""
    out, back = [], 1
    while len(out) < n:
        if _day(back).weekday() < 5:
            out.append(back)
        back += 1
    return out


def _weekend_back(n: int) -> list[int]:
    out, back = [], 1
    while len(out) < n:
        if _day(back).weekday() >= 5:
            out.append(back)
        back += 1
    return out


class TestWindow:
    def test_weekday_evenings_and_weekend_mornings_apart(self):
        obs = [_strength(b, h, m) for b, (h, m) in zip(
            _weekdays_back(6), [(18, 0), (18, 15), (18, 30), (18, 45), (19, 0), (18, 10)])]
        obs += [_strength(b, h) for b, h in zip(_weekend_back(4), [9, 9, 10, 9])]
        value, n = training_time.as_trait_value(obs, NOW)
        assert value == {"weekdays": "18:00-18:45", "weekend": "09:00-09:30"}
        assert n == {"weekdays": 6, "weekend": 4}
        assert training_time.slots(value) == {"weekdays": "evening", "weekend": "morning"}

    def test_needs_four_workouts_a_part(self):
        obs = [_strength(b, 7) for b in _weekdays_back(3)]
        assert training_time.as_trait_value(obs, NOW)[0] == {}

    def test_one_start_per_day_the_earliest(self):
        backs = _weekdays_back(4)
        obs = [_strength(b, 7) for b in backs] + [_strength(b, 19, kind="strength",
                                                            source="health_connect")
                                                  for b in backs]
        assert training_time.as_trait_value(obs, NOW)[0] == {"weekdays": "07:00-07:30"}

    def test_logs_typed_in_later_and_runs_do_not_count(self):
        backs = _weekdays_back(5)
        obs = [_manual(b, None) for b in backs] + [_strength(b, 6, kind="cardio") for b in backs]
        assert training_time.as_trait_value(obs, NOW)[0] == {}

    def test_live_workouts_count_with_their_own_clock(self):
        obs = [_manual(b, 12, 30) for b in _weekdays_back(4)]
        value = training_time.as_trait_value(obs, NOW)[0]
        assert value == {"weekdays": "12:30-13:00"}
        assert training_time.slots(value) == {"weekdays": "lunchtime"}

    def test_old_workouts_drop_out(self):
        obs = [_strength(b + training_time.WINDOW_DAYS, 7) for b in _weekdays_back(6)]
        assert training_time.as_trait_value(obs, NOW)[0] == {}

    def test_parse_refuses_what_does_not_read(self):
        assert training_time.parse({"weekdays": "25:00-26:00", "weekend": "nope"}) == {}
        assert training_time.parse("evening") == {}
        assert training_time.clean({"weekdays": "7:00-8:00", "x": "1"}) == {"weekdays": "07:00-08:00"}


class TestProfile:
    def _trait(self, value) -> ProfileTrait:
        return ProfileTrait(user_id=SINGLE_USER_ID, key="preferred_training_time", value=value,
                            source=TraitSource.inferred_activity, confidence=0.8)

    def test_extractor_proposes_it_for_confirmation(self):
        obs = [_strength(b, 18) for b in _weekdays_back(8)]
        traits = ProfileExtractor.extract(ExtractionContext(SINGLE_USER_ID, obs, as_of=NOW)).traits
        t = next(t for t in traits if t.key == "preferred_training_time")
        assert t.value == {"weekdays": "18:00-18:30"}
        assert t.source == TraitSource.inferred_activity
        assert t.metadata.get("requires_confirmation") is True

    def test_question_in_slot_words(self):
        assert question(self._trait({"weekdays": "18:00-19:00", "weekend": "09:00-10:00"})) == (
            "Do you usually train in the evening on weekdays, and in the morning at weekends?")
        assert question(self._trait({"weekdays": "18:00-19:00", "weekend": "18:30-19:00"})) == (
            "Do you usually train in the evening?")
        assert question(self._trait({"weekend": "22:00-23:00"})) == (
            "Do you usually train at night at weekends?")

    def test_said_wins_over_learned(self):
        from app.coach.structured_profile import project

        learned = self._trait({"weekdays": "18:00-19:00"})
        said = ProfileTrait(user_id=SINGLE_USER_ID, key="preferred_training_time",
                            value="morning", source=TraitSource.declared, confidence=1.0)
        sp = project(UserModel(), [learned])
        assert sp.schedule.training_time.value == {"weekdays": "18:00-19:00"}
        assert project(UserModel(), [said]).schedule.training_time.value == "morning"


# ------------------------------------------------------------------ through the API
BASE_ENV = {
    "DATABASE_URL": "memory://", "APP_TOKEN": "test-token", "LLM_PROVIDER": "anthropic",
    "ANTHROPIC_API_KEY": "", "GOOGLE_API_KEY": "", "MISTRAL_API_KEY": "",
}


@pytest.fixture
def client():
    os.environ.update(BASE_ENV)
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from app.main import create_app

    c = TestClient(create_app())
    c.headers["Authorization"] = f"Bearer {os.environ['APP_TOKEN']}"
    yield c
    for k in BASE_ENV:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def test_live_workout_start_is_kept_on_its_sets(client):
    from app.coach.planner import generate_plan
    from app.container import get_container
    from app.data.observation import ObservationQuery

    cont = get_container()
    user = UserModel(user_id=SINGLE_USER_ID, goals=["build muscle"],
                     experience_level=ExperienceLevel.intermediate, days_per_week=3,
                     session_minutes=45, equipment=["barbell", "dumbbell"],
                     constraints_asked=True)
    plan = generate_plan(user, cont.catalog, weeks=4)
    cont.repo.save_plan(plan)
    s1, s2 = plan.all_sessions()[:2]
    started = (clock.now() - timedelta(hours=1)).astimezone().isoformat()
    entry = {"prescription_id": s1.prescriptions[0].id, "sets": 2, "reps": 5, "weight_kg": 60}
    r = client.post(f"/plans/{plan.id}/sessions/{s1.id}/log",
                    json={"entries": [entry], "started_at": started})
    assert r.status_code == 200, r.text
    # A log without a time (typed in later) and one with no offset carry none.
    entry2 = {"prescription_id": s2.prescriptions[0].id, "sets": 1, "reps": 5, "weight_kg": 60}
    r = client.post(f"/plans/{plan.id}/sessions/{s2.id}/log",
                    json={"entries": [entry2], "started_at": "2026-12-10T18:00:00"})
    assert r.status_code == 200, r.text

    obs = cont.repo.query_observations(ObservationQuery(user_id=SINGLE_USER_ID, source="manual"))
    starts = {o.payload.get("local_start") for o in obs}
    want = datetime.fromisoformat(started).replace(tzinfo=None).isoformat(timespec="minutes")
    assert starts == {want, None}
