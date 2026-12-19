"""A person's own data: download it all, delete the account (DESIGN.md §14; GDPR).

Real principals through the real app (the two-token seam from test_tenancy) and, for
coming back after deleting, the real OIDC provider against a local issuer. Pinned:

1. the export holds the person's plans, chat, workouts, readiness, profile and coach use,
   and nothing of anyone else's;
2. deleting erases all of it, keeps no email or name, and leaves other people untouched;
3. the owner can't delete their account from the app;
4. signing in again after deleting opens an empty account, without a new trial;
5. starting over from the developer menu is the owner's only;
6. a member agrees to the current privacy notice before anything else: until then every
   route but signing in, the consent and their own data answers 403 consent_required;
   they can take that OK back at any time: the app then refuses their routes again and
   the scheduler's daily work (syncs, AI reviews) skips them, and their data stays;
7. with OIDC_ADMIN_TOKEN, deleting removes the sign-in at ZITADEL too (retried daily when
   it can't), and someone back under a new sign-in with the same email continues their
   old (empty) user, so no new trial.
"""

from __future__ import annotations

import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.coach.feed import post_assistant_message
from app.coach.planner import generate_plan
from app.data.exercise_db import get_catalog
from app.models import (
    SINGLE_USER_ID,
    Account,
    ExperienceLevel,
    Feature,
    Membership,
    Observation,
    ObservationKind,
    Tier,
    UsageEvent,
    UserModel,
)
from app.models.readiness import ReadinessEntry
from tests.test_auth_oidc import Issuer, signed_in_client
from tests.test_tenancy import AS_BOB, BOB, OWNER, two_user_client


@pytest.fixture
def app_client() -> Iterator[TestClient]:
    yield from two_user_client()


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def signed_in_app(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer)


def _seed(repo, user_id: str, tag: str) -> str:
    user = UserModel(
        user_id=user_id, goals=["build muscle"], experience_level=ExperienceLevel.intermediate,
        days_per_week=3, session_minutes=45, equipment=["barbell", "dumbbell"],
        constraints_asked=True,
    )
    repo.save_user_model(user)
    plan = generate_plan(user, get_catalog(), weeks=2)
    repo.save_plan(plan)
    post_assistant_message(repo, f"hello {tag}", user_id=user_id)
    repo.add_observation(Observation(
        user_id=user_id, kind=ObservationKind.activity, source="manual",
        external_id=f"w-{tag}", timestamp=clock.now(), day=clock.today(), payload={"t": tag},
    ))
    repo.save_readiness(ReadinessEntry(user_id=user_id, day=clock.today().isoformat()))
    repo.record_usage(UsageEvent(user_id=user_id, feature=Feature.chat, model="m", cost_usd=0.1))
    return plan.id


def test_the_export_holds_everything_and_only_mine(app_client):
    from app.container import get_container

    repo = get_container().repo
    repo.save_account(Account(subject="iss|bob", user_id=BOB, email="bob@example.com"))
    bob_plan = _seed(repo, BOB, "bob")
    _seed(repo, SINGLE_USER_ID, "owner")
    res = app_client.get("/me/export", headers=AS_BOB)
    assert res.status_code == 200
    assert "attachment" in res.headers["content-disposition"]
    data = res.json()
    assert data["account"]["email"] == "bob@example.com"
    assert [p["id"] for p in data["plans"]] == [bob_plan]
    assert [m["content"] for m in data["chat"]["messages"]] == ["hello bob"]
    assert [o["external_id"] for o in data["workouts_and_health"]] == ["w-bob"]
    assert len(data["readiness"]) == 1 and len(data["coach_use"]) == 1
    assert data["profile"]["goals"] == ["build muscle"]
    assert "owner" not in res.text.replace("owner_", "")


def test_deleting_erases_my_data_and_keeps_others(app_client):
    from app.container import get_container

    repo = get_container().repo
    repo.save_account(Account(subject="iss|bob", user_id=BOB, email="bob@example.com",
                              display_name="Bob"))
    _seed(repo, BOB, "bob")
    owner_plan = _seed(repo, SINGLE_USER_ID, "owner")
    assert app_client.delete("/me", headers=AS_BOB).json()["status"] == "deleted"
    data = app_client.get("/me/export", headers=AS_BOB).json()
    assert data["plans"] == [] and data["chat"]["messages"] == []
    assert data["workouts_and_health"] == [] and data["readiness"] == []
    assert data["account"]["email"] is None and data["account"]["name"] is None
    acct = repo.get_account("iss|bob")
    assert acct is not None and acct.deleted_at is not None
    # Gone from the owner's member list too; the owner's own data is untouched.
    assert app_client.get("/admin/members", headers=OWNER).json() == []
    assert [p["id"] for p in app_client.get("/plans", headers=OWNER).json()] == [owner_plan]


