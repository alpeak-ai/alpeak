import logging
import threading
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from app.auth import auth_mode, get_user_id, require_admin
from app.config import Settings, debug_routes_on, get_settings
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.llm.routing import current_models
from app.version import app_version

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])
logger = logging.getLogger(__name__)


# /healthz needs no sign-in, and its check takes the store's one lock: anyone could keep
# that lock busy for the members by asking in a loop. So the public
# answer is at most this old; the container check and the deploy probe ask every second
# or two and lose nothing.
PUBLIC_CHECK_SECONDS = 2.0
_checked_lock = threading.Lock()
# Which store was asked, when (monotonic), and what it found.
_checked: tuple[object, float, str | None] | None = None


def _database_check(max_age: float = 0.0) -> str | None:
    """None when the store answers a query, else what went wrong (for an admin's eyes
    only). Asked through the repository, so it shares its lock and its recovery.
    `max_age`: an answer this fresh (seconds) is reused instead of asking again."""
    global _checked
    repo = get_container().repo
    if max_age > 0:
        with _checked_lock:
            if (_checked is not None and _checked[0] is repo
                    and time.monotonic() - _checked[1] < max_age):
                return _checked[2]
    error: str | None = None
    try:
        repo.ping()
    except Exception as e:
        logger.warning("database health check failed", exc_info=True)
        error = str(e) or type(e).__name__
    with _checked_lock:
        _checked = (repo, time.monotonic(), error)
    return error


@router.get("/healthz")
def healthz(response: Response) -> dict:
    """Public: up or not, and which version (the app shows a reload hint on a mismatch).
    Nothing about how the server is set up. 503 when the store doesn't answer, so the
    container's health check (and any monitor) sees it: a 200 with `ok: false` reads as
    healthy to everything that only looks at the status."""
    ok = _database_check(PUBLIC_CHECK_SECONDS) is None
    if not ok:
        response.status_code = 503
    return {"ok": ok, "version": app_version(), "database": "ok" if ok else "unhealthy"}


@router.get("/healthz/details")
def healthz_details(_: str = Depends(require_admin)) -> dict:
    """An admin's view: which store, provider and mode this deployment runs, so a PR
    preview can be checked at a glance before testing on it."""
    s = get_settings()
    error = _database_check()
    result = {
        "ok": error is None,
        "app": s.app_name,
        "version": app_version(),
        "llm_provider": s.llm_provider,
        "llm_offline": s.llm_offline,
        # Which model does what now: the usage history lists every model ever billed.
        "llm_models": current_models(s.llm_provider),
        "llm_host": _llm_host(s),
        "database": "ok" if error is None else "unhealthy",
        "app_env": s.app_env,
        "auth_mode": auth_mode(s),
        "database_backend": _backend(s.database_url),
        "debug_routes": debug_routes_on(s.env),
    }
    if error:
        result["database_error"] = error
    return result


def _backend(url: str) -> str:
    """The store kind behind DATABASE_URL, never the URL itself (it holds the password)."""
    u = (url or "").strip().lower()
    if not u or u.startswith("memory"):
        return "memory"
    if u.startswith("sqlite") or u.endswith(".db"):
        return "sqlite"
    if u.startswith("postgres"):
        return "postgres"
    return "other"


def _llm_host(s: Settings) -> str:
    """The host the model calls go to (never a full URL: it could carry a key)."""
    url = {"mistral": s.mistral_server_url,
           "openai_compatible": s.openai_compatible_base_url}.get(s.llm_provider, "")
    return urlsplit(url).hostname or ""


_app_logger = logging.getLogger("alpeak.app")


class AppErrorIn(BaseModel):
    """A crash in the web or phone app (apps/web/src/crashReport.ts): what broke and
    where, never what was on screen."""

    message: str = Field(max_length=300)
    stack: str = Field(default="", max_length=1500)
    where: str = Field(default="", max_length=100)
    platform: str = Field(default="web", max_length=10)
    version: str = Field(default="", max_length=32)


@router.post("/app-errors", status_code=204)
def app_error(body: AppErrorIn, user_id: str = Depends(get_user_id)) -> None:
    """Logged as an error like the server's own: it reaches the error tracker and the
    alert email (app.error_tracking, app.alerts), cleaned like every log line. The text
    is the message itself, so the tracker groups each crash on its own. It is also whatever
    the sender wrote: past a day's share for one account, the rest is dropped."""
    from app import clock
    from app.coach.turn_limits import TurnRefusedError

    try:
        get_container().app_errors.spend(user_id, 1, clock.today().isoformat())
    except TurnRefusedError:
        return
    _app_logger.error(f"app crashed on {body.where or '?'}: {body.message}\n{body.stack}".strip(),
                      extra={"platform": body.platform, "app_version": body.version})
