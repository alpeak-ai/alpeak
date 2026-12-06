"""Two users on one server never see or spend each other's things (DESIGN.md §14 tenancy
path).

Two real principals go through the real app: the server owner (the self-hosted
`APP_TOKEN` user) and a second athlete, "bob". The auth seam is swapped for a two-token
provider, the same seam account sign-in will use. Pinned:

1. chat: each user has their own main conversation (read, coach-posted, wiped);
2. a client can't name another user's conversation;
3. every route that takes a plan id refuses another user's plan;
4. an LLM call is metered to the user it ran for (request or scheduler);
5. the scheduler's daily work runs for each user, on that user's behalf;
6. the server's Garmin login belongs to the owner only;
7. operator routes (knowledge review, debug dump) are owner-only.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from starlette.status import HTTP_401_UNAUTHORIZED

from app.coach.feed import MAIN_CONVERSATION_ID, post_assistant_message
from app.coach.planner import generate_plan
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.llm.gateway import LLMGateway, LLMResult
from app.models import (
    SINGLE_USER_ID,
    Consent,
    ExperienceLevel,
    Feature,
    Role,
    UserModel,
    UserRole,
)
from app.tenancy import acting_as, conversation_key, current_user_id

BOB = "bob"
TOKENS = {"owner-token": SINGLE_USER_ID, "bob-token": BOB}

ENV = {
    "DATABASE_URL": "memory://",
    "APP_TOKEN": "owner-token",
    "LLM_PROVIDER": "anthropic",
    "ANTHROPIC_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "MISTRAL_API_KEY": "",
    "GARMIN_EMAIL": "",
    "GARMIN_PASSWORD": "",
    "GARMIN_PERSONAL_API_KEY": "",
}


class TwoUserAuth:
    """A real AuthProvider: one bearer token per user."""

    def verify(self, request: Request, authorization: str | None = None) -> str:
        token = (authorization or "").removeprefix("Bearer ").strip()
        if token not in TOKENS:
            raise HTTPException(status_code=HTTP_401_UNAUTHORIZED, detail="Invalid token")
        return TOKENS[token]


@pytest.fixture
def app_client() -> Iterator[TestClient]:
    yield from two_user_client()


def two_user_client(database_url: str = "memory://",
                    env: dict[str, str] | None = None) -> Iterator[TestClient]:
    """The real app behind the two-token auth seam (also used by test_allowance). `env`:
    extra settings on top of ENV (a model key, a timeout)."""
    extra = env or {}
    saved = {k: os.environ.get(k) for k in {**ENV, **extra}}
    os.environ.update({**ENV, **extra, "DATABASE_URL": database_url})
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = TwoUserAuth()
    from app.coach import consent
    from app.main import create_app

    client = TestClient(create_app())
    # Bob agreed to the privacy notice (app.coach.consent); test_my_data covers asking.
    get_container().repo.save_consent(Consent(user_id=BOB, version=consent.CURRENT_VERSION))
    # The owner-token user runs the server (app.roles); Bob is a member.
    get_container().repo.save_role(UserRole(user_id=SINGLE_USER_ID, role=Role.admin))
    yield client
    auth_mod._auth_provider = None
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    get_settings.cache_clear()
    get_container.cache_clear()


def _as(user_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {user_token}"}


OWNER = _as("owner-token")
AS_BOB = _as("bob-token")


def _seed_plan(user_id: str):
    from app.container import get_container

    user = UserModel(
        user_id=user_id, goals=["build muscle"], experience_level=ExperienceLevel.intermediate,
        days_per_week=3, session_minutes=45, equipment=["barbell", "dumbbell", "machine"],
        constraints_asked=True,
    )
    repo = get_container().repo
    repo.save_user_model(user)
    plan = generate_plan(user, get_catalog(), weeks=2)
    assert plan.user_id == user_id
    repo.save_plan(plan)
    return plan


# --- 1-2. chat -----------------------------------------------------------------------


def test_each_user_reads_only_their_own_main_conversation(app_client):
    from app.container import get_container

    repo = get_container().repo
    post_assistant_message(repo, "Owner: your squat is up.", user_id=SINGLE_USER_ID)
    post_assistant_message(repo, "Bob: nice bench session.", user_id=BOB)

    mine = [m["content"] for m in app_client.get("/chat/messages", headers=OWNER).json()]
    bobs = [m["content"] for m in app_client.get("/chat/messages", headers=AS_BOB).json()]
    assert mine == ["Owner: your squat is up."]
    assert bobs == ["Bob: nice bench session."]
    paged = app_client.get("/chat/messages?limit=10", headers=AS_BOB).json()
    assert [m["content"] for m in paged] == bobs


def test_existing_owner_conversation_keeps_its_key():
    # The owner's data predates tenancy: its conversation must stay where it is.
    assert conversation_key(SINGLE_USER_ID, MAIN_CONVERSATION_ID) == MAIN_CONVERSATION_ID
    assert conversation_key(BOB, MAIN_CONVERSATION_ID) != MAIN_CONVERSATION_ID
    assert conversation_key(BOB, conversation_key(BOB, "main")) == conversation_key(BOB, "main")


@pytest.mark.parametrize("forged", ["bob:main", ":main", "someone:main"])
def test_a_client_cannot_name_a_scoped_conversation(app_client, forged):
    from app.container import get_container

    post_assistant_message(get_container().repo, "Bob only.", user_id=BOB)
    r = app_client.get("/chat/messages", params={"conversation_id": forged}, headers=OWNER)
    assert r.status_code == 400
    r = app_client.post("/chat", json={"message": "hi", "conversation_id": forged}, headers=OWNER)
    assert r.status_code in (400, 503)  # keyless: refused before or at the LLM check
    assert "Bob only." not in r.text


def test_wiping_one_user_keeps_the_other_users_chat(app_client):
    from app.container import get_container

    repo = get_container().repo
    post_assistant_message(repo, "Owner keeps this.", user_id=SINGLE_USER_ID)
    post_assistant_message(repo, "Bob loses this.", user_id=BOB)
    assert app_client.delete("/me", headers=AS_BOB).status_code == 200
    # Signing in again after deleting asks for consent again (test_my_data).
    version = app_client.get("/me/consent", headers=AS_BOB).json()["version"]
    app_client.post("/me/consent", json={"version": version, "adult": True}, headers=AS_BOB)
    assert app_client.get("/chat/messages", headers=AS_BOB).json() == []
    owner = [m["content"] for m in app_client.get("/chat/messages", headers=OWNER).json()]
    assert owner == ["Owner keeps this."]


def test_sql_wipe_scopes_conversations(tmp_path):
    from app.data.repository_sql import SqliteRepository

    repo = SqliteRepository(str(tmp_path / "t.db"))
    post_assistant_message(repo, "owner", user_id=SINGLE_USER_ID)
    post_assistant_message(repo, "bob", user_id=BOB)
    post_assistant_message(repo, "bobby", user_id="bobby")
    repo.wipe_user_data(BOB)
    assert [m.content for m in repo.get_messages(conversation_key(BOB, "main"))] == []
    assert [m.content for m in repo.get_messages(conversation_key("bobby", "main"))] == ["bobby"]
    assert [m.content for m in repo.get_messages("main")] == ["owner"]
    repo.wipe_user_data(SINGLE_USER_ID)
    assert repo.get_messages("main") == []
    assert [m.content for m in repo.get_messages(conversation_key("bobby", "main"))] == ["bobby"]



def test_sql_wipe_clears_check_ins(tmp_path):
    """Wipe drops the athlete's daily check-ins too (they survived it on SQL backends;
    found by the browser tests, apps/web/e2e)."""
    from datetime import date

    from app.data.repository_sql import SqliteRepository
    from app.models.readiness import ReadinessEntry

    repo = SqliteRepository(str(tmp_path / "t.db"))
    day = date(2030, 1, 1)
    repo.save_readiness(ReadinessEntry(user_id=BOB, day=day, energy=4))
    repo.save_readiness(ReadinessEntry(user_id=SINGLE_USER_ID, day=day, energy=2))
    repo.wipe_user_data(BOB)
    assert repo.get_readiness(BOB, day.isoformat()) is None
    assert repo.list_readiness(BOB) == []
    kept = repo.get_readiness(SINGLE_USER_ID, day.isoformat())
    assert kept is not None and kept.energy == 2

# --- 3. plans ------------------------------------------------------------------------

PLAN_ROUTES = [
    ("get", "/plans/{plan_id}", None),
    ("get", "/plans/{plan_id}/report", None),
    ("get", "/plans/{plan_id}/forecast", None),
    ("get", "/plans/{plan_id}/events", None),
    ("post", "/plans/{plan_id}/slide", {"days": 1}),
    ("post", "/plans/{plan_id}/sessions/{session_id}/log", {"entries": []}),
    ("delete", "/plans/{plan_id}/sessions/{session_id}/log", None),
    ("post", "/plans/{plan_id}/sessions/{session_id}/status", {"status": "skipped"}),
    ("post", "/plans/{plan_id}/sessions/{session_id}/reschedule", {"date": "2030-01-01"}),
    ("post", "/plans/{plan_id}/adapt/preview", {"ops": []}),
    ("post", "/plans/{plan_id}/adapt/apply", {"ops": [], "expected_version": 1}),
]


def test_another_users_plan_is_invisible(app_client):
    plan = _seed_plan(SINGLE_USER_ID)
    assert [p["id"] for p in app_client.get("/plans", headers=OWNER).json()] == [plan.id]
    assert app_client.get("/plans", headers=AS_BOB).json() == []


@pytest.mark.parametrize(("method", "path", "body"), PLAN_ROUTES)
def test_every_plan_route_refuses_another_users_plan(app_client, method, path, body):
    plan = _seed_plan(SINGLE_USER_ID)
    session = plan.all_sessions()[0]
    url = path.format(plan_id=plan.id, session_id=session.id)
    kwargs = {"json": body} if body is not None else {}
    r = app_client.request(method.upper(), url, headers=AS_BOB, **kwargs)
    assert r.status_code in (403, 404, 422), (url, r.status_code, r.text[:200])
    if r.status_code == 422:
        # A body the route rejects before the ownership check proves nothing: the same
        # body as the owner must get past validation.
        mine = app_client.request(method.upper(), url, headers=OWNER, **kwargs)
        assert mine.status_code == 422, "bob got a validation error the owner didn't"
    from app.container import get_container

    stored = get_container().repo.get_plan(plan.id)
    assert stored is not None and stored.version == plan.version, "bob changed the owner's plan"


# --- 4. metering ---------------------------------------------------------------------


def _metered(repo: InMemoryRepository) -> LLMGateway:
    from app.config import Settings

    return LLMGateway(Settings(llm_provider="anthropic", anthropic_api_key=""), record_usage=repo.record_usage)


def test_llm_calls_are_metered_to_the_user_they_ran_for():
    repo = InMemoryRepository()
    gw = _metered(repo)
    result = LLMResult(text="ok", model="claude-haiku-5-5", feature=Feature.chat, cost_usd=0.01)
    gw._meter(result)  # no user set: the owner (self-hosted, CLI)
    with acting_as(BOB):
        gw._meter(result)
        gw._meter(result)
    assert current_user_id() == SINGLE_USER_ID  # restored
    assert len(repo.list_usage(SINGLE_USER_ID)) == 1
    assert len(repo.list_usage(BOB)) == 2


def test_sql_usage_rows_keep_their_user(tmp_path):
    from app.data.repository_sql import SqliteRepository
    from app.models import UsageEvent

    repo = SqliteRepository(str(tmp_path / "u.db"))
    repo.record_usage(UsageEvent(user_id=BOB, feature=Feature.chat, model="m", cost_usd=0.5))
    assert [e.cost_usd for e in repo.list_usage(BOB)] == [0.5]
    assert repo.list_usage(SINGLE_USER_ID) == []


def test_a_request_sets_its_user_for_metering(app_client):
    # Usage is metered per user: bob's spend is bob's, the owner's is the owner's. (/usage
    # itself is the owner's view; a member reads no dollars, see test_cost_guard.)
    from app.container import get_container
    from app.models import UsageEvent

    repo = get_container().repo
    repo.record_usage(UsageEvent(user_id=BOB, feature=Feature.chat, model="m", cost_usd=0.25))
    assert [e.cost_usd for e in repo.list_usage(BOB)] == [0.25]
    assert app_client.get("/usage", headers=OWNER).json()["total_usd"] == 0.0


# --- 5. scheduler --------------------------------------------------------------------


def test_scheduler_runs_each_users_work_on_their_behalf(app_client):
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    _seed_plan(SINGLE_USER_ID)
    _seed_plan(BOB)
    sched = BackgroundScheduler(get_container())
    seen: list[tuple[str, str]] = []
    sched._for_each_user(lambda uid: seen.append((uid, current_user_id())), None)
    assert seen == sorted([(SINGLE_USER_ID, SINGLE_USER_ID), (BOB, BOB)])
    # The real jobs run for both without error (nothing connected, keyless).
    sched._run_daily_pull()
    sched._run_push_top_up()
    sched._run_periodic_synthesis()
    sched._run_check_ins()


@pytest.mark.logged_errors_expected
def test_one_users_failure_does_not_stop_the_others(app_client):
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    _seed_plan(BOB)
    sched = BackgroundScheduler(get_container())
    ran: list[str] = []

    def work(uid: str) -> None:
        if uid == min(SINGLE_USER_ID, BOB):
            raise RuntimeError("boom")
        ran.append(uid)

    sched._for_each_user(work, None)
    assert ran == [max(SINGLE_USER_ID, BOB)]


# --- 6. Garmin -----------------------------------------------------------------------


def test_server_garmin_login_is_the_owners_only(app_client, tmp_path):
    from app.config import Settings
    from app.integrations.garmin.adapter import GarminAdapter
    from app.integrations.garmin.sign_in import SignInError

    adapter = GarminAdapter(
        Settings(garmin_personal_api_key="k", garmin_tokenstore=str(tmp_path / "tok")),
        get_catalog(), repo=InMemoryRepository(),
    )
    assert adapter.is_connected(SINGLE_USER_ID)
    assert not adapter.is_connected(BOB)
    assert not adapter.can_send_workouts(BOB)
    assert adapter.status(BOB).state == "coming_soon"
    with pytest.raises(SignInError):
        adapter.sign_in(BOB, "bob@example.com", "pw")
    with pytest.raises(SignInError):
        adapter.submit_code(BOB, "123456")
    adapter.disconnect(BOB)  # a no-op: the owner stays connected
    assert adapter.is_connected(SINGLE_USER_ID)


def test_unofficial_garmin_switched_off_is_off_for_everyone(app_client, tmp_path):
    """Production before the official Garmin program: GARMIN_UNOFFICIAL_ENABLED=false means
    nobody, the owner included, can sign in, read or push through the server's login."""
    from datetime import date

    from app.config import Settings
    from app.integrations.garmin.adapter import (
        NOT_AVAILABLE_DETAIL,
        GarminAdapter,
        GarminNotAvailable,
    )
    from app.integrations.garmin.sign_in import SignInError

    adapter = GarminAdapter(
        Settings(garmin_personal_api_key="k", garmin_tokenstore=str(tmp_path / "tok"),
                 garmin_push_enabled=True, garmin_unofficial_enabled=False),
        get_catalog(), repo=InMemoryRepository(),
    )
    assert not adapter.is_connected(SINGLE_USER_ID)
    assert not adapter.can_send_workouts(SINGLE_USER_ID)
    assert adapter.status(SINGLE_USER_ID).state == "coming_soon"
    with pytest.raises(SignInError):
        adapter.sign_in(SINGLE_USER_ID, "me@example.com", "pw")
    today = date.today()
    with pytest.raises(GarminNotAvailable):
        adapter.pull_and_store_observations(SINGLE_USER_ID, today, today)
    plan = _seed_plan(SINGLE_USER_ID)
    results = adapter.push_plan(plan)
    assert results and all(r.detail == NOT_AVAILABLE_DETAIL for r in results)