def test_the_only_admin_cant_delete_their_account_until_someone_else_runs_the_server(
        app_client):
    res = app_client.delete("/me", headers=OWNER)
    assert res.status_code == 400 and res.json()["detail"]["reason"] == "last_admin"


def test_starting_over_from_the_developer_menu_is_owner_only(app_client):
    assert app_client.post("/debug/wipe", headers=AS_BOB).status_code == 403


def test_coming_back_after_deleting_is_an_empty_account_without_a_new_trial(
    signed_in_app, issuer,
):
    from app.coach import allowance
    from app.container import get_container

    carol = {"Authorization": f"Bearer {issuer.token('carol')}"}
    assert signed_in_app.get("/auth/me", headers=carol).json()["owner"] is False
    version = signed_in_app.get("/me/consent", headers=carol).json()["version"]
    signed_in_app.post("/me/consent", json={"version": version, "adult": True}, headers=carol)
    repo = get_container().repo
    (acct,) = repo.list_accounts()
    assert acct.email == "alice@example.com"  # from the issuer's userinfo
    repo.save_membership(Membership(user_id=acct.user_id, tier=Tier.free))
    assert signed_in_app.delete("/me", headers=carol).status_code == 200
    (gone,) = repo.list_accounts()
    assert gone.deleted_at is not None and gone.email is None

    # The token from before the delete (another device, a request in flight) doesn't
    # bring the account back: only signing in again does.
    assert signed_in_app.get("/me/consent", headers=carol).status_code == 401
    assert repo.list_accounts()[0].deleted_at is not None
    # Nor does a token refreshed after the delete: a session still open on another
    # device would silently bring it back. Only a real sign-in does.
    later = int(time.time()) + 2
    refreshed = {"Authorization": f"Bearer {issuer.token('carol', iat_in=2, auth_time=later - 60)}"}
    assert signed_in_app.get("/me/consent", headers=refreshed).status_code == 401
    assert signed_in_app.get("/me/consent", headers={
        "Authorization": f"Bearer {issuer.token('carol', iat_in=2)}"}).status_code == 401
    carol = {"Authorization": f"Bearer {issuer.token('carol', iat_in=2, auth_time=later)}"}
    # Coming back: asked to agree again before anything else, then an empty account.
    assert signed_in_app.get("/me/consent", headers=carol).json()["required"] is True
    refused = signed_in_app.get("/plans", headers=carol)
    assert refused.status_code == 403 and refused.json()["detail"]["reason"] == "consent_required"
    signed_in_app.post("/me/consent", json={"version": version, "adult": True}, headers=carol)
    assert signed_in_app.get("/plans", headers=carol).json() == []
    (back,) = repo.list_accounts()
    assert back.user_id == acct.user_id and back.deleted_at is None
    assert back.email == "alice@example.com"
    status = allowance.status(repo, acct.user_id, get_container().settings)
    assert status.tier is Tier.free  # no new trial


def test_a_member_agrees_before_anything_else(signed_in_app, issuer):
    dana = {"Authorization": f"Bearer {issuer.token('dana')}"}
    owner = {"Authorization": f"Bearer {issuer.token('owner-sub-1')}"}
    status = signed_in_app.get("/me/consent", headers=dana).json()
    assert status["required"] is True and status["accepted_at"] is None
    for path in ("/plans", "/chat/messages", "/integrations", "/onboarding"):
        res = signed_in_app.get(path, headers=dana)
        assert res.status_code == 403 and res.json()["detail"]["reason"] == "consent_required", path
    # Open before agreeing: who am I, my own data.
    assert signed_in_app.get("/auth/me", headers=dana).status_code == 200
    assert signed_in_app.get("/me/export", headers=dana).status_code == 200
    # An outdated notice is refused; the current one opens the app.
    assert signed_in_app.post("/me/consent", json={"version": "2020-01-01"}, headers=dana).status_code == 409
    ok = signed_in_app.post("/me/consent", json={"version": status["version"], "adult": True}, headers=dana).json()
    assert ok["required"] is False and ok["accepted_at"]
    assert signed_in_app.get("/plans", headers=dana).status_code == 200
    # The owner runs the server: never asked.
    assert signed_in_app.get("/me/consent", headers=owner).json()["required"] is False
    assert signed_in_app.get("/plans", headers=owner).status_code == 200


