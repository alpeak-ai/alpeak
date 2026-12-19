"""Pick the day you start (app/coach/start_day.py): someone who sets up on 28 December to
start on Monday 4 January gets a programme whose first workout is that week, one note from
the coach the evening before (chat, and email when emails from the coach are on), and no
"you haven't opened Alpeak" email while their start is still ahead."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest

from app import clock
from app.coach import comeback_mail, onboarding, plan_service, start_day
from app.config import Settings
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Account, LastUse, UserModel
from app.routers.setup import PreviewIn, setup_preview
from app.tenancy import conversation_key
from tests.smtp_server import SmtpServer
from tests.test_setup_form import ANSWERS

SIGN_UP = date(2026, 12, 28)
START = date(2027, 1, 4)  # a Monday
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture
def smtp() -> Iterator[SmtpServer]:
    s = SmtpServer()
    yield s
    s.close()


def _settings(smtp: SmtpServer) -> Settings:
    return Settings(_env_file=None, smtp_host="127.0.0.1", smtp_port=smtp.port,  # pyright: ignore[reportCallIssue]
                    smtp_security="none", mail_from="Alpeak <noreply@alpeak.test>",
                    public_url="https://app.alpeak.test")


def _setup(start_on: date | None = START):
    repo = InMemoryRepository()
    user = UserModel(user_id="u1", days_per_week=3, goals=["hypertrophy"], equipment=GEAR,
                     start_on=start_on)
    repo.save_user_model(user)
    repo.save_account(Account(subject="iss|u1", user_id="u1", email="sam@example.test"))
    plan = plan_service.create_plan(repo, get_catalog(), user,
                                    from_day=start_day.first_day(user, SIGN_UP))
    return repo, user, plan


def test_the_start_day_answer_is_a_day_ahead_within_two_months():
    assert start_day.parse(["2027-01-04"], today=SIGN_UP) == START
    assert start_day.parse(["2026-12-28"], today=SIGN_UP) is None  # today: no start day
    assert start_day.parse(["2026-12-01"], today=SIGN_UP) is None
    assert start_day.parse([(SIGN_UP + timedelta(days=61)).isoformat()], today=SIGN_UP) is None
    assert start_day.parse(["soon"], today=SIGN_UP) is None
    assert start_day.parse([], today=SIGN_UP) is None


def test_the_first_workout_is_in_the_chosen_week_not_before():
    _, _, plan = _setup()
    first = min(s.date for s in plan.all_sessions())
    assert START <= first < START + timedelta(days=7)
    # Without a start day: this week, as before.
    _, _, now = _setup(start_on=None)
    assert min(s.date for s in now.all_sessions()) < START


def test_one_note_the_evening_before_in_chat_and_by_email(smtp):
    repo, user, plan = _setup()
    settings = _settings(smtp)
    first = min(s.date for s in plan.all_sessions())
    two_before = first - timedelta(days=2)
    assert not start_day.send_eve_note(settings, repo, user, plan, today=two_before)
    eve = first - timedelta(days=1)
    assert start_day.send_eve_note(settings, repo, user, plan, today=eve)
    note = repo.get_messages(conversation_key("u1", "main"))[-1].content
    assert note.startswith("Tomorrow's your first workout: ")
    (msg,) = smtp.messages
    assert msg["To"] == "sam@example.test" and msg["Subject"] == "Your first workout is tomorrow"
    # Once.
    assert not start_day.send_eve_note(settings, repo, repo.get_user_model("u1"), plan, today=eve)
    assert len(smtp.messages) == 1


def test_no_note_without_a_chosen_start_day(smtp):
    repo, user, plan = _setup(start_on=None)
    first = min(s.date for s in plan.all_sessions())
    assert not start_day.send_eve_note(_settings(smtp), repo, user, plan,
                                       today=first - timedelta(days=1))


def test_no_comeback_email_before_the_first_workout(smtp):
    repo, user, plan = _setup()
    settings = _settings(smtp)
    repo.save_last_use(LastUse(user_id="u1", at=datetime(2026, 12, 20, 18, tzinfo=UTC)))
    # Ten days without opening the app, but their start is still ahead.
    assert not comeback_mail.send_if_due(settings, repo, user, plan,
                                         now=datetime(2027, 1, 2, 9, tzinfo=UTC))
    assert not smtp.messages


def test_setup_answers_carry_the_start_day_to_the_recap():
    day = (clock.today() + timedelta(days=10)).isoformat()
    answers = {**ANSWERS, "start_on": [day]}
    recap = setup_preview(PreviewIn(answers=answers)).recap
    assert recap is not None
    assert any(i.label == "Start" for i in recap.items)
    user = UserModel(user_id="u2")
    applied = onboarding.apply_form(InMemoryRepository(), user, {"start_on": ["2020-01-01"]})
    assert user.start_on is None and "start_on" not in applied
