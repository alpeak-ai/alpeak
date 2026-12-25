"""Phone notifications (app/push.py, app/coach/push_news.py): rare, at a decent hour, only
news about this person's week, never twice what they already saw.

Android goes through a real local HTTP server standing in for Google (token endpoint +
FCM send), so the whole path runs: queue, the hour comes, flush, delivery, a gone phone
forgotten. Apple is checked on what we build (its signed token, the payload): its
service only speaks HTTP/2 over TLS.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app import i18n, push
from app.coach import push_news
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.models import LastUse, UserModel

ZURICH = ZoneInfo("Europe/Zurich")


def _pem(key) -> str:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
EC_KEY = ec.generate_private_key(ec.SECP256R1())


class FakeGoogle:
    """A local HTTP server answering like Google's token endpoint, FCM's send, Google
    Play's list of tracks (`tracks`, None = this account isn't invited) and each track's
    releases (`releases`), and App Store Connect (`apple`, by the path's last word)."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.assertions: list[str] = []
        self.tracks: list[dict] | None = None
        self.open_edits = 0
        self.releases: dict[str, list[dict]] = {}
        self.apple: dict[str, dict] = {}
        self.apple_token = ""
        self.app_store: dict[str, dict] = {}  # by country, for Apple's lookup
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:  # quiet
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if self.path == "/token":
                    form = parse_qs(body.decode())
                    outer.assertions.append(form["assertion"][0])
                    self._send(200, {"access_token": "at-1", "expires_in": 3600})
                    return
                if self.path.endswith("/applications/ai.alpeak.app/edits"):
                    if outer.tracks is None:
                        self._send(403, {"error": {"status": "PERMISSION_DENIED"}})
                        return
                    outer.open_edits += 1
                    self._send(200, {"id": "e1"})
                    return
                msg = json.loads(body)["message"]
                if self.headers.get("authorization") != "Bearer at-1":
                    self._send(401, {"error": {"status": "UNAUTHENTICATED"}})
                elif msg["token"] == "gone":
                    self._send(404, {"error": {"status": "UNREGISTERED"}})
                else:
                    outer.sent.append(msg)
                    self._send(200, {"name": "projects/p/messages/1"})

            def do_GET(self) -> None:
                if self.path.startswith("/lookup"):
                    app = outer.app_store.get(parse_qs(self.path.split("?", 1)[1])["country"][0])
                    self._send(200, {"results": [app] if app else []})
                    return
                if self.path.startswith("/v1/"):
                    outer.apple_token = self.headers["authorization"].removeprefix("Bearer ")
                    self._send(200, outer.apple[self.path.split("?")[0].rsplit("/", 1)[1]])
                    return
                if self.path.endswith("/releases"):
                    found = outer.releases.get(self.path.split("/")[-2])
                    if outer.tracks is None:
                        self._send(403, {"error": {"status": "PERMISSION_DENIED",
                                                   "message": "The caller does not have permission"}})
                    elif found:
                        self._send(200, {"releases": found})
                    else:  # as Google does for a track without releases
                        self.send_response(204)
                        self.end_headers()
                    return
                assert self.path.endswith("/edits/e1/tracks")
                self._send(200, {"tracks": outer.tracks})

            def do_DELETE(self) -> None:
                outer.open_edits -= 1
                self._send(200, {})

            def _send(self, code: int, obj: dict) -> None:
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def google() -> Iterator[FakeGoogle]:
    g = FakeGoogle()
    push._tokens.clear()
    yield g
    g.close()
    push._tokens.clear()


def _settings(google: FakeGoogle | None = None, **extra) -> Settings:
    account = json.dumps({"project_id": "p", "client_email": "push@p.iam.test",
                          "private_key": _pem(RSA_KEY),
                          "token_uri": f"{google.url}/token" if google else ""})
    return Settings(_env_file=None, tz="Europe/Zurich",  # pyright: ignore[reportCallIssue]
                    fcm_service_account=account if google else "",
                    fcm_host=google.url if google else "",
                    play_host=google.url if google else "", **extra)


def _repo(token: str = "phone-1", platform: str = "android") -> InMemoryRepository:
    repo = InMemoryRepository()
    user = UserModel(user_id="u1")
    push.add_device(user, token, platform, "Europe/Zurich")
    repo.save_user_model(user)
    return repo


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    """A moment on 2026-12-<day> in Zurich, in UTC."""
    return datetime(2026, 12, day, hour, minute, tzinfo=ZURICH).astimezone(UTC)


# ------------------------------------------------------------------ when


def test_changes_go_out_from_8_questions_at_half_past_twelve_never_at_night():
    week, question = push.WEEK_AT, push.QUESTION_AT
    assert push.next_slot(_at(10, 6), ZURICH, week) == _at(10, 8)
    assert push.next_slot(_at(10, 15), ZURICH, week) == _at(10, 15)  # daytime: now
    assert push.next_slot(_at(10, 22), ZURICH, week) == _at(11, 8)  # late: tomorrow
    assert push.next_slot(_at(10, 1), ZURICH, week) == _at(10, 8)  # after midnight
    assert push.next_slot(_at(10, 10), ZURICH, question) == _at(10, 12, 30)
    assert push.next_slot(_at(10, 14), ZURICH, question) == _at(10, 14)
    assert push.quiet(_at(10, 21).astimezone(ZURICH)) and not push.quiet(_at(10, 8).astimezone(ZURICH))


def test_quiet_hours_follow_the_phone_not_the_server():
    user = UserModel(user_id="u1")
    push.add_device(user, "t", "ios", "America/New_York")
    assert push.zone_of(user, "Europe/Zurich") == ZoneInfo("America/New_York")
    push.add_device(user, "t2", "ios", "Not/AZone")
    assert user.push_devices[-1].time_zone == ""
    assert push.zone_of(user, "Europe/Zurich") == ZoneInfo("America/New_York")
    assert push.zone_of(UserModel(user_id="x"), "Europe/Zurich") == ZURICH


def test_phones_are_kept_once_and_a_few_at_most():
    user = UserModel(user_id="u1")
    for i in range(7):
        push.add_device(user, f"t{i}", "android")
    push.add_device(user, "t6", "android")
    assert [d.token for d in user.push_devices] == ["t2", "t3", "t4", "t5", "t6"]
    with pytest.raises(ValueError):
        push.add_device(user, "t", "windows")
    assert push.remove_device(user, "t2") and not push.remove_device(user, "t2")


# ------------------------------------------------------------------ queue and flush


def test_nothing_is_kept_without_keys_a_phone_or_the_switch():
    assert not push.queue(_settings(), _repo(), "u1", push.WEEK, "x", now=_at(10, 6))
    google = FakeGoogle()
    try:
        settings = _settings(google)
        bare = InMemoryRepository()
        bare.save_user_model(UserModel(user_id="u1"))
        assert not push.queue(settings, bare, "u1", push.WEEK, "x", now=_at(10, 6))
        repo = _repo()
        user = repo.get_user_model("u1")
        user.push_week = False
        repo.save_user_model(user)
        assert not push.queue(settings, repo, "u1", push.WEEK, "x", now=_at(10, 6))
        assert push.queue(settings, repo, "u1", push.QUESTION, "y", now=_at(10, 6))
    finally:
        google.close()


def test_a_change_at_dawn_goes_out_at_8_and_two_become_one(google):
    settings, repo = _settings(google), _repo()
    assert push.queue(settings, repo, "u1", push.WEEK, "Tuesday's workout is now on Thursday.",
                      route="/today", now=_at(10, 6))
    assert push.queue(settings, repo, "u1", push.WEEK, "Friday's workout is a little lighter "
                      "after Ride.", route="/today", now=_at(10, 6, 30))
    user = repo.get_user_model("u1")
    (waiting,) = user.push_outbox
    assert waiting.not_before == _at(10, 8)
    assert push.flush(settings, repo, user, _at(10, 7, 55)) == 0 and not google.sent
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(10, 8, 1)) == 1
    (msg,) = google.sent
    assert msg["notification"]["body"] == ("Tuesday's workout is now on Thursday. Friday's "
                                           "workout is a little lighter after Ride.")
    assert msg["data"] == {"route": "/today"} and msg["token"] == "phone-1"
    claims = jwt.decode(google.assertions[0], RSA_KEY.public_key(), algorithms=["RS256"],
                        audience=f"{google.url}/token")
    assert claims["scope"] == push.FCM_SCOPE and claims["iss"] == "push@p.iam.test"
    user = repo.get_user_model("u1")
    assert not user.push_outbox and len(user.push_sent) == 1


