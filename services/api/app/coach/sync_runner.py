"""The work behind a sync job, reporting each stage into a `SyncJob` (DESIGN.md §9, §11).

`run_sync` is the athlete's one Sync, both ways. People don't know or care whether data
goes in or out, so one tap does everything, and a second tap does as little as possible:

1. From every connected provider (`IntegrationRegistry` sources), fetch what is new:
   activities and recovery since that provider's last sync (a few days of overlap, for
   late watch uploads and last night's sleep), or the last `days` and the plan's dates
   the first time. Already-stored data is never stored twice.
2. Fold strength workouts into the plan, rebuild the profile and run the LLM review,
   each only when something new came in.
3. Bring the watch up to date with the plan (the provider that receives workouts): the
   rolling window there is checked, and only workouts that changed, are missing or are
   past are sent or removed. An unchanged plan sends nothing.

One provider failing is a warning while another one synced. `run_push` only sends the
plan (or one workout). Both always end the job (`complete` or `fail`), so the UI never
waits on a job that silently died.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date, timedelta
from typing import TYPE_CHECKING

from app.coach import allowance, red_flags
from app.data.dedupe import unique_activities
from app.integrations.registry import integrations_of
from app.models import ActivityKind, Feature, ObservationKind
from app.tenancy import acting_as

if TYPE_CHECKING:
    from app.container import Container
    from app.integrations.base import PushResult
    from app.integrations.registry import Provider
    from app.models import Plan

    from .sync_jobs import SyncJob

logger = logging.getLogger("ai-gym-coach.sync")

_MAX_WINDOW_DAYS = 365
# A sync re-reads this many days before the provider's last one: a watch can upload a
# workout to its service a day or two late, and today's sleep/recovery fills in later.
OVERLAP_DAYS = 3

NOTHING_CONNECTED = "Nothing connected yet. Connect your watch or app in Settings → Integrations."
NO_WORKOUT_TARGET = "Connect a watch in Settings → Integrations to send workouts to it."
UP_TO_DATE = "Everything's up to date"


def explain_sync_error(exc: BaseException, provider: Provider | None = None) -> str:
    """A plain reason for a failed provider call (the UI shows it as is)."""
    if not isinstance(exc, Exception):
        return type(exc).__name__
    if provider is not None:
        return provider.explain_error(exc)
    return str(exc) or type(exc).__name__


def _plural(n: int, word: str) -> str:
    if n == 1:
        return f"{n} {word}"
    consonant_y = word.endswith("y") and word[-2:-1] not in ("a", "e", "i", "o", "u")
    return f"{n} {word[:-1]}ies" if consonant_y else f"{n} {word}s"


def last_synced_day(c: Container, user_id: str, provider: Provider) -> date | None:
    """The day this provider's activities were last pulled through, if ever."""
    cursor = c.repo.get_sync_cursor(user_id, provider.name, "activities")
    if cursor is None or not cursor.cursor_value:
        return None
    try:
        return date.fromisoformat(cursor.cursor_value[:10])
    except ValueError:
        return None


def pull_start(c: Container, user_id: str, provider: Provider, *, first: date, end: date) -> date:
    """Where this provider's pull starts: a few days before its last sync (however long
    ago, bounded to ~12 months), else `first` (the first sync's window)."""
    last = last_synced_day(c, user_id, provider)
    if last is None:
        return first
    return max(min(last, end) - timedelta(days=OVERLAP_DAYS), end - timedelta(days=_MAX_WINDOW_DAYS))


def run_sync(
    c: Container, job: SyncJob, *, user_id: str, plan_id: str | None = None, days: int = 30
) -> None:
    try:
        # Runs after the response (a background task): meter its LLM calls to this user.
        with acting_as(user_id):
            _run_sync(c, job, user_id=user_id, plan_id=plan_id, days=days)
    except Exception as exc:  # the job must end: an unexpected bug becomes a visible failure
        logger.exception("sync job crashed")
        reason = crash_text(user_id, exc)
        job.fail(reason)
        for p in integrations_of(c).sources(user_id):
            p.record_last_sync(user_id, ok=False, detail=f"sync failed: {reason}")


run_import = run_sync  # the older name