def test_owners_garmin_data_methods_refuse_bob(app_client, tmp_path):
    """The account-less pull and push methods read and write the owner's Garmin; every
    entry point that carries a user refuses anyone else before touching it."""
    from datetime import date

    from app.config import Settings
    from app.integrations.garmin.adapter import (
        NOT_AVAILABLE_DETAIL,
        GarminAdapter,
        GarminNotAvailable,
    )

    adapter = GarminAdapter(
        Settings(garmin_personal_api_key="k", garmin_tokenstore=str(tmp_path / "tok"),
                 garmin_push_enabled=True),
        get_catalog(), repo=InMemoryRepository(),
    )
    today = date.today()
    with pytest.raises(GarminNotAvailable):
        adapter.pull_and_store_observations(BOB, today, today)
    with pytest.raises(GarminNotAvailable):
        adapter.pull_and_store_recovery(BOB, today, today)

    plan = _seed_plan(BOB)
    results = adapter.push_plan(plan)
    assert results and all(r.detail == NOT_AVAILABLE_DETAIL for r in results)
    session = plan.all_sessions()[0]
    assert adapter.push_session(session, plan_id=plan.id, user_id=BOB).detail == NOT_AVAILABLE_DETAIL
    # A preview builds Bob's own payload and sends nothing: still allowed.
    assert adapter.push_session(session, dry_run=True, user_id=BOB).status == "dry_run"


