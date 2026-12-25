"""The next-workout email (app/coach/comeback_mail.py): after 10 days without opening the
app, the coach writes once, in the athlete's language, with the next workout; not again
for the same time away, never when emails from the coach are off."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from email import message_from_bytes, policy

import pytest

from app import features
from app.coach import comeback_mail, plan_service, welcome_back
from app.config import Settings
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Account, LastUse, UserModel
from tests.smtp_server import SmtpServer

MONDAY = date(2026, 11, 2)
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


def _setup(locale: str | None = None):
    repo = InMemoryRepository()
    user = UserModel(user_id="u1", days_per_week=3, goals=["hypertrophy"], equipment=GEAR,
                     locale=locale)
    repo.save_user_model(user)
    repo.save_account(Account(subject="iss|u1", user_id="u1", email="sam@example.test"))
    plan = plan_service.create_plan(repo, get_catalog(), user, start=MONDAY)
    repo.save_last_use(LastUse(user_id="u1", at=datetime(2026, 11, 3, 18, tzinfo=UTC)))
    return repo, user, plan


def _body(msg) -> str:
    return message_from_bytes(msg.as_bytes(), policy=policy.default).get_body().get_content()


def test_ten_days_away_gets_one_email_with_the_next_workout(smtp):
    repo, user, plan = _setup()
    settings = _settings(smtp)
    nine = datetime(2026, 11, 12, 9, tzinfo=UTC)
    assert not comeback_mail.send_if_due(settings, repo, user, plan, now=nine)
    ten = datetime(2026, 11, 13, 19, tzinfo=UTC)
    assert comeback_mail.send_if_due(settings, repo, user, plan, now=ten)
    (msg,) = smtp.messages
    assert msg["To"] == "sam@example.test" and msg["Subject"] == "Your next workout is ready"
    body = _body(msg)
    assert body.startswith("It's been 10 days since you last opened Alpeak. No worries, "
                           "life gets busy.")
    assert "Your next workout is " in body and "full body, on Friday 13 Nov" in body
    assert "https://app.alpeak.test/" in body
    # Once per time away.
    later = ten + timedelta(days=3)
    assert not comeback_mail.send_if_due(settings, repo, repo.get_user_model("u1"), plan, now=later)
    # Back, then away again: one more.
    repo.save_last_use(LastUse(user_id="u1", at=later))
    again = later + timedelta(days=10)
    assert comeback_mail.send_if_due(settings, repo, repo.get_user_model("u1"), plan, now=again)
    assert len(smtp.messages) == 2


def test_in_french_and_never_when_turned_off(smtp):
    repo, user, plan = _setup(locale="fr")
    settings = _settings(smtp)
    now = datetime(2026, 11, 14, 9, tzinfo=UTC)
    user.coach_emails = False
    assert not comeback_mail.send_if_due(settings, repo, user, plan, now=now)
    user.coach_emails = True
    assert comeback_mail.send_if_due(settings, repo, user, plan, now=now)
    (msg,) = smtp.messages
    assert msg["Subject"] == "Ta prochaine séance t’attend"
    assert _body(msg).startswith("Ça fait 10 jours que tu n’as pas ouvert Alpeak.")



def test_offers_to_pick_the_plan_up_only_when_today_does(smtp):
    """The email says the plan can start again when Today offers it: switch on, workouts missed."""
    repo, user, plan = _setup()
    ten = datetime(2026, 11, 13, 19, tzinfo=UTC)
    features.set_everyone(repo, welcome_back.FEATURE, "on")
    assert comeback_mail.send_if_due(_settings(smtp), repo, user, plan, now=ten)
    (msg,) = smtp.messages
    assert "Your plan can start again from where you stopped" in _body(msg)
    assert "Your next workout is " not in _body(msg)
