"""Free vs membership (app.entitlements): every route is tagged, the membership ones are
refused on Free with 402, and scheduled work leaves a Free member's plan alone."""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import clock, entitlements
from app.entitlements import PLAN, Entitlement, Plan
from app.models import JoinMode
from tests.test_auth_oidc import Issuer, signed_in_client
from tests.test_billing import _member

ROUTERS = [
    "health", "chat", "plans", "sync", "usage", "log", "adapt", "readiness", "profile",
    "knowledge", "rulebook", "events", "forecast", "integrations", "auth", "admin", "me",
    "weights", "waitlist", "gifts", "billing", "progress", "setup", "feedback", "login",
    "activities", "features", "news", "calendar", "debug",
]

# The membership routes, written out: changing what is paid shows up here.
MEMBER_ROUTES = {
    ("POST", "/chat"): Entitlement.coach,
    ("POST", "/onboarding/restart"): Entitlement.new_programme,
    ("POST", "/plans/{plan_id}/sessions/{session_id}/follow-done-instead"): Entitlement.adapting,
    ("POST", "/plans/{plan_id}/sessions/{session_id}/follow-taste"): Entitlement.adapting,
    ("POST", "/plans/{plan_id}/adapt/preview"): Entitlement.adapting,
    ("POST", "/plans/{plan_id}/adapt/apply"): Entitlement.adapting,
    ("GET", "/plans/{plan_id}/taste-rework"): Entitlement.adapting,
    ("POST", "/plans/{plan_id}/taste-rework"): Entitlement.adapting,
    ("POST", "/crystallize"): Entitlement.learning,
    ("POST", "/plans/{plan_id}/events"): Entitlement.adapting,
    ("POST", "/me/calendar/read"): Entitlement.adapting,
    ("POST", "/me/gyms"): Entitlement.adapting,
    ("POST", "/me/places"): Entitlement.adapting,
    ("PUT", "/me/calendar/blocks"): Entitlement.adapting,
    ("POST", "/sync/jobs"): Entitlement.sync,
    ("PUT", "/integrations/{provider_id}/auto-sync"): Entitlement.sync,
    ("POST", "/integrations/{provider_id}/connect"): Entitlement.sync,
    ("POST", "/integrations/{provider_id}/upload"): Entitlement.sync,
    ("POST", "/integrations/{provider_id}/workout-record"): Entitlement.sync,
}


def _routes() -> Iterator[APIRoute]:
    for name in ROUTERS:
        for r in importlib.import_module(f"app.routers.{name}").router.routes:
            if isinstance(r, APIRoute):
                yield r


def test_every_route_says_whether_it_is_free_or_part_of_a_membership():
    untagged = [f"{sorted(r.methods)} {r.path}" for r in _routes()
                if not entitlements.route_entitlements(r)]
    assert untagged == []


def test_the_membership_routes_are_exactly_the_listed_ones():
    found = {}
    for r in _routes():
        paid = [e for e in entitlements.route_entitlements(r) if PLAN[e] is Plan.member]
        for m in r.methods:
            if paid:
                found[(m, r.path)] = paid[0]
    assert found == MEMBER_ROUTES


def test_a_member_feature_cannot_be_tagged_free():
    with pytest.raises(AssertionError):
        entitlements.free(Entitlement.adapting)
    with pytest.raises(AssertionError):
        entitlements.member(Entitlement.logging)


# --- on a server that sells memberships -----------------------------------------------


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def selling(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token, join=JoinMode.anyone,
                                extra_env={"BILLING_PROVIDER": "stripe"})


def _end_trial(uid: str) -> None:
    from app.container import get_container
    repo = get_container().repo
    m = repo.get_membership(uid)
    repo.save_membership(m.model_copy(update={"trial_ends_at": clock.now() - timedelta(days=1)}))


def test_no_next_plan_is_promised_while_training_is_on_hold(selling, issuer):
    from app.container import get_container

    uid, h = _member(selling, issuer, "ada")
    repo = get_container().repo
    user = repo.get_user_model(uid)
    repo.save_user_model(user.model_copy(update={"safety_flags": {"medical": clock.today().isoformat()}}))
    assert selling.get("/me/plan", headers=h).json()["next_plan"] is False


def test_on_free_membership_routes_answer_402_and_free_ones_work(selling, issuer):
    uid, h = _member(selling, issuer, "gus")
    plan = selling.get("/me/plan", headers=h).json()
    assert "adapting" in plan["entitlements"]  # on the trial: everything
    assert plan["next_plan"] is True
    _end_trial(uid)
    plan = selling.get("/me/plan", headers=h).json()
    assert plan["tier"] == "free"
    assert set(plan["entitlements"]) == {e.value for e in Entitlement if PLAN[e] is Plan.free}
    assert plan["next_plan"] is False  # Today and Plan don't promise one
    r = selling.post("/plans/p/adapt/preview", json={}, headers=h)
    assert r.status_code == 402 and r.json()["detail"]["reason"] == "membership_needed"
    r = selling.post("/onboarding/restart", headers=h)
    assert r.status_code == 402 and r.json()["detail"]["entitlement"] == "new_programme"
    assert selling.get("/me/settings", headers=h).status_code == 200
    assert selling.get("/plans", headers=h).status_code == 200
    # Sync with Garmin and health apps is part of a membership; the list and disconnecting
    # stay, and the list says why nothing syncs.
    r = selling.post("/sync/jobs", headers=h)
    assert r.status_code == 402 and r.json()["detail"]["entitlement"] == "sync"
    r = selling.post("/integrations/health_connect/upload", json={}, headers=h)
    assert r.status_code == 402
    listing = selling.get("/integrations", headers=h)
    assert listing.status_code == 200 and listing.json()["membership_needed"] is True


def test_scheduled_sync_and_sending_stop_on_free(selling, issuer):
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    uid, _h = _member(selling, issuer, "ida")
    sched = BackgroundScheduler(get_container())
    assert sched._syncs(uid)  # on the trial
    _end_trial(uid)
    assert not sched._syncs(uid)