def test_one_a_day_two_a_week_and_never_sent_late(google):
    settings, repo = _settings(google), _repo()
    for day in (7, 7, 8, 9):
        push.queue(settings, repo, "u1", push.WEEK, f"News {day}", now=_at(day, 15))
        push.flush(settings, repo, repo.get_user_model("u1"), _at(day, 15, 5))
    # Mon: one (the second that day waits for nothing: it stays in the app); Tue: the
    # week's second; Wed: over the weekly cap.
    assert [m["notification"]["body"] for m in google.sent] == ["News 7", "News 8"]
    assert not repo.get_user_model("u1").push_outbox
    # A week on, room again.
    push.queue(settings, repo, "u1", push.QUESTION, "First week done. How did it feel?",
               now=_at(15, 10))
    push.flush(settings, repo, repo.get_user_model("u1"), _at(15, 12, 31))
    assert google.sent[-1]["notification"]["body"] == "First week done. How did it feel?"


def test_already_seen_or_too_old_is_dropped(google):
    settings, repo = _settings(google), _repo()
    push.queue(settings, repo, "u1", push.WEEK, "Seen", now=_at(10, 6))
    repo.save_last_use(LastUse(user_id="u1", at=_at(10, 7)))
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(10, 8)) == 0
    # Opened just before (a Sync tap showed it on screen): seen too.
    push.queue(settings, repo, "u1", push.WEEK, "On screen", now=_at(10, 7, 10))
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(10, 8)) == 0
    push.queue(settings, repo, "u1", push.WEEK, "Old", now=_at(11, 15))
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(13, 9)) == 0
    assert not google.sent and not repo.get_user_model("u1").push_outbox


