"""Size and rate bounds for members.

M1: the write limiter counted requests, not size: five event posts with a 900 KB note
grew one plan to 4.5 MB, and one health upload carries 1,400 records.
M2: reads had no limit at all.
L1: a token naming one key type with another key's id was an unauthenticated 500.
L3: a malformed change was a 500.
L6: reading someone's data created a row for them.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import clock
from app.coach import events
from app.coach.schemas import MAX_APPLY_OPS, AdaptApplyRequest, PlannedEventIn
from app.coach.turn_limits import ReadLimiter, RowBudget, TurnRefusedError
from app.config import Settings
from tests.test_auth_oidc import Issuer, signed_in_client

DAY = date(2026, 12, 1)


# ------------------------------------------------------------------ M1
@pytest.mark.parametrize("field, value", [
    ("activity", "x" * 81), ("note", "x" * 501), ("muscles", ["legs"] * 13),
    ("muscles", ["x" * 41]), ("minutes", 100_000), ("intensity", "x" * 21),
])
def test_an_event_has_bounded_fields(field, value):
    with pytest.raises(ValidationError):
        PlannedEventIn(**{"date": DAY, "activity": "ski", field: value})
    assert PlannedEventIn(date=DAY, activity="ski", note="x" * 500, muscles=["legs"] * 12)


def test_an_apply_request_has_bounded_size():
    with pytest.raises(ValidationError):
        AdaptApplyRequest(ops=[{}] * (MAX_APPLY_OPS + 1))
    with pytest.raises(ValidationError):
        AdaptApplyRequest(rationale="x" * 2001)


def _event(day: date, name: str):
    return events.make_event(activity=name, iso=day.isoformat(), end_day="", minutes=60,
                             intensity="moderate", unavailable=False, muscles=[], note=None,
                             today=day - timedelta(days=400))


def test_a_plan_holds_a_bounded_number_of_events(scenario_plan):
    plan = scenario_plan
    today = clock.today()
    ahead = [_event(today + timedelta(days=1 + i), f"sport {i}")
             for i in range(events.MAX_EVENTS_PER_PLAN)]
    events.add_events(plan, ahead)
    assert len(plan.events) == events.MAX_EVENTS_PER_PLAN
    with pytest.raises(events.TooManyEventsError):
        events.add_events(plan, [_event(today + timedelta(days=500), "one more")])
    assert len(plan.events) == events.MAX_EVENTS_PER_PLAN  # left as it was


def test_past_events_make_room(scenario_plan):
    plan = scenario_plan
    today = clock.today()
    past = [_event(today - timedelta(days=1 + i), f"old {i}") for i in range(events.MAX_EVENTS_PER_PLAN)]
    plan.events = past
    events.add_events(plan, [_event(today + timedelta(days=2), "new")])
    assert [e.activity for e in plan.events] == ["new"]


@pytest.fixture
def scenario_plan():
    from app.models import Plan

    return Plan(user_id="u", title="t", goal="general_fitness", start_date=clock.today(), weeks=[])


def test_health_uploads_have_a_daily_record_budget():
    budget = RowBudget(Settings(upload_rows_per_day=3000))
    budget.spend("member", 1400, "2026-11-28")
    budget.spend("member", 1400, "2026-11-28")
    with pytest.raises(TurnRefusedError) as refused:
        budget.spend("member", 1400, "2026-11-28")
    assert refused.value.status_code == 429
    budget.spend("member", 1400, "2026-11-29")  # a new day
    budget.spend("someone-else", 1400, "2026-11-28")  # per member


# ------------------------------------------------------------------ M2
def test_reads_are_limited_per_member_with_a_lower_cap_on_the_heavy_ones():
    limiter = ReadLimiter(Settings(read_rate_limit_requests=5, heavy_read_rate_limit_requests=2,
                                   read_rate_limit_window_seconds=600))
    for _ in range(5):
        limiter.check("member", "/plans")
    with pytest.raises(TurnRefusedError):
        limiter.check("member", "/plans")
    for _ in range(2):
        limiter.check("member", "/profile")
    with pytest.raises(TurnRefusedError):
        limiter.check("member", "/me/export")
    limiter.check("other", "/plans")


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def app(issuer, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("READ_RATE_LIMIT_REQUESTS", "8")
    monkeypatch.setenv("HEAVY_READ_RATE_LIMIT_REQUESTS", "3")
    yield from signed_in_client(issuer, admin_token=issuer.admin_token)


def _member(client, issuer, sub: str) -> dict[str, str]:
    h = {"Authorization": f"Bearer {issuer.token(sub)}"}
    version = client.get("/me/consent", headers=h).json()["version"]
    client.post("/me/consent", json={"version": version, "adult": True}, headers=h)
    return h


def test_a_member_looping_on_reads_is_slowed_and_included_is_not(app, issuer):
    from tests.test_auth_oidc import OWNER_SUB

    ana = _member(app, issuer, "ana")
    codes = [app.get("/profile", headers=ana).status_code for _ in range(5)]
    assert codes.count(200) <= 3 and codes[-1] == 429
    codes = [app.get("/plans", headers=ana).status_code for _ in range(12)]
    assert 429 in codes and codes[0] == 200
    refused = app.get("/plans", headers=ana)
    assert refused.json()["detail"]["reason"] == "slow_down" and refused.headers["Retry-After"]
    # The admin who set the server up is on Included (app.coach.allowance).
    owner = {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}
    assert all(app.get("/plans", headers=owner).status_code == 200 for _ in range(12))


# ------------------------------------------------------------------ L1, L3, L6
def test_a_token_naming_the_wrong_key_type_is_401_not_500(app, issuer):
    good = issuer.token("zed")
    header = jwt.get_unverified_header(good)
    # ES256 in the header, the issuer's RSA key id: the key can't be prepared for it.
    import base64
    import json

    def b64(obj) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    forged = ".".join([b64({**header, "alg": "ES256"}), good.split(".")[1], "AAAA"])
    r = app.get("/auth/me", headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 401, r.text


def test_reading_someones_data_stores_nothing_for_them(app, issuer):
    from app.container import get_container

    repo = get_container().repo
    before = set(repo.list_user_ids())
    assert repo.get_user_model("nobody-yet").user_id == "nobody-yet"
    assert set(repo.list_user_ids()) == before
