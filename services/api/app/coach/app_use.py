"""How Alpeak is used, as totals (Admin, "How it's used").

Two kinds of numbers, neither of which says who did what:

* **Daily counts** (`UseCount`): one total per day per part of the app ("workout logged",
  "how-to opened"). A request to one of the routes in `ROUTES` that succeeds adds one
  (`UseCounter` middleware); the web app adds the few things that never reach the server,
  like opening a tab (`CLIENT_NAMES`, POST /app-use). No user, device or time of day is
  stored with a count.
* **Who's still training** (`numbers`): worked out when an admin opens Admin, from what
  is already kept to coach people (sign-up day, plan, workouts done, last use), and shown
  only as totals.

Admins, test members and test sign-ins (store reviewers, Admin > Test accounts) are
left out of both, so the people running and reviewing the server don't skew what
members do. So is anyone who hasn't agreed to the privacy notice.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from starlette.types import ASGIApp, Receive, Scope, Send

from app import clock
from app.data.repository import Repository
from app.models import SessionStatus

logger = logging.getLogger("alpeak.app_use")

# (method, route template) -> the name its daily total is kept under.
_SESSION = "/plans/{plan_id}/sessions/{session_id}"
ROUTES: dict[tuple[str, str], str] = {
    ("POST", f"{_SESSION}/log"): "workout_logged",
    ("DELETE", f"{_SESSION}/log"): "log_deleted",
    ("POST", f"{_SESSION}/move"): "workout_moved",
    ("POST", f"{_SESSION}/reschedule"): "workout_moved",
    ("POST", f"{_SESSION}/status"): "workout_status_changed",
    ("POST", f"{_SESSION}/bests"): "bests_saved",
    ("POST", f"{_SESSION}/prescriptions/{{prescription_id}}/swap"): "exercise_swapped",
    ("POST", "/plans/{plan_id}/undo"): "change_undone",
    ("POST", "/plans/{plan_id}/slide"): "workouts_moved_up",
    ("POST", "/plans/{plan_id}/events"): "event_added",
    ("GET", "/plans/{plan_id}/forecast"): "forecast_opened",
    ("GET", "/progress"): "progress_opened",
    ("GET", "/exercises/{exercise_id}"): "how_to_opened",
    ("POST", "/chat"): "coach_message",
    ("POST", "/readiness"): "check_in",
    ("POST", "/weights"): "weights_saved",
    ("POST", "/profile/traits/{key}/confirm"): "profile_answered",
    ("POST", "/profile/traits/{key}/correct"): "profile_answered",
    ("POST", "/profile/traits/{key}/reject"): "profile_answered",
    ("POST", "/onboarding/restart"): "setup_restarted",
    ("GET", "/me/export"): "data_downloaded",
    # New features (app.features), each under its own name: see `of_feature`.
    ("POST", "/me/calendar"): "feature:calendar_feed",
    ("POST", "/plans/{plan_id}/sick"): "feature:life_stretches",
    ("POST", "/plans/{plan_id}/keep"): "feature:life_stretches",
    ("POST", "/routine/today"): "feature:mobility_routine",
    ("POST", "/routine/done"): "routine_done",
    ("POST", "/integrations/{provider_id}/workout-record"): "feature:health_save",
}


def of_feature(feature_id: str) -> str:
    """The name a feature's daily total is kept under."""
    return f"feature:{feature_id}"


# What only the app sees: a tab opened, a live workout started.
CLIENT_NAMES = frozenset({
    "tab_today", "tab_plan", "tab_coach", "tab_profile", "tab_settings",
    "live_workout_started", "feature:lock_screen_rest",
})


def counted(repo: Repository, user_id: str) -> bool:
    """Does this person's use go into the totals?"""
    from app import roles
    from app.coach import consent, test_member, throwaway

    return (consent.has_consented(repo, user_id)
            and not roles.is_admin(user_id, repo)
            and not test_member.is_test_member(repo, user_id)
            and not throwaway.is_review_account(repo, user_id))


def today(now: datetime | None = None) -> str:
    return (now or clock.now()).astimezone(UTC).date().isoformat()


