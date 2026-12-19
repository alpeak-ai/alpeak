"""Alert emails to the operator (app.alerts), over a real SMTP conversation.

Pinned:
1. the model service refusing the account (HTTP 402 out of credit, 401/403 key) is mailed
   from the first failed call, through the real gateway;
2. failed calls of other kinds are mailed only in a burst, once per window;
3. errors are grouped: one mail for many, then at most one mail per gap, and the same
   problem again only after the repeat window ("still happening", with counts);
4. nothing a member wrote leaves in the mail (emails and quoted inputs removed);
5. alerts are on only in production with email set up; ALERT_EMAIL picks or turns off
   the address.
"""

from __future__ import annotations

import http.server
import logging
import threading
import time
from collections.abc import Iterator

import pytest

from app import alerts
from app.config import Settings, get_settings
from app.llm.gateway import LLMGateway
from app.models import Feature, MailKind
from tests.smtp_server import SmtpServer


@pytest.fixture
def smtp() -> Iterator[SmtpServer]:
    s = SmtpServer()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _clean_state() -> Iterator[None]:
    alerts.reset_model_failures()
    yield
    get_settings.cache_clear()
    alerts.uninstall()
    alerts.reset_model_failures()


def _settings(smtp: SmtpServer, **over) -> Settings:
    values: dict = {
        "app_env": "production", "smtp_host": "127.0.0.1", "smtp_port": smtp.port,
        "smtp_security": "none", "alert_email": "ops@alpeak.test",
        "mail_from": "Alpeak <noreply@alpeak.test>", "public_url": "https://app.alpeak.test",
        **over,
    }
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def _installed(smtp: SmtpServer, **over) -> alerts.AlertMailer:
    # A long tick: the test flushes by hand, so what is mailed when is decided here.
    mailer = alerts.install(_settings(smtp, **over), tick_seconds=3600)
    assert mailer is not None
    return mailer


class _Refusing(http.server.BaseHTTPRequestHandler):
    status = 402

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = b'{"message":"Out of credits","code":"2308"}'
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def model_service() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Refusing)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()
    server.server_close()


def test_an_empty_wallet_is_mailed_from_the_first_failed_call(smtp, model_service,
                                                              monkeypatch):
    mailer = _installed(smtp)
    service = {"LLM_PROVIDER": "openai_compatible", "OPENAI_COMPATIBLE_BASE_URL": model_service,
               "OPENAI_COMPATIBLE_MODELS": "m", "OPENAI_COMPATIBLE_PRICES": "m=0/0"}
    for key, value in service.items():
        monkeypatch.setenv(key, value)  # model routing reads the process settings
    get_settings.cache_clear()
    gateway = LLMGateway(_settings(smtp, **{k.lower(): v for k, v in service.items()}))
    with pytest.raises(RuntimeError, match="HTTP 402"):
        gateway.complete(messages=[{"role": "user", "content": "hi"}], feature=Feature.chat)
    assert mailer.flush()
    (msg,) = smtp.messages
    assert msg["To"] == "ops@alpeak.test"
    assert "out of credit" in msg["Subject"]
    body = msg.get_content()
    assert "top up or raise the limit" in body and "openai_compatible" in body
    assert "Out of credits" not in body  # the provider's own words stay out


@pytest.mark.parametrize(("code", "words"), [(401, "key was refused"),
                                             (403, "not allowed")])
def test_a_refused_key_is_mailed_too(smtp, code, words):
    mailer = _installed(smtp)
    alerts.note_model_failure(RuntimeError(f"HTTP {code} from the model service: no"),
                              "mistral")
    assert mailer.flush()
    assert words in smtp.messages[0]["Subject"]


def test_other_failures_are_mailed_only_in_a_burst(smtp):
    mailer = _installed(smtp)
    for i in range(alerts.MODEL_FAILURE_BURST - 1):
        alerts.note_model_failure(TimeoutError("slow"), "mistral", now=100.0 + i)
    assert not mailer.flush()
    alerts.note_model_failure(TimeoutError("slow"), "mistral", now=110.0)
    # More failures in the same window add no second report.
    alerts.note_model_failure(TimeoutError("slow"), "mistral", now=111.0)
    assert mailer.flush()
    (msg,) = smtp.messages
    assert "failed 5 calls in 10 minutes" in msg["Subject"]
    assert "1 time" in msg.get_content()


def test_old_failures_drop_out_of_the_window(smtp):
    mailer = _installed(smtp)
    window = alerts.MODEL_FAILURE_WINDOW_SECONDS
    for i in range(alerts.MODEL_FAILURE_BURST - 1):
        alerts.note_model_failure(TimeoutError("slow"), "mistral", now=float(i))
    alerts.note_model_failure(TimeoutError("slow"), "mistral", now=window + 10)
    assert not mailer.flush() and smtp.messages == []


