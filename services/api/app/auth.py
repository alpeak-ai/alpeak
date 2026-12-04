"""AuthProvider seam (DESIGN.md §14).

Three modes (`auth_mode`, from AUTH_MODE or inferred from the settings):

- `oidc`: account sign-in (`app.auth_oidc.OidcAuthProvider`), one user per identity.
- `token`: one shared bearer token (APP_TOKEN) that the web proxy adds to every call, so
  whoever reaches the site is its one user (an admin). Fail-closed: 401 without the token. Requests a
  browser sends from another website (an `Origin` that isn't this site's) are refused, and
  in production so are requests that reach the server under a public name it wasn't told
  is its own (`ALLOWED_HOSTS`): a website can point a name of its own at this machine.
- `local`: no token; only loopback clients (dev and tests).

`check_auth_settings` refuses to start a production server in anything but a complete
account sign-in setup (unless token mode is allowed there on purpose), and refuses the
no-token mode outside dev and tests. `check_server_settings` adds the keys production
can't run without. Production is any APP_ENV but dev, test,
e2e and preview (`Settings.is_production`).
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
from typing import Protocol
from urllib.parse import urlsplit

from fastapi import Depends, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.status import HTTP_401_UNAUTHORIZED, HTTP_403_FORBIDDEN

from app.config import Settings, get_settings
from app.models import SINGLE_USER_ID
from app.tenancy import runs_own_server, set_current_user

logger = logging.getLogger("ai-gym-coach.auth")

MODES = ("oidc", "token", "local")
# Where the no-token mode may run at all.
LOCAL_ENVS = ("dev", "test", "e2e")
LOOPBACK = ("127.0.0.1", "::1", "localhost")
# The phone app's web views (iOS, Android) call the API from these origins.
NATIVE_ORIGINS = ("capacitor://localhost", "https://localhost")
# Settings that are a limit on what one member can do or cost.
PROTECTIVE_LIMITS = (
    "llm_rate_limit_turns", "llm_rate_limit_window_seconds", "llm_failed_calls_limit",
    "write_rate_limit_requests", "write_rate_limit_window_seconds",
    "read_rate_limit_requests", "heavy_read_rate_limit_requests",
    "read_rate_limit_window_seconds", "upload_rows_per_day", "chat_turn_max_usd",
    "llm_timeout_seconds",
)
# Names that public DNS can't hand to a stranger: a machine on the home network or a VPN.
# A server in token mode answers to these without being told (see `_check_host`).
PRIVATE_NAME_SUFFIXES = (".localhost", ".local", ".lan", ".internal", ".home.arpa", ".ts.net")
# The address the browser used, as the web proxy received it (apps/web/nginx.conf).
BROWSER_HOST_HEADER = "x-alpeak-host"
OPS_TOKEN_MIN_LENGTH = 32
# The shared token and the email-fingerprint key, outside dev and tests.
APP_TOKEN_MIN_LENGTH = 32
ACCOUNT_HASH_KEY_MIN_LENGTH = 32


class AuthConfigError(RuntimeError):
    """The auth settings would leave the server open: it refuses to start."""


def auth_mode(settings: Settings) -> str:
    mode = settings.auth_mode.strip().lower()
    if mode:
        return mode
    if settings.oidc_issuer:
        return "oidc"
    if settings.app_token:
        return "token"
    return "local"


def check_auth_settings(settings: Settings) -> str:
    """The auth mode, or AuthConfigError when the settings don't make a safe server."""
    mode = auth_mode(settings)
    env = settings.env
    production = settings.is_production
    if mode not in MODES:
        raise AuthConfigError(f"AUTH_MODE must be one of {', '.join(MODES)}, not {mode!r}")
    if mode == "oidc":
        if not settings.oidc_issuer or not settings.oidc_client_id:
            # Without a client id the audience check is off: any token the provider
            # issues to any application would be accepted.
            raise AuthConfigError("account sign-in needs OIDC_ISSUER and OIDC_CLIENT_ID")
        if not settings.oidc_owner_subject:
            if production:
                raise AuthConfigError("account sign-in in production needs OIDC_OWNER_SUBJECT")
            logger.warning("OIDC_OWNER_SUBJECT is empty: nobody signs in as the owner")
        if production and not settings.oidc_admin_token:
            # Without it a deleted account's sign-in stays at the provider, and so do its
            # sessions (a silent refresh on another device): L4.
            raise AuthConfigError(
                "account sign-in in production needs OIDC_ADMIN_TOKEN (deleting an account "
                "must delete its sign-in too)"
            )
        if settings.ops_token and len(settings.ops_token) < OPS_TOKEN_MIN_LENGTH:
            raise AuthConfigError(f"OPS_TOKEN must be at least {OPS_TOKEN_MIN_LENGTH} characters")
        if settings.app_token:
            logger.warning("APP_TOKEN is ignored with account sign-in on (use OPS_TOKEN)")
    elif mode == "token":
        if not settings.app_token:
            raise AuthConfigError("token mode needs APP_TOKEN")
        if env not in LOCAL_ENVS and len(settings.app_token) < APP_TOKEN_MIN_LENGTH:
            raise AuthConfigError(f"APP_TOKEN must be at least {APP_TOKEN_MIN_LENGTH} characters")
        if production and not settings.allow_token_auth_in_production:
            raise AuthConfigError(
                "production runs with account sign-in (OIDC_ISSUER, OIDC_CLIENT_ID, "
                "OIDC_OWNER_SUBJECT); set ALLOW_TOKEN_AUTH_IN_PRODUCTION=true to run it with "
                "the shared APP_TOKEN on purpose"
            )
    elif env not in LOCAL_ENVS:
        raise AuthConfigError(
            f"APP_ENV={settings.app_env or '(empty)'} needs APP_TOKEN or account sign-in "
            f"(the no-token mode is for {', '.join(LOCAL_ENVS)} only)"
        )
    return mode


