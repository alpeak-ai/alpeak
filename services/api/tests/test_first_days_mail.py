"""The first-days email (app/coach/first_days_mail.py): two days after joining (or after
the chosen start day) the coach asks once how it is going, with a question that fits what
they did; never when emails from the coach are off, to admins, test accounts or people
who joined long ago."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from email import message_from_bytes, policy

import pytest

from app import features
from app.coach import first_days_mail, plan_service, test_member
from app.config import Settings
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Account, Role, SessionStatus, UserModel, UserRole
from tests.smtp_server import SmtpServer

MONDAY = date(2026, 11, 2)
JOINED = datetime(2026, 11, 2, 8, tzinfo=UTC)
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


def _setup(locale: str | None = None, *, plan: bool = True, subject: str = "iss|u1"):
    repo = InMemoryRepository()
    # Someone else is the admin, so u1 is a plain member.
    repo.save_role(UserRole(user_id="admin", role=Role.admin))
    user = UserModel(user_id="u1", days_per_week=3, goals=["hypertrophy"], equipment=GEAR,
                     locale=locale)
    repo.save_user_model(user)
    repo.save_account(Account(subject=subject, user_id="u1", email="sam@example.test",
                              created_at=JOINED))
    p = plan_service.create_plan(repo, get_catalog(), user, start=MONDAY) if plan else None
    return repo, user, p


def _body(msg) -> str:
    return message_from_bytes(msg.as_bytes(), policy=policy.default).get_body().get_content()


def _do_first_workout(repo, plan) -> None:
    first = min(plan.all_sessions(), key=lambda s: s.date)
    first.status = SessionStatus.done
    repo.save_plan(plan)


def test_two_days_after_joining_one_email_asking_how_the_workouts_felt(smtp):
    repo, user, plan = _setup()
    _do_first_workout(repo, plan)
    settings = _settings(smtp)
    assert not first_days_mail.send_if_due(settings, repo, user, plan,
                                           now=JOINED + timedelta(days=1, hours=23))
    now = JOINED + timedelta(days=2, hours=1)
    assert first_days_mail.send_if_due(settings, repo, user, plan, now=now)
    (msg,) = smtp.messages
    assert msg["To"] == "sam@example.test"
    assert msg["Subject"] == "How are your first workouts going?"
    body = _body(msg)
    assert body.startswith("How did your first workouts feel? Too easy, too hard, too long")
    assert "Open Alpeak\nhttps://app.alpeak.test/coach" in body
    assert "Just reply to this email: a real person reads every reply." in body
    assert "turn off Emails from your coach in Settings" in body
    # Once.
    assert not first_days_mail.send_if_due(settings, repo, repo.get_user_model("u1"), plan,
                                           now=now + timedelta(days=1))
    assert len(smtp.messages) == 1


def test_nothing_logged_asks_what_is_in_the_way(smtp):
    repo, user, plan = _setup()
    assert first_days_mail.send_if_due(_settings(smtp), repo, user, plan,
                                       now=JOINED + timedelta(days=3))
    (msg,) = smtp.messages
    assert msg["Subject"] == "How's your first week going?"
    body = _body(msg)
    assert "One sentence in the app is enough to rework your week." in body
    # No "tell me": the email doesn't speak as someone.
    assert " me " not in body and "I'll" not in body


def test_no_training_yet_asks_what_was_missing(smtp):
    repo, user, _ = _setup(plan=False)
    assert first_days_mail.send_if_due(_settings(smtp), repo, user, None,
                                       now=JOINED + timedelta(days=2, hours=2))
    (msg,) = smtp.messages
    assert msg["Subject"] == "Anything missing?"
    body = _body(msg)
    assert body.startswith("Your training isn't set up yet.")
    assert "Build my first plan\nhttps://app.alpeak.test/" in body


def test_a_start_day_ahead_waits_for_the_first_days_of_training(smtp):
    repo, user, _ = _setup(plan=False)
    later = MONDAY + timedelta(days=14)
    plan = plan_service.create_plan(repo, get_catalog(), user, start=later)
    settings = _settings(smtp)
    assert not first_days_mail.send_if_due(settings, repo, user, plan, now=JOINED + timedelta(days=3))
    first = min(s.date for s in plan.all_sessions())
    at = datetime(first.year, first.month, first.day, 10, tzinfo=UTC) + timedelta(days=2)
    assert first_days_mail.send_if_due(settings, repo, user, plan, now=at)


def test_in_each_language(smtp):
    for lang, subject, start in [
        ("fr", "Alors, ces premières séances ?", "Comment se sont passées tes premières séances\u00a0?"),
        ("de", "Wie laufen deine ersten Workouts?", "Wie haben sich deine ersten Workouts angefühlt?"),
        ("it", "Come vanno i primi allenamenti?", "Come ti sono sembrati i primi allenamenti?"),
    ]:
        repo, user, plan = _setup(locale=lang)
        _do_first_workout(repo, plan)
        assert first_days_mail.send_if_due(_settings(smtp), repo, user, plan,
                                           now=JOINED + timedelta(days=2, hours=2))
        msg = smtp.messages[-1]
        assert msg["Subject"] == subject
        assert _body(msg).startswith(start)


def test_never_when_off_too_late_for_admins_or_test_accounts(smtp):
    settings = _settings(smtp)
    now = JOINED + timedelta(days=2, hours=2)
    repo, user, plan = _setup()
    user.coach_emails = False
    assert not first_days_mail.send_if_due(settings, repo, user, plan, now=now)
    user.coach_emails = True
    features.set_everyone(repo, "first_days_email", "off")
    assert not first_days_mail.send_if_due(settings, repo, user, plan, now=now)
    features.set_everyone(repo, "first_days_email", "on")
    # Joined long ago (e.g. when the email is first turned on): nothing.
    assert not first_days_mail.send_if_due(settings, repo, user, plan,
                                           now=JOINED + timedelta(days=15))
    repo.save_role(UserRole(user_id="u1", role=Role.admin))
    assert not first_days_mail.send_if_due(settings, repo, user, plan, now=now)
    repo, user, plan = _setup(subject=test_member.SUBJECT_PREFIX + "x")
    assert not first_days_mail.send_if_due(settings, repo, user, plan, now=now)
    assert smtp.messages == []