def test_a_phone_google_says_is_gone_is_forgotten(google):
    settings, repo = _settings(google), _repo(token="gone")
    push.add_device(user := repo.get_user_model("u1"), "phone-2", "android", "Europe/Zurich")
    repo.save_user_model(user)
    push.queue(settings, repo, "u1", push.WEEK, "Moved", now=_at(10, 15))
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(10, 15, 1)) == 1
    assert [d.token for d in repo.get_user_model("u1").push_devices] == ["phone-2"]


# ------------------------------------------------------------------ the reply they wait for


def test_the_coachs_reply_after_they_left_the_app(google):
    settings, repo = _settings(google), _repo()
    started = _at(10, 15)
    assert not push.reply_ready(settings, repo, "u1", plan_changed=True, started=started, now=started)
    push.app_visible("u1", False, now=started + timedelta(seconds=5))
    assert push.reply_ready(settings, repo, "u1", plan_changed=True, started=started, now=started)
    assert google.sent[-1]["notification"]["body"] == "Your new week is ready."
    assert google.sent[-1]["data"] == {"route": "/coach"}
    push.app_visible("u1", True)
    assert not push.reply_ready(settings, repo, "u1", plan_changed=False, started=started, now=started)
    # Outside the cap: it doesn't use up the day's share.
    assert not repo.get_user_model("u1").push_sent


# ------------------------------------------------------------------ Apple


def test_apple_gets_a_signed_token_and_a_plain_alert():
    settings = Settings(_env_file=None, apns_key=_pem(EC_KEY), apns_key_id="KEY123",  # pyright: ignore[reportCallIssue]
                        apns_team_id="TEAM456")
    assert push.apns_ready(settings) and push.enabled(settings)
    token = push.apns_jwt(settings, now=1_700_000_000)
    assert jwt.get_unverified_header(token)["kid"] == "KEY123"
    claims = jwt.decode(token, EC_KEY.public_key(), algorithms=["ES256"])
    assert claims == {"iss": "TEAM456", "iat": 1_700_000_000}
    assert push.apns_payload("Hi", "/today") == {
        "aps": {"alert": {"body": "Hi"}, "sound": "default"}, "route": "/today"}


# ------------------------------------------------------------------ the words


def test_the_words_are_short_and_in_their_language():
    monday, thursday = date(2026, 12, 7), date(2026, 12, 10)
    assert push_news.moved(monday, thursday, date(2026, 12, 8)) == \
        "Monday's workout is now on Thursday."
    assert push_news.moved(monday, date(2026, 12, 8), date(2026, 12, 8)) == \
        "Monday's workout is now today."
    assert push_news.check_in("recovery") is None
    with i18n.use("fr"):
        assert push_news.moved(monday, thursday, date(2026, 12, 8)) == \
            "Ta séance de lundi passe à jeudi."
        assert push_news.check_in("first_week") == \
            "Première semaine terminée. Tu l’as trouvée comment ?"
        assert push_news.check_in("missed") == \
            "Tes jours d’entraînement te conviennent-ils toujours ?"
        assert push.QUIET_UNTIL == dtime(8, 0)