def test_many_errors_make_one_mail_then_wait(smtp):
    mailer = _installed(smtp)
    log = logging.getLogger("app.test-alerts")
    for _ in range(10):
        log.error("plan save failed for %s", "a plan")
    log.error("something else broke")
    assert mailer.flush()
    (msg,) = smtp.messages
    assert msg["Subject"].endswith("plan save failed for a plan (+1 more)")
    assert "10 times" in msg.get_content()
    # Within the gap, nothing more goes out, however much happens.
    log.error("a third thing broke")
    assert not mailer.flush()
    assert len(smtp.messages) == 1


def test_an_error_that_spans_lines_is_still_mailed(smtp):
    """An error's text often has line breaks; an email subject can't. The mail goes out
    with the subject on one line, instead of failing without a word."""
    mailer = _installed(smtp)
    logging.getLogger("app.test-alerts").error("sync failed:\n  first line\r\n  second line")
    assert mailer.flush()
    (msg,) = smtp.messages
    assert msg["Subject"].endswith("sync failed: first line second line")


def test_an_address_with_a_line_break_is_refused_not_sent(smtp):
    from app import mail

    with pytest.raises(mail.MailError):
        mail.send(_settings(smtp), "someone@example.com\nBcc: other@example.com", "Hi", "text",
                  kind=MailKind.alert)
    assert smtp.messages == []


def test_the_same_problem_is_mailed_again_only_after_the_repeat_window(smtp):
    mailer = _installed(smtp)
    mailer.gap = 0.0
    log = logging.getLogger("app.test-alerts")
    log.error("wallet empty")
    assert mailer.flush()
    log.error("wallet empty")
    log.error("wallet empty")
    assert not mailer.flush()  # mailed under an hour ago
    mailer.repeat = 0.0
    assert mailer.flush()
    body = smtp.messages[1].get_content()
    assert "(still happening)" in body and "2 times" in body and "3 in all" in body


@pytest.mark.logged_errors_expected
def test_an_exception_says_its_type_and_where_not_its_values(smtp):
    mailer = _installed(smtp)
    try:
        {}["missing"]
    except KeyError:
        logging.getLogger("app.test-alerts").exception(
            "saving failed for jo@example.com: input_value='my knee hurts'")
    assert mailer.flush()
    body = smtp.messages[0].get_content()
    assert "KeyError" in body
    assert "jo@example.com" not in body and "my knee hurts" not in body
    assert "[email]" in body


def test_a_failed_send_is_a_warning_and_never_loops(smtp, caplog):
    mailer = _installed(smtp)
    smtp.refuse = True
    logging.getLogger("app.test-alerts").error("broke")
    with caplog.at_level(logging.WARNING, logger="alpeak.alerts"):
        assert not mailer.flush()
    assert any("alert email not sent" in r.getMessage() for r in caplog.records)
    assert not mailer.flush()  # nothing queued by the failure itself


def test_the_background_round_sends_without_being_asked(smtp):
    mailer = alerts.install(_settings(smtp), tick_seconds=0.05)
    assert mailer is not None
    logging.getLogger("app.test-alerts").error("broke")
    deadline = time.monotonic() + 5
    while not smtp.messages and time.monotonic() < deadline:
        time.sleep(0.05)
    assert len(smtp.messages) == 1


def test_off_outside_production_without_email_or_when_turned_off(smtp):
    assert alerts.install(_settings(smtp, app_env="preview")) is None
    assert alerts.install(_settings(smtp, smtp_host="")) is None
    assert alerts.install(_settings(smtp, alert_email="off")) is None


def test_the_address_defaults_to_the_mailbox_then_the_sender(smtp):
    # The test server takes no sign-in, so the mailbox is only named here.
    mailbox = _settings(smtp, alert_email="", smtp_username="ops@alpeak.test")
    assert alerts.recipient(mailbox) == "ops@alpeak.test"
    assert alerts.recipient(_settings(smtp, alert_email="")) == "noreply@alpeak.test"
    assert alerts.recipient(_settings(smtp, alert_email="me@alpeak.test")) == "me@alpeak.test"


def test_status_codes_are_read_from_the_error_or_its_cause():
    class ProviderError(Exception):
        status_code = 402

    try:
        try:
            raise ProviderError("no")
        except ProviderError as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as outer:
        assert alerts.status_code(outer) == 402
    assert alerts.status_code(TimeoutError("slow")) is None