def count(repo: Repository, user_id: str, name: str, now: datetime | None = None,
          n: int = 1) -> bool:
    """Add `n` to today's total for `name`, if this person counts. True when it did."""
    if n < 1 or not counted(repo, user_id):
        return False
    for _ in range(n):
        repo.count_use(today(now), name)
    return True


class UseCounter:
    """ASGI middleware: a successful request to a route in `ROUTES` adds one to its daily
    total. Counting never fails a request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = 500

        async def watch(message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, watch)
        if status >= 400:
            return
        name = ROUTES.get((scope.get("method", ""), getattr(scope.get("route"), "path", "")))
        user_id = (scope.get("state") or {}).get("user_id")
        if not name or not user_id:
            return
        from starlette.concurrency import run_in_threadpool

        from app.container import get_container

        try:
            await run_in_threadpool(count, get_container().repo, user_id, name)
        except Exception:
            logger.exception("counting a use failed")


# --- who's still training ---------------------------------------------------------------


@dataclass(frozen=True)
class Share:
    """`did` of `of` people."""

    did: int
    of: int


@dataclass(frozen=True)
class Numbers:
    members: int
    joined_7d: int
    joined_30d: int
    with_plan: int
    active_7d: int
    active_30d: int
    workouts_7d: int
    workouts_30d: int
    first_week_workout: Share  # of those who joined 7+ days ago: a workout in week one
    training_after_4_weeks: Share  # of those who joined 28+ days ago: a workout this week


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def numbers(repo: Repository, now: datetime | None = None) -> Numbers:
    from app.coach import use_clock

    now = now or clock.now()
    day = now.astimezone(UTC).date()
    joined: dict[str, datetime] = {}
    for a in repo.list_accounts():
        if a.deleted_at is None and counted(repo, a.user_id):
            at = _aware(a.created_at)
            joined[a.user_id] = min(at, joined.get(a.user_id, at))

    def within(when: datetime | None, days: int) -> bool:
        return when is not None and now - _aware(when) < timedelta(days=days)

    with_plan = active_7 = active_30 = w7 = w30 = 0
    week1 = Share(0, 0)
    after4 = Share(0, 0)
    for uid, at in joined.items():
        plans = repo.list_plans(uid)
        with_plan += bool(plans)
        last = use_clock.last_used(repo, uid)
        active_7 += within(last, 7)
        active_30 += within(last, 30)
        done: list[date] = [s.date for p in plans for s in p.all_sessions()
                            if s.status == SessionStatus.done and s.date <= day]
        w7 += sum(1 for d in done if (day - d).days < 7)
        w30 += sum(1 for d in done if (day - d).days < 30)
        start = at.date()
        if (day - start).days >= 7:
            week1 = Share(week1.did + any(0 <= (d - start).days < 7 for d in done), week1.of + 1)
        if (day - start).days >= 28:
            after4 = Share(after4.did + any((day - d).days < 7 for d in done), after4.of + 1)
    return Numbers(
        members=len(joined),
        joined_7d=sum(within(at, 7) for at in joined.values()),
        joined_30d=sum(within(at, 30) for at in joined.values()),
        with_plan=with_plan, active_7d=active_7, active_30d=active_30,
        workouts_7d=w7, workouts_30d=w30,
        first_week_workout=week1, training_after_4_weeks=after4,
    )


def totals(repo: Repository, now: datetime | None = None) -> list[tuple[str, int, int]]:
    """Each counted name with its last-7-days and last-30-days totals, busiest first."""
    day = (now or clock.now()).astimezone(UTC).date()
    since7 = (day - timedelta(days=6)).isoformat()
    since30 = (day - timedelta(days=29)).isoformat()
    week: dict[str, int] = {}
    month: dict[str, int] = {}
    for c in repo.list_use_counts(since30):
        month[c.name] = month.get(c.name, 0) + c.count
        if c.day >= since7:
            week[c.name] = week.get(c.name, 0) + c.count
    return sorted(((n, week.get(n, 0), m) for n, m in month.items()),
                  key=lambda r: (-r[2], r[0]))