def check_server_settings(settings: Settings) -> str:
    """`check_auth_settings`, plus the keys a production server must have: the Garmin
    token key when Garmin is on (else sign-in tokens sit on disk in plain text; with it
    off no Garmin sign-in is ever stored) and the email-fingerprint key (else the
    fingerprint is a bare hash anyone can test guesses against)."""
    mode = check_auth_settings(settings)
    if not settings.is_production:
        return mode
    missing = []
    if not settings.garmin_token_key:
        if settings.garmin_unofficial_enabled:
            missing.append("GARMIN_TOKEN_KEY")
    else:
        from cryptography.fernet import Fernet

        try:
            Fernet(settings.garmin_token_key.encode())
        except (ValueError, TypeError):
            raise AuthConfigError("GARMIN_TOKEN_KEY is not a valid key (see app/config.py)") from None
    if len(settings.account_hash_key) < ACCOUNT_HASH_KEY_MIN_LENGTH:
        missing.append(f"ACCOUNT_HASH_KEY ({ACCOUNT_HASH_KEY_MIN_LENGTH}+ characters)")
    if missing:
        raise AuthConfigError(f"production needs {', '.join(missing)}")
    # A limit set to zero or less is a protection switched off without anyone noticing
    #. Production refuses to start that way.
    off = [name.upper() for name in PROTECTIVE_LIMITS if getattr(settings, name) <= 0]
    if off:
        raise AuthConfigError(
            f"production needs a positive value for {', '.join(off)} (zero or less turns "
            "that protection off)")
    for line in production_warnings(settings):
        logger.warning(line)
    return mode


def production_warnings(settings: Settings) -> list[str]:
    """Settings a production server may run with, but that the operator should have
    chosen on purpose: said at every start."""
    out = []
    if settings.garmin_unofficial_enabled:
        out.append(
            "GARMIN_UNOFFICIAL_ENABLED is on: members can connect Garmin through the "
            "unofficial sign-in. Set it to false on a hosted server until the official "
            "program is in place.")
    if settings.llm_provider == "openai_compatible":
        out.append(
            "LLM_PROVIDER=openai_compatible: coaching conversations go to "
            f"{settings.openai_compatible_base_url or '(no OPENAI_COMPATIBLE_BASE_URL)'}. "
            "Make sure your privacy notice names that service and where it runs.")
    if settings.ops_token:
        out.append(
            "OPS_TOKEN is set: it is an operator credential that works from anywhere the "
            "site is reachable. Leave it empty on a public server.")
    return out


def cors_origins(settings: Settings) -> list[str]:
    extra = [o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip()]
    return [*NATIVE_ORIGINS, *extra]


def cors_origin_regex(settings: Settings) -> str | None:
    """Local mode: a dev web server on any localhost port may call the API."""
    if auth_mode(settings) == "local":
        return r"^http://(localhost|127\.0\.0\.1)(:\d+)?$"
    return None


def _hostname(value: str) -> str:
    """The host of "name:port" / "[v6]:port", lower case; "" when it isn't one."""
    try:
        return (urlsplit("//" + value.strip()).hostname or "").rstrip(".").lower()
    except ValueError:
        return ""


def is_private_name(host: str) -> bool:
    """Can only this machine's own people have typed `host`? True for an IP address,
    "localhost", a name without a dot and the private-network suffixes: none of them can
    be registered and pointed here by someone else. Any other name can."""
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    return host == "localhost" or "." not in host or host.endswith(PRIVATE_NAME_SUFFIXES)


