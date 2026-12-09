"""Tests for the auth seam (DESIGN.md §14).

Unit tests drive `AppTokenAuthProvider.verify` with REAL Starlette `Request` objects
built from ASGI scopes — no mock request classes. HTTP-level tests go through the real
app via FastAPI TestClient.

Invariants pinned:
1. When APP_TOKEN is set: 401 without matching Authorization: Bearer header
2. When APP_TOKEN is unset: allow only from localhost
3. user_id on every persisted row resolved from the principal
4. memory:// repository unchanged
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.auth import AppTokenAuthProvider
from app.config import Settings
from app.main import create_app
from app.models import SINGLE_USER_ID


def make_request(
    client_host: str | None = "127.0.0.1",
    headers: dict[str, str] | None = None,
    scheme: str = "http",
    netloc: str | None = None,
) -> Request:
    """A real Starlette Request built from a raw ASGI scope (not a mock)."""
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()
    ]
    if netloc is None:
        netloc = f"[{client_host}]:8080" if ":" in client_host else f"{client_host}:8080"
    parts = urlsplit(f"{scheme}://{netloc}")
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": scheme,
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "root_path": "",
        "headers": raw_headers,
        "client": (client_host, 12345) if client_host else None,
        "server": (parts.hostname or "", parts.port or 80),
    }
    return Request(scope)


class TestAppTokenAuthProvider:
    """Unit tests for AppTokenAuthProvider against real Request objects."""

    def test_with_token_set_valid_bearer(self):
        settings = Settings(app_token="test_token_123")
        provider = AppTokenAuthProvider(settings)
        user_id = provider.verify(make_request(), "Bearer test_token_123")
        assert user_id == SINGLE_USER_ID

    def test_with_token_set_missing_header(self):
        settings = Settings(app_token="test_token_123")
        provider = AppTokenAuthProvider(settings)
        with pytest.raises(HTTPException) as exc_info:
            provider.verify(make_request(), None)
        assert exc_info.value.status_code == 401
        assert "Missing" in exc_info.value.detail

    def test_with_token_set_wrong_token(self):
        settings = Settings(app_token="test_token_123")
        provider = AppTokenAuthProvider(settings)
        with pytest.raises(HTTPException) as exc_info:
            provider.verify(make_request(), "Bearer wrong_token")
        assert exc_info.value.status_code == 401
        assert "Invalid token" in exc_info.value.detail

    def test_with_token_set_invalid_scheme(self):
        settings = Settings(app_token="test_token_123")
        provider = AppTokenAuthProvider(settings)
        with pytest.raises(HTTPException) as exc_info:
            provider.verify(make_request(), "Basic dGVzdA==")
        assert exc_info.value.status_code == 401

    def test_without_token_localhost_allowed(self):
        settings = Settings(app_token="")
        provider = AppTokenAuthProvider(settings)
        assert provider.verify(make_request("127.0.0.1"), None) == SINGLE_USER_ID

    def test_without_token_ipv6_localhost_allowed(self):
        settings = Settings(app_token="")
        provider = AppTokenAuthProvider(settings)
        assert provider.verify(make_request("::1"), None) == SINGLE_USER_ID

    def test_without_token_localhost_name_allowed(self):
        settings = Settings(app_token="")
        provider = AppTokenAuthProvider(settings)
        assert provider.verify(make_request("localhost"), None) == SINGLE_USER_ID

    def test_without_token_non_localhost_denied(self):
        settings = Settings(app_token="")
        provider = AppTokenAuthProvider(settings)
        with pytest.raises(HTTPException) as exc_info:
            provider.verify(make_request("192.168.1.1"), None)
        assert exc_info.value.status_code == 401

    @pytest.mark.parametrize(
        "headers, netloc",
        [
            ({"x-forwarded-for": "127.0.0.1, 10.0.0.5"}, None),
            ({"x-forwarded-for": "::1"}, None),
            ({"host": "localhost:8080"}, "localhost:8080"),
            ({"host": "127.0.0.1"}, "127.0.0.1"),
        ],
        ids=["xff-loopback", "xff-ipv6", "host-localhost", "host-loopback-ip"],
    )
    def test_without_token_spoofed_localhost_denied(self, headers, netloc):
        """Only the socket's peer address counts: X-Forwarded-For and Host are whatever
        the client says."""
        provider = AppTokenAuthProvider(Settings(app_token=""))
        req = make_request("10.0.0.5", headers=headers, netloc=netloc)
        with pytest.raises(HTTPException) as exc_info:
            provider.verify(req, None)
        assert exc_info.value.status_code == 401

    def test_without_token_forwarded_non_localhost_denied(self):
        settings = Settings(app_token="")
        provider = AppTokenAuthProvider(settings)
        req = make_request("10.0.0.5", headers={"x-forwarded-for": "8.8.8.8, 10.0.0.5"})
        with pytest.raises(HTTPException) as exc_info:
            provider.verify(req, None)
        assert exc_info.value.status_code == 401


class TestAuthHttp:
    """HTTP-level auth tests through the real app (FastAPI TestClient)."""

    @pytest.fixture
    def app_with_token(self):
        os.environ["APP_TOKEN"] = "test_token_123"
        os.environ["DATABASE_URL"] = "memory://"
        from app.config import get_settings
        from app.container import get_container

        get_settings.cache_clear()
        get_container.cache_clear()
        import app.auth as auth_mod

        auth_mod._auth_provider = None
        app = create_app()
        yield app
        del os.environ["APP_TOKEN"]
        del os.environ["DATABASE_URL"]
        get_settings.cache_clear()
        get_container.cache_clear()
        auth_mod._auth_provider = None

    def test_healthz_without_auth(self, app_with_token):
        """Health endpoint works without auth (no dependency on user_id)."""
        client = TestClient(app_with_token)
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json()["ok"] is True

    def test_chat_with_valid_token_but_no_llm_key(self, app_with_token):
        """Valid token passes auth, but with no LLM key chat is refused: 503 no_llm_key
        (chat is LLM-only — no deterministic fallback)."""
        client = TestClient(app_with_token)
        response = client.post(
            "/chat",
            json={"message": "test", "conversation_id": "test"},
            headers={"Authorization": "Bearer test_token_123"},
        )
        assert response.status_code == 503
        assert response.json()["detail"]["reason"] == "no_llm_key"

    def test_chat_without_token_fails(self, app_with_token):
        client = TestClient(app_with_token)
        response = client.post(
            "/chat",
            json={"message": "test", "conversation_id": "test"},
        )
        assert response.status_code == 401

    def test_chat_with_wrong_token_fails(self, app_with_token):
        client = TestClient(app_with_token)
        response = client.post(
            "/chat",
            json={"message": "test", "conversation_id": "test"},
            headers={"Authorization": "Bearer wrong_token"},
        )
        assert response.status_code == 401

    def test_plans_list_with_valid_token(self, app_with_token):
        client = TestClient(app_with_token)
        response = client.get(
            "/plans",
            headers={"Authorization": "Bearer test_token_123"},
        )
        assert response.status_code == 200

    def test_plans_list_without_token_fails(self, app_with_token):
        client = TestClient(app_with_token)
        response = client.get("/plans")
        assert response.status_code == 401


class TestUserIdOnRows:
    """user_id is on every persisted row."""

    def test_user_model_has_user_id(self):
        from app.models.user import UserModel

        model = UserModel(user_id="test_user")
        assert model.user_id == "test_user"

    def test_learning_has_user_id(self):
        from app.models.user import Learning

        learning = Learning(user_id="test_user", type="preference", key="test", value="test")
        assert learning.user_id == "test_user"

    def test_plan_has_user_id(self):
        from app.models.plan import Plan

        plan = Plan(user_id="test_user", id="test_plan", title="Test Plan")
        assert plan.user_id == "test_user"

    def test_readiness_has_user_id(self):
        from datetime import date

        from app.models.readiness import ReadinessEntry

        entry = ReadinessEntry(user_id="test_user", day=date.today())
        assert entry.user_id == "test_user"

    def test_chat_message_has_conversation_id(self):
        from app.models.chat import ChatMessage

        msg = ChatMessage(conversation_id="test_conv", content="test", role="user")
        assert msg.conversation_id == "test_conv"

    def test_usage_event_has_user_id(self):
        from app.models.usage import Feature, UsageEvent

        event = UsageEvent(user_id="test_user", feature=Feature.chat, cost_usd=0.0)
        assert event.user_id == "test_user"


# --- fail closed, origins, what's exposed ------------------

from app.auth import AuthConfigError, check_auth_settings

OIDC = {"oidc_issuer": "https://id.example", "oidc_client_id": "web-1",
        "oidc_owner_subject": "owner-1", "oidc_admin_token": "pat"}
TOK = "tok-1-" + "x" * 26  # token mode outside dev and tests: 32+ characters


@pytest.mark.parametrize(
    "settings, mode",
    [
        ({"app_env": "dev"}, "local"),
        ({"app_env": "e2e"}, "local"),
        ({"app_env": "preview", "app_token": TOK}, "token"),
        ({"app_env": "test", "app_token": "t"}, "token"),
        ({"app_env": "production", **OIDC}, "oidc"),
        ({"app_env": "production", "app_token": TOK, "allow_token_auth_in_production": True},
         "token"),
        ({"app_env": "production", **OIDC, "ops_token": "x" * 32}, "oidc"),
    ],
    ids=["dev-local", "e2e-local", "preview-token", "test-short-token", "prod-oidc", "prod-token-on-purpose",
         "prod-oidc-ops"],
)
def test_safe_auth_settings_start(settings, mode):
    assert check_auth_settings(Settings(**settings)) == mode


@pytest.mark.parametrize(
    "settings",
    [
        # Production without sign-in: the proxy would make every visitor the owner.
        {"app_env": "production", "app_token": "t"},
        {"app_env": "production"},
        # Sign-in without a client id: the audience check would be off.
        {"app_env": "production", "oidc_issuer": "https://id.example",
         "oidc_owner_subject": "o"},
        {"app_env": "dev", "oidc_issuer": "https://id.example"},
        {"app_env": "production", "oidc_issuer": "https://id.example", "oidc_client_id": "w"},
        # No token outside dev and tests.
        {"app_env": "preview"},
        {"app_env": "dev", "auth_mode": "token"},
        {"app_env": "dev", "auth_mode": "oidc"},
        {"app_env": "dev", "auth_mode": "open"},
        {"app_env": "production", **OIDC, "ops_token": "short"},
        # Production deletes the sign-in with the account.
        {"app_env": "production", **OIDC, "oidc_admin_token": ""},
        # Anything not on the dev list is production; tokens are long.
        {"app_env": "prod", "app_token": TOK},
        {"app_env": "Live", "app_token": TOK},
        {"app_env": "preview", "app_token": "short"},
    ],
    ids=["prod-token", "prod-nothing", "prod-no-client", "dev-no-client", "prod-no-owner",
         "preview-no-token", "token-without-token", "oidc-without-issuer", "unknown-mode",
         "short-ops-token", "prod-no-admin-token", "prod-typo", "live", "preview-short-token"],
)
def test_unsafe_auth_settings_refuse_to_start(settings):
    with pytest.raises(AuthConfigError):
        check_auth_settings(Settings(**settings))


from cryptography.fernet import Fernet

GARMIN_KEY = Fernet.generate_key().decode()  # a throwaway key, made per run
PROD_KEYS = {"garmin_token_key": GARMIN_KEY, "account_hash_key": "h" * 64}


def test_a_server_without_app_env_is_production():
    import os
    from unittest import mock

    with mock.patch.dict(os.environ):
        os.environ.pop("APP_ENV", None)
        s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.app_env == "production" and s.is_production
    for env in ("dev", "test", "e2e", "preview", " Preview "):
        assert not Settings(app_env=env).is_production


def test_production_needs_its_keys_to_start():
    """No plain-text Garmin tokens, no unkeyed email fingerprints."""
    from app.auth import check_server_settings

    assert check_server_settings(Settings(app_env="production", **OIDC, **PROD_KEYS)) == "oidc"
    garmin_on = {"garmin_client_id": "cid", "garmin_client_secret": "secret"}
    for missing in ({"garmin_token_key": ""}, {"account_hash_key": ""},
                    {"account_hash_key": "short"}, {"garmin_token_key": "not-a-fernet-key"}):
        with pytest.raises(AuthConfigError):
            check_server_settings(Settings(app_env="production", **OIDC, **garmin_on,
                                           **{**PROD_KEYS, **missing}))
    # Without Garmin's program set up, no Garmin tokens are ever stored, so the Garmin key
    # is optional; a key that is set must still be a valid one.
    off = {**PROD_KEYS, "garmin_token_key": ""}
    assert check_server_settings(Settings(app_env="production", **OIDC, **off)) == "oidc"
    with pytest.raises(AuthConfigError):
        check_server_settings(Settings(app_env="production", **OIDC,
                                       **{**PROD_KEYS, "garmin_token_key": "not-a-fernet-key"}))
    # Elsewhere they're optional.
    assert check_server_settings(Settings(app_env="preview", app_token=TOK)) == "token"


@pytest.fixture
def env_app():
    """create_app() under the given environment variables, restored afterwards."""
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    saved: dict[str, str | None] = {}

    def make(**env: str):
        base = {"DATABASE_URL": "memory://", "APP_TOKEN": "", "OIDC_ISSUER": "",
                "OIDC_CLIENT_ID": "", "OIDC_OWNER_SUBJECT": "", "AUTH_MODE": "",
                "ALLOW_TOKEN_AUTH_IN_PRODUCTION": "false", "APP_ENV": "dev",
                "CORS_ORIGINS": "", "OPS_TOKEN": "", "GARMIN_TOKEN_KEY": "",
                "ACCOUNT_HASH_KEY": "", "OIDC_ADMIN_TOKEN": ""}
        for k, v in {**base, **env}.items():
            saved.setdefault(k, os.environ.get(k))
            os.environ[k] = v
        get_settings.cache_clear()
        get_container.cache_clear()
        auth_mod._auth_provider = None
        return create_app()

    yield make
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def test_a_production_server_without_sign_in_refuses_to_start(env_app):
    with pytest.raises(AuthConfigError):
        env_app(APP_ENV="production", APP_TOKEN="t")
    with pytest.raises(AuthConfigError):
        env_app(APP_ENV="preview")


TOKEN = {"Authorization": f"Bearer {TOK}"}


def test_token_mode_refuses_requests_from_other_websites(env_app):
    """The proxy adds the shared token to every call: a page on another site must not
    drive the API through the owner's browser."""
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK))
    host = {"Host": "7.preview.gym.example"}
    assert client.get("/plans", headers={**TOKEN, **host}).status_code == 200
    same = {**TOKEN, **host, "Origin": "https://7.preview.gym.example"}
    assert client.post("/readiness", headers=same, json={}).status_code != 403
    for origin in ("https://evil.example", "https://7.preview.gym.example.evil.example", "null"):
        res = client.get("/me/export", headers={**TOKEN, **host, "Origin": origin})
        assert res.status_code == 403, origin
    # A phone web view's origin is no pass here: any app's web view can claim it, and the
    # proxy would hand it the shared token.
    assert client.get("/plans", headers={**TOKEN, **host, "Origin": "capacitor://localhost"}
                      ).status_code == 403


