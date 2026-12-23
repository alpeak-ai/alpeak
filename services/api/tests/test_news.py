"""Announcements of new features (app.news, app/routers/news.py): sent only when an admin
chooses (the hosted service's Admin screen, alpeak-ops), to the members who were already
here, shown once, and as a phone notification only through app/push.py (its switch, caps
and quiet hours).

The real app behind the two-token seam (tests/test_tenancy.py) on the in-memory store, and
Google's side of phone notifications on a local server (tests/test_push.py).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app import clock, i18n, news, push
from app.container import get_container
from app.data.repository import InMemoryRepository
from app.data.repository_sql import SqliteRepository
from app.models import Account, AppClient, NewsState, PendingPush, UserModel
from tests.test_push import _at, _settings, google  # noqa: F401  (fixture)
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client

STRETCHING = news.ANNOUNCEMENTS[0]
assert STRETCHING.id == "stretching"


@pytest.fixture
def client():
    yield from two_user_client()


def _member(repo, user_id: str, joined: datetime) -> None:
    repo.save_account(Account(subject=f"iss|{user_id}", user_id=user_id, created_at=joined, last_seen_at=joined,
                              activated_at=joined))


def test_every_announcement_has_words_and_a_way_to_try_it():
    ids = [a.id for a in news.ANNOUNCEMENTS]
    assert len(ids) == len(set(ids))
    for a in news.ANNOUNCEMENTS:
        assert a.title and a.body and a.action and a.route.startswith("/")
        assert len(a.body) <= push.MAX_TEXT  # whole on a lock screen
        assert not a.starter or a.route == "/coach"
        for lang in i18n.SUPPORTED:
            with i18n.use(lang):
                assert len(i18n._(a.body)) <= push.MAX_TEXT, (a.id, lang)


def test_nothing_shows_until_an_admin_sends_it_then_once(client):
    """Sent from the hosted service's Admin (alpeak-ops); browser tests use the debug route."""
    repo = get_container().repo
    _member(repo, BOB, clock.now() - timedelta(days=30))
    assert client.get("/me/news", headers=AS_BOB).json()["item"] is None
    assert client.post("/debug/news/stretching", headers=AS_BOB).status_code == 403
    assert client.post("/debug/news/nope", headers=OWNER).status_code == 404
    assert client.post("/debug/news/stretching", headers=OWNER).status_code == 200

    item = client.get("/me/news", headers=AS_BOB).json()["item"]
    assert item["id"] == "stretching" and item["route"] == "/coach" and item["starter"]
    client.post("/me/news/seen", headers=AS_BOB)
    assert client.get("/me/news", headers=AS_BOB).json()["item"] is None  # never again
    assert news.reach(repo, STRETCHING, news.state(repo).sent["stretching"])[1] == 1


def test_it_reads_in_the_members_language(client):
    _member(get_container().repo, BOB, clock.now() - timedelta(days=30))
    client.post("/debug/news/stretching", headers=OWNER)
    client.put("/me/settings", json={"locale": "fr"}, headers=AS_BOB)
    item = client.get("/me/news", headers={**AS_BOB, "Accept-Language": "fr"}).json()["item"]
    assert item["title"] == "Des étirements dans tes séances"


def test_members_who_joined_after_it_never_see_it():
    repo = InMemoryRepository()
    now = datetime(2026, 12, 10, 12, tzinfo=UTC)
    _member(repo, "old", now - timedelta(days=3))
    news.send(repo, STRETCHING, push=False, now=now)
    _member(repo, "new", now + timedelta(hours=1))
    assert [a.id for a in news.pending(repo, "old", now + timedelta(days=1))] == ["stretching"]
    assert news.pending(repo, "new", now + timedelta(days=1)) == []
    assert news.reach(repo, STRETCHING, news.state(repo).sent["stretching"]) == (1, 0)