def test_settings_and_phones_through_the_api():
    from tests.test_tenancy import AS_BOB, BOB, two_user_client

    for client in two_user_client():
        r = client.get("/me/settings", headers=AS_BOB).json()
        assert r["push_week"] is True and r["push_questions"] is True and r["sends_push"] is False
        r = client.put("/me/settings", json={"push_questions": False}, headers=AS_BOB).json()
        assert r["push_questions"] is False and r["push_week"] is True
        assert client.post("/me/push/devices", json={"token": "abc", "platform": "ios",
                                                     "time_zone": "Europe/Zurich"},
                           headers=AS_BOB).status_code == 204
        assert client.post("/me/push/devices", json={"token": "abc", "platform": "fax"},
                           headers=AS_BOB).status_code == 422
        from app.container import get_container

        assert [d.token for d in get_container().repo.get_user_model(BOB).push_devices] == ["abc"]
        assert client.post("/me/push/visibility", json={"visible": False},
                           headers=AS_BOB).status_code == 204
        assert client.post("/me/push/devices/remove", json={"token": "abc"},
                           headers=AS_BOB).status_code == 204
        assert get_container().repo.get_user_model(BOB).push_devices == []
        push.app_visible(BOB, True)


def test_the_daily_pass_queues_a_moved_workout_for_the_morning(google):
    """The scheduler's daily pass (app/scheduler.py) moves a missed workout and keeps the
    notification for the phone's morning."""
    from app.coach import plan_service
    from app.container import get_container
    from app.data.exercise_db import get_catalog
    from app.models import SessionStatus
    from app.scheduler import BackgroundScheduler
    from tests.test_tenancy import BOB, two_user_client

    account = json.dumps({"project_id": "p", "client_email": "push@p.iam.test",
                          "private_key": _pem(RSA_KEY), "token_uri": f"{google.url}/token"})
    for _client in two_user_client(env={"FCM_SERVICE_ACCOUNT": account, "FCM_HOST": google.url,
                                        "TZ": "Europe/Zurich"}):
        c = get_container()
        user = UserModel(user_id=BOB, days_per_week=3, goals=["hypertrophy"],
                         equipment=["barbell", "dumbbell", "cable", "machine", "body only"])
        push.add_device(user, "phone-1", "android", "Europe/Zurich")
        c.repo.save_user_model(user)
        plan = plan_service.create_plan(c.repo, get_catalog(), user, start=date(2026, 11, 2))
        ss = sorted(plan.all_sessions(), key=lambda s: s.date)
        ss[0].status = SessionStatus.done
        c.repo.save_plan(plan)
        today = ss[1].date + timedelta(days=1)
        BackgroundScheduler(c)._check_in_for(BOB, today)
        (waiting,) = c.repo.get_user_model(BOB).push_outbox
        assert waiting.kind == push.WEEK and waiting.route == "/today"
        assert waiting.text.startswith(f"{i18n.day_name(ss[1].date)}'s workout is now ")


def test_the_morning_nudge_goes_at_8_outside_the_share_and_never_on_top_of_news(google):
    settings, repo = _settings(google), _repo()
    # Two notifications this week already: the morning one still goes, and counts for nothing.
    user = repo.get_user_model("u1")
    user.push_sent = [_at(8, 9), _at(9, 9)]
    repo.save_user_model(user)
    assert push.queue(settings, repo, "u1", push.MORNING, "Upper body today.", route="/today",
                      now=_at(10, 6))
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(10, 7, 59)) == 0
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(10, 8, 1)) == 1
    assert google.sent[-1]["notification"]["body"] == "Upper body today."
    assert google.sent[-1]["data"] == {"route": "/today"}
    assert len(repo.get_user_model("u1").push_sent) == 2

    # The coach's news the same day takes the place: the morning one is dropped.
    repo = _repo()
    push.queue(settings, repo, "u1", push.MORNING, "Legs today.", now=_at(11, 6))
    push.queue(settings, repo, "u1", push.WEEK, "Friday's workout is now today.", now=_at(11, 6))
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(11, 8, 1)) == 1
    assert google.sent[-1]["notification"]["body"] == "Friday's workout is now today."
    assert not repo.get_user_model("u1").push_outbox
    # A question waiting for later that day: no morning one either.
    push.queue(settings, repo, "u1", push.QUESTION, "First week done. How did it feel?", now=_at(12, 6))
    push.queue(settings, repo, "u1", push.MORNING, "Legs today.", now=_at(12, 6))
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(12, 8, 1)) == 0
    assert [p.kind for p in repo.get_user_model("u1").push_outbox] == [push.QUESTION]

    # Only the day it was for: a server back late at night doesn't send it tomorrow.
    repo = _repo()
    push.queue(settings, repo, "u1", push.MORNING, "Legs today.", now=_at(13, 6))
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(14, 8, 1)) == 0
    assert not repo.get_user_model("u1").push_outbox

    # Off with "Questions from your coach".
    user = repo.get_user_model("u1")
    user.push_questions = False
    repo.save_user_model(user)
    assert not push.queue(settings, repo, "u1", push.MORNING, "Legs today.", now=_at(15, 6))