def test_legacy_garmin_routes_refuse_bob(app_client):
    """/recovery, /sync/garmin/ingest, /sync/garmin/pull and a real /sync/garmin push use the
    server's (owner's) Garmin login, so another account gets a 404, never the owner's data."""
    plan = _seed_plan(BOB)
    day = plan.all_sessions()[0].date.isoformat()
    assert app_client.get("/recovery", params={"day": day}, headers=AS_BOB).status_code == 404
    assert app_client.post("/sync/garmin/ingest", headers=AS_BOB).status_code == 404
    r = app_client.post(
        "/sync/garmin/pull", params={"plan_id": plan.id, "start": day, "end": day}, headers=AS_BOB,
    )
    assert r.status_code == 404
    r = app_client.post("/sync/garmin", params={"plan_id": plan.id, "dry_run": False}, headers=AS_BOB)
    assert r.status_code == 404
    # The preview only builds Bob's own workouts.
    r = app_client.post("/sync/garmin", params={"plan_id": plan.id}, headers=AS_BOB)
    assert r.status_code == 200


def test_coach_cannot_send_bobs_workouts_to_the_owners_garmin(app_client, tmp_path):
    from app.coach.tools import ToolContext, execute_tool
    from app.config import Settings
    from app.container import get_container
    from app.integrations.garmin.adapter import GarminAdapter

    plan = _seed_plan(BOB)
    c = get_container()
    adapter = GarminAdapter(
        Settings(garmin_personal_api_key="k", garmin_tokenstore=str(tmp_path / "tok"),
                 garmin_push_enabled=True),
        get_catalog(), repo=c.repo,
    )
    ctx = ToolContext(
        repo=c.repo, catalog=get_catalog(), memory=c.memory, user_id=BOB,
        conversation_id="main", garmin=adapter, plan_provider=lambda: plan,
    )
    out = execute_tool("sync_to_garmin", {"dry_run": False}, ctx)
    assert out["ok"] is False
    out = execute_tool(
        "sync_to_garmin", {"dry_run": False, "session_id": plan.all_sessions()[0].id}, ctx,
    )
    assert out["ok"] is False