def test_waiting_members_deleted_and_blocked_accounts_are_left_out():
    repo = InMemoryRepository()
    now = datetime(2026, 12, 10, 12, tzinfo=UTC)
    before = now - timedelta(days=3)
    from app.models.account import Access

    repo.save_account(Account(subject="i|w", user_id="w", created_at=before, access=Access.waiting))
    repo.save_account(Account(subject="i|d", user_id="d", created_at=before, deleted_at=before))
    repo.save_account(Account(subject="i|b", user_id="b", created_at=before, blocked_at=before))
    news.send(repo, STRETCHING, push=False, now=now)
    assert news.reach(repo, STRETCHING, news.state(repo).sent["stretching"]) == (0, 0)
    assert all(news.pending(repo, u, now) == [] for u in ("w", "d", "b"))


def test_it_stops_showing_after_a_month_or_when_withdrawn():
    repo = InMemoryRepository()
    now = datetime(2026, 12, 10, 12, tzinfo=UTC)
    _member(repo, "u1", now - timedelta(days=3))
    news.send(repo, STRETCHING, push=False, now=now)
    assert news.pending(repo, "u1", now + news.SHOW_FOR - timedelta(hours=1))
    assert news.pending(repo, "u1", now + news.SHOW_FOR) == []
    news.withdraw(repo, "stretching")
    assert news.pending(repo, "u1", now + timedelta(days=1)) == []


def test_a_feature_switched_off_for_them_is_not_announced(monkeypatch):
    from app import features

    repo = InMemoryRepository()
    now = datetime(2026, 12, 10, 12, tzinfo=UTC)
    _member(repo, "u1", now - timedelta(days=3))
    _app(repo, "u1", "web", "2.8.0")
    gated = news.Announcement("x", "X", "Y.", "Try it", switch="calendar_feed")
    monkeypatch.setattr(news, "ANNOUNCEMENTS", (gated,))
    features.set_member(repo, "calendar_feed", "u1", False)
    news.send(repo, gated, push=False, now=now)
    assert news.pending(repo, "u1", now) == []
    features.set_member(repo, "calendar_feed", "u1", True)
    assert [a.id for a in news.pending(repo, "u1", now)] == ["x"]


def test_every_switch_an_announcement_names_exists_or_it_is_hidden():
    """One whose switch this server doesn't have (Garmin's is only on the hosted service)
    is not available to send."""
    from app import features

    for a in news.ANNOUNCEMENTS:
        assert news.available(a) is (not a.switch or features.get(a.switch) is not None)
    assert news.available(news.get("calendar"))  # type: ignore[arg-type]


# ------------------------------------------------------------------ phone notifications


def _app(repo, user_id: str, platform: str, version: str) -> None:
    repo.save_app_client(AppClient(user_id=user_id, platform=platform, bundle_version=version,
                                   app_version=None if platform == "web" else version,
                                   seen_at=clock.now()))


def _phone(repo, user_id: str, joined: datetime, **switches) -> None:
    _member(repo, user_id, joined)
    user = UserModel(user_id=user_id, **switches)
    push.add_device(user, f"phone-{user_id}", "android", "Europe/Zurich")
    repo.save_user_model(user)


def test_with_a_notification_it_goes_through_the_push_rules(google):  # noqa: F811
    settings, repo = _settings(google), InMemoryRepository()
    sent_at = _at(10, 9)
    _phone(repo, "yes", sent_at - timedelta(days=5))
    _phone(repo, "off", sent_at - timedelta(days=5), push_news=False)
    _phone(repo, "later", sent_at + timedelta(hours=1))
    _member(repo, "nophone", sent_at - timedelta(days=5))
    _, queued = news.send(repo, STRETCHING, push=True, settings=settings, now=sent_at)
    assert queued == 1
    (waiting,) = repo.get_user_model("yes").push_outbox
    assert waiting.kind == push.NEWS and waiting.route == "/news/stretching"
    assert waiting.not_before == _at(10, 12, 30)
    assert not repo.get_user_model("off").push_outbox
    assert push.flush(settings, repo, repo.get_user_model("yes"), _at(10, 12, 31)) == 1
    (msg,) = google.sent
    assert msg["data"] == {"route": "/news/stretching"}
    assert msg["notification"]["body"] == STRETCHING.body


