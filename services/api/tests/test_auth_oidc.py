"""Account sign-in through the auth seam (DESIGN.md §14).

A real local OpenID Connect issuer (discovery + JWKS over HTTP on 127.0.0.1) signs real
JWTs with a real RSA key; `OidcAuthProvider` verifies them exactly as it would ZITADEL's.
Pinned:
1. a valid token signs in: the owner's identity is the existing data, anyone else gets
   their own user, stable across sign-ins;
2. a token from another issuer, for another client, expired, or signed with another key is
   refused (401), and so is no token;
3. APP_TOKEN still authenticates as the owner;
4. through the real app: /auth/config tells the web app how to sign in, and two signed-in
   people see only their own plans.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth_oidc import OidcAuthProvider
from app.config import Settings
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID, Consent, JoinConfig, JoinMode

CLIENT_ID = "401438724702935684"
NATIVE_CLIENT_ID = "native-client-9"  # the store app's own client (private-scheme redirect)
OWNER_SUB = "owner-sub-1"
KID = "test-key"


def _new_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


SIGNING_KEY = _new_key()
OTHER_KEY = _new_key()


class Issuer:
    """A minimal OIDC issuer: discovery document + JWKS, served over real HTTP."""

    def __init__(self) -> None:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(SIGNING_KEY.public_key()))
        jwk.update({"kid": KID, "use": "sig", "alg": "RS256"})
        issuer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                issuer.hits.append(self.path)
                if self.path == "/.well-known/openid-configuration":
                    body = {"issuer": issuer.url, "jwks_uri": f"{issuer.url}/oauth/v2/keys",
                            "userinfo_endpoint": f"{issuer.url}/oidc/v1/userinfo"}
                elif self.path == "/oauth/v2/keys":
                    body = {"keys": [jwk]}
                elif self.path.startswith("/v2/users/"):
                    # ZITADEL user service v2: GET /v2/users/{id}, 404 once deleted.
                    user = self.path.removeprefix("/v2/users/")
                    ok = self.headers.get("Authorization") == f"Bearer {issuer.admin_token}"
                    if not ok or user in issuer.deleted or user in issuer.failing:
                        self.send_response(
                            401 if not ok else 503 if user in issuer.failing else 404)
                        self.end_headers()
                        return
                    body = {"user": {"userId": user}}
                elif self.path == "/oidc/v1/userinfo" and self.headers.get("Authorization"):
                    body = {"email": issuer.email, "name": "Alice A.",
                            "email_verified": issuer.email_verified}
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self._send(body)

            def do_DELETE(self):
                # ZITADEL user service v2: DELETE /v2/users/{id} with the service user's token.
                user = self.path.removeprefix("/v2/users/")
                if not self.path.startswith("/v2/users/"):
                    code = 404
                elif self.headers.get("Authorization") != f"Bearer {issuer.admin_token}":
                    code = 401
                elif user in issuer.failing:
                    code = 503
                elif user in issuer.deleted:
                    code = 404
                else:
                    issuer.deleted.append(user)
                    self._send({"details": {}})
                    return
                self.send_response(code)
                self.end_headers()

            def _send(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.admin_token = "admin-pat"
        self.hits: list[str] = []  # every GET path, in order
        self.email = "alice@example.com"  # what userinfo says the email is
        self.email_verified = True  # what userinfo says about the email
        self.deleted: list[str] = []  # users deleted through the user service
        self.failing: set[str] = set()  # users whose delete answers 503
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def token(self, sub: str, *, key=SIGNING_KEY, iss: str | None = None, aud=None,
              exp_in: int = 600, iat_in: int = 0, kid: str = KID, typ: str | None = None,
              **extra) -> str:
        """An access token; `iat_in` shifts its issue time (seconds from now), `extra`
        adds claims (an ID token's `at_hash`, say)."""
        now = int(time.time())
        claims = {
            "iss": iss or self.url, "sub": sub, "aud": aud or ["project-1", CLIENT_ID],
            "iat": now + iat_in, "exp": now + exp_in, **extra,
        }
        headers = {"kid": kid, **({"typ": typ} if typ else {})}
        return jwt.encode(claims, key, algorithm="RS256", headers=headers)

    def close(self) -> None:
        self.server.shutdown()


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


def _provider(
    issuer: Issuer, repo=None, app_token: str = "", native_client_id: str = "",
    ops_token: str = "", hash_key: str = "",
) -> OidcAuthProvider:
    settings = Settings(
        oidc_issuer=issuer.url + "/", oidc_client_id=CLIENT_ID, oidc_owner_subject=OWNER_SUB,
        app_token=app_token, oidc_native_client_id=native_client_id, ops_token=ops_token,
        account_hash_key=hash_key,
    )
    return OidcAuthProvider(settings, repo or InMemoryRepository())


def _verify(p: OidcAuthProvider, token: str | None) -> str:
    return p.verify(None, None if token is None else f"Bearer {token}")  # type: ignore[arg-type]


# --- 1. signing in -------------------------------------------------------------------


def test_owner_identity_signs_in_to_the_existing_data(issuer):
    assert _verify(_provider(issuer), issuer.token(OWNER_SUB)) == SINGLE_USER_ID


def test_anyone_else_gets_their_own_stable_user(issuer):
    repo = InMemoryRepository()
    p = _provider(issuer, repo)
    alice = _verify(p, issuer.token("alice"))
    bob = _verify(p, issuer.token("bob"))
    assert len({alice, bob, SINGLE_USER_ID}) == 3
    assert _verify(p, issuer.token("alice")) == alice
    # A restart (new provider, same store) keeps the mapping.
    assert _verify(_provider(issuer, repo), issuer.token("bob")) == bob


def test_accounts_survive_in_sql(issuer, tmp_path):
    from app.data.repository_sql import SqliteRepository

    db = str(tmp_path / "a.db")
    first = _verify(_provider(issuer, SqliteRepository(db)), issuer.token("carol"))
    again = _verify(_provider(issuer, SqliteRepository(db)), issuer.token("carol"))
    assert first == again != SINGLE_USER_ID


def test_a_new_account_keeps_its_email_and_name_for_the_owner(issuer):
    repo = InMemoryRepository()
    p = _provider(issuer, repo)
    user = _verify(p, issuer.token("alice"))
    acct = next(a for a in repo.list_accounts() if a.user_id == user)
    assert (acct.email, acct.display_name) == ("alice@example.com", "Alice A.")


# --- 2. refusals ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "make",
    [
        lambda i: i.token("bob", iss="https://evil.example"),
        lambda i: i.token("bob", aud=["someone-else"]),
        lambda i: i.token("bob", exp_in=-3600),
        lambda i: i.token("bob", key=OTHER_KEY),
        lambda i: "not-a-jwt",
        lambda i: None,
    ],
    ids=["other-issuer", "other-client", "expired", "wrong-key", "garbage", "missing"],
)
def test_bad_tokens_are_refused(issuer, make):
    with pytest.raises(HTTPException) as exc:
        _verify(_provider(issuer), make(issuer))
    assert exc.value.status_code == 401