def _run_sync(c: Container, job: SyncJob, *, user_id: str, plan_id: str | None, days: int) -> None:
    from app.coach import plan_service, pull_sync
    from app.coach.feed import analysis_done_message, post_assistant_message
    from app.coach.profile import ProfileService
    from app.coach.profile_suggester import suggest_profile_updates
    from app.data.repository import PlanVersionConflict

    end = date.today()
    first_start = end - timedelta(days=max(1, min(days, _MAX_WINDOW_DAYS)))
    plan = c.repo.get_plan(plan_id) if plan_id else None
    if plan is not None and plan.user_id != user_id:
        plan = None
    # A provider's first pull covers both the ingest window and the plan's dates
    # (matching needs every session date the plan has passed through), bounded to ~12
    # months. Later pulls start just before the provider's last sync.
    first_act_start = first_start
    if plan is not None:
        past = [s.date for s in plan.all_sessions() if s.date <= end]
        if past:
            first_act_start = max(min(first_start, min(past)), end - timedelta(days=_MAX_WINDOW_DAYS))

    # 1. activities, from every connected provider
    sources = integrations_of(c).sources(user_id)
    if not sources:
        job.fail(NOTHING_CONNECTED, stage="activities")
        return
    job.begin("activities")
    activities: list = []
    new_obs: list = []
    synced: list[Provider] = []
    failures: list[tuple[Provider, str]] = []
    windows: dict[str, date] = {}  # provider -> recovery start
    for p in sources:
        act_start = pull_start(c, user_id, p, first=first_act_start, end=end)
        windows[p.name] = pull_start(c, user_id, p, first=first_start, end=end)
        if "workouts" not in p.capabilities:
            synced.append(p)
            continue
        try:
            pulled = p.pull_activities(act_start, end)
        except Exception as exc:
            logger.exception("%s activities pull failed", p.name)
            reason = explain_sync_error(exc, p)
            failures.append((p, reason))
            p.record_last_sync(user_id, ok=False, detail=f"sync failed: {reason}")
            continue
        new_obs.extend(p.store_activities(user_id, pulled))
        activities.extend(pulled)
        synced.append(p)
    if not synced:
        job.fail(failure_text(failures), stage="activities")
        return
    for p, reason in failures:
        job.warn(f"{p.display_name}: {reason}", stage="activities")
    # The phone health stores repeat other providers' workouts: each one counts once.
    unique, same_as = unique_activities(activities, c.repo, user_id)
    new_ids = {o.external_id for o in new_obs if o.kind == ObservationKind.activity}
    n_new = sum(1 for a in unique if a.external_id in new_ids)
    n_strength = sum(1 for a in unique if a.kind == ActivityKind.strength and a.external_id in new_ids)
    job.finish("activities", (f"{_plural(n_new, 'new activity')} · {n_strength} strength"
                              if n_new else "Nothing new"))

    # 2. recovery (per-day, since the last sync; a missing day is a warning, not a failure)
    recovery_days = 0
    for p in synced:
        if "recovery" in p.capabilities:
            start = windows[p.name]
            recovery_days = max(recovery_days, (end - start).days + 1)
            new_obs.extend(p.pull_and_store_recovery(user_id, start, end, progress=job))
    job.finish("recovery", f"{_plural(recovery_days, 'day')} checked")

    # 3. plan
    matched = 0
    rescheduled = 0
    folded = True
    if plan is None:
        job.skip("plan", "No plan yet")
    elif not unique:
        job.skip("plan", "No new workouts")
    else:
        job.begin("plan")
        report = pull_sync.MatchReport()

        def _fold(p: Plan) -> None:
            nonlocal report
            report = pull_sync.apply_activities(p, unique, same_as)

        try:
            plan = plan_service.update_plan(c.repo, plan.id, _fold)
            matched = report.matched_sessions
            rescheduled = report.rescheduled
            detail = (f"{_plural(matched, 'workout')} matched · {_plural(report.actuals_written, 'set')} logged"
                      if matched else "No new workouts to match")
            if report.rescheduled:
                detail += f" · {report.rescheduled} moved to the day you trained"
            if report.repaired:
                detail += f" · {_plural(report.repaired, 'workout')} wrongly marked done put back"
            job.finish("plan", detail)
        except PlanVersionConflict:
            folded = False
            job.warn("The plan changed during the sync; sync again to match workouts.", stage="plan")
            job.finish("plan", "Skipped: plan changed meanwhile")
    if folded:
        # The next sync starts from here. Not when the workouts couldn't be matched: the
        # next one reads them again.
        for p in synced:
            p.advance_cursors(user_id, end)

    # 4. profile (only when something came in: nothing new leaves it as it is)
    if not new_obs and not matched:
        job.skip("profile", "Nothing new")
    else:
        job.begin("profile")
        svc = ProfileService(c.repo)
        try:
            svc.build_profile(user_id)
            job.finish("profile", "Updated")
        except Exception as exc:
            logger.exception("profile rebuild after sync failed")
            job.warn(f"Profile update failed: {type(exc).__name__}: {exc}", stage="profile")
            job.finish("profile", "Failed", status="warning")
        if svc.last_failed_extractors:
            job.warn(
                "Some profile insights were skipped after an internal error ("
                + ", ".join(svc.last_failed_extractors) + ").",
                stage="profile",
            )

    # 5. coach review (LLM suggestions)
    if c.settings.llm_offline:
        job.skip("coach", "No coach model configured")
    elif not allowance.allows(c.repo, user_id, c.settings, Feature.profile_suggestion):
        job.skip("coach", "Paused until next month")
    elif not new_obs:
        job.skip("coach", "No new data")
    else:
        job.begin("coach")
        errors: list[str] = []
        applied = suggest_profile_updates(
            settings=c.settings, gateway=c.gateway, repo=c.repo,
            user_id=user_id, new_observations=new_obs, errors=errors,
        )
        if errors:
            job.warn(f"Coach review failed: {errors[0]}", stage="coach")
            job.finish("coach", "Failed", status="warning")
        else:
            job.finish("coach", f"{_plural(len(applied), 'suggestion')} to confirm" if applied else "Nothing new")

    # 6. the other way: bring the watch up to date with the plan (as matched just now)
    watch = ""
    if any(s.key == "send" for s in job.stages):
        watch = _send(c, job, plan=c.repo.get_plan(plan.id) if plan is not None else None,
                      user_id=user_id, failed={p.name: r for p, r in failures})

    parts = []
    if n_new:
        parts.append(_plural(n_new, "new activity"))
    if matched:
        parts.append(f"{_plural(matched, 'workout')} matched to your plan")
    if rescheduled:
        parts.append(f"{rescheduled} moved to the day you trained")
    if watch:
        parts.append(watch)
    summary = " · ".join(parts) or UP_TO_DATE
    job.complete(summary)
    for p in synced:
        p.record_last_sync(
            user_id, ok=True,
            detail=summary + (f"; {len(job.warnings)} warning(s): " + " | ".join(job.warnings) if job.warnings else ""),
        )
    msg = analysis_done_message(
        c.repo, user_id, observations_ingested=len(new_obs),
        ingest_detail=f"{min(windows.values(), default=first_start).isoformat()} to {end.isoformat()}",
    )
    if msg:
        post_assistant_message(c.repo, msg, user_id=user_id)


