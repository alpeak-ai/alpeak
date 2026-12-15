"""Give Alpeak (app/billing/gifts.py): off until an admin turns gifts on; anyone can buy
one; the paid checkout stores a code and emails the buyer; on the chosen day the person
it's for gets the code (and can sign in while sign-ups are closed); redeeming it gives
the months after their trial; a refund before redeeming stops the code. Real app, a local
Stripe stand-in over HTTP and a local SMTP server (tests/test_stripe.py,
tests/smtp_server.py)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from email import message_from_bytes, policy

import pytest
from fastapi.testclient import TestClient

from app.billing import gifts
from app.models import JoinMode
from tests.smtp_server import SmtpServer, smtp_env
from tests.test_auth_oidc import Issuer, signed_in_client
from tests.test_stripe import PUBLIC, StripeApi, _charge, _env, _event, _member, _post


@pytest.fixture
def stripe() -> Iterator[StripeApi]:
    api = StripeApi()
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
def app_client(issuer, stripe, smtp) -> Iterator[TestClient]:
    from app.routers.gifts import reset_rate_limit

    reset_rate_limit()
    yield from signed_in_client(issuer, admin_token=issuer.admin_token,
                                join=JoinMode.invite_only,
                                extra_env={**smtp_env(smtp), **_env(stripe), "PUBLIC_URL": PUBLIC})


def _gifts_on(on: bool = True) -> None:
    from app.coach import access
    from app.container import get_container

    repo = get_container().repo
    repo.save_join_config(access.join_config(repo).model_copy(update={"gifts": on}))


def _paid(order: gifts.Order, pi: str = "pi_gift", email: str = "buyer@example.test") -> dict:
    return {"id": "cs_" + pi, "object": "checkout.session", "mode": "payment",
            "payment_status": "paid", "payment_intent": pi, "customer": None,
            "customer_details": {"email": email}, "metadata": order.metadata()}


def _join(client: TestClient, issuer: Issuer, sub: str, email: str, invite: bool = False):
    """Sign in as `email` (invited first when `invite`)."""
    from app.container import get_container
    from app.models import WaitlistEntry

    if invite:
        get_container().repo.save_waitlist_entry(
            WaitlistEntry(email=email, invited_at=datetime.now(UTC)))
    issuer.email = email
    return _member(client, issuer, sub)


def _body(msg) -> str:
    return message_from_bytes(msg.as_bytes(), policy=policy.default).get_body().get_content()


def test_gifts_are_off_until_an_admin_turns_them_on(app_client):
    assert app_client.get("/gifts/config").json() == {"on_sale": False, "prices": [],
                                                      "latest_send_on": None}
    res = app_client.post("/gifts/checkout", json={"kind": "months_3", "to_email": "a@b.test"})
    assert res.status_code == 404
    _gifts_on()
    cfg = app_client.get("/gifts/config").json()
    assert cfg["on_sale"] is True
    assert [(p["months"], p["amount_minor"]) for p in cfg["prices"]] == [(3, 2100), (6, 3600),
                                                                          (12, 6000)]


def test_anyone_can_start_buying_one_with_the_order_in_the_checkout(app_client, stripe):
    _gifts_on()
    day = (date.today() + timedelta(days=10)).isoformat()
    res = app_client.post("/gifts/checkout", json={
        "kind": "months_6", "to_email": " Sam@Example.TEST ", "to_name": "Sam",
        "from_name": "Alex", "message": "Happy new year!", "send_on": day})
    assert res.status_code == 200, res.text
    assert res.json()["pay_url"].startswith("https://checkout.stripe.com/")
    (call,) = [c for c in stripe.calls if c[0] == "POST /v1/checkout/sessions"]
    body = call[2]
    assert body["mode"] == "payment" and body["line_items[0][price]"] == "price_6"
    assert body["managed_payments[enabled]"] == "true"
    assert body["metadata[gift]"] == "1" and body["metadata[to_email]"] == "sam@example.test"
    assert body["metadata[send_on]"] == day and "client_reference_id" not in body
    # A day too far, or a bad address: refused before Stripe.
    far = (date.today() + timedelta(days=61)).isoformat()
    assert app_client.post("/gifts/checkout", json={
        "kind": "months_3", "to_email": "sam@example.test", "send_on": far}).status_code == 422
    assert app_client.post("/gifts/checkout", json={
        "kind": "months_3", "to_email": "not an email"}).status_code == 422


def test_paid_today_it_goes_out_and_the_person_redeems_it_after_their_trial(app_client, issuer, smtp):
    from app.container import get_container

    _gifts_on()
    order = gifts.Order(kind="months_3", to_email="sam@example.test", send_on=date.today(),
                        to_name="Sam", from_name="Alex", message="Enjoy")
    res = _post(app_client, _event("evt_g1", "checkout.session.completed", _paid(order)))
    assert res.json() == {"ok": True, "applied": True}
    # Delivered twice: one gift.
    assert _post(app_client, _event("evt_g1b", "checkout.session.completed",
                                    _paid(order))).json()["applied"] is False
    repo = get_container().repo
    (gift,) = repo.list_gifts()
    assert gift.sent_at is not None and gift.buyer_email == "buyer@example.test"
    to = {m["To"]: m for m in smtp.messages}
    assert set(to) == {"buyer@example.test", "sam@example.test"}
    assert gift.code in _body(to["buyer@example.test"])
    assert to["sam@example.test"]["Subject"] == "Alex gave you 3 months of Alpeak"
    body = _body(to["sam@example.test"])
    assert f"{PUBLIC}/gift?code={gift.code}" in body and "“Enjoy”" in body
    # Sign-ups are closed, but the address it went to gets in.
    uid, h = _join(app_client, issuer, "sam", "sam@example.test")
    from app.coach import access

    assert access.is_active(repo, uid)
    trial_end = repo.get_membership(uid).trial_ends_at
    res = app_client.post("/gifts/redeem", json={"code": gift.code.lower().replace("-", " ")},
                          headers=h)
    assert res.status_code == 200, res.text
    assert res.json()["months"] == 3
    if trial_end is not None:
        assert res.json()["starts_on"] == trial_end.date().isoformat()
    # Once.
    _, other = _join(app_client, issuer, "kim", "kim@example.test", invite=True)
    again = app_client.post("/gifts/redeem", json={"code": gift.code}, headers=other)
    assert again.status_code == 409 and again.json()["detail"]["reason"] == "used"
    assert app_client.post("/gifts/redeem", json={"code": "AAAA-BBBB-CCCC"},
                           headers=other).status_code == 404


def test_a_later_day_waits_and_a_refund_before_redeeming_stops_the_code(app_client, issuer, smtp):
    from app.container import get_container

    _gifts_on()
    later = date.today() + timedelta(days=5)
    order = gifts.Order(kind="months_12", to_email="lee@example.test", send_on=later)
    _post(app_client, _event("evt_g2", "checkout.session.completed", _paid(order, pi="pi_g2")))
    repo = get_container().repo
    (gift,) = repo.list_gifts()
    assert gift.sent_at is None and [m["To"] for m in smtp.messages] == ["buyer@example.test"]
    s = get_container().settings
    assert gifts.send_due(repo, s, later - timedelta(days=1)) == 0
    assert gifts.send_due(repo, s, later) == 1
    assert gifts.send_due(repo, s, later) == 0
    res = _post(app_client, _event("evt_r2", "charge.refunded", _charge("pi_g2", None, True)))
    assert res.json()["applied"] is True
    _, h = _join(app_client, issuer, "lee", "lee@example.test")
    res = app_client.post("/gifts/redeem", json={"code": gift.code}, headers=h)
    assert res.status_code == 409 and res.json()["detail"]["reason"] == "refunded"


def test_a_refund_after_redeeming_ends_the_months(app_client, issuer):
    from app import billing
    from app.container import get_container

    _gifts_on()
    order = gifts.Order(kind="months_3", to_email="max@example.test", send_on=date.today())
    _post(app_client, _event("evt_g3", "checkout.session.completed", _paid(order, pi="pi_g3")))
    repo = get_container().repo
    (gift,) = repo.list_gifts()
    uid, h = _join(app_client, issuer, "max", "max@example.test")
    assert app_client.post("/gifts/redeem", json={"code": gift.code}, headers=h).status_code == 200
    _post(app_client, _event("evt_r3", "charge.refunded", _charge("pi_g3", None, True)))
    later = datetime.now(UTC) + timedelta(days=60)
    assert billing.pass_ends_at(repo, uid, later) is None


def test_codes_are_easy_to_read_and_typed_codes_are_tidied():
    code = gifts.new_code()
    assert len(code) == 14 and code.count("-") == 2
    assert not set(code) & set("01OIL")
    assert gifts.normal_code(" k7qm 3xra-pw9t ") == "K7QM-3XRA-PW9T"


def test_in_french_the_email_reads_in_french(app_client, smtp):
    _gifts_on()
    order = gifts.Order(kind="months_6", to_email="lou@example.test", send_on=date.today(),
                        from_name="Alex", message="Bonne année", locale="fr")
    _post(app_client, _event("evt_g4", "checkout.session.completed", _paid(order, pi="pi_g4")))
    to = {m["To"]: m for m in smtp.messages}
    assert to["lou@example.test"]["Subject"] == "Alex t’offre 6 mois d’Alpeak"
    assert "« Bonne année »" in _body(to["lou@example.test"])


def test_in_german_the_email_reads_in_german(app_client, smtp):
    _gifts_on()
    order = gifts.Order(kind="months_6", to_email="lena@example.test", send_on=date.today(),
                        from_name="Alex", message="Frohes neues Jahr", locale="de")
    _post(app_client, _event("evt_g5", "checkout.session.completed", _paid(order, pi="pi_g5")))
    to = {m["To"]: m for m in smtp.messages}
    assert to["lena@example.test"]["Subject"] == "Alex schenkt dir 6 Monate Alpeak"
    assert "„Frohes neues Jahr“" in _body(to["lena@example.test"])


def test_in_italian_the_gift_words_are_quoted_the_italian_way(app_client, smtp):
    _gifts_on()
    order = gifts.Order(kind="months_6", to_email="sara@example.test", send_on=date.today(),
                        from_name="Alex", message="Buon anno", locale="it")
    _post(app_client, _event("evt_g6", "checkout.session.completed", _paid(order, pi="pi_g6")))
    to = {m["To"]: m for m in smtp.messages}
    assert "«Buon anno»" in _body(to["sara@example.test"])