def test_the_store_app_signs_in_with_its_own_client(issuer):
    # The phone app's tokens are issued to its native client: same person, same data.
    phone = issuer.token(OWNER_SUB, aud=["project-1", NATIVE_CLIENT_ID])
    assert _verify(_provider(issuer, native_client_id=NATIVE_CLIENT_ID), phone) == SINGLE_USER_ID
    # Web tokens keep working next to it, and without the setting the phone client is refused.
    web = issuer.token(OWNER_SUB)
    assert _verify(_provider(issuer, native_client_id=NATIVE_CLIENT_ID), web) == SINGLE_USER_ID
    with pytest.raises(HTTPException):
        _verify(_provider(issuer), phone)


OPS = "o" * 40  # a 40-character operator token


def test_app_token_is_ignored_and_only_the_ops_token_means_the_owner(issuer):
    """With sign-in on, the shared APP_TOKEN is no credential at all (it bypassed the
    provider's sign-in and never expired); OPS_TOKEN is the one static owner token."""
    p = _provider(issuer, app_token="shared-app-token")
    with pytest.raises(HTTPException) as exc:
        _verify(p, "shared-app-token")
    assert exc.value.status_code == 401
    p = _provider(issuer, ops_token=OPS)
    assert _verify(p, OPS) == SINGLE_USER_ID
    for wrong in (OPS + "x", OPS[:-1], "ops-tökén-ü"):
        with pytest.raises(HTTPException) as exc:
            _verify(p, wrong)
        assert exc.value.status_code == 401  # never a 500, non-ASCII included