def test_a_token_server_answers_only_to_names_that_are_its_own(env_app):
    """A website can give one of its names this machine's address: the browser then sends
    its pages' requests here as if the app were part of that site, and the proxy adds the
    token. A production server in token mode refuses a public name it wasn't given."""
    prod = {"APP_ENV": "production", "APP_TOKEN": TOK, "ALLOW_TOKEN_AUTH_IN_PRODUCTION": "true",
            "GARMIN_TOKEN_KEY": GARMIN_KEY, "ACCOUNT_HASH_KEY": "h" * 64}
    client = TestClient(env_app(**prod))

    def get(host: str, **extra: str) -> int:
        return client.get("/plans", headers={**TOKEN, "Host": host, **extra}).status_code

    for own in ("localhost:8080", "127.0.0.1:8080", "[::1]:8080", "192.168.1.20", "nas:8080",
                "box.local", "box.tail1234.ts.net", "coach.home.arpa", "LOCALHOST"):
        assert get(own) == 200, own
    for theirs in ("evil.example:8080", "localhost.evil.example", "ts.net.evil.example",
                   "evil.example."):
        assert get(theirs) == 403, theirs
    res = client.get("/plans", headers={**TOKEN, "Host": "evil.example"})
    assert res.json()["detail"]["reason"] == "host_not_allowed"
    assert "ALLOWED_HOSTS" in res.json()["detail"]["message"]
    # The name the web proxy saw wins over the Host it passes on (a forwarded one, which
    # the page's own script can write).
    assert get("localhost:8080", **{"X-Alpeak-Host": "evil.example:8080"}) == 403
    assert get("evil.example", **{"X-Alpeak-Host": "localhost:8080"}) == 200
    # Nothing to refuse on the open routes.
    assert client.get("/healthz", headers={"Host": "evil.example"}).status_code == 200

    # A name whoever runs the server listed, or the one in PUBLIC_URL.
    client = TestClient(env_app(**prod, ALLOWED_HOSTS="coach.example.com, other.example.org:8443",
                                PUBLIC_URL="https://app.example.net"))
    for own in ("coach.example.com", "other.example.org:8443", "app.example.net"):
        assert get(own) == 200, own
    assert get("sub.coach.example.com") == 403

    # Previews live under changing names and hold nothing real: left as they were.
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK))
    assert get("7.preview.gym.example") == 200