def test_after_a_notice_change_the_app_knows_which_version_they_agreed_to(
        signed_in_app, issuer):
    """So the app can show only what changed since (Consent.tsx NOTICE_CHANGES)."""
    from app.container import get_container
    from app.models import Consent

    fay = {"Authorization": f"Bearer {issuer.token('fay')}"}
    signed_in_app.get("/auth/me", headers=fay)
    repo = get_container().repo
    (fay_id,) = [a.user_id for a in repo.list_accounts() if a.subject.endswith("|fay")]
    repo.save_consent(Consent(user_id=fay_id, version="2026-12-09.1"))
    status = signed_in_app.get("/me/consent", headers=fay).json()
    assert status["required"] is True and status["agreed_version"] == "2026-12-09.1"
    signed_in_app.post("/me/consent", json={"version": status["version"], "adult": True},
                       headers=fay)
    assert signed_in_app.get("/me/consent", headers=fay).json()["agreed_version"] is None
    # Took their OK back: asked like someone new, with the whole notice.
    signed_in_app.delete("/me/consent", headers=fay)
    assert signed_in_app.get("/me/consent", headers=fay).json()["agreed_version"] is None


def test_a_member_can_take_their_ok_back(signed_in_app, issuer):
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    erin = {"Authorization": f"Bearer {issuer.token('erin')}"}
    owner = {"Authorization": f"Bearer {issuer.token('owner-sub-1')}"}
    version = signed_in_app.get("/me/consent", headers=erin).json()["version"]
    signed_in_app.post("/me/consent", json={"version": version, "adult": True}, headers=erin)
    repo = get_container().repo
    (erin_id,) = [a.user_id for a in repo.list_accounts() if a.subject.endswith("|erin")]
    sched = BackgroundScheduler(get_container())
    ran: list[str] = []
    sched._for_each_user(ran.append, erin_id)
    assert ran == [erin_id]

    out = signed_in_app.delete("/me/consent", headers=erin)
    assert out.status_code == 200 and out.json()["required"] is True
    res = signed_in_app.get("/plans", headers=erin)
    assert res.status_code == 403 and res.json()["detail"]["reason"] == "consent_required"
    # Nothing runs for her in the background any more, whoever asks for it.
    ran.clear()
    sched._for_each_user(ran.append, erin_id)
    sched._for_each_user(ran.append, None)
    assert erin_id not in ran
    # Her data stays (she can still download it) and agreeing again opens the app.
    assert signed_in_app.get("/me/export", headers=erin).status_code == 200
    assert repo.get_consent(erin_id) is not None
    signed_in_app.post("/me/consent", json={"version": version, "adult": True}, headers=erin)
    assert signed_in_app.get("/plans", headers=erin).status_code == 200
    # The admin who runs the server can take theirs back too, like anyone.
    assert signed_in_app.delete("/me/consent", headers=owner).status_code == 200
    assert signed_in_app.get("/plans", headers=owner).json()["detail"]["reason"] == "consent_required"


@pytest.fixture
def deleting_app(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token)


def _member(client, issuer, sub: str) -> dict[str, str]:
    h = {"Authorization": f"Bearer {issuer.token(sub)}"}
    version = client.get("/me/consent", headers=h).json()["version"]
    client.post("/me/consent", json={"version": version, "adult": True}, headers=h)
    return h


def test_deleting_removes_the_sign_in_at_zitadel(deleting_app, issuer):
    from app.container import get_container

    erin = _member(deleting_app, issuer, "erin")
    assert deleting_app.delete("/me", headers=erin).json() == {
        "status": "deleted", "sign_in_deleted": True,
    }
    assert issuer.deleted == ["erin"]
    (acct,) = get_container().repo.list_accounts()
    assert acct.identity_deleted and acct.email is None and acct.display_name is None
    assert acct.email_fingerprint and "alice" not in acct.email_fingerprint


def test_a_sign_in_zitadel_couldnt_delete_is_retried(deleting_app, issuer):
    from app.coach import my_data
    from app.container import get_container

    issuer.failing.add("fred")
    fred = _member(deleting_app, issuer, "fred")
    assert deleting_app.delete("/me", headers=fred).json()["sign_in_deleted"] is False
    c = get_container()
    assert my_data.retry_identity_deletions(c) == 1  # still down
    issuer.failing.clear()
    assert my_data.retry_identity_deletions(c) == 0
    assert issuer.deleted == ["fred"]
    assert my_data.retry_identity_deletions(c) == 0  # nothing more to do, no new call
    assert issuer.deleted == ["fred"]


def test_without_the_token_only_our_data_goes(signed_in_app, issuer):
    gina = _member(signed_in_app, issuer, "gina")
    assert signed_in_app.delete("/me", headers=gina).json()["sign_in_deleted"] is False
    assert issuer.deleted == []


