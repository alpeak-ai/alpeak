"""FastAPI entrypoint. `uvicorn app.main:app --reload`."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import alerts, extensions, problems, tenancy
from app.auth import check_server_settings, cors_origin_regex, cors_origins
from app.coach.app_use import UseCounter
from app.coach.my_data import DeletedAccountSweep
from app.config import debug_routes_on, get_settings
from app.container import get_container
from app.error_tracking import init_error_tracking
from app.i18n import LocaleMiddleware, set_form_resolver
from app.observability import RequestLogMiddleware, configure_logging
from app.routers import (
    activities,
    adapt,
    admin,
    auth,
    billing,
    calendar,
    chat,
    debug,
    events,
    features,
    feedback,
    forecast,
    gifts,
    health,
    integrations,
    invites,
    knowledge,
    life,
    log,
    login,
    me,
    news,
    plans,
    profile,
    progress,
    readiness,
    routine,
    rulebook,
    setup,
    sync,
    usage,
    waitlist,
    weights,
)
from app.scheduler import BackgroundScheduler
from app.version import app_version


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start/stop background tasks (Phase 1.2: automated Garmin pull)."""
    scheduler = BackgroundScheduler(get_container())
    scheduler.start()
    yield
    await scheduler.stop()




def _reader_sex() -> str | None:
    """The sex the person this work is for gave ("female", "male"), else None."""
    if not tenancy.has_current_user():
        return None
    return get_container().repo.get_user_model(tenancy.current_user_id()).sex


def create_app() -> FastAPI:
    s = get_settings()
    # Refuse to start with settings that would leave the API open (app.auth).
    check_server_settings(s)
    # A BILLING_PROVIDER no adapter answers to stops the start (app.billing).
    from app import billing as payments

    payments.provider_name(s)
    configure_logging(s.log_level, s.log_format, s.app_env)
    init_error_tracking(s)
    alerts.install(s)
    problems.install(lambda: get_container().repo)
    dev = debug_routes_on(s.env)
    # The browser tests choose the day (app.clock) so the browser and the API agree on it;
    # only where the debug routes are on, never in production.
    if dev and os.environ.get("ALPEAK_TODAY"):
        from datetime import date

        from app import clock

        clock.set_today(date.fromisoformat(os.environ["ALPEAK_TODAY"]))
    app = FastAPI(
        title=s.app_name, version=app_version(), lifespan=lifespan,
        # The API's own map (/docs, /openapi.json) only where it's developed.
        docs_url="/docs" if dev else None, redoc_url="/redoc" if dev else None,
        openapi_url="/openapi.json" if dev else None,
    )

    # The web app calls the API on its own origin (/api). Other origins: the phone app's
    # web views, any listed in CORS_ORIGINS, and a localhost dev server in local mode.
    # Work still running when its account was deleted (a chat turn, a sync in the
    # background) is swept up when it ends (app.coach.my_data).
    app.add_middleware(DeletedAccountSweep)
    # A successful use of a counted part of the app adds to the day's totals
    # (app.coach.app_use): no user is kept with them.
    app.add_middleware(UseCounter)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins(s),
        allow_origin_regex=cors_origin_regex(s),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Server-written text follows the language the app asks for (app.i18n), and words
    # that agree with the reader follow the sex they gave, when they gave one.
    app.add_middleware(LocaleMiddleware)
    set_form_resolver(_reader_sex)

    # Outermost of ours: every request gets an id and one log line (app.observability).
    app.add_middleware(RequestLogMiddleware)

    modules = [
        health, chat, plans, sync, usage, log, adapt, readiness, profile, knowledge,
        rulebook, events, forecast, integrations, auth, admin, me, weights, waitlist, gifts, invites,
        billing, progress, setup, feedback, login, activities, features, news, calendar, life,
        routine,
    ]
    if dev:
        modules.append(debug)  # wipe / raw dumps: dev and tests only (DEV_ENVS)
    # The hosted service's private routes (app.extensions) first: their fixed paths, such
    # as /integrations/garmin/connect, must win over the app's /integrations/{id}/connect.
    for extra in extensions.routers():
        app.include_router(extra)
    for module in modules:
        app.include_router(module.router)
    return app


app = create_app()