def test_cors_lists_only_the_apps_own_origins(env_app):
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK,
                                CORS_ORIGINS="https://gym.example"))

    def preflight(origin: str) -> str | None:
        return client.options("/plans", headers={
            "Origin": origin, "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization"},
        ).headers.get("access-control-allow-origin")

    assert preflight("https://evil.example") is None
    assert preflight("capacitor://localhost") == "capacitor://localhost"
    assert preflight("https://localhost") == "https://localhost"
    assert preflight("https://gym.example") == "https://gym.example"
    # Local dev: a web dev server on any localhost port.
    client = TestClient(env_app(APP_ENV="dev"))
    assert preflight("http://localhost:5173") == "http://localhost:5173"
    assert preflight("http://evil.example:5173") is None


def test_health_says_only_up_and_version_to_strangers(env_app):
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK))
    body = client.get("/healthz").json()
    assert set(body) == {"ok", "version", "database"} and body["ok"] is True
    assert client.get("/healthz/details").status_code == 401
    details = client.get("/healthz/details", headers=TOKEN).json()
    assert details["app_env"] == "preview" and details["auth_mode"] == "token"
    assert details["debug_routes"] is False


def test_api_docs_and_debug_routes_stay_off_production_and_previews(env_app):
    client = TestClient(env_app(APP_ENV="production", APP_TOKEN=TOK,
                                ALLOW_TOKEN_AUTH_IN_PRODUCTION="true",
                                GARMIN_TOKEN_KEY=GARMIN_KEY, ACCOUNT_HASH_KEY="h" * 64))
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404
    assert client.post("/debug/wipe", headers=TOKEN).status_code == 404
    assert client.get("/healthz/details", headers=TOKEN).json()["debug_routes"] is False
    # Previews run on real keys at an address others may reach: no docs, no debug routes
    #. Dev has both.
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK))
    assert client.get("/openapi.json").status_code == 404
    assert client.post("/debug/wipe", headers=TOKEN).status_code == 404
    assert client.get("/debug/conversations", headers=TOKEN).status_code == 404
    client = TestClient(env_app(APP_ENV="dev", APP_TOKEN=TOK))
    assert client.get("/openapi.json").status_code == 200
    assert client.post("/debug/wipe", headers=TOKEN).status_code == 200


