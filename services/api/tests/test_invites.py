"""Invite a friend (app/billing/invites.py): the link says who invited; once the friend has
trained on 3 different days both earn a free month, at most 2 a year for inviting. The month
never runs while something else covers the person or they're being charged: it waits for the
trial, takes the next website payment off, moves the store's, or runs as a pass. Real app, a
local Stripe and RevenueCat stand-in over HTTP and a local SMTP server."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import billing, clock, features
from app.billing import invites
from app.data.repository_sql import SqliteRepository
from app.models import Invite, JoinMode, Subscription, SubscriptionState
from tests.smtp_server import SmtpServer, smtp_env
from tests.test_auth_oidc import Issuer, signed_in_client
from tests.test_feedback_and_use import _trained
from tests.test_stripe import (
    PUBLIC,
    StripeApi,
    _end_trial,
    _env,
    _event,
    _member,
    _post,
    _subscription,
)

RC_KEY = "sk_revenuecat"


class RevenueCatApi:
    """RevenueCat's API (V2) for one project, over real HTTP: finding a subscription by the
    store's id for it, and extending it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.found: list[dict] = []
        self.fail = False
        api = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self, body: dict, out: dict) -> None:
                api.calls.append((f"{self.command} {self.path}", self.headers["Authorization"], body))
                raw = json.dumps(out).encode()
                self.send_response(500 if api.fail else 200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._answer({}, {"object": "list", "items": api.found})

            def do_POST(self):
                self._answer(json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                             {"object": "subscription"})

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def stripe() -> Iterator[StripeApi]:
    api = StripeApi()
    yield api
    api.close()


@pytest.fixture
def revenuecat() -> Iterator[RevenueCatApi]:
    api = RevenueCatApi()
    yield api
    api.close()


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


@pytest.fixture
def client(issuer, stripe, revenuecat, smtp) -> Iterator[TestClient]:
    yield from signed_in_client(
        issuer, admin_token=issuer.admin_token, join=JoinMode.anyone,
        extra_env={**smtp_env(smtp), **_env(stripe), "PUBLIC_URL": PUBLIC,
                   "FEATURE_INVITE_FRIENDS": "on", "REVENUECAT_SECRET_KEY": RC_KEY,
                   "REVENUECAT_PROJECT_ID": "proj1",
                   "REVENUECAT_API_URL": revenuecat.url})


def _c():
    from app.container import get_container

    return get_container()


def _join(client, issuer, name: str, link: str | None = None) -> tuple[str, dict[str, str]]:
    issuer.email = f"{name}@example.com"
    uid, h = _member(client, issuer, name)
    client.get("/me/plan", headers=h)  # their trial starts
    if link:
        ref = link.split("?ref=")[1]
        assert client.post("/me/came-from", json={"ref": ref}, headers=h).status_code == 204
    return uid, h


def _train(uid: str, days: int, workouts_a_day: int = 1) -> None:
    """Workouts done on `days` different days, up to today."""
    repo = _c().repo
    _trained(repo, uid, days * workouts_a_day)
    plan = repo.list_plans(uid)[-1]
    done = [s for s in plan.all_sessions() if s.status == "done"]
    for i, s in enumerate(done):
        s.date = clock.today() - timedelta(days=i // workouts_a_day)
    repo.save_plan(plan)


def _link(client, h) -> str:
    return client.get("/me/invite", headers=h).json()["link"]


def _run(days_from_now: float = 0) -> None:
    c = _c()
    invites.run_daily(c.repo, c.settings, clock.now() + timedelta(days=days_from_now))


def _earned(client, issuer, inviter: str = "amy", friend: str = "bob"):
    """Someone whose friend has trained enough, before the daily run."""
    uid, h = _join(client, issuer, inviter)
    fid, fh = _join(client, issuer, friend, _link(client, h))
    _train(fid, 3)
    return uid, h, fid, fh


def _subscribe(client, stripe, uid: str, ends, **at_stripe) -> None:
    stripe.subs["/v1/subscriptions/sub_1"] = {"id": "sub_1", "status": "active", "discounts": [],
                                              "metadata": {"user_id": uid}, **at_stripe}
    _post(client, _event("evt_new", "customer.subscription.created",
                         _subscription(uid, "active", ends)))


def test_the_link_says_who_invited(client, issuer):
    uid, h = _join(client, issuer, "amy")
    (account,) = _c().repo.accounts_for_user(uid)
    account.display_name = "Amy Martin"
    _c().repo.save_account(account)
    link = _link(client, h)
    assert link.startswith(f"{PUBLIC}/?ref=i-") and _link(client, h) == link
    code = link.split("=")[1]
    assert client.get(f"/invites/{code}").json() == {"name": "Amy", "free_days": 30}  # no sign-in, no surname
    account.display_name = "amy@example.com"
    _c().repo.save_account(account)
    assert client.get(f"/invites/{code}").json() == {"name": "", "free_days": 30}
    assert client.get("/invites/i-nobody").status_code == 404
    # Off for the person whose link it is: no link, and it no longer says anything.
    features.set_everyone(_c().repo, "invite_friends", "off")
    assert client.get("/me/invite", headers=h).status_code == 404
    assert client.get(f"/invites/{code}").status_code == 404


def test_three_different_training_days_earn_both_a_month(client, issuer, smtp):
    _uid, h = _join(client, issuer, "amy")
    fid, fh = _join(client, issuer, "bob", _link(client, h))
    assert client.get("/me/invite", headers=fh).json()["days_left"] == 3
    _train(fid, 2, workouts_a_day=2)  # four workouts, two days
    assert client.get("/me/invite", headers=fh).json()["days_left"] == 1
    before = len(smtp.messages)
    _run()
    assert client.get("/me/plan", headers=h).json()["free_months"] == 0

    _c().repo.delete_plans(fid)
    _train(fid, 3)
    for _ in range(3):  # counted once, however often it runs
        _run()
    for who in (h, fh):
        plan = client.get("/me/plan", headers=who).json()
        assert plan["free_months"] == 1 and plan["tier"] == "trial"
    assert client.get("/me/invite", headers=h).json()["earned"] == 1
    assert client.get("/me/invite", headers=fh).json()["days_left"] is None
    sent = smtp.messages[before:]
    assert sorted(m["To"] for m in sent) == ["amy@example.com", "bob@example.com"]
    assert {m["Subject"] for m in sent} == {"You've earned a free month"}


def test_a_month_starts_when_the_trial_ends_and_the_trial_can_still_grow(client, issuer):
    uid, h, fid, fh = _earned(client, issuer)
    _run()
    repo = _c().repo
    assert repo.list_passes(fid) == []  # nothing yet that would freeze the trial's end
    m = repo.get_membership(fid)
    m.trial_ends_at = clock.now() + timedelta(days=1)
    repo.save_membership(m)
    _run()
    (p,) = repo.list_passes(fid)
    assert p.starts_at == m.trial_ends_at and p.ends_at == billing.add_months(m.trial_ends_at, 1)
    assert client.get("/me/plan", headers=fh).json()["free_months"] == 1  # still to come
    assert billing.pays(repo, fid, clock.now() + timedelta(days=5))
    # On Free already: it starts now.
    _end_trial(uid)
    _run()
    plan = client.get("/me/plan", headers=h).json()
    assert (plan["tier"], plan["free_months"]) == ("coach", 0) and plan["pass_ends_on"]


def test_at_most_two_months_a_year_for_inviting(client, issuer):
    _, h = _join(client, issuer, "amy")
    link = _link(client, h)
    for name in ("bob", "cid", "dan"):
        fid, _fh = _join(client, issuer, name, link)
        _train(fid, 3)
    _run()
    assert client.get("/me/invite", headers=h).json()["earned"] == 2
    assert client.get("/me/plan", headers=_fh).json()["free_months"] == 1  # the friend still does


def test_who_does_not_count(client, issuer):
    from app.models import Account

    uid, h = _join(client, issuer, "amy")
    link = _link(client, h)
    # Their own link.
    client.post("/me/came-from", json={"ref": link.split("=")[1]}, headers=h)
    _train(uid, 3)
    # Someone back after deleting their account.
    back, _bh = _join(client, issuer, "bob", link)
    _c().repo.save_account(Account(subject="iss|old-bob", user_id=back, deleted_at=clock.now()))
    _train(back, 3)
    # An ad's code, and an invite nobody has.
    for name, ref in (("cid", "x?ref=ig-a"), ("dan", "x?ref=i-nobody")):
        other, _ = _join(client, issuer, name, ref)
        _train(other, 3)
    _run()
    assert all(not i.months for i in _c().repo.list_invites())


def test_paying_monthly_on_the_website_the_next_payment_is_free(client, issuer, stripe):
    uid, h, _, _ = _earned(client, issuer)
    ends = (clock.now() + timedelta(days=12)).replace(microsecond=0)
    _subscribe(client, stripe, uid, ends, discounts=["di_new_year"])
    _run()  # the New Year price is still running: used up first
    plan = client.get("/me/plan", headers=h).json()
    assert (plan["free_months"], plan["next_payment_free"]) == (1, False)
    sub = stripe.subs["/v1/subscriptions/sub_1"]
    sub["discounts"] = []
    for _ in range(2):
        _run()
    assert sub["discounts"] == [invites_coupon := "free-month"]
    assert stripe.coupons[invites_coupon]["percent_off"] == "100"
    assert stripe.coupons[invites_coupon]["duration"] == "once"
    assert sum(c[0] == "POST /v1/subscriptions/sub_1" for c in stripe.calls) == 1
    assert _c().repo.list_passes(uid) == []  # never a month running while they're charged
    plan = client.get("/me/plan", headers=h).json()
    assert (plan["free_months"], plan["next_payment_free"]) == (1, True)
    # The free month began.
    assert invites.waiting(_c().repo.get_invite(uid), ends + timedelta(hours=1)) == 0


def test_a_free_payment_that_never_came_is_given_again(client, issuer, stripe):
    uid, _, _, _ = _earned(client, issuer)
    ends = (clock.now() + timedelta(days=12)).replace(microsecond=0)
    _subscribe(client, stripe, uid, ends)
    _run()
    assert _c().repo.get_invite(uid).months[0].given == "payment"
    # Cancelled before that payment: the paid month runs out, then the free one follows.
    _end_trial(uid)
    _post(client, _event("evt_end", "customer.subscription.deleted",
                         _subscription(uid, "canceled", ends), clock.now() + timedelta(seconds=5)))
    _run()
    assert _c().repo.list_passes(uid) == []
    _run(days_from_now=11)
    (p,) = _c().repo.list_passes(uid)
    assert p.starts_at == ends


def test_a_subscription_about_to_end_or_a_stripe_outage_keeps_the_month(client, issuer, stripe):
    uid, h, _, _ = _earned(client, issuer)
    _subscribe(client, stripe, uid, clock.now() + timedelta(days=12), cancel_at_period_end=True)
    _run()
    stripe.fail = True
    _run()
    assert client.get("/me/plan", headers=h).json()["free_months"] == 1
    assert not any(c[0] == "POST /v1/subscriptions/sub_1" for c in stripe.calls)


@pytest.mark.parametrize("store,order", [
    ("app_store", "2000000123"), ("play_store", "GPA.1234-5678..0")])
def test_paying_in_the_phone_app_the_store_moves_the_next_payment(client, issuer, revenuecat,
                                                                  store, order):
    uid, h, _, _ = _earned(client, issuer)
    ends = (clock.now() + timedelta(days=12)).replace(microsecond=0)
    _c().repo.save_store_subscription(Subscription(
        user_id=uid, provider=store, customer_id="", subscription_id=order,
        state=SubscriptionState.active, current_period_end=ends))

    def waits() -> bool:
        return client.get("/me/plan", headers=h).json()["free_months"] == 1

    revenuecat.fail = True
    _run()
    assert waits()
    revenuecat.fail = False
    revenuecat.found = [{"id": "sub_other", "customer_id": "someone-else"}]
    _run()  # never someone else's
    assert waits() and not any(c[0].startswith("POST") for c in revenuecat.calls)
    revenuecat.found.append({"id": "sub_hers", "customer_id": uid})
    revenuecat.calls.clear()
    for _ in range(2):
        _run()
    find, extend = revenuecat.calls
    assert find[0] == f"GET /v2/projects/proj1/subscriptions?store_subscription_identifier={order}"
    assert extend == ("POST /v2/projects/proj1/subscriptions/sub_hers/actions/extend",
                      f"Bearer {RC_KEY}",
                      {"extend_by_days": (billing.add_months(ends, 1) - ends).days,
                       "extend_reason_code": "other"})
    assert _c().repo.list_passes(uid) == []


def test_the_admin_sees_invites_as_one_source(client, issuer):
    from app.coach import came_from

    _, h = _join(client, issuer, "amy")
    _join(client, issuer, "bob", _link(client, h))
    assert [t.ref for t in came_from.totals(_c().repo)] == ["invite"]


def test_the_table_on_the_database(tmp_path):
    repo = SqliteRepository(str(tmp_path / "db.sqlite"))
    repo.save_invite(Invite(user_id="amy", code="i-abc"))
    found = repo.get_invite_by_code("i-abc")
    assert found is not None and found.user_id == "amy" and repo.list_invites() == [found]
    repo.wipe_user_data("amy", keep_account=True)  # Start over keeps what they earned
    assert repo.get_invite("amy") == found
    repo.wipe_user_data("amy")
    assert repo.get_invite("amy") is None and repo.get_invite_by_code("i-abc") is None