def test_integrations_page_offers_bob_no_garmin_sign_in(app_client):
    # Not even listed as "coming soon": the app doesn't promise what isn't built.
    body = app_client.get("/integrations", headers=AS_BOB).json()
    assert all(p["id"] != "garmin" for p in body["providers"])
    r = app_client.post(
        "/integrations/garmin/sign-in", json={"email": "b@example.com", "password": "pw"},
        headers=AS_BOB,
    )
    assert r.status_code >= 400


# --- 7. operator routes --------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/knowledge/curation"),
        ("post", "/knowledge/synthesis/run"),
        ("post", "/knowledge/packs/x/promote"),
        ("get", "/debug/conversations"),
        ("post", "/debug/wipe"),
    ],
)
def test_operator_routes_are_owner_only(app_client, method, path):
    r = app_client.request(method.upper(), path, headers=AS_BOB)
    assert r.status_code == 403
    mine = app_client.request(method.upper(), path, headers=OWNER)
    assert mine.status_code != 403


def test_curation_review_is_owner_only(app_client):
    r = app_client.post(
        "/knowledge/curation/review", json={"item_id": "x", "action": "approve"}, headers=AS_BOB
    )
    assert r.status_code in (403, 422)
    if r.status_code == 422:
        assert app_client.post(
            "/knowledge/curation/review", json={"item_id": "x", "action": "approve"}, headers=OWNER
        ).status_code == 422