def test_back_with_the_same_email_continues_the_old_user_without_a_trial(deleting_app, issuer):
    from app.coach import allowance
    from app.container import get_container

    repo = get_container().repo
    hana = _member(deleting_app, issuer, "hana")
    (acct,) = repo.list_accounts()
    repo.save_membership(Membership(user_id=acct.user_id, tier=Tier.free))
    deleting_app.delete("/me", headers=hana)
    # A new invite at ZITADEL = a new sub, but the same email (the issuer's userinfo).
    again = {"Authorization": f"Bearer {issuer.token('hana-2')}"}
    assert deleting_app.get("/me/consent", headers=again).json()["required"] is True
    _member(deleting_app, issuer, "hana-2")
    assert deleting_app.get("/plans", headers=again).json() == []
    back = next(a for a in repo.list_accounts() if a.deleted_at is None)
    assert back.user_id == acct.user_id and back.email == "alice@example.com"
    assert allowance.status(repo, acct.user_id, get_container().settings).tier is Tier.free
    assert deleting_app.get("/me/export", headers=again).json()["account"]["email"] == "alice@example.com"
    # The old record no longer matches anyone.
    old = next(a for a in repo.list_accounts() if a.deleted_at is not None)
    assert old.email_fingerprint is None


def test_the_export_holds_every_conversation_and_the_sync_state(app_client):
    """Not only the main chat: any other conversation the person started, and where
    each sync stands (export gaps)."""
    from app.container import get_container
    from app.models import ChatMessage, ChatRole
    from app.tenancy import conversation_key

    repo = get_container().repo
    _seed(repo, BOB, "bob")
    repo.append_message(ChatMessage(
        conversation_id=conversation_key(BOB, "side"), role=ChatRole.user, content="side chat"))
    repo.append_message(ChatMessage(
        conversation_id="owner-side", role=ChatRole.user, content="owner only"))
    repo.advance_sync_cursor(BOB, "garmin", "activities", "2026-11-26")
    data = app_client.get("/me/export", headers=AS_BOB).json()
    assert [m["content"] for m in data["chat"]["messages"]] == ["hello bob"]
    assert [(c["id"], [m["content"] for m in c["messages"]])
            for c in data["other_conversations"]] == [("side", ["side chat"])]
    assert [(s["source"], s["cursor_value"]) for s in data["sync_state"]] == [
        ("garmin", "2026-11-26")]
    assert "owner only" not in app_client.get("/me/export", headers=AS_BOB).text


def test_an_unverified_email_never_continues_someone_elses_account(deleting_app, issuer):
    """Relinking by email needs the provider to say the email is verified: otherwise
    anyone holding an identity with that address would inherit the old user."""
    from app.container import get_container

    repo = get_container().repo
    ivy = _member(deleting_app, issuer, "ivy")
    (old,) = repo.list_accounts()
    deleting_app.delete("/me", headers=ivy)
    issuer.email_verified = False
    # No account at all without a verified email.
    mallory = {"Authorization": f"Bearer {issuer.token('mallory')}"}
    for path in ("/auth/me", "/me/consent", "/plans"):
        res = deleting_app.get(path, headers=mallory)
        assert res.status_code == 403 and res.json()["detail"]["reason"] == "email_unverified"
    assert [a.user_id for a in repo.list_accounts()] == [old.user_id]
    # The old record still waits for the real person (verified email).
    assert next(a for a in repo.list_accounts() if a.deleted_at).email_fingerprint


def test_no_relink_while_the_old_sign_in_still_exists(signed_in_app, issuer):
    """Without OIDC_ADMIN_TOKEN the old sign-in stays at the provider: a second
    identity with the same email must not share that user."""
    from app.container import get_container

    repo = get_container().repo
    jo = _member(signed_in_app, issuer, "jo")
    (old,) = repo.list_accounts()
    signed_in_app.delete("/me", headers=jo)
    _member(signed_in_app, issuer, "jo-2")
    new = next(a for a in repo.list_accounts() if a.deleted_at is None)
    assert new.user_id != old.user_id


def test_the_email_fingerprint_is_keyed(issuer):
    """With ACCOUNT_HASH_KEY the stored fingerprint isn't the bare sha256 anyone can
    compute from a guessed address; fingerprints from before the key still match."""
    from app.auth_oidc import email_fingerprint

    keyed = email_fingerprint("alice@example.com", "server-secret")
    assert keyed != email_fingerprint("alice@example.com")
    assert keyed == email_fingerprint(" Alice@Example.com ", "server-secret")
    for client in signed_in_client(issuer, admin_token=issuer.admin_token,
                                   extra_env={"ACCOUNT_HASH_KEY": "server-secret"}):
        from app.container import get_container

        repo = get_container().repo
        kim = _member(client, issuer, "kim")
        client.delete("/me", headers=kim)
        (acct,) = repo.list_accounts()
        assert acct.email_fingerprint == keyed
        # A record from before the key (bare hash) is still found.
        acct.email_fingerprint = email_fingerprint("alice@example.com")
        repo.save_account(acct)
        _member(client, issuer, "kim-2")
        back = next(a for a in repo.list_accounts() if a.deleted_at is None)
        assert back.user_id == acct.user_id