def _send(c: Container, job: SyncJob, *, plan: Plan | None, user_id: str, failed: dict[str, str]) -> str:
    """The sync's last stage: the watch's rolling window brought in line with the plan.
    Returns the summary part ("" when nothing had to change)."""
    target = integrations_of(c).workout_target(user_id)
    if plan is None or target is None:
        job.skip("send", "No watch to update")
        return ""
    if red_flags.plan_pause(c.repo.get_user_model(user_id)) is not None:
        # "Your plan is on hold" must be true on the watch too (third audit M3).
        job.skip("send", "Your plan is on hold")
        return ""
    if target.name in failed:
        # The pull from the same account just failed: sending would fail the same way.
        job.warn(f"Workouts not sent to {target.display_name}: {failed[target.name]}", stage="send")
        job.finish("send", "Not sent", status="warning")
        return ""
    job.begin("send")
    try:
        results = target.push_plan(
            plan, dry_run=False, progress=lambda done, total: job.set_progress("send", done, total),
        )
    except Exception as exc:  # the pull went through: a failed send is a warning, not a failure
        logger.exception("%s send during sync failed", target.name)
        job.warn(f"Workouts not sent to {target.display_name}: {explain_sync_error(exc, target)}", stage="send")
        job.finish("send", "Not sent", status="warning")
        return ""
    sent, queued, failures = _tally(results)
    changed = [r for r in sent if r.changed]
    for reason, n in failures.most_common():
        job.warn(f"{_plural(n, 'workout')} not sent: {reason}", stage="send")
    for reason, n in _unscheduled(results).most_common():
        job.warn(f"{_plural(n, 'workout')} {reason}", stage="send")
    if not results:
        job.finish("send", "No upcoming workouts")
        return ""
    if not changed and not failures:
        job.finish("send", f"Already up to date · {_plural(len(sent), 'workout')} on your watch")
        return ""
    detail = f"{_plural(len(changed), 'workout')} updated · {len(sent)} on your watch"
    if queued:
        detail += f" · {len(queued)} more as earlier ones pass"
    job.finish("send", detail)
    return f"{_plural(len(changed), 'workout')} updated on your watch" if changed else ""