def test_auth_runs_off_the_event_loop(env_app):
    """Token checks can wait on the network and the database: never on the event loop,
    where one slow check would stall every request."""
    import asyncio

    import app.auth as auth_mod

    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK))
    seen: list[bool] = []

    class Recording(AppTokenAuthProvider):
        def verify(self, request, authorization=None):
            try:
                asyncio.get_running_loop()
                seen.append(True)
            except RuntimeError:
                seen.append(False)
            return super().verify(request, authorization)

    auth_mod._auth_provider = Recording(Settings(app_token=TOK))
    assert client.get("/plans", headers=TOKEN).status_code == 200
    assert seen == [False]


def test_a_non_ascii_token_is_a_401_not_a_500(env_app):
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK))
    res = client.get("/plans", headers={"Authorization": "Bearer tök".encode("latin-1")})
    assert res.status_code == 401


def test_admin_sees_which_model_does_what_now(env_app):
    """Admin > Coach model reads the current routing, not the models in the usage history
    (it showed Mistral Small after chat had moved to DeepSeek)."""
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK, LLM_PROVIDER="mistral",
                                MISTRAL_API_KEY="k"))
    details = client.get("/healthz/details", headers=TOKEN).json()
    assert details["llm_models"] == [
        {"job": "Chat and message reading", "model": "deepseek-v4-1-flash-1017",
         "name": "DeepSeek V4.1 Flash"},
        {"job": "Setup and plans", "model": "mistral-large-latest", "name": "Mistral Large"},
    ]
    assert details["llm_host"] == "api.eu.mistral.ai"
    # A chat tier set in the settings shows up: chat on Large, reading stays on DeepSeek.
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK, LLM_PROVIDER="mistral",
                                MISTRAL_API_KEY="k", LLM_CHAT_TIER="mid"))
    jobs = [(r["job"], r["name"]) for r in client.get(
        "/healthz/details", headers=TOKEN).json()["llm_models"]]
    assert jobs == [("Chat", "Mistral Large"), ("Message reading", "DeepSeek V4.1 Flash"),
                    ("Setup and plans", "Mistral Large")]
    # A server with no model provider lists none.
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK, LLM_PROVIDER="offline"))
    assert client.get("/healthz/details", headers=TOKEN).json()["llm_models"] == []