# --- onboarding: the welcome and Start over, per account ------------------------------


def test_a_new_account_sees_the_welcome_with_nothing_to_connect_and_can_skip(app_client):
    """Garmin is the owner's only: another account's welcome on the web offers no working connect,
    and "Skip for now" goes straight to the questions. The choice is that account's."""
    integrations = app_client.get("/integrations", headers=AS_BOB).json()["providers"]
    # Garmin is the owner's; the phone health stores only connect in the phone app.
    assert integrations and all(
        p["state"] == "coming_soon" or p["connect_method"] == "phone_app" for p in integrations
    )
    state = app_client.get("/onboarding", headers=AS_BOB).json()
    assert state["welcome"] is True and state["question"]["step"] == "goal"

    r = app_client.post("/onboarding/welcome", json={"choice": "skip"}, headers=AS_BOB)
    assert r.status_code == 200 and r.json()["welcome"] is False
    assert app_client.get("/onboarding", headers=AS_BOB).json()["welcome"] is False
    assert app_client.get("/onboarding", headers=OWNER).json()["welcome"] is True, "per account"


def test_the_owner_with_a_plan_never_sees_the_welcome(app_client):
    _seed_plan(SINGLE_USER_ID)
    state = app_client.get("/onboarding", headers=OWNER).json()
    assert state["welcome"] is False and state["has_plan"] is True


