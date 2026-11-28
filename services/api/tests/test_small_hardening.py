"""Third security audit, PR 7 (small hardening): L2, L4, L11, L15, L20, L25, L26, L29, L35.

Real app, repository and sign-in provider (tests/test_auth_oidc.py); no model.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import PROTECTIVE_LIMITS, AuthConfigError, check_server_settings
from app.coach import access
from app.config import Settings
from app.models import JoinMode, Tier
from tests.test_auth import TOK, TOKEN, env_app  # noqa: F401  (env_app is a fixture)
from tests.test_auth_oidc import Issuer, signed_in_client
from tests.test_my_data import _member

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    i = Issuer()
    yield i
    i.close()


@pytest.fixture
def deleting_app(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token,
                                extra_env={"ACCOUNT_HASH_KEY": "k" * 40})


def _owner(issuer: Issuer) -> dict[str, str]:
    from tests.test_auth_oidc import OWNER_SUB

    return {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}


def _user_id(sub: str) -> str:
    from app.container import get_container

    return next(a.user_id for a in get_container().repo.list_accounts()
                if a.subject.endswith(f"|{sub}") and a.deleted_at is None)


# ------------------------------------------------------------------ L2
def test_background_work_skips_someone_the_owner_paused(deleting_app, issuer):
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    _member(deleting_app, issuer, "olga")
    _member(deleting_app, issuer, "pete")
    olga, pete = _user_id("olga"), _user_id("pete")
    assert deleting_app.put(f"/admin/members/{olga}/access", json={"blocked": True},
                            headers=_owner(issuer)).status_code == 200
    c = get_container()
    assert access.is_paused(c.repo, olga) and not access.is_paused(c.repo, pete)
    ran: list[str] = []
    scheduler = BackgroundScheduler(c)
    scheduler._user_ids = lambda: [olga, pete]  # type: ignore[method-assign]
    scheduler._for_each_user(ran.append, None)
    assert ran == [pete]


# ------------------------------------------------------------------ L4
@pytest.mark.parametrize("origin, proto, ok", [
    (None, "", True),
    ("https://7.preview.gym.example", "", True),
    ("https://7.preview.gym.example", "https", True),
    ("https://7.preview.gym.example", "http", False),   # another scheme than the visitor used
    ("https://7.preview.gym.example:8443", "", False),  # same name, another port
    ("https://elsewhere.example", "", False),
    ("https://localhost", "", False),         # a phone web view's origin, in token mode
    ("capacitor://localhost", "", False),
])
def test_token_mode_takes_calls_from_its_own_origin_only(env_app, origin, proto, ok):  # noqa: F811
    client = TestClient(env_app(APP_ENV="preview", APP_TOKEN=TOK))
    headers = {**TOKEN, "Host": "7.preview.gym.example"}
    if origin:
        headers["Origin"] = origin
    if proto:
        headers["X-Forwarded-Proto"] = proto
    assert (client.get("/plans", headers=headers).status_code == 200) is ok, origin


# ------------------------------------------------------------------ L25, L26
def test_a_granted_plan_does_not_come_back_after_delete_and_return(deleting_app, issuer):
    from app.container import get_container

    quin = _member(deleting_app, issuer, "quin")
    user_id = _user_id("quin")
    assert deleting_app.put(f"/admin/members/{user_id}", json={"tier": "coach"},
                            headers=_owner(issuer)).status_code == 200
    assert deleting_app.delete("/me", headers=quin).status_code == 200
    # Back with a new sign-in and a "+tag" on the same address.
    issuer.email = "alice+again@example.com"
    _member(deleting_app, issuer, "quin2")
    repo = get_container().repo
    assert _user_id("quin2") == user_id  # the same person, so no new trial
    m = repo.get_membership(user_id)
    assert m is not None and m.tier is Tier.trial and m.trial_ends_at is not None


def test_a_paused_person_waits_under_a_second_sign_in(issuer):
    from app.container import get_container

    for client in signed_in_client(issuer, admin_token=issuer.admin_token,
                                   join=JoinMode.anyone):
        _member(client, issuer, "rita")
        rita = _user_id("rita")
        client.put(f"/admin/members/{rita}/access", json={"blocked": True},
                   headers=_owner(issuer))
        issuer.email = "Alice+2@example.com"
        client.get("/me/consent", headers={"Authorization": f"Bearer {issuer.token('rita2')}"})
        second = next(a for a in get_container().repo.list_accounts()
                      if a.subject.endswith("|rita2"))
        assert second.access is access.Access.waiting
        # Someone else still gets straight in.
        issuer.email = "sam@example.com"
        client.get("/me/consent", headers={"Authorization": f"Bearer {issuer.token('sam')}"})
        sam = next(a for a in get_container().repo.list_accounts()
                   if a.subject.endswith("|sam"))
        assert sam.access is access.Access.active


# ------------------------------------------------------------------ L35
def _production(**changes) -> Settings:
    from cryptography.fernet import Fernet

    base = {
        "app_env": "production", "oidc_issuer": "https://auth.example.com",
        "oidc_client_id": "web", "oidc_owner_subject": "owner", "oidc_admin_token": "t" * 40,
        "garmin_token_key": Fernet.generate_key().decode(), "account_hash_key": "k" * 40,
        "app_token": "", "auth_mode": "",
    }
    return Settings(**{**base, **changes})


def test_production_starts_with_the_default_limits():
    assert check_server_settings(_production()) == "oidc"


@pytest.mark.parametrize("name", PROTECTIVE_LIMITS)
def test_production_refuses_a_limit_switched_off(name):
    with pytest.raises(AuthConfigError) as refused:
        check_server_settings(_production(**{name: 0}))
    assert name.upper() in str(refused.value)
    # Outside production a zero is the developer's business.
    check_server_settings(Settings(app_env="dev", app_token="", oidc_issuer="",
                                   **{name: 0}))


# ------------------------------------------------------------------ L15, L20, L29
def test_api_answers_are_never_stored_and_the_token_is_checked_before_nginx_gets_it():
    conf = (REPO / "apps/web/nginx.conf").read_text()
    api = conf[conf.index("location /api/"):conf.index("# Never cache the service worker")]
    assert 'add_header Cache-Control "no-store" always;' in api
    assert "security-headers.conf" in api  # add_header here would otherwise drop them
    entry = (REPO / "apps/web/docker-entrypoint.sh").read_text()
    assert entry.index("APP_TOKEN may only hold") < entry.index('sed -i "s/\\${APP_TOKEN}/')


def test_documented_settings_reach_the_api_container():
    compose = (REPO / "deploy/docker-compose.yml").read_text()
    for name in ("SENTRY_DSN", "LOG_LEVEL", "LOG_FORMAT", *(n.upper() for n in PROTECTIVE_LIMITS)):
        assert f"{name}: ${{{name}:-" in compose, name
    defaults = Settings()
    import re

    for name in PROTECTIVE_LIMITS:
        given = re.search(rf"{name.upper()}: \$\{{{name.upper()}:-([^}}]*)\}}", compose)
        assert given and float(given.group(1)) == float(getattr(defaults, name)), name
