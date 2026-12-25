"""The coaching allowance per user (DESIGN.md, cost control).

Real principals through the real app (the two-token auth seam from test_tenancy), real
usage rows, the real gateway. Pinned:

1. tiers: the owner is never capped; a new member starts a trial; an expired trial is Free;
2. chat pauses at the allowance with plain words (no dollars) and says when it's back;
   Free says chat isn't included; plan, logging and sync are untouched;
3. background work pauses first (at the background share), chat keeps going;
4. all members together stop at the ceiling, the owner doesn't;
5. the gateway refuses a call past the allowance before reaching any provider;
6. starting over doesn't reset the month's spend;
7. the numbers and each member's tier are the owner's to set (admin API), stored, owner-only.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.coach import allowance
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.llm.gateway import AllowanceReachedError, LLMGateway, LLMNotConfiguredError
from app.models import (
    Account,
    Block,
    CoachPass,
    Feature,
    Membership,
    Plan,
    Session,
    Tier,
    UsageEvent,
    Week,
)
from app.tenancy import acting_as
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client

SETTINGS = Settings(
    llm_provider="mistral", mistral_api_key="", allowance_trial_usd=1.5,
    allowance_coach_usd=1.5, members_monthly_ceiling_usd=10.0, allowance_background_share=0.8,
    trial_days=30,
)


@pytest.fixture
def app_client() -> Iterator[TestClient]:
    yield from two_user_client()


@pytest.fixture(autouse=True)
def _fresh_ceiling() -> Iterator[None]:
    allowance.CEILING.clear()
    yield
    allowance.CEILING.clear()


def _spend(repo, user_id: str, usd: float, when: datetime | None = None) -> None:
    repo.record_usage(UsageEvent(
        user_id=user_id, feature=Feature.chat, model="m", cost_usd=usd,
        created_at=when or clock.now(),
    ))


# --- 1. tiers ------------------------------------------------------------------------


def test_included_is_never_capped():
    repo = InMemoryRepository()
    repo.save_membership(Membership(user_id="ana", tier=Tier.included))
    _spend(repo, "ana", 500.0)
    st = allowance.status(repo, "ana", SETTINGS)
    assert st.tier is Tier.included and st.allowance_usd is None
    assert st.allows(Feature.chat) and st.allows(None) and st.state == "ok"


def test_a_new_member_starts_a_trial_that_ends_in_free():
    repo = InMemoryRepository()
    now = datetime(2026, 11, 27, 12, tzinfo=UTC)
    st = allowance.status(repo, BOB, SETTINGS, now)
    assert st.tier is Tier.trial and st.allowance_usd == 1.5
    assert st.trial_ends_on == (now + timedelta(days=30)).date()
    assert st.resets_on.isoformat() == "2026-12-01"
    # The trial date is stored once, not pushed back on every look.
    later = allowance.status(repo, BOB, SETTINGS, now + timedelta(days=10))
    assert later.trial_ends_on == st.trial_ends_on
    expired = allowance.status(repo, BOB, SETTINGS, now + timedelta(days=31))
    assert expired.tier is Tier.free and expired.state == "not_included"
    assert not expired.allows(Feature.chat)


def test_last_months_spend_does_not_count():
    repo = InMemoryRepository()
    now = datetime(2026, 11, 27, tzinfo=UTC)
    _spend(repo, BOB, 5.0, datetime(2026, 10, 31, 23, tzinfo=UTC))
    assert allowance.status(repo, BOB, SETTINGS, now).spent_usd == 0.0


# --- 2-3. chat, background, through the app ------------------------------------------


def test_chat_pauses_at_the_allowance_in_plain_words(app_client):
    from app.container import get_container

    repo = get_container().repo
    _spend(repo, BOB, 1.6)
    res = app_client.post("/chat", json={"message": "add more arms"}, headers=AS_BOB)
    assert res.status_code == 429
    detail = res.json()["detail"]
    assert detail["reason"] == "budget_reached"
    assert "$" not in detail["message"] and "back on 1 " in detail["message"]
    st = app_client.get("/chat/status", headers=AS_BOB).json()
    assert st["available"] is False and st["reason"] == "budget_reached"
    assert st["allowance"]["state"] == "reached" and st["allowance"]["percent_used"] == 100
    # The owner's chat is untouched by a member's allowance (keyless here: 503, not 429).
    assert app_client.post("/chat", json={"message": "hi"}, headers=OWNER).status_code == 503
    # Everything that isn't the model keeps working.
    assert app_client.get("/plans", headers=AS_BOB).status_code == 200
    assert app_client.get("/onboarding", headers=AS_BOB).status_code == 200


def test_free_members_hear_chat_is_not_included(app_client):
    from app.container import get_container

    repo = get_container().repo
    repo.save_membership(Membership(user_id=BOB, tier=Tier.free))
    res = app_client.post("/chat", json={"message": "hi"}, headers=AS_BOB)
    assert res.status_code == 429 and res.json()["detail"]["reason"] == "not_included"
    assert "part of a membership" in res.json()["detail"]["message"]
    st = app_client.get("/chat/status", headers=AS_BOB).json()
    assert st["reason"] == "not_included" and st["allowance"]["tier"] == "free"


def test_the_reading_of_a_message_runs_even_past_the_allowance():
    """Someone out of allowance (or on Free) who writes that they are in danger still gets
    the crisis reply: the short reading that finds it is always allowed, and metered."""
    repo = InMemoryRepository()
    _spend(repo, BOB, 1.6)
    st = allowance.status(repo, BOB, SETTINGS)
    assert not st.allows(Feature.chat)
    assert st.allows(Feature.conversation_analysis, 0.01)
    repo.save_membership(Membership(user_id=BOB, tier=Tier.free))
    assert allowance.status(repo, BOB, SETTINGS).allows(Feature.conversation_analysis)


def test_background_work_pauses_first():
    repo = InMemoryRepository()
    _spend(repo, BOB, 1.25)  # 83% of 1.5
    st = allowance.status(repo, BOB, SETTINGS)
    assert st.state == "low" and "most of this month" in st.message()
    assert st.allows(Feature.chat) and st.allows(Feature.intake)
    for f in (Feature.profile_suggestion, Feature.synthesis, Feature.summarization, None):
        assert not st.allows(f)


def test_a_paused_member_skips_profile_suggestions_quietly():
    from app.coach.profile_suggester import suggest_profile_updates
    from app.models import Observation, ObservationKind

    repo = InMemoryRepository()
    settings = SETTINGS.model_copy(update={"mistral_api_key": "set-but-never-called"})
    gw = LLMGateway(settings, record_usage=repo.record_usage,
                    spend_guard=lambda u, f, c: allowance.reserve(repo, settings, u, f, c))
    _spend(repo, BOB, 1.4)
    obs = Observation(user_id=BOB, kind=ObservationKind.activity, source="garmin",
                      external_id="a1", timestamp=clock.now(),
                      day=clock.today(), payload={})
    errors: list[str] = []
    with acting_as(BOB):
        assert suggest_profile_updates(settings=settings, gateway=gw, repo=repo, user_id=BOB,
                                       new_observations=[obs], errors=errors) == []
    assert errors == []


# --- 4. the ceiling ------------------------------------------------------------------


def test_all_members_together_stop_at_the_ceiling():
    repo = InMemoryRepository()
    for i in range(7):
        _spend(repo, f"member-{i}", 1.45)  # each under their own allowance; 10.15 together
    st = allowance.status(repo, BOB, SETTINGS)
    assert st.ceiling_reached and st.state == "reached" and not st.allows(Feature.chat)
    repo.save_membership(Membership(user_id="ana", tier=Tier.included))
    assert allowance.status(repo, "ana", SETTINGS).allows(Feature.chat)


def test_included_spend_is_outside_the_ceiling():
    repo = InMemoryRepository()
    repo.save_membership(Membership(user_id="ana", tier=Tier.included))
    _spend(repo, "ana", 50.0)
    assert not allowance.status(repo, BOB, SETTINGS).ceiling_reached


# --- 5. the gateway ------------------------------------------------------------------


def test_the_gateway_refuses_before_any_provider_call():
    repo = InMemoryRepository()
    settings = SETTINGS.model_copy(update={"mistral_api_key": "set-but-never-called"})
    gw = LLMGateway(settings, record_usage=repo.record_usage,
                    spend_guard=lambda u, f, c: allowance.reserve(repo, settings, u, f, c))
    _spend(repo, BOB, 2.0)
    with acting_as(BOB):
        assert gw.is_offline() and gw.is_offline(Feature.chat)
        with pytest.raises(AllowanceReachedError) as exc:
            gw.complete(messages=[{"role": "user", "content": "hi"}], feature=Feature.chat)
    # A kind of "no model", so every caller's no-key path already handles it.
    assert isinstance(exc.value, LLMNotConfiguredError)
    assert len(repo.list_usage(BOB)) == 1  # nothing new was metered


# --- 6. starting over ----------------------------------------------------------------


def test_starting_over_keeps_the_months_spend(app_client, tmp_path):
    from app.container import get_container
    from app.data.repository_sql import SqliteRepository

    repo = get_container().repo
    _spend(repo, BOB, 1.6)
    assert app_client.delete("/me", headers=AS_BOB).status_code == 200
    # Signing in again after deleting asks for consent again (test_my_data).
    version = app_client.get("/me/consent", headers=AS_BOB).json()["version"]
    app_client.post("/me/consent", json={"version": version, "adult": True}, headers=AS_BOB)
    assert app_client.post("/chat", json={"message": "hi"}, headers=AS_BOB).status_code == 429

    sql = SqliteRepository(str(tmp_path / "w.db"))
    _spend(sql, BOB, 1.6)
    sql.wipe_user_data(BOB)
    assert sql.month_spend_by_user(allowance.month_key(clock.now())) == {BOB: 1.6}


# --- 7. the owner's settings ---------------------------------------------------------


def _bob_account(repo) -> None:
    repo.save_account(Account(subject="iss|bob", user_id=BOB, email="bob@example.com",
                              display_name="Bob"))


def test_admin_routes_are_owner_only(app_client):
    for method, path, body in [
        ("get", "/admin/allowance", None), ("put", "/admin/allowance", {}),
        ("get", "/admin/members", None), ("put", f"/admin/members/{BOB}", {"tier": "coach"}),
    ]:
        res = getattr(app_client, method)(path, headers=AS_BOB, **({"json": body} if body is not None else {}))
        assert res.status_code == 403, path


def test_the_owner_changes_the_numbers_without_a_redeploy(app_client):
    from app.container import get_container

    repo = get_container().repo
    first = app_client.get("/admin/allowance", headers=OWNER).json()
    assert first["stored"] is False and first["trial_usd"] == 1.5
    _spend(repo, BOB, 1.6)
    assert app_client.post("/chat", json={"message": "hi"}, headers=AS_BOB).status_code == 429
    new = {"trial_usd": 2.0, "coach_usd": 4.0, "members_ceiling_usd": 20.0,
           "background_share": 0.9, "trial_days": 14}
    saved = app_client.put("/admin/allowance", json=new, headers=OWNER).json()
    assert saved["stored"] is True and saved["coach_usd"] == 4.0
    assert saved["members_spent_usd"] == 1.6
    # Bob is back under his (raised) allowance: no longer refused for the allowance.
    assert app_client.get("/chat/status", headers=AS_BOB).json()["allowance"]["state"] == "ok"
    bad = dict(new, background_share=1.5)
    assert app_client.put("/admin/allowance", json=bad, headers=OWNER).status_code == 422


def test_the_owner_sees_members_and_grants_coach(app_client):
    from app.container import get_container

    repo = get_container().repo
    _bob_account(repo)
    repo.save_membership(Membership(user_id=BOB, tier=Tier.free))
    _spend(repo, BOB, 0.3)
    rows = app_client.get("/admin/members", headers=OWNER).json()
    assert [(r["user_id"], r["email"], r["effective_tier"], r["month_spent_usd"]) for r in rows] == [
        (BOB, "bob@example.com", "free", 0.3)
    ]
    row = app_client.put(f"/admin/members/{BOB}", json={"tier": "coach"}, headers=OWNER).json()
    assert row["tier"] == "coach" and row["allowance_usd"] == 1.5
    assert app_client.get("/chat/status", headers=AS_BOB).json()["allowance"]["tier"] == "coach"
    trial = app_client.put(f"/admin/members/{BOB}", json={"tier": "trial", "trial_days": 7},
                           headers=OWNER).json()
    assert trial["effective_tier"] == "trial" and trial["trial_ends_on"]
    assert app_client.put("/admin/members/nobody", json={"tier": "coach"},
                          headers=OWNER).status_code == 404


def test_numbers_survive_in_sql(tmp_path):
    from app.data.repository_sql import SqliteRepository
    from app.models import AllowanceConfig

    db = str(tmp_path / "c.db")
    SqliteRepository(db).save_allowance_config(AllowanceConfig(
        trial_usd=1, coach_usd=2, members_ceiling_usd=3, background_share=0.5, trial_days=9))
    SqliteRepository(db).save_membership(Membership(user_id=BOB, tier=Tier.coach))
    repo = SqliteRepository(db)
    assert allowance.config(repo, SETTINGS).coach_usd == 2
    assert allowance.status(repo, BOB, SETTINGS).tier is Tier.coach


def test_the_owner_lifts_a_members_health_hold(app_client):
    """A minor flag set by mistake (or a pause the member can't lift in words) is lifted
    by the owner; a member can't call it."""
    from app.coach import red_flags
    from app.container import get_container

    repo = get_container().repo
    _bob_account(repo)
    user = repo.get_user_model(BOB)
    red_flags.record(user, "minor")
    repo.save_user_model(user)
    row = next(r for r in app_client.get("/admin/members", headers=OWNER).json()
               if r["user_id"] == BOB)
    assert row["safety_flags"] == ["minor"]
    assert app_client.delete(f"/admin/members/{BOB}/safety-hold",
                             headers=AS_BOB).status_code == 403
    row = app_client.delete(f"/admin/members/{BOB}/safety-hold", headers=OWNER).json()
    assert row["safety_flags"] == []
    assert not red_flags.is_minor(repo.get_user_model(BOB))


# ------------------------------------------------- the trial covers the first programme


NOW = datetime(2026, 12, 15, 9, 30, tzinfo=UTC)


def _on_trial(last_workout_in: int) -> tuple[InMemoryRepository, list[Plan]]:
    """Bob got in at NOW; his first programme's last workout is that many days later."""
    repo = InMemoryRepository()
    repo.save_account(Account(subject="iss|bob", user_id=BOB, created_at=NOW, activated_at=NOW))
    allowance.membership_for(repo, BOB, SETTINGS, NOW)
    day = NOW.date()
    sessions = [Session(date=day + timedelta(days=d)) for d in (0, last_workout_in)]
    sessions.append(Session(date=day + timedelta(days=50), ad_hoc=True))
    return repo, [Plan(user_id=BOB, title="p", blocks=[
        Block(name="b", goal="get fit", weeks=[Week(index=1, sessions=sessions)])])]


def _trial_days(repo: InMemoryRepository) -> int:
    m = repo.get_membership(BOB)
    assert m is not None and m.trial_ends_at is not None
    return (m.trial_ends_at - NOW).days


@pytest.mark.parametrize(("last_workout_in", "days"), [(20, 30), (26, 30), (31, 35), (90, 60)])
def test_the_trial_lasts_until_the_first_programme_is_over(last_workout_in, days):
    repo, plans = _on_trial(last_workout_in)
    for _ in range(2):  # daily: the second look changes nothing
        allowance.cover_first_programme(repo, BOB, plans, NOW)
        assert _trial_days(repo) == days
    # A second programme doesn't move it.
    later = Plan(user_id=BOB, title="p", blocks=[Block(name="b", goal="get fit", weeks=[Week(
        index=1, sessions=[Session(date=NOW.date() + timedelta(days=55))])])])
    allowance.cover_first_programme(repo, BOB, [*plans, later], NOW)
    assert _trial_days(repo) == days


def test_a_trial_that_is_over_or_followed_by_prepaid_months_keeps_its_date():
    repo, plans = _on_trial(40)
    allowance.cover_first_programme(repo, BOB, plans, NOW + timedelta(days=31))
    assert _trial_days(repo) == 30
    repo.save_pass(CoachPass(user_id=BOB, provider="gift", order_id="g1",
                             starts_at=NOW + timedelta(days=30), ends_at=NOW + timedelta(days=60)))
    allowance.cover_first_programme(repo, BOB, plans, NOW)
    assert _trial_days(repo) == 30


def test_the_daily_job_moves_the_trial(app_client):
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    app_client.get("/me/plan", headers=AS_BOB)  # let in: the trial starts
    repo = get_container().repo
    repo.save_account(Account(subject="iss|bob", user_id=BOB))
    before = repo.get_membership(BOB).trial_ends_at
    [plan] = _on_trial(1)[1]
    last = before.date() + timedelta(days=3)
    plan.blocks[0].weeks[0].sessions = [Session(date=last)]
    repo.save_plan(plan)
    BackgroundScheduler(get_container())._run_check_ins(BOB)
    assert repo.get_membership(BOB).trial_ends_at.date() == last + timedelta(days=4)