def test_the_tour_shows_once_a_plan_exists_until_finished_per_account(app_client):
    """The first-run tour of the tabs: not before a plan, then once per account (any
    device) until finished or skipped; Start over doesn't bring it back."""
    assert app_client.get("/onboarding", headers=AS_BOB).json()["tour"] is False, "no plan yet"
    _seed_plan(SINGLE_USER_ID)
    _seed_plan(BOB)
    assert app_client.get("/onboarding", headers=AS_BOB).json()["tour"] is True

    r = app_client.post("/onboarding/tour", headers=AS_BOB)
    assert r.status_code == 200 and r.json()["tour"] is False
    assert app_client.get("/onboarding", headers=AS_BOB).json()["tour"] is False
    assert app_client.get("/onboarding", headers=OWNER).json()["tour"] is True, "per account"

    from app.container import get_container

    repo = get_container().repo
    app_client.post("/onboarding/restart", headers=AS_BOB)
    repo.save_plan(generate_plan(repo.get_user_model(BOB), get_catalog(), weeks=2))
    assert app_client.get("/onboarding", headers=AS_BOB).json()["tour"] is False, "seen stays seen"


def test_start_over_leaves_other_accounts_untouched(app_client):
    from app.container import get_container

    repo = get_container().repo
    _seed_plan(SINGLE_USER_ID)
    _seed_plan(BOB)
    post_assistant_message(repo, "Owner's thread.", user_id=SINGLE_USER_ID)

    r = app_client.post("/onboarding/restart", headers=AS_BOB)
    assert r.status_code == 200, r.text
    assert repo.list_plans(BOB) == [] and r.json()["question"]["step"] == "goal"
    assert repo.get_user_model(BOB).goals == []
    # The owner keeps their plan, answers and conversation.
    assert len(repo.list_plans(SINGLE_USER_ID)) == 1
    assert repo.get_user_model(SINGLE_USER_ID).goals == ["build muscle"]
    owner_thread = [m["content"] for m in app_client.get("/chat/messages", headers=OWNER).json()]
    assert owner_thread == ["Owner's thread."]
    bob_thread = [m["content"] for m in app_client.get("/chat/messages", headers=AS_BOB).json()]
    assert bob_thread[-1].startswith("Let's set up your new plan.")


