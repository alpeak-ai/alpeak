"""Background scheduler for the automated daily sync of every connected provider (Phase 1.2).

Runs periodic tasks using asyncio on a background thread to avoid blocking the main
event loop. Tasks are best-effort — failures are logged but don't crash the scheduler.

Current tasks:
- Daily pull of each connected provider, e.g. Garmin (every morning ~6am, or right after startup on a fresh deployment):
  the first pull runs the bounded ~12-month backfill and rebuilds the AthleteProfile
  from the ingested history (DESIGN.md §7 Phase A); later pulls cover the last 3 days,
  fold them into the plan, trigger crystallization, run medium-loop adaptation
- Crystallization (after each pull)
- Auto-send (every minute): plan changes go to the connected workout target (the Garmin
  calendar) within a minute or two of the last edit, for connections whose "Sync
  automatically" switch is on. A burst of edits (or an edit, then Undo) goes out once,
  when the plan has been still for a minute; a refused or failed send waits longer
  each time before it tries again, so a busy or broken connection is never hammered
- Periodic knowledge synthesis (checked daily after the pull, runs on its weekly cadence):
  bounded synthesis over new observations, queued in the curation gate for manual review
  (DESIGN.md §9 long loop; `app/knowledge/periodic.py`)

This is designed to gracefully handle: no provider connected, network failures,
no plan existing yet, etc.

Several API copies can share one database (a rolling deploy runs the old and the new
copy side by side for a few seconds): only the copy holding the store's scheduler lease
does any of this, and the day each job last ran is stored, so a restart or a deploy
never runs the day's work twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from datetime import UTC, date, datetime, timedelta

from app import i18n_content, roles
from app.coach import allowance, pull_sync
from app.coach.feed import MAIN_CONVERSATION_ID, analysis_done_message, post_assistant_message
from app.container import Container
from app.i18n import _, ngettext, use
from app.integrations.registry import Provider, integrations_of
from app.models import SINGLE_USER_ID, Feature, SchedulerState
from app.tenancy import acting_as, runs_own_server

logger = logging.getLogger("alpeak.scheduler")

# How often the loop wakes (seconds): the auto-send runs every wake, so plan changes reach
# the watch within a minute or two; the rest runs every _FULL_INTERVAL and the daily jobs
# once a day whatever these are.
_CHECK_INTERVAL = 60
_FULL_INTERVAL = 300  # every 5 minutes

# Auto-send: a plan is sent once it has been unchanged this long (seconds), so a burst of
# edits goes out as one send; a failed send waits _RETRY_FIRST, doubling up to _RETRY_MAX.
_QUIET = 60
_RETRY_FIRST = 120
_RETRY_MAX = 3600

# The hour of day (0-23) to trigger the daily pull
_PULL_HOUR = 6  # 6am
_CHECK_IN_HOUR = 9  # check-ins go out mid-morning, not at dawn
_EVENING_HOUR = 17  # UTC: early evening in Europe, for "tomorrow" notes

# A copy without the lease checks this often whether it can take the jobs over (the
# copy holding it stopped), so a deploy never leaves the jobs unattended for long.
_STANDBY_INTERVAL = 60


class BackgroundScheduler:
    """Lightweight asyncio-based background task runner.

    Started during FastAPI lifespan startup; cancelled on shutdown.
    """

    def __init__(self, container: Container) -> None:
        self.container = container
        self._task: asyncio.Task | None = None
        self._next_full = 0.0  # monotonic time the 5-minute work is due again
        # Auto-send, per user, in memory (a restart forgets it: the target only sends what
        # differs from what it holds, so the first look after one costs nothing):
        self._sent: dict[str, str] = {}  # the plan as last sent in full
        self._seen: dict[str, tuple[str, float]] = {}  # the plan as last seen, and since when
        self._retry: dict[str, tuple[float, int]] = {}  # next try, failures in a row

    def start(self) -> None:
        """Start the background loop (called from lifespan startup)."""
        if self._task is not None:
            return
        self._task = asyncio.create_task(self._loop())
        logger.info("background scheduler started")

    async def stop(self) -> None:
        """Cancel the background loop (called from lifespan shutdown)."""
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
        # Hand the jobs to the copy that replaces this one right away.
        try:
            self.container.repo.release_scheduler_lease()
        except Exception:
            logger.warning("releasing the scheduler lease failed", exc_info=True)
        logger.info("background scheduler stopped")

    def _state(self) -> SchedulerState:
        return self.container.repo.get_scheduler_state() or SchedulerState()

    def _mark(self, **days: date) -> None:
        """Store the day a job ran (read fresh, so the other field is never rolled back)."""
        state = self._state().model_copy(update=days)
        state.updated_at = datetime.now(UTC)
        self.container.repo.save_scheduler_state(state)

    async def _loop(self) -> None:
        """Main loop: check every interval if it's time to pull."""
        while True:
            interval = _CHECK_INTERVAL
            try:
                if await asyncio.to_thread(self._tick):
                    interval = _STANDBY_INTERVAL
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("scheduler loop error")
            await asyncio.sleep(interval)

    def _tick(self) -> bool:
        """One check: run what is due. True when another copy holds the lease (this one
        stands by and checks again soon). Runs in a worker thread: the providers' network
        calls block, and the first sync's backfill can take minutes."""
        if not self.container.repo.hold_scheduler_lease():
            return True
        self._run_auto_send()
        if time.monotonic() >= self._next_full:
            self._next_full = time.monotonic() + _FULL_INTERVAL
            self._run_due(datetime.now(UTC))
        return False

    def _run_due(self, now: datetime) -> None:
        today = now.date()
        state = self._state()
        self._run_test_member_sweep(now)
        self._run_push_outbox(now)
        # Pull once per day at the configured hour — or shortly after startup when this
        # deployment has never synced, so a fresh deployment shows Garmin data
        # immediately instead of waiting for 6am.
        never_synced = any(
            not any(p.last_sync_status(uid) for p in integrations_of(self.container).sources(uid))
            and integrations_of(self.container).sources(uid)
            for uid in self._user_ids()
        )
        if state.last_pull_day != today and (now.hour >= _PULL_HOUR or never_synced):
            logger.info("daily pull starting (last: %s)", state.last_pull_day)
            self._run_daily_pull()
            self._run_push_top_up()
            self._run_recovery_ease(today=today)
            self._mark(last_pull_day=today)
        # At most one synthesis check a day (after the pull, so new observations are in);
        # the cadence inside decides whether it actually runs. Marked before running so a
        # failing provider is retried tomorrow, not hourly.
        if state.last_synthesis_check_day != today and now.hour >= _PULL_HOUR:
            self._mark(last_synthesis_check_day=today)
            self._run_identity_deletions()
            self._run_join_upkeep()
            self._run_periodic_synthesis()
        # Check-ins (app/coach/check_ins.py): once a day, mid-morning, after the pull so
        # the day's recovery numbers and workouts are in.
        if state.last_check_in_day != today and now.hour >= _CHECK_IN_HOUR:
            self._mark(last_check_in_day=today)
            self._run_check_ins(today=today)
        # The evening before a later-chosen first workout: one note (app/coach/start_day.py).
        if state.last_evening_day != today and now.hour >= _EVENING_HOUR:
            self._mark(last_evening_day=today)
            self._run_evening(today=today)

    def _run_evening(self, user_id: str | None = None, *, today: date | None = None) -> None:
        day = today or date.today()
        self._for_each_user(lambda uid: self._evening_for(uid, day), user_id)

    def _evening_for(self, user_id: str, today: date) -> None:
        from app.coach import start_day

        c = self.container
        plans = c.repo.list_plans(user_id)
        if plans:
            start_day.send_eve_note(c.settings, c.repo, c.repo.get_user_model(user_id),
                                    plans[-1], today=today)

    def _run_recovery_ease(self, user_id: str | None = None, *, today: date | None = None) -> None:
        """After the morning pull: a rough night in the health data eases today's workout
        (app/coach/recovery_ease.py, behind its feature switch)."""
        from app.coach import recovery_ease

        day = today or date.today()
        self._for_each_user(lambda uid: recovery_ease.ease_from_data(self.container, uid, today=day),
                            user_id)

    def _run_check_ins(self, user_id: str | None = None, *, today: date | None = None) -> None:
        day = today or date.today()
        self._for_each_user(lambda uid: self._check_in_for(uid, day), user_id)

    def _check_in_for(self, user_id: str, today: date) -> None:
        """A plan that ended: the next one (app/coach/next_plan.py). Else the coach's
        check-in that's due for `user_id`'s current plan, if any."""
        from app import i18n, push
        from app.coach import check_ins, comeback_mail, missed_week, next_plan, push_news

        c = self.container
        plans = c.repo.list_plans(user_id)
        if not plans:
            return
        user = c.repo.get_user_model(user_id)
        # Ten days away: one email from the coach, the next workout is ready
        # (app/coach/comeback_mail.py).
        comeback_mail.send_if_due(c.settings, c.repo, user, plans[-1])
        built = next_plan.maybe_build(c.repo, c.catalog, user, plans[-1], today)
        if built is not None:
            with i18n.use(user.locale):
                text = push_news.next_plan(built, bool(next_plan.feedback(plans[-1])))
            push.queue(c.settings, c.repo, user_id, push.WEEK, text, route="/plan")
            return
        # A workout missed yesterday is moved first (app/coach/missed_week.py); its message
        # is the coach's word for the day, so no check-in comes on top of it.
        moved = missed_week.rearrange(c.repo, c.catalog, user, plans[-1], today)
        if moved is not None:
            with i18n.use(user.locale):
                text = push_news.moved(moved.from_day, moved.to_day, today)
            push.queue(c.settings, c.repo, user_id, push.WEEK, text, route="/today")
            return
        asked = check_ins.ask(c.repo, c.catalog, user, plans[-1], today)
        if asked is not None:
            with i18n.use(user.locale):
                text = push_news.check_in(asked.kind)
            if text is not None:
                push.queue(c.settings, c.repo, user_id, push.QUESTION, text, route="/coach")

    def _run_push_outbox(self, now: datetime) -> None:
        """Phone notifications whose hour has come (app/push.py): every wake."""
        from app import push

        if not push.enabled(self.container.settings):
            return

        def _one(uid: str) -> None:
            user = self.container.repo.get_user_model(uid)
            if user.push_outbox:
                push.flush(self.container.settings, self.container.repo, user, now)

        self._for_each_user(_one, None)

    def _user_ids(self) -> list[str]:
        """Everyone the daily work runs for: every user with stored state, and on a server
        without sign-in its one user (who may have none yet)."""
        try:
            ids = set(self.container.repo.list_user_ids())
        except Exception:
            logger.exception("listing users failed")
            ids = set()
        if runs_own_server(SINGLE_USER_ID):
            ids.add(SINGLE_USER_ID)
        return sorted(ids)

    def _for_each_user(self, work, user_id: str | None) -> None:
        """Run `work(uid)` for `user_id`, or for every user when None, each on that user's
        behalf (LLM metering) and isolated: one user's failure never stops the others.
        Someone who hasn't agreed to the privacy notice, or took their OK back, or isn't
        let in yet, is skipped: no sync, no AI review, nothing (app.coach.consent,
        app.coach.access). An account deleted while its work ran is swept up after."""
        from app.coach import access, my_data
        from app.coach.consent import has_consented

        repo = self.container.repo
        for uid in [user_id] if user_id is not None else self._user_ids():
            if not runs_own_server(uid) and (
                    not has_consented(repo, uid) or not access.is_active(repo, uid)
                    or access.is_paused(repo, uid)):
                continue
            with acting_as(uid):
                try:
                    work(uid)
                except Exception:
                    logger.exception("scheduled %s failed for a user", getattr(work, "__name__", "work"))
                finally:
                    my_data.sweep_after_work(self.container, uid)

    def _away(self, user_id: str) -> bool:
        """A month or more since the person last used the app (app.coach.use_clock)."""
        from app.coach import use_clock

        if use_clock.is_idle(self.container.repo, user_id):
            logger.info("skipping sync for a person away a month or more")
            return True
        return False

    def _run_daily_pull(self, user_id: str | None = None) -> None:
        self._for_each_user(self._daily_pull_for, user_id)

    def _daily_pull_for(self, user_id: str) -> None:
        """Ingest every connected provider's data (bounded backfill on its first sync,
        else the last 3 days), rebuild the profile from the observation store, and fold
        recent activities into plans.

        Synchronous on purpose: the providers' network calls are blocking, so the caller
        must run this via `asyncio.to_thread` (see `_loop`) to keep the event loop free.

        Skipped for someone who hasn't used the app for a month (app.coach.use_clock):
        syncing stops while they're away and picks up when they come back."""
        c = self.container
        if self._away(user_id):
            return
        # Only connections left on "Sync automatically"; the others wait for a tap on Sync.
        sources = integrations_of(c).auto_sources(user_id)
        if not sources:
            # Nothing connected is not a failure: the Integrations page says so.
            logger.debug("no provider connected — skipping daily pull")
            return

        # Report into a sync job so the UI can show a scheduled pull (the first one is
        # the ~12-month backfill, minutes long) like a manual sync.
        from app.coach.sync_jobs import SyncAlreadyRunning

        # Written in the person's saved language: no request says which one.
        with use(c.repo.get_user_model(user_id).locale):
            try:
                job = c.sync_jobs.start("import", user_id, trigger="scheduled")
            except SyncAlreadyRunning:
                logger.info("a sync is already running — skipping this daily pull")
                return
            try:
                self._daily_pull(job, sources, user_id)
            except Exception as exc:  # the job must end, whatever broke
                logger.exception("daily pull crashed")
                from app.coach.sync_runner import crash_text

                job.fail(crash_text(user_id, exc))
            finally:
                if job.running:
                    job.complete(job.summary or _("Daily sync done"))

    def _daily_pull(self, job, sources: list[Provider], user_id: str) -> None:
        from app.coach.sync_runner import explain_sync_error, failure_text

        c = self.container
        end = date.today()
        start = end - timedelta(days=3)

        # Ingest activities + recovery into the observation store — independent of plans,
        # so health data lands even before the first plan exists. A provider's first pull
        # after it is connected runs the bounded historical backfill (DESIGN.md §7 Phase
        # A); later pulls are incremental over the recent window. One provider failing
        # doesn't stop the others.
        added: list = []
        ok_sources: list[Provider] = []
        backfilled = False
        failures: list[tuple[Provider, str]] = []
        for p in sources:
            try:
                if p.is_backfill_complete(user_id):
                    added.extend(p.pull_and_store_observations(user_id, start, end, progress=job))
                else:
                    job.begin("activities", _("First sync: up to 12 months of history"))
                    added.extend(p.sync_with_backfill(user_id, progress=job))
                    backfilled = True
                ok_sources.append(p)
            except Exception as exc:
                logger.exception("%s observation ingest failed", p.name)
                reason = explain_sync_error(exc, p)
                failures.append((p, reason))
                p.record_last_sync(user_id, ok=False, detail=f"ingest failed: {reason}")
        if not ok_sources:
            job.fail(failure_text(failures))
            return
        for p, reason in failures:
            job.warn(f"{p.display_name}: {reason}", stage="activities")
        ingest_detail = f"{len(added)} observation(s) ingested" + (" (initial backfill)" if backfilled else "")
        # What the person reads: no counts of data points (product rule: no internals).
        shown = _("History brought in") if backfilled else _("Up to date")
        job.finish("activities")
        job.finish("recovery", _("Updated") if added else _("Nothing new"))

        def _record_ok(detail: str) -> None:
            for p in ok_sources:
                p.record_last_sync(user_id, ok=True, detail=detail)

        # Deep analysis + profile build over everything ingested so far, so a connected
        # account yields a populated AthleteProfile out of the box (DESIGN.md §7, §11).
        analysis_detail = self._analyze_and_build_profile(added, job=job, user_id=user_id)
        detail_parts = [ingest_detail]
        if analysis_detail:
            detail_parts.append(analysis_detail)

        # Tell the user in chat that the analysis is done and what it learned — posted to
        # the main conversation the chat UI displays (DESIGN.md §3, §11).
        analysis_msg = analysis_done_message(
            c.repo, user_id, observations_ingested=len(added), ingest_detail=ingest_detail
        )
        if analysis_msg:
            post_assistant_message(c.repo, analysis_msg, user_id=user_id)
            # The history sets the starting weights ahead, and Today says so once.
            from app.coach import history_note

            history_note.after_history(c.repo, user_id, analysis_msg)

        try:
            plans = c.repo.list_plans(user_id)
        except Exception:
            logger.exception("failed to list plans for daily pull")
            plans = []

        if not plans:
            logger.info("no plans to sync")
            job.skip("plan", _("No plan yet"))
            job.complete(shown)
            _record_ok("; ".join(detail_parts + ["no plans to fold into"]))
            return

        # The recent workouts of every provider that synced, fetched once for all plans.
        job.begin("plan")
        activities: list = []
        for p in ok_sources:
            if "workouts" not in p.capabilities:
                continue
            try:
                activities.extend(p.pull_activities(start, end))
            except Exception as exc:
                logger.exception("%s pull_activities failed", p.name)
                reason = explain_sync_error(exc, p)
                job.warn(_("Couldn't match workouts to your plan: {reason}", reason=reason), stage="plan")
                p.record_last_sync(user_id, ok=False, detail=f"pull failed: {reason}")

        from app.data.dedupe import unique_activities

        activities, same_as = unique_activities(activities, c.repo, user_id)
        matched_total = 0
        for plan in plans:
            # Version-checked write (compare-and-set): a concurrent chat/log write that
            # landed between our read and this save is not clobbered — update_plan
            # reloads and retries on the fresh plan (DESIGN.md §4).
            from app.coach import plan_service
            from app.data.repository import PlanVersionConflict

            report: pull_sync.MatchReport | None = None

            def _fold(p, _activities=activities) -> None:
                nonlocal report
                report = pull_sync.apply_activities(p, _activities, same_as)

            try:
                plan = plan_service.update_plan(c.repo, plan.id, _fold)
            except PlanVersionConflict:
                logger.info("plan %s changed concurrently — pull fold retried past limit", plan.id)
                continue
            if report is not None:
                matched_total += report.matched_sessions
            if report is not None and report.matched_sessions:
                try:
                    c.memory.crystallize(user_id, "scheduler")
                except Exception:
                    logger.exception("crystallization failed after pull")

                try:
                    self._post_pull_review(plan, report)
                except Exception:
                    logger.exception("post-pull review failed for plan %s", plan.id)

                logger.info(
                    "plan %s: %d sessions matched (%d rescheduled), %d actuals written, "
                    "%d unmatched",
                    plan.id,
                    report.matched_sessions,
                    report.rescheduled,
                    report.actuals_written,
                    report.unmatched_activities,
                )
            else:
                logger.debug("plan %s: no new activities matched", plan.id)

            try:
                self._forecast_upkeep(plan)
            except Exception:
                logger.exception("forecast upkeep failed for plan %s", plan.id)

        matched_line = ngettext("{n} workout matched", "{n} workouts matched", matched_total)
        job.finish("plan", matched_line)
        job.complete(f"{shown} · {matched_line}" if matched_total else shown)
        _record_ok("; ".join(detail_parts + [f"{len(plans)} plan(s) checked"]))

    def _run_push_top_up(self, user_id: str | None = None) -> None:
        self._for_each_user(self._push_top_up_for, user_id)

    def _push_top_up_for(self, user_id: str) -> None:
        """Roll the push window forward on the provider that receives workouts (DESIGN.md
        §9 push): delete the app's workouts for sessions that have passed and push the
        next upcoming ones, so the watch always holds the coming sessions without hitting
        the provider's workout cap.

        Runs only once the user has sent a plan (the app owns workouts there) and that
        provider can still receive workouts. Blocking — run via `asyncio.to_thread`.
        Skipped like the daily pull while the person is away a month."""
        c = self.container
        if self._away(user_id):
            return
        target = integrations_of(c).auto_target(user_id)
        if target is None:
            return
        from app.coach import red_flags

        if red_flags.plan_pause(c.repo.get_user_model(user_id)) is not None:
            return  # the plan is on hold for a health reason: nothing new on the watch
        try:
            plan_ids = target.pushed_plan_ids(user_id)
            plan = c.repo.get_plan(plan_ids[-1]) if plan_ids else None
            if plan is None:
                return
            results = target.push_plan(plan, dry_run=False)
        except Exception:
            logger.exception("%s push top-up failed", target.name)
            return
        failed = [r for r in results if r.status == "error"]
        if failed:
            logger.warning(
                "%s push top-up: %d of %d session(s) failed (%s)",
                target.name, len(failed), len(results), failed[0].detail,
            )
        else:
            logger.info("%s push top-up: %d session(s) in the window", target.name, len(results))

    def _run_auto_send(self, user_id: str | None = None, now: float | None = None) -> None:
        at = time.monotonic() if now is None else now
        self._for_each_user(lambda uid: self._auto_send_for(uid, at), user_id)

    def _auto_send_for(self, user_id: str, now: float) -> None:
        """Bring the workout target in line with the current plan when it changed (a coach
        edit, a move, an Undo, a new plan) or the window rolled to a new day, so the watch
        follows the plan without a tap on Sync. The target compares each workout with what
        it last sent and only calls out for the ones that differ.

        Sent once the plan has been still for _QUIET seconds, so a burst of edits goes out
        once. A failed send (the provider busy, a sign-in gone) is retried after a wait
        that doubles each time, up to an hour; only the first failure in a row is logged
        as a warning. Skipped while a sync runs (it sends too), while the person is away a
        month, and while the plan is on hold."""
        c = self.container
        target = integrations_of(c).auto_target(user_id)
        if target is None:
            self._forget_auto_send(user_id)
            return
        latest = c.sync_jobs.latest(user_id)
        if latest is not None and latest.running:
            return
        from app.coach import red_flags, use_clock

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
        seen = self._seen.get(user_id)
        if seen is None or seen[0] != shape:
            self._seen[user_id] = (shape, now)
            if seen is not None:
                return  # just changed: wait until it has been still for _QUIET
        elif now - seen[1] < _QUIET:
            return
        retry_at, failures = self._retry.get(user_id, (0.0, 0))
        if now < retry_at:
            return
        try:
            results = target.push_plan(plan, dry_run=False)
        except Exception:  # noqa: BLE001 - logged with its trace on the first failure in a row
            self._auto_send_failed(user_id, now, failures, target.name, "", trace=True)
            return
        failed = [r for r in results if r.status == "error"]
        if failed:
            self._auto_send_failed(user_id, now, failures, target.name,
                                   f"{len(failed)} of {len(results)}: {failed[0].detail}")
            return
        self._sent[user_id] = shape
        self._retry.pop(user_id, None)
        changed = [r for r in results if r.changed and r.status in ("scheduled", "uploaded")]
        if changed or failures:
            logger.info("%s auto-send: %d changed%s", target.name, len(changed),
                        f" (after {failures} failed tries)" if failures else "")

    def _auto_send_failed(self, user_id: str, now: float, failures: int, target: str,
                          detail: str, *, trace: bool = False) -> None:
        wait = min(_RETRY_FIRST * 2 ** failures, _RETRY_MAX)
        self._retry[user_id] = (now + wait, failures + 1)
        # The first failure in a row is a warning (with the error when one was raised);
        # the retries after it only say they're still failing.
        log = logger.warning if failures == 0 else logger.info
        log("%s auto-send failed%s; next try in %d min", target,
            f" ({detail})" if detail else "", wait // 60, exc_info=trace and failures == 0)

    def _forget_auto_send(self, user_id: str) -> None:
        self._sent.pop(user_id, None)
        self._seen.pop(user_id, None)
        self._retry.pop(user_id, None)

    def _run_identity_deletions(self) -> None:
        """Retry deleting sign-ins at the provider that an account delete couldn't reach."""
        from app.coach import my_data

        try:
            pending = my_data.retry_identity_deletions(self.container)
        except Exception:
            logger.exception("retrying sign-in deletions failed")
            return
        if pending:
            logger.warning("%d deleted account(s) still have a sign-in at the provider", pending)

    def _run_test_member_sweep(self, now: datetime) -> None:
        """Erase the admins' throwaway test members once their day is up."""
        from app.coach import test_member

        try:
            test_member.sweep(self.container, now)
        except Exception:
            logger.exception("test member sweep failed")

    def _run_join_upkeep(self) -> None:
        """Let waiting people in while the day's cap allows ("anyone" mode); remove those
        who waited too long (app.coach.access)."""
        from app.coach import access

        try:
            access.daily_upkeep(self.container)
        except Exception:
            logger.exception("join upkeep failed")
        # Gifts whose day has come go to the person they're for (app/billing/gifts.py).
        from app.billing import gifts

        try:
            gifts.send_due(self.container.repo, self.container.settings, date.today())
        except Exception:
            logger.exception("sending gifts failed")

    def _run_periodic_synthesis(self, user_id: str | None = None) -> None:
        self._for_each_user(self._periodic_synthesis_for, user_id)

    def _periodic_synthesis_for(self, user_id: str) -> None:
        """Bounded periodic synthesis into the curation gate. Best-effort: logged, never
        fatal. Blocking (one LLM call) — run via `asyncio.to_thread`."""
        from app.knowledge.periodic import run_periodic_synthesis

        c = self.container
        if not roles.is_admin(user_id, c.repo):
            # Insights wait for an admin's review, so a member's would show the admins
            # their health data: synthesis runs on admins' own data only, until a member
            # can review their own.
            return
        if not allowance.allows(c.repo, user_id, c.settings, Feature.synthesis):
            logger.debug("knowledge synthesis skipped: no LLM key or allowance")
            return
        try:
            report = run_periodic_synthesis(
                repo=c.repo, synthesizer=c.synthesizer, gate=c.curation,
                user_id=user_id, settings=c.settings,
            )
        except Exception:
            logger.exception("periodic knowledge synthesis failed")
            return
        if report.ran:
            logger.info(
                "knowledge synthesis: %d insight(s), %d queued for review, %d auto-approved",
                report.insights, report.queued, report.auto_approved,
            )
        else:
            logger.debug("knowledge synthesis skipped: %s", report.reason)

    def _analyze_and_build_profile(
        self, new_observations: list | None = None, job=None, user_id: str = SINGLE_USER_ID,
    ) -> str:
        """Run the deterministic extractors over the stored observations and rebuild the
        AthleteProfile, then hand the newly ingested data + current profile to the LLM for
        suggested trait updates (DESIGN.md §7 Phase A step 3, §11 deep analysis on sync).

        Returns a short summary for the last-sync status shown on the Settings page.
        Best-effort: a failure is logged and reported as an empty detail, never fatal.
        """
        from app.coach.profile import ProfileService
        from app.coach.profile_suggester import suggest_profile_updates
        from app.data.observation import ObservationQuery

        c = self.container
        if job is not None:
            job.begin("profile")
        try:
            n_obs = len(c.repo.query_observations(ObservationQuery(user_id=user_id)))
            svc = ProfileService(c.repo)
            profile = svc.build_profile(user_id)
            detail = f"profile built from {n_obs} observation(s), {len(profile.traits)} trait(s)"
            if job is not None:
                if svc.last_failed_extractors:
                    logger.warning("profile extractors failed: %s", ", ".join(svc.last_failed_extractors))
                    job.warn(_("Some of your profile couldn't be updated this time."), stage="profile")
                job.finish("profile", _("Updated"))
                coach_ok = allowance.allows(c.repo, user_id, c.settings, Feature.profile_suggestion)
                if c.settings.llm_offline:
                    job.skip("coach", _("The coach isn't available right now"))
                elif not coach_ok:
                    job.skip("coach", _("Paused until next month"))
                elif not new_observations:
                    job.skip("coach", _("No new data"))
                else:
                    job.begin("coach")
            errors: list[str] = []
            applied = suggest_profile_updates(
                settings=c.settings, gateway=c.gateway, repo=c.repo,
                user_id=user_id, new_observations=new_observations or [],
                errors=errors,
            )
            if job is not None and coach_ok and new_observations:
                if errors:
                    logger.warning("coach review failed: %s", errors[0])
                    job.warn(_("The coach couldn't look over your new data this time."), stage="coach")
                job.finish("coach", ngettext("{n} suggestion to confirm", "{n} suggestions to confirm", len(applied))
                           if applied else _("Nothing new"))
            if applied:
                detail += f"; {len(applied)} profile suggestion(s) proposed"
            return detail
        except Exception:
            logger.exception("profile build after ingest failed")
            if job is not None:
                job.warn(_("Your profile couldn't be updated this time."), stage="profile")
            return ""

    def _post_pull_review(self, plan, report: pull_sync.MatchReport) -> None:
        """Generate a chat message summarizing the pull results (Phase 1.3)."""
        lines: list[str] = []
        if report.matched_sessions == 1:
            session = next(s for s in plan.all_sessions() if s.status.value == "done")
            latest = None
            for p in session.prescriptions:
                if p.actuals:
                    a = p.actuals[-1]
                    if a.rpe:
                        latest = _("{exercise}: effort {rpe} out of 10", exercise=p.display_name, rpe=a.rpe)
                        break
            if latest:
                lines.append(_("Noticed you completed your **{focus}** workout. {latest}. How did it feel?",
                               focus=i18n_content.focus_name(session.focus), latest=latest))
            else:
                lines.append(_("Good work: your **{focus}** workout is marked done!",
                               focus=i18n_content.focus_name(session.focus)))
        elif report.matched_sessions > 1:
            lines.append(_("I've logged {n} workouts you did from your watch.", n=report.matched_sessions))
            if report.rescheduled:
                lines.append(ngettext("({n} was done on a different day, so I moved it in your plan.)",
                                      "({n} were done on a different day, so I moved them in your plan.)",
                                      report.rescheduled))
            lines.append(_("Nice work!"))

        if not lines:
            return

        # Post to the main conversation so the chat UI actually shows it (deduped against
        # an exact repeat).
        msg = "\n\n".join(lines)
        posted = post_assistant_message(
            self.container.repo, msg, conversation_id=MAIN_CONVERSATION_ID, user_id=plan.user_id
        )
        if posted is not None:
            logger.info("posted auto-review for plan %s", plan.id)

    def _forecast_upkeep(self, plan) -> None:
        """Forecasts (DESIGN.md §9): give a block built before forecasts existed its
        forecast, and once a block is over post its review (predicted vs lifted) once."""
        from datetime import date

        from app.coach import forecast, plan_service

        c = self.container
        if not plan.blocks:
            return
        block = plan.blocks[0]
        if not block.forecasts and not forecast.block_finished(plan, date.today()):
            made = forecast.forecasts_of(plan, c.repo, c.catalog)
            if made:
                def _put(p, _made=made) -> None:
                    p.blocks[0].forecasts = _made

                plan = plan_service.update_plan(c.repo, plan.id, _put)
                block = plan.blocks[0]
        if block.forecast_reviewed or not block.forecasts:
            return
        items = forecast.review(plan, block.forecasts, forecast.history_for(c.repo, plan.user_id, plan),
                                c.catalog)
        if items is None:
            return
        msg = forecast.review_message(items)
        if msg:
            post_assistant_message(
                c.repo, msg, conversation_id=MAIN_CONVERSATION_ID, user_id=plan.user_id
            )

        def _mark(p) -> None:
            p.blocks[0].forecast_reviewed = True

        plan_service.update_plan(c.repo, plan.id, _mark)