def allowed_hosts(settings: Settings) -> set[str]:
    """The public names this server answers to in token mode: ALLOWED_HOSTS, and the
    hosts of PUBLIC_URL and CORS_ORIGINS (whoever runs it wrote them)."""
    names = {_hostname(h) for h in settings.allowed_hosts.split(",")}
    for url in (settings.public_url, *settings.cors_origins.split(",")):
        try:
            names.add((urlsplit(url.strip()).hostname or "").lower())
        except ValueError:
            continue
    return names - {""}


def _port(port: int | None, scheme: str) -> int:
    return port or (80 if scheme == "http" else 443)


def _same_bytes(a: str, b: str) -> bool:
    """Constant-time comparison that never raises (non-ASCII input included)."""
    return hmac.compare_digest(a.encode("utf-8", "surrogatepass"), b.encode("utf-8", "surrogatepass"))


def bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise HTTPException(
            status_code=HTTP_401_UNAUTHORIZED, detail="Missing Authorization header"
        )
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header: expected Bearer scheme",
        )
    return token.strip()


class AuthProvider(Protocol):
    """Interface for authentication. All routers depend on this, not on concrete impl."""

    def verify(self, request: Request, authorization: str | None = None) -> str:
        """Verify the request and return the user_id, or raise HTTPException(401/403)."""
        ...