# --- shared coach state ----------------------------------------------------------------


def test_intake_turn_state_is_per_request_not_shared():
    """What one typed intake turn read (approval at the recap, answers filled, usage) lives
    per request: another request running at the same moment, on another worker thread,
    starts clean and can't build a plan on someone else's go-ahead."""
    import threading

    from app.coach import orchestrator as orch

    seen: dict[str, object] = {}
    first_set = threading.Event()
    second_read = threading.Event()

    def first_request() -> None:
        orch._INTAKE_READ.set(orch._IntakeRead(build_now=True, filled=[]))
        first_set.set()
        second_read.wait(5)
        seen["first"] = orch._intake_read().build_now

    def second_request() -> None:
        first_set.wait(5)
        seen["second"] = orch._intake_read().build_now
        second_read.set()

    threads = [threading.Thread(target=first_request), threading.Thread(target=second_request)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert seen == {"first": True, "second": False}


def test_llm_provider_defaults_to_the_european_service(monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert Settings(_env_file=None).llm_provider == "mistral"  # type: ignore[call-arg]


def test_without_garmin_nobody_sees_it_and_the_coach_never_offers_it(tmp_path):
    """Before the official Garmin program (the default), Garmin is nowhere in the app:
    not on the Integrations page, not among the coach's tools, not in its instructions."""
    from app.coach import tools as chat_tools
    from app.config import Settings
    from app.integrations.garmin.adapter import GarminAdapter
    from app.integrations.registry import IntegrationRegistry

    assert Settings.model_fields["garmin_unofficial_enabled"].default is False
    adapter = GarminAdapter(
        Settings(garmin_tokenstore=str(tmp_path / "tok"), garmin_unofficial_enabled=False),
        get_catalog(), repo=InMemoryRepository(),
    )
    reg = IntegrationRegistry()
    reg.register(adapter)
    assert all(s.id != "garmin" for s in reg.statuses(SINGLE_USER_ID))
    names = [t["name"] for t in chat_tools.tool_dicts(can_send=False)]
    assert "sync_to_garmin" not in names
    assert "Garmin" not in " ".join(str(t) for t in chat_tools.tool_dicts(can_send=False))
