"""The three-month goodbye (app.coach.goodbye) and the email it sends (app.mail).

Real app, real OIDC sign-in (tests/test_auth_oidc.py), and a real SMTP conversation with
a small local SMTP server below. Pinned:

1. at 83 days away the reminder goes to the verified address, in the person's language,
   with the deletion day, a download link and a "keep my data" link; once per spell away;
2. the account is deleted at 90 days away, never without a week's notice;
3. "keep my data" restarts the count (forged or stale links don't); a visit clears it;
4. with email off, no address, a failed send, or for an admin: nobody is deleted.
"""

from __future__ import annotations

import socketserver
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email.policy import default as email_policy
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app.coach import goodbye, use_clock
from app.models import SINGLE_USER_ID, JoinMode, LastUse
from tests.test_auth_oidc import Issuer, signed_in_client

HASH_KEY = "k" * 32


class SmtpServer:
    """Just enough SMTP (RFC 5321) to receive mail: no TLS, no auth."""

    def __init__(self) -> None:
        self.messages: list = []
        self.refuse = False
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.wfile.write(b"220 test ESMTP\r\n")
                while line := self.rfile.readline():
                    cmd = line.decode().strip().upper()
                    if cmd.startswith(("EHLO", "HELO")):
                        self.wfile.write(b"250 test\r\n")
                    elif cmd.startswith("MAIL FROM"):
                        self.wfile.write(b"550 refused\r\n" if outer.refuse else b"250 ok\r\n")
                    elif cmd.startswith("RCPT TO"):
                        self.wfile.write(b"250 ok\r\n")
                    elif cmd == "DATA":
                        self.wfile.write(b"354 go\r\n")
                        data = b""
                        while (chunk := self.rfile.readline()) != b".\r\n":
                            data += chunk[1:] if chunk.startswith(b"..") else chunk
                        outer.messages.append(message_from_bytes(data, policy=email_policy))
                        self.wfile.write(b"250 queued\r\n")
                    elif cmd == "QUIT":
                        self.wfile.write(b"221 bye\r\n")
                        return
                    else:
                        self.wfile.write(b"250 ok\r\n")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def smtp() -> Iterator[SmtpServer]:
    s = SmtpServer()
    yield s
    s.close()


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


def _env(smtp: SmtpServer, **over: str) -> dict[str, str]:
    return {"SMTP_HOST": "127.0.0.1", "SMTP_PORT": str(smtp.port), "SMTP_SECURITY": "none",
            "MAIL_FROM": "Alpeak <hello@alpeak.test>", "PUBLIC_URL": "https://app.alpeak.test",
            "ACCOUNT_HASH_KEY": HASH_KEY, **over}


@pytest.fixture
def app_client(issuer, smtp) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, join=JoinMode.anyone, extra_env=_env(smtp))


def _c():
    from app.container import get_container

    return get_container()


def _member(client: TestClient, issuer: Issuer, sub: str, locale: str | None = None) -> str:
    h = {"Authorization": f"Bearer {issuer.token(sub)}"}
    client.get("/auth/me", headers=h)
    version = client.get("/me/consent", headers=h).json()["version"]
    assert client.post("/me/consent", json={"version": version, "adult": True},
                       headers=h).status_code == 200
    (acct,) = [a for a in _c().repo.list_accounts() if a.subject.endswith(f"|{sub}")]
    if locale:
        user = _c().repo.get_user_model(acct.user_id)
        user.locale = locale
        _c().repo.save_user_model(user)
    return acct.user_id


def _away(uid: str, days: int, now: datetime) -> None:
    _c().repo.save_last_use(LastUse(user_id=uid, at=now - timedelta(days=days)))


def _deleted(uid: str) -> bool:
    return all(a.deleted_at is not None for a in _c().repo.accounts_for_user(uid))


# --- 1. the reminder ----------------------------------------------------------------------


def test_the_reminder_goes_out_at_83_days_with_both_links_once(app_client, issuer, smtp):
    uid = _member(app_client, issuer, "ana")
    now = datetime(2026, 12, 1, 7, tzinfo=UTC)
    _away(uid, 82, now)
    goodbye.run(_c(), now)
    assert smtp.messages == []

    _away(uid, 83, now)
    goodbye.run(_c(), now)
    (msg,) = smtp.messages
    assert msg["To"] == "alice@example.com"
    assert msg["Subject"] == "Your Alpeak account will be deleted on 8 December"
    body = msg.get_content()
    assert "https://app.alpeak.test/settings?data=1" in body
    assert "https://app.alpeak.test/api/goodbye/keep?" in body
    assert _c().repo.get_last_use(uid).goodbye_sent_at is not None

    goodbye.run(_c(), now + timedelta(days=1))
    assert len(smtp.messages) == 1


def test_the_reminder_is_in_the_persons_language(app_client, issuer, smtp):
    uid = _member(app_client, issuer, "bea", locale="fr")
    now = datetime(2026, 12, 1, 7, tzinfo=UTC)
    _away(uid, 83, now)
    goodbye.run(_c(), now)
    (msg,) = smtp.messages
    assert msg["Subject"] == "Votre compte Alpeak sera supprimé le 8 décembre"


# --- 2. deleting --------------------------------------------------------------------------