def test_an_id_token_is_not_an_access_token(issuer):
    p = _provider(issuer)
    for extra in ({"at_hash": "abc"}, {"c_hash": "abc"}, {"s_hash": "abc"}, {"nonce": "n-1"},
                  {"typ": "id+jwt"}, {"typ": "logout+jwt"}):
        with pytest.raises(HTTPException) as exc:
            _verify(p, issuer.token("bob", **extra))
        assert exc.value.status_code == 401
    assert _verify(p, issuer.token(OWNER_SUB)) == SINGLE_USER_ID
    for typ in ("JWT", "at+jwt", "application/at+jwt"):
        assert _verify(p, issuer.token(OWNER_SUB, typ=typ)) == SINGLE_USER_ID


def test_unknown_key_ids_dont_make_the_server_refetch_keys_each_time(issuer):
    """Random key ids on valid-looking tokens used to refetch the key set per request
    on the event loop: now at most once a minute."""
    p = _provider(issuer)
    assert _verify(p, issuer.token(OWNER_SUB)) == SINGLE_USER_ID
    fetched = issuer.hits.count("/oauth/v2/keys")
    for i in range(20):
        with pytest.raises(HTTPException) as exc:
            _verify(p, issuer.token("bob", kid=f"random-{i}"))
        assert exc.value.status_code == 401
    assert issuer.hits.count("/oauth/v2/keys") == fetched
    # Known keys keep working all along.
    assert _verify(p, issuer.token(OWNER_SUB)) == SINGLE_USER_ID


def test_a_down_provider_is_asked_at_most_once_a_minute():
    """Discovery and the key set both fail fast and aren't retried per request."""
    import socket

    with socket.socket() as sock:  # a port nothing listens on
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    settings = Settings(oidc_issuer=url, oidc_client_id=CLIENT_ID, oidc_owner_subject=OWNER_SUB)
    p = OidcAuthProvider(settings, InMemoryRepository())
    token = jwt.encode({"sub": "x", "iss": url, "aud": CLIENT_ID, "exp": int(time.time()) + 60},
                       SIGNING_KEY, algorithm="RS256", headers={"kid": KID})
    started = time.monotonic()
    for _ in range(5):
        with pytest.raises(HTTPException):
            p.verify(None, f"Bearer {token}")  # type: ignore[arg-type]
    assert p._discovery_failed_at and p._keys_fetched_at
    assert time.monotonic() - started < 5


# --- 4. through the app --------------------------------------------------------------


@pytest.fixture
def signed_in_app(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer)


def signed_in_client(
    issuer: Issuer, admin_token: str = "", extra_env: dict[str, str] | None = None,
    join: JoinMode = JoinMode.anyone,
) -> Iterator[TestClient]:
    """The real app with account sign-in against `issuer` (also used by test_my_data).
    `admin_token` = OIDC_ADMIN_TOKEN (account deletes remove the sign-in too). `join`: the
    owner's join mode (default: anyone gets in, no daily cap to speak of)."""
    env = {
        "OIDC_ADMIN_TOKEN": admin_token,
        "OIDC_APPLE_IDP_ID": "", "OIDC_GOOGLE_IDP_ID": "",
        "DATABASE_URL": "memory://", "APP_TOKEN": "", "LLM_PROVIDER": "anthropic",
        "ANTHROPIC_API_KEY": "", "GOOGLE_API_KEY": "", "MISTRAL_API_KEY": "",
        "OPS_TOKEN": "", "ACCOUNT_HASH_KEY": "", "APP_ENV": "dev", "AUTH_MODE": "",
        "OIDC_ISSUER": issuer.url, "OIDC_CLIENT_ID": CLIENT_ID, "OIDC_OWNER_SUBJECT": OWNER_SUB,
        "OIDC_NATIVE_CLIENT_ID": NATIVE_CLIENT_ID,
        **(extra_env or {}),
    }
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from app.main import create_app

    client = TestClient(create_app())
    get_container().repo.save_join_config(JoinConfig(mode=join, daily_new_members=1000))
    # The person who set the server up has read the privacy notice like anyone else
    # (test_same_rules_for_everyone covers being asked).
    from app.coach import consent

    get_container().repo.save_consent(Consent(user_id=SINGLE_USER_ID,
                                              version=consent.CURRENT_VERSION))
    yield client
    auth_mod._auth_provider = None
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    get_settings.cache_clear()
    get_container.cache_clear()