def test_the_coachs_news_goes_first_when_only_one_fits_the_day(google):  # noqa: F811
    settings, repo = _settings(google), InMemoryRepository()
    _phone(repo, "u1", _at(1, 9))
    user = repo.get_user_model("u1")
    user.push_outbox = [
        PendingPush(kind=push.NEWS, text="New thing.", route="/news/x", queued_at=_at(10, 9),
                    not_before=_at(10, 9)),
        PendingPush(kind=push.WEEK, text="Tuesday's workout is now on Thursday.", route="/today",
                    queued_at=_at(10, 9), not_before=_at(10, 9)),
    ]
    repo.save_user_model(user)
    assert push.flush(settings, repo, repo.get_user_model("u1"), _at(10, 9, 5)) == 1
    (msg,) = google.sent
    assert msg["data"] == {"route": "/today"}


def test_withdrawing_drops_the_notifications_still_waiting(google):  # noqa: F811
    settings, repo = _settings(google), InMemoryRepository()
    _phone(repo, "u1", _at(1, 9))
    news.send(repo, STRETCHING, push=True, settings=settings, now=_at(10, 9))
    assert repo.get_user_model("u1").push_outbox
    news.withdraw(repo, "stretching")
    assert not repo.get_user_model("u1").push_outbox


def test_the_switch_is_in_settings(client):
    r = client.put("/me/settings", json={"push_news": False}, headers=AS_BOB).json()
    assert r["push_news"] is False and r["push_week"] is True
    assert client.get("/me/settings", headers=AS_BOB).json()["push_news"] is False


def test_what_was_sent_is_kept_in_the_database(tmp_path):
    repo = SqliteRepository(f"sqlite:///{tmp_path}/n.db")
    assert repo.get_news_state() is None
    st = NewsState()
    repo.save_news_state(st)
    news.send(repo, STRETCHING, push=False, now=datetime(2026, 12, 10, tzinfo=UTC))
    stored = repo.get_news_state()
    assert stored is not None and "stretching" in stored.sent


def test_the_calendar_news_reaches_phone_app_members_who_havent_allowed_it_yet():
    """Calendar reading is phone-only: the card goes to members with the phone app (a phone
    that gets notifications, or who joined from the app), not to web-only members, and not
    to those whose phone already sends their calendar."""
    from app import features
    from app.models import CalendarBlock, CameFrom

    repo = InMemoryRepository()
    features.set_everyone(repo, "calendar_feed", "on")
    a = news.get("calendar")
    assert a is not None and a.switch == "calendar_feed"
    joined = clock.now() - timedelta(days=30)
    for uid in ("web", "notified", "from_app", "allowed"):
        _member(repo, uid, joined)
        _app(repo, uid, "web" if uid == "web" else "android", "2.8.0")
    notified = UserModel(user_id="notified")
    push.add_device(notified, "phone-n", "ios", "Europe/Zurich")
    repo.save_user_model(notified)
    repo.save_came_from(CameFrom(user_id="from_app", ref=None, platform="android", at=joined))
    allowed = UserModel(user_id="allowed")
    push.add_device(allowed, "phone-a", "android", "Europe/Zurich")
    allowed.calendar_blocks = [CalendarBlock(start=joined, end=joined + timedelta(hours=1), kind="busy")]
    repo.save_user_model(allowed)

    news.send(repo, a, push=False)
    got = {uid for uid in ("web", "notified", "from_app", "allowed") if news.pending(repo, uid)}
    assert got == {"notified", "from_app"}
    features.set_everyone(repo, "calendar_feed", "off")
    assert news.pending(repo, "notified") == []


