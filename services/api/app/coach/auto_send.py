"""Plan changes go to the connected workout app (the Garmin calendar) the moment they're
saved, with no tap on Sync, for connections whose "Sync automatically" switch is on.

Every plan write goes through the repository, which calls `AutoSender.plan_changed` once
the write is stored: the send starts right away on a background thread, so the request
that changed the plan never waits for the provider. The provider compares each workout
with what it last sent and only calls out for the ones that differ.

* A change saved while a send for the same person runs is sent right after it, so the
  app always ends on the plan as it is now. Several changes saved during one send go out
  as one more send, never one each.
* A refused or failed send (the provider busy or rate-limited, a sign-in gone) waits
  before the next try, two minutes and doubling up to an hour, so a broken connection is
  never hammered; only the first failure in a row is a warning. The scheduler looks every
  minute too (app.scheduler): it retries those and rolls the window to a new day.
* Nothing goes out for someone the scheduler leaves alone (no OK to the privacy notice,
  not let in, paused), while a Sync runs (it sends too),
  while the person is away a month, or while the plan is on hold for a health reason.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import TYPE_CHECKING, Any

from app.integrations.registry import integrations_of
from app.tenancy import acting_as

if TYPE_CHECKING:
    from app.container import Container

logger = logging.getLogger("alpeak.auto_send")

RETRY_FIRST = 120  # seconds before the first retry; doubles each time
RETRY_MAX = 3600


class AutoSender:
    def __init__(self, container: Container,
                 submit: Callable[[Callable[[str], None], str], Any] | None = None) -> None:
        self.c = container
        # How a send is started: on a small thread pool by default; the tests pass a direct
        # call, so a change has reached the provider when the request returns.
        self._submit = submit
        self._pool: ThreadPoolExecutor | None = None
        self._lock = threading.Lock()
        self._queued: set[str] = set()
        self._user_locks: dict[str, threading.Lock] = {}
        self._sent: dict[str, str] = {}  # the plan as last sent in full, per person
        self._retry: dict[str, tuple[float, int]] = {}  # next try, failures in a row

    # ------------------------------------------------------------------ starting a send
    def plan_changed(self, user_id: str) -> None:
        """A plan of `user_id` was just saved: send it now (in the background)."""
        with self._lock:
            if user_id in self._queued:
                return  # a send that hasn't started yet will read this change
            self._queued.add(user_id)
        try:
            self._start(self._run_queued, user_id)
        except RuntimeError:  # the pool is shutting down (the server stops)
            with self._lock:
                self._queued.discard(user_id)

    def _start(self, work: Callable[[str], None], user_id: str) -> None:
        if self._submit is not None:
            self._submit(work, user_id)
            return
        if self._pool is None:
            with self._lock:
                if self._pool is None:
                    self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="auto-send")
        self._pool.submit(work, user_id)

    def _run_queued(self, user_id: str) -> None:
        with self._lock:
            self._queued.discard(user_id)
        with acting_as(user_id):
            try:
                self.send(user_id)
            except Exception:
                logger.exception("auto-send failed for a user")

    # ------------------------------------------------------------------ the send
    def send(self, user_id: str, now: float | None = None) -> None:
        """Bring the workout app in line with the person's current plan, if it differs
        from what was last sent and no retry wait is running. One send per person at a
        time; a second caller waits and then sends only what is still different."""
        with self._lock:
            lock = self._user_locks.setdefault(user_id, threading.Lock())
        with lock:
            self._send(user_id, time.monotonic() if now is None else now)

    def _send(self, user_id: str, now: float) -> None:
        c = self.c
        from app import entitlements

        # Sending the programme to a workout app is part of a membership (app.entitlements).
        target = integrations_of(c).auto_target(user_id) if entitlements.has(
            c.repo, user_id, c.settings, entitlements.Entitlement.sync) else None
        if target is None:
            self._sent.pop(user_id, None)
            self._retry.pop(user_id, None)
            return
        latest = c.sync_jobs.latest(user_id)
        if latest is not None and latest.running:
            return
        from app.coach import access, red_flags, use_clock
        from app.coach.consent import has_consented
        from app.tenancy import runs_own_server

        if not runs_own_server(user_id) and (
                not has_consented(c.repo, user_id) or not access.is_active(c.repo, user_id)
                or access.is_paused(c.repo, user_id)):
            return  # the same people the scheduler leaves alone
        if use_clock.is_idle(c.repo, user_id):
            return
        if red_flags.plan_pause(c.repo.get_user_model(user_id)) is not None:
            return
        plans = c.repo.list_plans(user_id)
        if not plans:
            return
        plan = plans[-1]
        shape = hashlib.sha256(
            (target.name + date.today().isoformat() + plan.model_dump_json()).encode()).hexdigest()
        if self._sent.get(user_id) == shape:
            return
        retry_at, failures = self._retry.get(user_id, (0.0, 0))
        if now < retry_at:
            return
        try:
            results = target.push_plan(plan, dry_run=False)
        except Exception:  # noqa: BLE001 - logged with its trace on the first failure in a row
            self._failed(user_id, now, failures, target.name, "", trace=True)
            return
        failed = [r for r in results if r.status == "error"]
        if failed:
            self._failed(user_id, now, failures, target.name,
                         f"{len(failed)} of {len(results)}: {failed[0].detail}")
            return
        self._sent[user_id] = shape
        self._retry.pop(user_id, None)
        changed = [r for r in results if r.changed and r.status in ("scheduled", "uploaded")]
        if changed or failures:
            logger.info("%s auto-send: %d changed%s", target.name, len(changed),
                        f" (after {failures} failed tries)" if failures else "")

    def _failed(self, user_id: str, now: float, failures: int, target: str, detail: str,
                *, trace: bool = False) -> None:
        wait = min(RETRY_FIRST * 2 ** failures, RETRY_MAX)
        self._retry[user_id] = (now + wait, failures + 1)
        log = logger.warning if failures == 0 else logger.info
        log("%s auto-send failed%s; next try in %d min", target,
            f" ({detail})" if detail else "", wait // 60, exc_info=trace and failures == 0)

    def shutdown(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