def test_auth_config_tells_the_web_app_how_to_sign_in(signed_in_app, issuer):
    body = signed_in_app.get("/auth/config").json()
    assert body == {
        "mode": "oidc", "issuer": issuer.url, "client_id": CLIENT_ID,
        "native_client_id": NATIVE_CLIENT_ID, "sign_in_options": [], "new_member": False, "emails": False,
        "new_look": False,
    }


def test_auth_config_offers_one_tap_apple_and_google(issuer):
    """With the providers' ids set, the sign-in screen gets a button for each, Apple first;
    a provider without an id gets no button."""
    env = {"OIDC_GOOGLE_IDP_ID": "google-idp-1", "OIDC_APPLE_IDP_ID": " apple-idp-2 "}
    for client in signed_in_client(issuer, extra_env=env):
        assert client.get("/auth/config").json()["sign_in_options"] == [
            {"kind": "apple", "idp_id": "apple-idp-2"},
            {"kind": "google", "idp_id": "google-idp-1"},
        ]
    for client in signed_in_client(issuer, extra_env={"OIDC_GOOGLE_IDP_ID": "google-idp-1"}):
        assert client.get("/auth/config").json()["sign_in_options"] == [
            {"kind": "google", "idp_id": "google-idp-1"},
        ]


def test_auth_config_without_sign_in():
    from app.routers.auth import AuthConfigOut

    assert AuthConfigOut(mode="token").issuer == ""


def test_signed_in_people_see_only_their_own_plans(signed_in_app, issuer):
    from app.coach.planner import generate_plan
    from app.container import get_container
    from app.data.exercise_db import get_catalog
    from app.models import ExperienceLevel, UserModel

    owner = {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}
    bob = {"Authorization": f"Bearer {issuer.token('bob')}"}
    assert signed_in_app.get("/plans").status_code == 401
    assert signed_in_app.get("/auth/me", headers=owner).json() == {"signed_in": True, "admin": True, "owner": True}
    assert signed_in_app.get("/auth/me", headers=bob).json() == {"signed_in": True, "admin": False, "owner": False}
    # A new member agrees to the privacy notice before anything else (test_my_data).
    version = signed_in_app.get("/me/consent", headers=bob).json()["version"]
    assert signed_in_app.post("/me/consent", json={"version": version, "adult": True}, headers=bob).status_code == 200

    user = UserModel(
        user_id=SINGLE_USER_ID, goals=["build muscle"],
        experience_level=ExperienceLevel.intermediate, days_per_week=3, session_minutes=45,
        equipment=["barbell", "dumbbell"], constraints_asked=True,
    )
    plan = generate_plan(user, get_catalog(), weeks=2)
    get_container().repo.save_plan(plan)
    assert [p["id"] for p in signed_in_app.get("/plans", headers=owner).json()] == [plan.id]
    assert signed_in_app.get("/plans", headers=bob).json() == []
    assert signed_in_app.get(f"/plans/{plan.id}", headers=bob).status_code in (403, 404)


# --- 5. revocation, blocking, first sign-in -------------------------------------------


def _agree(client: TestClient, headers: dict[str, str]) -> None:
    version = client.get("/me/consent", headers=headers).json()["version"]
    client.post("/me/consent", json={"version": version, "adult": True}, headers=headers)


def test_the_owner_can_block_a_member_at_once(signed_in_app, issuer):
    from app.container import get_container

    owner = {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}
    zoe = {"Authorization": f"Bearer {issuer.token('zoe')}"}
    _agree(signed_in_app, zoe)
    assert signed_in_app.get("/plans", headers=zoe).status_code == 200
    (acct,) = get_container().repo.list_accounts()
    # Members can't block anyone; the owner can't be blocked.
    assert signed_in_app.put(f"/admin/members/{acct.user_id}/access", json={"blocked": True},
                             headers=zoe).status_code == 403
    assert signed_in_app.put(f"/admin/members/{SINGLE_USER_ID}/access", json={"blocked": True},
                             headers=owner).status_code == 400
    out = signed_in_app.put(f"/admin/members/{acct.user_id}/access", json={"blocked": True},
                            headers=owner)
    assert out.status_code == 200 and out.json()["blocked"] is True
    # Her still-valid token stops working right away, a new one too.
    for h in (zoe, {"Authorization": f"Bearer {issuer.token('zoe', iat_in=1)}"}):
        res = signed_in_app.get("/plans", headers=h)
        assert res.status_code == 403 and res.json()["detail"]["reason"] == "account_blocked"
    assert signed_in_app.put(f"/admin/members/{acct.user_id}/access", json={"blocked": False},
                             headers=owner).json()["blocked"] is False
    assert signed_in_app.get("/plans", headers=zoe).status_code == 200