def _reached(news_id: str, *user_ids: str) -> set[str]:
    """Release the feature to everyone, announce it, and who has the card waiting."""
    from app import features

    repo = get_container().repo
    a = news.get(news_id)
    assert a is not None and a.switch
    features.set_everyone(repo, a.switch, "on")
    for uid in user_ids:
        _member(repo, uid, clock.now() - timedelta(days=30))
    news.send(repo, a, push=False)
    return {uid for uid in user_ids if [n.id for n in news.pending(repo, uid)] == [news_id]}


def _works(monkeypatch, feature_id: str, **works) -> None:
    from app import features

    monkeypatch.setattr(features, "FEATURES", tuple(
        replace(f, works=features.Works(**works)) if f.id == feature_id else f
        for f in features.FEATURES))


@pytest.mark.parametrize("news_id", ["lock_screen_rest", "health_save"])
def test_what_only_a_newer_phone_app_does_waits_for_the_update(client, monkeypatch, news_id):
    """The website and an older phone app can't do it: no card until they update."""
    _works(monkeypatch, news_id, web=None, ios="2.8.0", android="2.8.0")
    repo = get_container().repo
    for uid, platform, version in (("web", "web", "2.9.0"), ("old", "ios", "2.6.1"),
                                   ("ios", "ios", "2.8.0"), ("android", "android", "2.10.0"),
                                   ("both", "web", "2.9.0"), ("both", "ios", "2.8.0")):
        _app(repo, uid, platform, version)
    assert _reached(news_id, "web", "old", "ios", "android", "both") == {"ios", "android", "both"}
    _app(repo, "old", "ios", "2.8.1")
    assert [n.id for n in news.pending(repo, "old")] == [news_id]


def test_the_good_days_news_reaches_those_whose_recovery_comes_in(client):
    get_container().phone_health[0].connect("synced")
    assert _reached("good_days", "synced", "nothing") == {"synced"}


def test_the_morning_news_reaches_those_who_take_the_coachs_notifications(client):
    repo = get_container().repo
    joined = clock.now() - timedelta(days=30)
    _phone(repo, "yes", joined)
    _phone(repo, "no_questions", joined, push_questions=False)
    assert _reached("morning_nudge", "yes", "no_questions", "no_phone") == {"yes"}


def test_new_screens_are_announced_where_the_screens_are_new(client, monkeypatch):
    """A phone too old for the live update still shows the old screens: the card waits,
    also for someone whose website is already new."""
    _works(monkeypatch, "new_look", web="2.8.0", ios="2.9.0", android="2.8.0")
    repo = get_container().repo
    for uid, platform, version in (("web", "web", "2.8.0"), ("phone", "ios", "2.10.0"),
                                   ("early", "ios", "2.8.0"), ("old", "android", "2.6.1"),
                                   ("both", "web", "2.9.0"), ("both", "android", "2.6.1")):
        _app(repo, uid, platform, version)
    assert _reached("new_look", "web", "phone", "early", "old", "both", "unseen") == {"web", "phone"}


def test_every_feature_comes_with_its_announcement():
    """AGENTS.md rule 16. A feature members wouldn't notice goes in `unseen`, with why."""
    from app import features

    unseen: dict[str, str] = {}
    announced = {a.switch for a in news.ANNOUNCEMENTS}
    assert [f.id for f in features.FEATURES if f.id not in announced and f.id not in unseen] == []


def test_whats_new_lists_what_they_have_with_what_they_test_first(client):
    from app import features

    repo = get_container().repo
    _member(repo, BOB, clock.now() - timedelta(days=30))
    ids = lambda: [(r["id"], r["testing"]) for r in client.get("/me/whats-new", headers=AS_BOB).json()]
    assert ids() == []
    news.send(repo, STRETCHING, push=False)
    assert ids() == [("stretching", False)]
    features.set_member(repo, "morning_nudge", BOB, True)  # a tester
    assert ids() == [("morning_nudge", True), ("stretching", False)]
    # Still there once seen, gone when the admin takes it back.
    news.mark_seen(repo, BOB, ["stretching"])
    assert ("stretching", False) in ids()
    news.withdraw(repo, "stretching")
    assert ids() == [("morning_nudge", True)]
