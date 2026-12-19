"""Every email the app sends is recorded on the account it went to (app.mail): its kind,
when, and whether the mail server took it. Admin shows the list on each member. Sending
goes through one function that has to be told the kind, so a new email is recorded with
no extra step."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import mail
from app.coach import first_days_mail, plan_service
from app.config import Settings
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import (
    Account,
    MailKind,
    SentMail,
    SentMails,
    SessionStatus,
    UserModel,
)
from tests.smtp_server import SmtpServer
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client

APP = Path(__file__).resolve().parents[1] / "app"
JOINED = datetime(2026, 11, 2, 8, tzinfo=UTC)


@pytest.fixture
def smtp() -> Iterator[SmtpServer]:
    s = SmtpServer()
    yield s
    s.close()


def _settings(port: int) -> Settings:
    return Settings(_env_file=None, smtp_host="127.0.0.1", smtp_port=port,  # pyright: ignore[reportCallIssue]
                    smtp_security="none", mail_from="Alpeak <noreply@alpeak.test>",
                    public_url="https://app.alpeak.test")


def _repo() -> InMemoryRepository:
    repo = InMemoryRepository()
    repo.save_account(Account(subject="iss|sam", user_id="sam", email="sam@example.test",
                              created_at=JOINED))
    return repo


def _kinds(repo, user_id: str) -> list[tuple[MailKind, bool]]:
    log = repo.get_sent_mails(user_id)
    return [(m.kind, m.sent) for m in log.mails] if log else []


def test_an_email_to_a_members_address_is_recorded_on_their_account(smtp):
    repo = _repo()
    mail.send(_settings(smtp.port), "Sam@Example.test", "Hi", "text",
              kind=MailKind.welcome, repo=repo)
    assert len(smtp.messages) == 1
    assert _kinds(repo, "sam") == [(MailKind.welcome, True)]


def test_an_address_without_an_account_records_nothing(smtp):
    repo = _repo()
    mail.send(_settings(smtp.port), "someone@else.test", "Hi", "text",
              kind=MailKind.invite, repo=repo)
    assert len(smtp.messages) == 1
    assert repo.get_sent_mails("sam") is None


def test_a_refused_email_is_recorded_as_not_sent():
    repo = _repo()
    with pytest.raises(mail.MailError):  # nothing listens on port 9: the send fails
        mail.send(_settings(9), "sam@example.test", "Hi", "text",
                  kind=MailKind.comeback, repo=repo)
    assert _kinds(repo, "sam") == [(MailKind.comeback, False)]


def test_an_email_that_can_reach_a_member_must_be_recordable(smtp):
    for kind in mail.RECORDED:
        with pytest.raises(ValueError):
            mail.send(_settings(smtp.port), "sam@example.test", "Hi", "text", kind=kind)
    assert smtp.messages == []
    mail.send(_settings(smtp.port), "ops@example.test", "Alert", "text", kind=MailKind.alert)


def test_every_send_in_the_app_names_its_kind_and_records_it():
    """Read every call of mail.send in the app: each names its kind, and passes the
    repository unless it is an alert to the operator. And every kind is used."""
    source = ""
    for path in APP.rglob("*.py"):
        if path.name == "mail.py" and path.parent == APP:
            continue
        text = path.read_text()
        source += text
        for node in ast.walk(ast.parse(text)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "send" and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "mail"):
                words = {k.arg: k.value for k in node.keywords}
                where = f"{path.name}:{node.lineno}"
                assert "kind" in words, f"{where} names no kind"
                kind = words["kind"]
                if not (isinstance(kind, ast.Attribute) and kind.attr == MailKind.alert.value):
                    assert "repo" in words, f"{where} does not record the email"
    assert [k for k in MailKind if f"MailKind.{k.value}" not in source] == []


def test_the_list_keeps_the_newest(smtp):
    repo = _repo()
    old = [SentMail(kind=MailKind.sign_in_code, at=JOINED) for _ in range(mail.KEPT)]
    repo.save_sent_mails(SentMails(user_id="sam", mails=old))
    mail.send(_settings(smtp.port), "sam@example.test", "Hi", "text",
              kind=MailKind.first_days, repo=repo)
    kept = repo.get_sent_mails("sam").mails
    assert len(kept) == mail.KEPT and kept[-1].kind is MailKind.first_days


def test_emails_sent_before_recording_are_filled_in_once():
    user = UserModel(user_id="sam", first_days_mail_at=JOINED + timedelta(days=2),
                     comeback_mail_at=JOINED + timedelta(days=20))
    assert [m.kind for m in mail.history(user, None)] == [MailKind.comeback, MailKind.first_days]
    # The same first-days email recorded a few seconds apart is listed once.
    log = SentMails(user_id="sam", mails=[
        SentMail(kind=MailKind.first_days, at=JOINED + timedelta(days=2, seconds=3))])
    assert [m.kind for m in mail.history(user, log)] == [MailKind.comeback, MailKind.first_days]


@pytest.fixture
def mail_client(smtp) -> Iterator[TestClient]:
    yield from two_user_client(env={"SMTP_HOST": "127.0.0.1", "SMTP_PORT": str(smtp.port),
                                    "SMTP_SECURITY": "none",
                                    "MAIL_FROM": "Alpeak <noreply@alpeak.test>",
                                    "PUBLIC_URL": "https://app.alpeak.test"})


def test_the_first_days_email_shows_on_the_member_in_admin(mail_client):
    _first_days_for_bob(mail_client)


def _first_days_for_bob(client: TestClient) -> None:
    from app.container import get_container

    c = get_container()
    repo = c.repo
    repo.save_account(Account(subject="iss|bob", user_id=BOB, email="bob@example.com",
                              created_at=JOINED))
    user = UserModel(user_id=BOB, days_per_week=3, goals=["hypertrophy"],
                     equipment=["barbell", "dumbbell", "machine", "body only"])
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, get_catalog(), user, start=date(2026, 11, 2))
    first = min(plan.all_sessions(), key=lambda s: s.date)
    first.status = SessionStatus.done
    repo.save_plan(plan)
    assert first_days_mail.send_if_due(c.settings, repo, user, plan,
                                       now=JOINED + timedelta(days=2, hours=2))
    row = next(r for r in client.get("/admin/members", headers=OWNER).json()
               if r["user_id"] == BOB)
    assert [(e["kind"], e["sent"]) for e in row["emails"]] == [("first_days", True)]
    # Their own copy of their data lists it too.
    mine = client.get("/me/export", headers=AS_BOB).json()
    assert [e["kind"] for e in mine["emails_sent"]] == ["first_days"]


def test_starting_over_keeps_the_record_and_deleting_the_account_removes_it(smtp):
    repo = _repo()
    mail.send(_settings(smtp.port), "sam@example.test", "Hi", "text",
              kind=MailKind.youre_in, repo=repo)
    repo.wipe_user_data("sam", keep_account=True)
    assert repo.get_sent_mails("sam") is not None
    repo.wipe_user_data("sam")
    assert repo.get_sent_mails("sam") is None
