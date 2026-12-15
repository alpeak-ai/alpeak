"""Workouts in the athlete's own calendar (app/coach/calendar_feed.py, app/routers/calendar.py).

Pins: a link is made, replaced and stopped from Settings; the feed answers without sign-in
only to a live link; workouts sit at the usual start time when it is known, all day
otherwise; skipped ones are left out; text is in the athlete's language; the file is valid
iCalendar (CRLF, folded lines). No mocks: real API, real repository.
"""

from __future__ import annotations

import os
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.models import SINGLE_USER_ID, ProfileTrait, SessionStatus, TraitSource, UserModel
from app.models.user import ExperienceLevel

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
    from app import features

    # Off by default while it's built; an admin turns it on in the hosted Admin, or FEATURE_<ID>.
    features.set_everyone(get_container().repo, "calendar_feed", "on")
    yield c
    for k in BASE_ENV:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def _plan(locale: str | None = None):
    from app.coach.planner import generate_plan
    from app.container import get_container

    cont = get_container()
    user = UserModel(user_id=SINGLE_USER_ID, goals=["build muscle"],
                     experience_level=ExperienceLevel.intermediate, days_per_week=3,
                     session_minutes=45, equipment=["barbell", "dumbbell"],
                     constraints_asked=True, locale=locale)
    cont.repo.save_user_model(user)
    plan = generate_plan(user, cont.catalog, weeks=4, start=date.today())
    cont.repo.save_plan(plan)
    return cont, plan


def _feed(client, token: str) -> str:
    r = client.get(f"/calendar/{token}.ics", headers={"Authorization": ""})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/calendar")
    return r.text


def test_link_is_made_replaced_and_stopped(client):
    _plan()
    assert client.get("/me/calendar").json() == {"available": True, "token": None}
    first = client.post("/me/calendar").json()["token"]
    assert first and len(first) >= 30
    assert "BEGIN:VCALENDAR" in _feed(client, first)

    second = client.post("/me/calendar").json()["token"]
    assert second != first
    assert client.get(f"/calendar/{first}.ics", headers={"Authorization": ""}).status_code == 404
    assert client.get("/me/calendar").json()["token"] == second

    assert client.delete("/me/calendar").json()["token"] is None
    assert client.get(f"/calendar/{second}.ics", headers={"Authorization": ""}).status_code == 404
    assert client.get("/calendar/not-a-real-link-at-all-xx.ics").status_code == 404


def test_all_day_until_the_usual_time_is_known_then_timed(client):
    cont, plan = _plan()
    token = client.post("/me/calendar").json()["token"]
    text = _feed(client, token)
    assert "\r\n" in text and "\n" not in text.replace("\r\n", "")
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    sessions = plan.all_sessions()
    assert text.count("BEGIN:VEVENT") == len(sessions)
    first = sessions[0]
    assert f"DTSTART;VALUE=DATE:{first.date.strftime('%Y%m%d')}" in text

    cont.repo.save_trait(ProfileTrait(
        user_id=SINGLE_USER_ID, key="preferred_training_time",
        value={"weekdays": "18:00-19:00", "weekend": "09:30-10:00"},
        source=TraitSource.inferred_activity, confidence=0.8))
    text = _feed(client, token)
    hhmm = "180000" if first.date.weekday() < 5 else "093000"
    assert f"DTSTART:{first.date.strftime('%Y%m%d')}T{hhmm}" in text
    assert "SUMMARY:Alpeak: " in text


def test_skipped_left_out_done_marked_and_french(client):
    from app.coach import plan_service

    cont, plan = _plan(locale="fr")
    s1, s2 = plan.all_sessions()[:2]

    def _mut(p):
        for s in p.all_sessions():
            if s.id == s1.id:
                s.status = SessionStatus.skipped
            if s.id == s2.id:
                s.status = SessionStatus.done

    plan_service.update_plan(cont.repo, plan.id, _mut)
    token = client.post("/me/calendar").json()["token"]
    text = _feed(client, token)
    assert f"UID:{s1.id}@alpeak" not in text
    assert f"UID:{s2.id}@alpeak" in text
    assert "X-WR-CALNAME:Entraînements Alpeak" in text
    assert "(fait)" in text.replace("\r\n ", "")


def test_switched_off_means_no_feed(client):
    from app import features
    from app.container import get_container

    _plan()
    token = client.post("/me/calendar").json()["token"]
    features.set_everyone(get_container().repo, "calendar_feed", "off")
    assert client.get(f"/calendar/{token}.ics").status_code == 404
    assert client.get("/me/calendar").json() == {"available": False, "token": None}
    assert client.post("/me/calendar").status_code == 404


def test_google_gets_a_name_a_time_zone_and_a_head_answer(client):
    """Google Calendar names the calendar from the feed and reads floating times in
    X-WR-TIMEZONE; some apps check the link with HEAD before fetching it."""
    from app import push
    from app.container import get_container

    _plan()
    token = client.post("/me/calendar").json()["token"]
    text = _feed(client, token)
    assert "NAME:Alpeak workouts\r\n" in text and "X-WR-CALNAME:Alpeak workouts\r\n" in text
    assert "X-WR-TIMEZONE:Europe/Paris\r\n" in text  # no phone yet: the server's zone

    repo = get_container().repo
    user = repo.get_user_model(SINGLE_USER_ID)
    push.add_device(user, "phone-token", "ios", "America/New_York")
    repo.save_user_model(user)
    assert "X-WR-TIMEZONE:America/New_York\r\n" in _feed(client, token)

    r = client.head(f"/calendar/{token}.ics", headers={"Authorization": ""})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/calendar")
    assert client.head("/calendar/" + "x" * 30 + ".ics", headers={"Authorization": ""}).status_code == 404