def test_after_a_provider_move_the_email_is_the_one_signed_in_with(signed_in_app, issuer):
    """The server moved to another sign-in provider: the set-up person has a row from the
    old one, with another address. Settings, Admin, the download and their emails all use
    the address they sign in with now."""
    from datetime import timedelta

    from app.coach.join_mail import _email_of
    from app.container import get_container
    from app.models import Account, utcnow

    repo = get_container().repo
    before = utcnow() - timedelta(days=30)
    repo.add_account(Account(
        subject="https://old-provider.example|1", user_id=SINGLE_USER_ID,
        email="old@example.com", display_name="Old Name", created_at=before, last_seen_at=before))
    issuer.email = "new@example.com"
    me = {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}
    _agree(signed_in_app, me)

    assert signed_in_app.get("/me/settings", headers=me).json()["email"] == "new@example.com"
    assert signed_in_app.get("/me/export", headers=me).json()["account"]["email"] == "new@example.com"
    (member,) = signed_in_app.get("/admin/members", headers=me).json()
    assert (member["email"], member["display_name"]) == ("new@example.com", "Alice A.")
    assert _email_of(repo, SINGLE_USER_ID) == "new@example.com"


def test_parallel_first_requests_make_one_user(issuer, tmp_path):
    """The app fires several calls right after sign-in: they must agree on one user
    (else rows written under the losing id are orphaned)."""
    from concurrent.futures import ThreadPoolExecutor

    from app.data.repository_sql import SqliteRepository

    for repo in (InMemoryRepository(), SqliteRepository(str(tmp_path / "race.db"))):
        p = _provider(issuer, repo)
        token = issuer.token("newbie")
        with ThreadPoolExecutor(max_workers=8) as pool:
            users = set(pool.map(_verify, [p] * 16, [token] * 16))
        assert len(users) == 1
        assert [a.user_id for a in repo.list_accounts()] == list(users)
        # Two servers on one store: the stored row wins over a fresh insert.
        from app.models import Account

        assert repo.add_account(Account(subject=repo.list_accounts()[0].subject,
                                        user_id="other")).user_id in users


def test_an_admin_can_delete_a_member(signed_in_app, issuer):
    """Admin -> Members -> Delete account: the same full delete as Settings, never the
    admin's own account."""
    from app.container import get_container

    owner = {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}
    zoe = {"Authorization": f"Bearer {issuer.token('zoe')}"}
    _agree(signed_in_app, zoe)
    assert signed_in_app.get("/plans", headers=zoe).status_code == 200
    (acct,) = get_container().repo.list_accounts()
    assert signed_in_app.delete(f"/admin/members/{acct.user_id}", headers=zoe).status_code == 403
    assert signed_in_app.delete(f"/admin/members/{SINGLE_USER_ID}", headers=owner).status_code == 400
    assert signed_in_app.delete("/admin/members/nobody", headers=owner).status_code == 404
    res = signed_in_app.delete(f"/admin/members/{acct.user_id}", headers=owner)
    assert res.status_code == 200 and res.json()["status"] == "deleted"
    assert [m["is_you"] for m in signed_in_app.get("/admin/members", headers=owner).json()
            if m["user_id"] == SINGLE_USER_ID] in ([], [True])
    # Gone from the list, the account marked deleted with no email kept.
    listed = signed_in_app.get("/admin/members", headers=owner).json()
    assert acct.user_id not in {m["user_id"] for m in listed}
    (gone,) = [a for a in get_container().repo.list_accounts() if a.user_id == acct.user_id]
    assert gone.deleted_at is not None and gone.email is None
    assert any(a["action"] == "member_deleted" and a["target"] == acct.user_id
               for a in signed_in_app.get("/admin/audit", headers=owner).json())
    # A second delete finds nobody.
    assert signed_in_app.delete(f"/admin/members/{acct.user_id}", headers=owner).status_code == 404