def test_deleted_at_90_days_and_never_without_a_weeks_notice(app_client, issuer, smtp):
    uid = _member(app_client, issuer, "cai")
    now = datetime(2026, 12, 1, 7, tzinfo=UTC)
    # Away 95 days but never reminded (say email was off until now): reminded, not deleted.
    _away(uid, 95, now)
    goodbye.run(_c(), now)
    assert len(smtp.messages) == 1 and not _deleted(uid)
    # The reminder promised a week: the deletion day is a week out.
    assert "8 December" in smtp.messages[0]["Subject"]
    goodbye.run(_c(), now + timedelta(days=6))
    assert not _deleted(uid)
    goodbye.run(_c(), now + timedelta(days=7))
    assert _deleted(uid)
    assert _c().repo.get_last_use(uid) is None


# --- 3. keep my data, and visits ----------------------------------------------------------


def _keep_link(body: str) -> str:
    return next(line for line in body.splitlines() if "/api/goodbye/keep?" in line)


def test_keep_my_data_restarts_the_count(app_client, issuer, smtp):
    uid = _member(app_client, issuer, "dan")
    now = datetime.now(UTC)
    _away(uid, 83, now)
    goodbye.run(_c(), now)
    link = _keep_link(smtp.messages[0].get_content())
    path = urlsplit(link)
    q = {k: v[0] for k, v in parse_qs(path.query).items()}

    # A forged or altered link does nothing.
    bad = app_client.get("/goodbye/keep", params={**q, "t": "0" * 64})
    assert bad.status_code == 200 and "doesn&#x27;t work anymore" in bad.text
    assert app_client.get("/goodbye/keep", params={**q, "u": "someone-else"}).status_code == 200
    assert _c().repo.get_last_use(uid).kept_at is None

    ok = app_client.get("/goodbye/keep", params=q)
    assert "Your data stays" in ok.text and ok.headers["cache-control"] == "no-store"
    rec = _c().repo.get_last_use(uid)
    assert rec.kept_at is not None and rec.goodbye_sent_at is None
    # Used again, the same link is stale.
    assert "doesn&#x27;t work anymore" in app_client.get("/goodbye/keep", params=q).text

    # A week later nothing happens; the count starts again from the tap.
    goodbye.run(_c(), now + timedelta(days=8))
    assert not _deleted(uid) and len(smtp.messages) == 1
    # Keeping isn't a visit: fair pricing still sees them away.
    assert use_clock.is_idle(_c().repo, uid, now + timedelta(days=8))
    goodbye.run(_c(), now + timedelta(days=84))  # 83 days after the tap
    assert len(smtp.messages) == 2


def test_a_visit_clears_the_reminder(app_client, issuer, smtp):
    uid = _member(app_client, issuer, "eli")
    now = datetime.now(UTC)
    _away(uid, 83, now)
    goodbye.run(_c(), now)
    assert len(smtp.messages) == 1
    h = {"Authorization": f"Bearer {issuer.token('eli')}"}
    assert app_client.get("/plans", headers=h).status_code == 200
    assert _c().repo.get_last_use(uid).goodbye_sent_at is None
    goodbye.run(_c(), now + timedelta(days=7))
    assert not _deleted(uid)


# --- 4. nobody deleted without the reminder ------------------------------------------------


def test_with_email_off_nobody_is_reminded_or_deleted(issuer, smtp):
    for client in signed_in_client(issuer, join=JoinMode.anyone,
                                   extra_env=_env(smtp, SMTP_HOST="")):
        uid = _member(client, issuer, "fay")
        now = datetime.now(UTC)
        _away(uid, 200, now)
        goodbye.run(_c(), now)
        goodbye.run(_c(), now + timedelta(days=30))
        assert smtp.messages == [] and not _deleted(uid)


def test_without_an_address_nobody_is_deleted(app_client, issuer, smtp):
    uid = _member(app_client, issuer, "gus")
    for a in _c().repo.accounts_for_user(uid):
        a.email = None
        _c().repo.save_account(a)
    now = datetime.now(UTC)
    _away(uid, 200, now)
    goodbye.run(_c(), now)
    goodbye.run(_c(), now + timedelta(days=30))
    assert smtp.messages == [] and not _deleted(uid)


def test_a_failed_send_is_tried_again_and_nobody_is_deleted_meanwhile(app_client, issuer, smtp):
    uid = _member(app_client, issuer, "hal")
    now = datetime.now(UTC)
    _away(uid, 100, now)
    smtp.refuse = True
    goodbye.run(_c(), now)
    goodbye.run(_c(), now + timedelta(days=8))
    assert not _deleted(uid) and _c().repo.get_last_use(uid).goodbye_sent_at is None
    smtp.refuse = False
    goodbye.run(_c(), now + timedelta(days=9))
    assert len(smtp.messages) == 1 and not _deleted(uid)


def test_admins_are_left_out(app_client, issuer, smtp):
    """They run the server: deleting one could leave it without anyone to run it."""
    from tests.test_auth_oidc import OWNER_SUB

    _member(app_client, issuer, OWNER_SUB)  # the admin who set the server up
    now = datetime.now(UTC)
    _away(SINGLE_USER_ID, 300, now)
    goodbye.run(_c(), now)
    goodbye.run(_c(), now + timedelta(days=9))
    assert smtp.messages == [] and not _deleted(SINGLE_USER_ID)