class AppTokenAuthProvider:
    """Token mode (APP_TOKEN set) and local mode (unset), DESIGN.md §14."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.app_token = settings.app_token
        # Only the origins the operator listed. The phone app's own origins are not
        # among them here: any app's web view can claim "https://localhost", and in
        # token mode the proxy would hand it the shared token.
        self.allowed_origins = {o for o in cors_origins(settings) if o not in NATIVE_ORIGINS}
        self.allowed_hosts = allowed_hosts(settings)
        self.check_host = settings.is_production

    def _check_host(self, request: Request) -> None:
        """The proxy adds the shared token whatever name the browser called the server
        by. A website can give one of its own names this machine's address (DNS
        rebinding): the browser then treats the app as part of that website, and its
        pages could read and change everything here. So a production server answers only
        to names a stranger can't point at it (`is_private_name`) and the ones whoever
        runs it listed. Previews and tests are left out: they hold nothing real and
        live under changing names."""
        if not self.check_host:
            return
        raw = request.headers.get(BROWSER_HOST_HEADER) or request.headers.get("host") or ""
        host = _hostname(raw)
        if is_private_name(host) or host in self.allowed_hosts:
            return
        logger.warning("refused a request under a name this server wasn't given (ALLOWED_HOSTS)")
        from app.i18n import _

        raise HTTPException(status_code=HTTP_403_FORBIDDEN, detail={
            "reason": "host_not_allowed",
            "message": _("This address isn't set up yet. Add it to ALLOWED_HOSTS in .env "
                         "and run ./alpeak up."),
        })

    def _check_origin(self, request: Request) -> None:
        """The proxy adds the shared token to every call, whoever makes it: a page on any
        other website must not be able to drive the API through the user's browser.
        The whole origin must be this server's own: host and port, and the scheme when
        the proxy says which one the visitor used."""
        origin = request.headers.get("origin")
        if not origin or origin.rstrip("/") in self.allowed_origins:
            return
        try:
            here = urlsplit("//" + (request.headers.get("host") or ""))
            there = urlsplit(origin)
            host, origin_host = here.hostname or "", there.hostname or ""
            same_port = _port(here.port, there.scheme) == _port(there.port, there.scheme)
        except ValueError:
            host = origin_host = ""
            same_port = False
            there = None
        scheme = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        same_scheme = there is not None and (not scheme or there.scheme == scheme)
        if not host or origin_host != host or not same_port or not same_scheme:
            raise HTTPException(status_code=HTTP_403_FORBIDDEN, detail="Cross-site request refused")

    def verify(self, request: Request, authorization: str | None = None) -> str:
        if self.app_token:
            token = bearer_token(authorization)
            if not _same_bytes(token, self.app_token):
                raise HTTPException(status_code=HTTP_401_UNAUTHORIZED, detail="Invalid token")
            if request is not None:
                self._check_host(request)
                self._check_origin(request)
            return _the_one_user()
        # No token: only a client on this machine. The socket's peer address is the one
        # thing a client can't choose (never X-Forwarded-For or Host).
        client_host = request.client.host if request is not None and request.client else None
        if client_host in LOOPBACK:
            return _the_one_user()
        raise HTTPException(
            status_code=HTTP_401_UNAUTHORIZED,
            detail="Access denied: localhost-only mode requires connection from localhost",
        )


def _the_one_user() -> str:
    """Without account sign-in the server has one user, who runs it: its first admin
    (app.roles)."""
    from app import roles
    from app.container import get_container

    roles.make_first_admin(get_container().repo, SINGLE_USER_ID)
    return SINGLE_USER_ID


# Module-level singleton to avoid Depends in function defaults
_auth_provider: AuthProvider | None = None


def get_auth_provider() -> AuthProvider:
    """The provider for the configured mode (`check_auth_settings` first)."""
    global _auth_provider
    if _auth_provider is None:
        settings = get_settings()
        if check_auth_settings(settings) == "oidc":
            from app.auth_oidc import OidcAuthProvider
            from app.container import get_container

            _auth_provider = OidcAuthProvider(settings, get_container().repo)
        else:
            _auth_provider = AppTokenAuthProvider(settings)
    return _auth_provider


def _authenticate(request: Request, authorization: str | None) -> str:
    """Token check, account lookup and consent: blocking work (network, database), so
    it runs on a worker thread, never on the event loop."""
    user_id = get_auth_provider().verify(request, authorization)
    if request is not None and request.headers.get("x-test-member"):
        # An admin trying the app as a throwaway new member (app.coach.test_member).
        from app.coach import test_member
        from app.container import get_container

        user_id = test_member.acting_user(get_container().repo, request, user_id)
    if not runs_own_server(user_id):
        from app.coach import access, consent
        from app.container import get_container

        repo = get_container().repo
        path = request.url.path
        # Not let in yet (app.coach.access): only signing in, their state and deleting
        # the account. Asked before consent: nothing is stored for them until then.
        if not access.is_open(path) and not access.is_active(repo, user_id):
            raise HTTPException(status_code=HTTP_403_FORBIDDEN, detail={"reason": access.PENDING})
        # Health data needs the person's OK first (app.coach.consent).
        if not consent.is_open(path) and not consent.has_consented(repo, user_id):
            raise HTTPException(
                status_code=HTTP_403_FORBIDDEN,
                detail={"reason": "consent_required", "version": consent.CURRENT_VERSION},
            )
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            from app.coach import red_flags
            from app.coach.turn_limits import TurnRefusedError

            # Adults only: someone who said they are under 18 changes
            # nothing through any route. Chat still answers them with the fixed words,
            # and their account, download and delete stay reachable.
            if not (consent.is_open(path) or path == "/chat") and red_flags.is_minor(
                    repo.get_user_model(user_id)):
                raise HTTPException(
                    status_code=HTTP_403_FORBIDDEN,
                    detail={"reason": "adults_only", "message": red_flags.say(red_flags.MINOR_REPLY)})

            try:
                get_container().writes.check(user_id)
            except TurnRefusedError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=exc.detail(), headers=exc.headers(),
                ) from exc
        elif request.method == "GET":
            from app.coach.turn_limits import TurnRefusedError

            try:
                get_container().reads.check(user_id, path)
            except TurnRefusedError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=exc.detail(), headers=exc.headers(),
                ) from exc
        # The person used the app (fair pricing: a month away pauses syncing and the
        # membership; coming back starts them again).
        from app.coach import use_clock

        if use_clock.touch(repo, user_id, path):
            from app import billing

            settings = get_container().settings
            if billing.enabled(settings):
                from app.billing import fair

                fair.on_return(repo, settings, user_id)
    return user_id


def plan_not_on_hold(request: Request) -> None:
    """Route dependency for everything that changes a plan or sends it to a watch: 423
    while a health flag pauses the plan (app.coach.red_flags). Listed
    after `get_user_id` on the route, which has signed the user in."""
    from app.coach import red_flags
    from app.container import get_container

    user_id = getattr(request.state, "user_id", None)
    if user_id is None:
        return
    paused = red_flags.plan_pause(get_container().repo.get_user_model(user_id))
    if paused is not None:
        raise HTTPException(status_code=423, detail={"reason": "health_hold", "message": paused})


async def get_user_id(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> str:
    """FastAPI dependency that verifies auth and returns the user_id.

    Wire this on every router to enforce auth.
    """
    user_id = await run_in_threadpool(_authenticate, request, authorization)
    # For work that outlives a delete (app.coach.my_data.DeletedAccountSweep).
    request.state.user_id = user_id
    # Everything this request does (LLM metering above all) is for this user. Set here,
    # in the request's own context (a worker thread's changes don't come back).
    set_current_user(user_id)
    return user_id


async def require_admin(user_id: str = Depends(get_user_id)) -> str:
    """Dependency for the routes that run the server (Admin, knowledge review, debug
    dumps): 403 for anyone who isn't an admin (app.roles)."""
    from app import roles

    if not await run_in_threadpool(roles.is_admin, user_id):
        raise HTTPException(status_code=HTTP_403_FORBIDDEN, detail="Not allowed")
    return user_id