def _tally(results: list[PushResult]) -> tuple[list[PushResult], list[PushResult], Counter[str]]:
    sent = [r for r in results if r.status in ("uploaded", "scheduled")]
    queued = [r for r in results if r.status == "deferred"]
    failures: Counter[str] = Counter(
        r.detail or "unknown error" for r in results if r.status == "error"
    )
    return sent, queued, failures


def _unscheduled(results: list[PushResult]) -> Counter[str]:
    """On the watch's service but not on its date: the watch won't offer it on the day."""
    return Counter(r.detail or "not scheduled" for r in results if r.status == "uploaded")


def crash_text(user_id: str, exc: Exception) -> str:
    """What a crashed job tells its user: the owner gets the error itself, a member a
    plain line (the detail is in the server log with the request; third audit L3)."""
    from app.tenancy import is_owner

    if is_owner(user_id):
        return f"Unexpected error: {type(exc).__name__}: {exc}"
    return "Something went wrong on our side. Please try again later."


def run_push(c: Container, job: SyncJob, *, plan: Plan, session_id: str | None = None) -> None:
    try:
        _run_push(c, job, plan=plan, session_id=session_id)
    except Exception as exc:  # the job must end
        logger.exception("push job crashed")
        job.fail(crash_text(plan.user_id, exc))


def _run_push(c: Container, job: SyncJob, *, plan: Plan, session_id: str | None = None) -> None:
    """Push the plan's upcoming sessions through the receiving provider's rolling window
    (only the next N are kept there; later ones are queued, past ones cleaned up) — or,
    with `session_id`, just that one workout (still within the cap)."""
    job.begin("upload")
    target = integrations_of(c).workout_target(plan.user_id)
    if target is None:
        job.fail(NO_WORKOUT_TARGET, stage="upload")
        return
    if red_flags.plan_pause(c.repo.get_user_model(plan.user_id)) is not None:
        job.fail("Your plan is on hold, so nothing was sent", stage="upload")
        return
    if session_id is not None:
        session = next((s for s in plan.all_sessions() if s.id == session_id), None)
        if session is None:
            job.fail("That workout is no longer in the plan", stage="upload")
            return
        job.set_progress("upload", 0, 1)
        results = [target.push_session(
            session, dry_run=False, plan_id=plan.id, user_id=plan.user_id,
        )]
    else:
        results = target.push_plan(
            plan, dry_run=False,
            progress=lambda done, total: job.set_progress("upload", done, total),
        )
    sent, queued, failures = _tally(results)
    if not results:
        job.skip("upload", "No upcoming sessions")
        job.complete("Nothing to send")
        return
    if not sent and failures:
        reason, _ = failures.most_common(1)[0]
        job.fail(reason, stage="upload")
        return
    for reason, n in failures.most_common():
        job.warn(f"{_plural(n, 'workout')} not sent: {reason}", stage="upload")
    for reason, n in _unscheduled(results).most_common():
        job.warn(f"{_plural(n, 'workout')} {reason}", stage="upload")
    window = len(sent) + sum(failures.values())
    detail = f"{len(sent)}/{window} sent"
    if queued:
        detail += f" · {len(queued)} queued for later"
    job.finish("upload", detail)
    job.complete(f"{_plural(len(sent), 'workout')} on your watch"
                 + (f" · {len(queued)} more as earlier ones pass" if queued else ""))


def failure_text(failures: list[tuple[Provider, str]]) -> str:
    if len(failures) == 1:
        return failures[0][1]
    return " · ".join(f"{p.display_name}: {reason}" for p, reason in failures)
