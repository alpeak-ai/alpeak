"""No model reads anything of a person's before they agree to the privacy notice
(app.coach.consent; GDPR art. 9(2)(a) for health data).

Three layers, each tested here on the real app:
- the API refuses every signed-in route except signing in, the consent itself and the
  person's own data until they agree (app.auth), so the coach is never reached;
- the routes open to anyone (no account) are a fixed, reviewed list, and none of them
  calls a model, even with a key configured, but the first week of setup, which refuses
  without their agreement to the current notice;
- the gateway itself refuses a call made for someone who hasn't agreed
  (LLMGateway._refuse_without_consent), whatever code path got there: the scheduler,
  a background job, a route added later.
Keyless: the provider key is a dummy, and every model call is refused or logged before
any network is reached.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import extensions
from app.auth import get_user_id
from tests.test_auth_oidc import Issuer, signed_in_client
from tests.test_setup_form import ANSWERS

# Every route a request can reach without signing in. A new one needs a look: it must not
# call a model or store anything about a person.
PUBLIC_ROUTES = {
    ("GET", "/auth/config"),
    # Our own sign-in screen (app.own_login): codes, Google, finishing at ZITADEL.
    ("GET", "/auth/login/{request_id}"),
    ("POST", "/auth/login/{request_id}/code"),
    ("POST", "/auth/login/{request_id}/verify"),
    ("POST", "/auth/login/{request_id}/idp"),
    ("POST", "/auth/login/{request_id}/idp/done"),
    ("GET", "/billing/config"),
    ("POST", "/billing/webhooks/stripe"),
    ("POST", "/billing/webhooks/revenuecat"),
    ("GET", "/healthz"),
    ("GET", "/setup/questions"),
    ("POST", "/setup/preview"),
    # The one that calls a model, once they agree (test_the_first_week_waits_for_their_ok).
    ("POST", "/setup/first-week"),
    ("GET", "/setup/exercises/{exercise_id}"),
    # A visitor from an ad got this far: a total per link and day (no model, nobody named).
    ("POST", "/setup/step"),
    ("POST", "/waitlist"),
    # Give Alpeak: prices, and starting a gift's checkout (stores nothing; no model).
    ("GET", "/gifts/config"),
    ("POST", "/gifts/checkout"),
    # A friend's link: who sent it, for the first screen (reads only; no model).
    ("GET", "/invites/{code}"),
    # A calendar app reading someone's workouts by their private link (reads only; no model).
    ("GET", "/calendar/{token}.ics"),
    ("HEAD", "/calendar/{token}.ics"),
}

# What the gateway logs before any model call it lets through or refuses.
MODEL_CALL_LOGS = ("model call with no acting user", "model call refused")


def _dependencies(dependant) -> Iterator[object]:
    for d in dependant.dependencies:
        yield d.call
        yield from _dependencies(d)


def _public_routes() -> set[tuple[str, str]]:
    from app import routers

    found = set()
    every = list(extensions.routers())  # the hosted service's private routes, if any
    for m in pkgutil.iter_modules(routers.__path__):
        if m.name == "debug":  # dev and tests only, never on a real server
            continue
        every.append(importlib.import_module(f"app.routers.{m.name}").router)
    for router in every:
        for r in router.routes:
            if get_user_id not in set(_dependencies(r.dependant)):
                found |= {(method, r.path) for method in r.methods}
    return found


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def client(issuer) -> Iterator[TestClient]:
    # A key is set, so the gateway isn't "offline": a model call would really be tried.
    yield from signed_in_client(issuer, extra_env={"ANTHROPIC_API_KEY": "not-a-real-key"})


def _model_calls(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records
            if r.name == "app.llm.gateway" and r.getMessage().startswith(MODEL_CALL_LOGS)]


def test_only_the_reviewed_routes_are_open_without_signing_in():
    # The hosted service's private routes (app.extensions) declare their own open ones.
    assert _public_routes() == PUBLIC_ROUTES | extensions.public_routes()


def test_the_open_routes_never_call_a_model(client, caplog):
    from app.container import get_container

    assert not get_container().gateway.is_offline()
    caplog.set_level(logging.WARNING, logger="app.llm.gateway")
    assert client.get("/setup/questions").status_code == 200
    r = client.post("/setup/preview", json={"answers": ANSWERS, "dumbbell_max_kg": 3})
    assert r.status_code == 200 and r.json()["recap"]
    assert client.post("/waitlist", json={"email": "new@example.com"}).status_code == 202
    assert client.get("/auth/config").status_code == 200
    assert client.get("/healthz").status_code == 200
    assert _model_calls(caplog) == []


def test_the_first_week_waits_for_their_ok(client, monkeypatch):
    from app.coach import consent, first_week

    calls = []
    monkeypatch.setattr(first_week, "pick", lambda *a, **kw: calls.append(kw["words"]))
    body = {"answers": ANSWERS, "dumbbell_max_kg": 3, "note": "My knee hurts"}
    assert client.post("/setup/first-week", json=body).status_code == 422
    r = client.post("/setup/first-week", json=body | {"agreed": "2020-01-01.1"})
    assert r.status_code == 403 and r.json()["detail"]["reason"] == "consent_required"
    assert calls == []
    r = client.post("/setup/first-week", json=body | {"agreed": consent.CURRENT_VERSION})
    assert r.status_code == 200 and calls == ["My knee hurts"]


def test_signed_in_without_agreeing_the_coach_is_never_reached(client, issuer, caplog):
    caplog.set_level(logging.WARNING, logger="app.llm.gateway")
    h = {"Authorization": f"Bearer {issuer.token('newcomer')}"}
    # What they can reach before agreeing: none of it calls a model.
    assert client.get("/auth/me", headers=h).status_code == 200
    assert client.get("/me/consent", headers=h).json()["required"] is True
    assert client.get("/me/export", headers=h).status_code == 200
    # The coach, the setup answers and the first build: refused before anything runs.
    for body in ({"message": "Build me a plan, my knee hurts"},
                 {"onboarding": {"kind": "form", "answers": ANSWERS}},
                 {"onboarding": {"kind": "build"}}):
        r = client.post("/chat", json=body, headers=h)
        assert r.status_code == 403 and r.json()["detail"]["reason"] == "consent_required"
    assert _model_calls(caplog) == []


def test_the_gateway_refuses_a_call_for_someone_who_has_not_agreed(client):
    from app.coach import consent
    from app.container import get_container
    from app.llm.gateway import NoConsentError
    from app.models.usage import Feature
    from app.tenancy import acting_as

    c = get_container()
    uid = "member-who-has-not-agreed"
    with acting_as(uid):
        # Callers that ask first take their no-model path...
        assert c.gateway.is_offline(Feature.chat)
        # ...and a call made anyway never leaves the app.
        with pytest.raises(NoConsentError):
            c.gateway.complete(messages=[{"role": "user", "content": "hi"}], feature=Feature.chat)
    consent.accept(c.repo, uid, consent.CURRENT_VERSION, adult=True)
    with acting_as(uid):
        assert not c.gateway.is_offline(Feature.chat)
    # Taking the OK back closes it again.
    consent.withdraw(c.repo, uid)
    with acting_as(uid):
        assert c.gateway.is_offline(Feature.chat)
