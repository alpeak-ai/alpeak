"""Garmin adapter — maps our Plan onto the proven v1 pipeline:

    Prescription -> v1 StrengthExercise -> Connect payload -> upload + schedule

All garmin/anthropic-heavy modules are imported lazily so the app runs (and tests) without
the `garmin` extra installed. Real pushes require `pip install -e '.[garmin]'`, Garmin
credentials in the environment, and a seeded OAuth tokenstore (see DESIGN.md §9).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app import i18n
from app.config import Settings
from app.data.exercise_db import ExerciseCatalog
from app.data.observation import (
    activity_to_observations,
    recovery_to_observations,
)
from app.data.repository import Repository
from app.integrations.base import PushResult
from app.integrations.registry import Capability, ProviderStatus
from app.models import (
    ActivityKind,
    ActivitySummary,
    Observation,
    PerformedSet,
    Plan,
    Prescription,
    RecoverySnapshot,
    Session,
)
from app.models import needs_confirmation as trait_needs_confirmation
from app.models.plan import HOLD_SECONDS
from app.tenancy import runs_own_server

if TYPE_CHECKING:
    from app.coach.sync_jobs import SyncJob

logger = logging.getLogger("ai-gym-coach.garmin")

# Bounded backfill (DESIGN.md §6/§7 Phase A): up to ~12 months of history, pulled in
# ~90-day chunks so per-request pull limits apply per chunk; afterwards every scheduled
# pull is incremental over a short recent window.
_BACKFILL_WINDOW_DAYS = 365
_BACKFILL_CHUNK_DAYS = 90
_INCREMENTAL_WINDOW_DAYS = 3


PUSH_DISABLED_DETAIL = (
    # GARMIN_PUSH_ENABLED=false (e.g. a PR preview).
    i18n.N_("Sending workouts is turned off on this server: nothing was sent to Garmin.")
)


def _push_disabled(session: Session) -> PushResult:
    return PushResult(session.id, session.date, status="error", detail=i18n._(PUSH_DISABLED_DETAIL))


NOT_AVAILABLE_DETAIL = i18n.N_("Garmin isn't available on your account yet.")


class GarminNotAvailable(PermissionError):
    """Raised when someone reaches the server's Garmin login who doesn't use it."""

    def __init__(self) -> None:
        super().__init__(NOT_AVAILABLE_DETAIL)


def _not_available(session: Session) -> PushResult:
    return PushResult(session.id, session.date, status="error", detail=NOT_AVAILABLE_DETAIL)


class GarminAdapter:
    name = "garmin"
    display_name = "Garmin"
    capabilities: tuple[Capability, ...] = ("workouts", "recovery", "send_workouts")

    def __init__(self, settings: Settings, catalog: ExerciseCatalog, repo: Repository | None = None) -> None:
        self.settings = settings
        self.catalog = catalog
        self._repo = repo  # Optional: if provided, use this repo instead of global container

    # ------------------------------------------------------------------ connection
    # Garmin is connected by an in-app sign-in (tokens in the tokenstore) or, on a
    # self-hosted server, by GARMIN_* settings. Disconnecting in the app wins over both
    # until the athlete connects again (a "connection" cursor set to "off").
    def _server_login(self) -> bool:
        return bool(self.settings.garmin_email and self.settings.garmin_password)

    def _has_tokens(self) -> bool:
        from .sign_in import has_tokens

        return has_tokens(self.settings.garmin_tokenstore)

    def _switched_off(self, user_id: str) -> bool:
        return self.get_sync_cursor(user_id, "connection") == "off"

    def _available_to(self, user_id: str) -> bool:
        """The server's Garmin login (GARMIN_* settings, the one tokenstore) is one Garmin
        account: only the person an admin picked uses it (app.roles.uses_server_garmin),
        or the one user of a server without sign-in. Nobody else may read from or write
        to it; other athletes get Garmin through the official Garmin developer program,
        as its own provider. With GARMIN_UNOFFICIAL_ENABLED off, nobody gets it."""
        if not self.settings.garmin_unofficial_enabled:
            return False
        from app import roles

        return runs_own_server(user_id) or roles.uses_server_garmin(user_id, self._get_repo())

    def available_to(self, user_id: str) -> bool:
        """Public form of the gate, for routes and tools that reach the
        account-less pull methods (`pull_activities`, `pull_recovery`)."""
        return self._available_to(user_id)

    def _require_available(self, user_id: str) -> None:
        if not self._available_to(user_id):
            raise GarminNotAvailable()

    def is_connected(self, user_id: str) -> bool:
        if not self._available_to(user_id) or self._switched_off(user_id):
            return False
        return bool(self.settings.garmin_personal_api_key) or self._server_login() or self._has_tokens()

    def can_send_workouts(self, user_id: str) -> bool:
        """Sending needs an account login (the read-only Personal API can't write)."""
        return (
            self.is_connected(user_id)
            and self.settings.garmin_push_enabled
            and (self._server_login() or self._has_tokens())
        )

    def status(self, user_id: str) -> ProviderStatus:
        if not self._available_to(user_id):
            return ProviderStatus(
                id=self.name, name=self.display_name, capabilities=list(self.capabilities),
                state="coming_soon", connect_method="none", summary=i18n._("Coming soon"),
            )
        connected = self.is_connected(user_id)
        last = self.last_sync_status(user_id) if connected else None
        failed = bool(last and last.get("ok") is False)
        if not connected:
            state, summary = "not_connected", i18n._("Not connected")
        elif failed:
            state, summary = "needs_attention", i18n._("Last sync failed")
        else:
            state, summary = "connected", i18n._("Connected")
        return ProviderStatus(
            id=self.name, name=self.display_name, capabilities=list(self.capabilities),
            state=state, connect_method="sign_in", summary=summary,
            last_sync_at=(last or {}).get("ts"), last_sync_ok=(last or {}).get("ok"),
            last_sync_detail=str((last or {}).get("detail") or ""),
            can_disconnect=connected, can_send_workouts=self.can_send_workouts(user_id),
        )

    def sign_in(self, user_id: str, email: str, password: str) -> str:
        """In-app sign-in: "connected", or "needs_code" when Garmin sent a verification
        code (finish with `submit_code`). Raises `SignInError` with a plain reason."""
        from .sign_in import SignInError, start

        if not self._available_to(user_id):
            raise SignInError(i18n._(NOT_AVAILABLE_DETAIL))
        outcome = start(user_id, email, password, self.settings.garmin_tokenstore)
        if outcome == "connected":
            self._switch_on(user_id)
        return outcome

    def submit_code(self, user_id: str, code: str) -> None:
        from .sign_in import SignInError, finish

        if not self._available_to(user_id):
            raise SignInError(i18n._(NOT_AVAILABLE_DETAIL))
        finish(user_id, code, self.settings.garmin_tokenstore)
        self._switch_on(user_id)

    def disconnect(self, user_id: str) -> None:
        """Stop syncing: forget the in-app tokens and switch Garmin off for this athlete.
        Already-imported workouts and history stay."""
        from .sign_in import clear_pending, forget_tokens
        from .uploader import reset_login

        if not self._available_to(user_id):
            return  # never touch the login's tokens on someone else's behalf
        forget_tokens(self.settings.garmin_tokenstore)
        clear_pending(user_id)
        reset_login()
        self.set_sync_cursor(user_id, "connection", "off")

    def explain_error(self, exc: Exception) -> str:
        if isinstance(exc, ImportError):
            return i18n._("Garmin sync isn't set up on this server yet.")
        return _explain(exc) or type(exc).__name__

    def _switch_on(self, user_id: str) -> None:
        if self._switched_off(user_id):
            self.set_sync_cursor(user_id, "connection", "on")

    # ------------------------------------------------------------------ push
    def push_plan(
        self, plan: Plan, *, dry_run: bool = False,
        progress: Callable[[int, int], None] | None = None,
    ) -> list[PushResult]:
        """Push the plan's upcoming sessions as a rolling window: each one created and
        scheduled on its date, at most `garmin_max_app_workouts` at a time, after deleting
        the app's own workouts that are no longer wanted (past sessions, a previous copy,
        a replaced plan). User-created Garmin workouts are never touched. See `push.py`.

        `dry_run` previews the same window (payloads only, nothing sent)."""
        from .push import upcoming_sessions

        today = self._today()
        if dry_run:
            targets = upcoming_sessions(plan.all_sessions(), today)
            return [self.push_session(s, dry_run=True, user_id=plan.user_id) for s in targets]
        if not self._available_to(plan.user_id):
            return [_not_available(s) for s in upcoming_sessions(plan.all_sessions(), today)]
        if not self.settings.garmin_push_enabled:
            return [_push_disabled(s) for s in upcoming_sessions(plan.all_sessions(), today)]
        try:
            pusher = self._pusher(plan.id, plan.user_id, today)
        except Exception as exc:  # noqa: BLE001 - login fails in many SDK-specific ways; report it on every session
            return self._login_failed(upcoming_sessions(plan.all_sessions(), today), exc)
        return pusher.push_plan(plan.all_sessions(), self._build_payload, progress)

    def push_session(
        self,
        session: Session,
        *,
        dry_run: bool = False,
        plan_id: str = "",
        user_id: str,
    ) -> PushResult:
        """Push a single session — build its payload and (unless dry_run) upload + schedule,
        replacing the copy the app pushed before.

        Lets the calendar sync one workout at a time for testing without flooding the
        Garmin account.
        """
        try:
            payload = self._build_payload(session)
        except Exception as exc:  # noqa: BLE001 - FIT mapping/validation can raise anything; report it per-session rather than crashing the push
            return PushResult(session.id, session.date, status="error", detail=str(exc))

        if dry_run:
            return PushResult(session.id, session.date, status="dry_run", payload=payload)
        if not self._available_to(user_id):
            return _not_available(session)
        if not self.settings.garmin_push_enabled:
            return _push_disabled(session)

        try:
            pusher = self._pusher(plan_id, user_id, self._today())
        except Exception as exc:  # noqa: BLE001 - see push_plan
            return self._login_failed([session], exc)[0]
        return pusher.push_one(session, lambda _s: payload)

    def has_pushed_workouts(self, user_id: str) -> bool:
        """True once this app has workouts on the user's Garmin calendar (push opted in)."""
        from .push import PushRegistry

        return bool(PushRegistry(self, user_id).entries)

    def pushed_plan_ids(self, user_id: str) -> list[str]:
        from .push import PushRegistry

        return PushRegistry(self, user_id).plan_ids()

    def _build_payload(self, session: Session) -> dict:
        from .connect_payload import to_connect_payload  # lazy (needs FIT SDK)
        from .push import APP_MARKER

        warm_up, lighter = _warm_up_for_watch(session)
        payload = to_connect_payload(self._session_to_workout(session), warm_up=warm_up,
                                     lighter=lighter)
        payload["description"] = APP_MARKER
        return payload

    def _today(self) -> date:
        """The athlete's local date — sessions are dated in their timezone."""
        from zoneinfo import ZoneInfo

        try:
            return datetime.now(ZoneInfo(self.settings.tz)).date()
        except (KeyError, ValueError):
            return date.today()

    def _pusher(self, plan_id: str, user_id: str, today: date):
        from .push import PushPolicy, PushRegistry, RollingPusher

        s = self.settings
        return RollingPusher(
            self._login(),  # cached; authenticates once per process
            PushRegistry(self, user_id),
            plan_id=plan_id,
            today=today,
            policy=PushPolicy(
                max_app_workouts=s.garmin_max_app_workouts,
                pause_seconds=s.garmin_push_pause_seconds,
                backoff_seconds=s.garmin_push_backoff_seconds,
            ),
            explain=_explain,
        )

    def _login_failed(self, sessions: list[Session], exc: Exception) -> list[PushResult]:
        # Drop the cached client so a wedged/expired session is re-created next time.
        from .uploader import reset_login

        reset_login()
        detail = _explain(exc)
        logger.warning("garmin push: login failed, nothing sent: %s", detail)
        return [PushResult(s.id, s.date, status="error", detail=detail) for s in sessions]

    def _login(self):
        """Authenticate using credentials from Settings (which loads `.env`)."""
        from .uploader import login  # lazy (needs garminconnect)

        return login(
            email=self.settings.garmin_email or None,
            password=self.settings.garmin_password or None,
            tokenstore=self.settings.garmin_tokenstore or None,
        )

    # ------------------------------------------------------------------ pull (M2)
    def _pull_adapter(self):
        """Return a Personal API adapter when a key is configured, else None."""
        if not self.settings.garmin_personal_api_key:
            return None
        try:
            from .personal_api_adapter import GarminPersonalApiAdapter

            return GarminPersonalApiAdapter(self.settings.garmin_personal_api_key, self.catalog)
        except Exception:  # noqa: BLE001 — any import/init failure means "no Personal API"
            return None

    def pull_activities(self, start: date, end: date) -> list[ActivitySummary]:
        """Fetch Garmin activities in a date range and map them to provider-neutral
        `ActivitySummary` (DESIGN D3/§9/§13 — the core never sees Garmin JSON).

        Prefers the official Personal API (no password needed) when configured;
        falls back to python-garminconnect (needs email+password+tokenstore).
        """
        adapter = self._pull_adapter()
        if adapter is not None:
            try:
                return adapter.pull_activities(start, end)
            except Exception:  # noqa: BLE001, S110
                pass  # fall through to unofficial lib

        client = self._login()
        raw = client.get_activities_by_date(start.isoformat(), end.isoformat()) or []
        out: list[ActivitySummary] = []
        for a in raw:
            summary = _to_activity_summary(a)
            if summary is None:
                continue
            if summary.kind == ActivityKind.strength and not summary.exercise_sets:
                summary.exercise_sets = _pull_exercise_sets(client, summary.external_id)
            out.append(summary)
        return out

    def pull_recovery(self, day: date) -> RecoverySnapshot:
        """Assemble a provider-neutral `RecoverySnapshot` for one day from Garmin's various
        wellness endpoints.

        Prefers the official Personal API (no password needed) when configured;
        falls back to python-garminconnect (needs email+password+tokenstore).
        """
        adapter = self._pull_adapter()
        if adapter is not None:
            try:
                return adapter.pull_recovery(day)
            except Exception:  # noqa: BLE001, S110
                pass  # fall through to unofficial lib

        client = self._login()
        iso = day.isoformat()
        snap = RecoverySnapshot(provider=self.name, day=day)
        snap.hrv_ms = _safe(lambda: _extract_hrv(client.get_hrv_data(iso)))
        snap.resting_hr = _safe(lambda: _extract_rhr(client.get_rhr_day(iso)))
        sleep = _safe(lambda: client.get_sleep_data(iso))
        if sleep:
            snap.sleep_hours = _extract_sleep_hours(sleep)
            snap.sleep_score = _extract_sleep_score(sleep)
        snap.body_battery = _safe(lambda: _extract_body_battery(client.get_body_battery(iso, iso)))

        return snap

    # --------------------------------------------------------------- observation store
    def pull_and_store_observations(
        self, user_id: str, start: date, end: date, *, backfill: bool = False,
        progress: SyncJob | None = None,
    ) -> list[Observation]:
        """Pull activities and recovery data and store as observations.

        This is the main entry point for incremental ingestion. It:
        1. Pulls activities in the date range
        2. Pulls recovery snapshots for each day
        3. Converts them to observations
        4. Stores them in the observation store (via repository)
        5. Advances sync cursors
        6. Returns all observations that were added

        Unmatched activities are stored, never dropped (DESIGN.md §11).
        Bounded backfill stops at ~12 months (DESIGN.md §6).
        `progress` (a `SyncJob`) gets the "activities" / "recovery" stage progress.
        """
        self._require_available(user_id)
        if progress is not None:
            progress.begin("activities")
            progress.add_total("activities", 1)
        activities = self.pull_activities(start, end)
        if progress is not None:
            progress.advance("activities")
        observations = self.store_activities(user_id, activities)
        observations.extend(self.pull_and_store_recovery(user_id, start, end, progress=progress))
        self.advance_cursors(user_id, end, backfill=backfill)
        return observations

    def store_activities(self, user_id: str, activities: list[ActivitySummary]) -> list[Observation]:
        """Store pulled activities as observations; returns the newly added ones."""
        repo = self._get_repo()
        added: list[Observation] = []
        for act in activities:
            added.extend(repo.add_observations(activity_to_observations(act, user_id)))
        return added

    def pull_and_store_recovery(
        self, user_id: str, start: date, end: date, *, progress: SyncJob | None = None
    ) -> list[Observation]:
        """Pull + store one recovery snapshot per day in [start, end].

        A day that fails to load does not abort the sync (the activities are already
        stored): it is counted, the first failure is logged with its traceback, and the
        gap is reported as a warning on `progress` so the user sees it.
        """
        self._require_available(user_id)
        repo = self._get_repo()
        observations: list[Observation] = []
        days = (end - start).days + 1
        if progress is not None:
            progress.begin("recovery")
            progress.add_total("recovery", max(days, 0))
        failed = 0
        first_error: Exception | None = None
        current = start
        while current <= end:
            try:
                snap = self.pull_recovery(current)
            except Exception as exc:
                if first_error is None:
                    first_error = exc
                    logger.exception("garmin recovery pull failed for %s", current.isoformat())
                failed += 1
                snap = None
            if snap:
                observations.extend(repo.add_observations(recovery_to_observations(snap, user_id)))
            if progress is not None:
                progress.advance("recovery")
            current += timedelta(days=1)
        if failed and progress is not None:
            progress.warn(
                i18n._("Sleep & recovery missing for {failed} of {days} days: {reason}", failed=failed, days=days,
                       reason=_explain(first_error) if first_error else i18n._("unknown error")),
                stage="recovery",
            )
        return observations

    def advance_cursors(self, user_id: str, end: date, *, backfill: bool = False) -> None:
        """Advance the activities + health cursors to `end`. A completed backfill stays
        complete: an ad-hoc import must not re-arm the ~12-month backfill."""
        repo = self._get_repo()
        complete = backfill or self.is_backfill_complete(user_id)
        repo.advance_sync_cursor(user_id, self.name, 'activities', end.isoformat(), backfill_complete=complete)
        repo.advance_sync_cursor(user_id, self.name, 'health', end.isoformat(), backfill_complete=complete)

    def sync_and_analyze(
        self, user_id: str, start: date, end: date, *, backfill: bool = False
    ) -> dict[str, Any]:
        """Sync Garmin data and perform deep analysis.

        This is the main entry point for Garmin integration with deep analysis (Phase 5).
        It:
        1. Pulls and stores observations (activities + recovery)
        2. Runs deep analysis extractors on the new data
        3. Returns structured insights for user confirmation

        Args:
            user_id: The user ID
            start: Start date for sync
            end: End date for sync
            backfill: Whether this is a backfill sync

        Returns:
            Dictionary containing:
            - observations: List of new observations
            - traits: List of extracted traits from deep analysis
            - insights: Human-readable insights summary
            - needs_confirmation: List of traits requiring user confirmation
        """
        from app.coach.extractors import (
            ExercisePreferenceExtractor,
            ExtractionContext,
            MovementVolumeExtractor,
            TrainingPatternExtractor,
        )
        
        # Pull and store observations
        observations = self.pull_and_store_observations(user_id, start, end, backfill=backfill)
        
        if not observations:
            return {
                "observations": [],
                "traits": [],
                "insights": "No new data to analyze.",
                "needs_confirmation": [],
            }
        
        # Create extraction context
        ctx = ExtractionContext(
            user_id=user_id,
            observations=observations,
            as_of=datetime.now(UTC),
        )
        
        # Run deep analysis extractors
        exercise_prefs = ExercisePreferenceExtractor.extract(ctx)
        training_patterns = TrainingPatternExtractor.extract(ctx)
        volume_by_group = MovementVolumeExtractor.extract(ctx)
        
        # Combine all traits
        all_traits = (
            exercise_prefs.traits +
            training_patterns.traits +
            volume_by_group.traits
        )
        
        # Generate human-readable insights
        insights = self._generate_insights(all_traits, observations)
        
        # Only steerable preferences are worth asking about; facts/inferences stay silent.
        needs_confirmation = [t for t in all_traits if trait_needs_confirmation(t)]
        
        return {
            "observations": observations,
            "traits": all_traits,
            "insights": insights,
            "needs_confirmation": needs_confirmation,
            "planning_inputs": {
                **exercise_prefs.planning_inputs,
                **training_patterns.planning_inputs,
                **volume_by_group.planning_inputs,
            },
        }

    def _generate_insights(self, traits: list, observations: list[Observation]) -> str:
        """Generate human-readable insights from deep analysis.

        Args:
            traits: List of extracted traits
            observations: List of observations

        Returns:
            Human-readable summary of insights
        """
        lines = ["Garmin Data Analysis Insights:", ""]
        
        # Exercise preferences
        pref_exercises = None
        for t in traits:
            if t.key == "preferred_exercises":
                pref_exercises = t.value
                break
        if pref_exercises:
            lines.append(f"• Most frequent exercises: {', '.join(pref_exercises)}")
        
        # Primary training days
        primary_days = None
        for t in traits:
            if t.key == "primary_training_days":
                primary_days = t.value
                break
        if primary_days:
            lines.append(f"• Primary training days: {', '.join(primary_days)}")
        
        # Average sessions per week
        avg_sessions = None
        for t in traits:
            if t.key == "avg_sessions_per_week":
                avg_sessions = t.value
                break
        if avg_sessions:
            lines.append(f"• Average sessions per week: {avg_sessions}")
        
        # Weekly volume per movement pattern, and main patterns left untrained
        by_key = {t.key: t.value for t in traits}
        weekly = by_key.get("weekly_sets_by_pattern")
        if isinstance(weekly, dict) and weekly:
            lines.append("• Weekly sets by movement: " + ", ".join(f"{p} {n}" for p, n in weekly.items()))
        missing = by_key.get("undertrained_patterns")
        if missing:
            lines.append(f"• Barely trained: {', '.join(missing)}")

        # Observation count
        act_count = len([o for o in observations if o.kind == "activity"])
        health_count = len([o for o in observations if o.kind == "health"])
        lines.append(f"\nAnalyzed {act_count} activities and {health_count} health observations.")
        
        return "\n".join(lines)

    def _get_repo(self) -> Repository:
        if self._repo is not None:
            return self._repo
        from app.container import get_container
        return get_container().repo

    def store_observation(self, observation: Observation) -> Observation | None:
        return self._get_repo().add_observation(observation)

    def get_sync_cursor(self, user_id: str, stream: str) -> str | None:
        cursor = self._get_repo().get_sync_cursor(user_id, self.name, stream)
        return cursor.cursor_value if cursor else None

    def set_sync_cursor(self, user_id: str, stream: str, cursor_value: str) -> None:
        self._get_repo().advance_sync_cursor(user_id, self.name, stream, cursor_value)

    def record_last_sync(self, user_id: str, *, ok: bool, detail: str) -> None:
        """Persist the outcome of the last pull attempt (success or failure) so the UI can
        surface 'why is nothing loading' instead of failing silently in logs."""
        payload = json.dumps({
            "ts": datetime.now(UTC).isoformat(),
            "ok": bool(ok),
            "detail": detail[:500],
        })
        self.set_sync_cursor(user_id, "last_sync", payload)

    def last_sync_status(self, user_id: str) -> dict | None:
        raw = self.get_sync_cursor(user_id, "last_sync")
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return {"ts": None, "ok": None, "detail": raw}

    # --------------------------------------------------------------- bounded backfill
    def is_backfill_complete(self, user_id: str) -> bool:
        """True once the initial bounded backfill has run.

        Checks the cursor's backfill_complete flag, not mere cursor existence — an
        incremental pull also advances the cursor, with backfill_complete=False.
        """
        cursor = self._get_repo().get_sync_cursor(user_id, self.name, "activities")
        return bool(cursor and cursor.backfill_complete)

    def sync_with_backfill(
        self, user_id: str, *, days: int = 365, progress: SyncJob | None = None
    ) -> list[Observation]:
        """Sync with bounded backfill for onboarding (DESIGN.md §6/§7 Phase A).

        If the initial backfill has not run yet, pulls up to `days` (capped at ~12 months)
        of history in bounded ~90-day chunks, then marks the sync cursors backfill-complete.
        If it has run, pulls only the recent incremental window. Unmatched activities are
        stored, never dropped. Idempotent: observations dedupe by idempotency key, so a
        re-run after a mid-backfill failure is safe.
        """
        days = min(days, _BACKFILL_WINDOW_DAYS)
        end = date.today()
        if self.is_backfill_complete(user_id):
            return self.pull_and_store_observations(
                user_id, end - timedelta(days=_INCREMENTAL_WINDOW_DAYS), end, progress=progress
            )

        start = end - timedelta(days=days)
        added: list[Observation] = []
        chunk = timedelta(days=_BACKFILL_CHUNK_DAYS)
        current = start
        while current <= end:
            chunk_end = min(current + chunk - timedelta(days=1), end)
            is_last = chunk_end >= end
            added.extend(
                self.pull_and_store_observations(
                    user_id, current, chunk_end, backfill=is_last, progress=progress
                )
            )
            current = chunk_end + timedelta(days=1)
        return added



    # --------------------------------------------------------------- conversion
    def _session_to_workout(self, session: Session):
        from .fit_models import StrengthExercise, Workout  # lazy

        exercises: list[StrengthExercise] = []
        prescriptions = session.prescriptions
        for i, presc in enumerate(prescriptions):
            nxt = prescriptions[i + 1] if i + 1 < len(prescriptions) else None
            # chained through every exercise of a superset pair or circuit but the last
            superset = bool(
                presc.superset_group and nxt and nxt.superset_group == presc.superset_group
            )
            exercises.append(self._to_strength_exercise(presc, superset_with_next=superset))

        name = f"{session.focus.replace('_', ' ')} {session.date:%a %d-%m}"
        return Workout(name=name, exercises=exercises)

    def _to_strength_exercise(self, presc: Prescription, *, superset_with_next: bool):
        from .catalog import exercises_in  # lazy (needs FIT SDK)
        from .fit_models import StrengthExercise  # lazy

        ex = self.catalog.get(presc.exercise_id)
        category = (ex.garmin_category if ex else None) or "cardio"
        specific = ex.garmin_exercise_name if ex else None

        reps = None
        duration = None
        if presc.work_seconds is not None:
            duration = presc.work_seconds  # timed work: the step ends on time
        elif presc.rep_low is None and presc.rep_high is None:
            duration = HOLD_SECONDS  # default-length hold (plank/carry/pallof)
        elif presc.rep_low and presc.rep_high:
            reps = (presc.rep_low + presc.rep_high + 1) // 2
        else:
            reps = presc.rep_low or presc.rep_high

        # Resolve a Garmin exercise_name: use the seed mapping, else try to match the
        # exercise's display name to a real sub-exercise enum, else prescribe the
        # category alone (a valid step — the watch shows the category label). The old
        # `<category>_unknown` sentinel does NOT exist in garmin-fit-sdk >= 21, so
        # falling back to it made every strength session fail validation.
        candidates: list[str | None] = []
        if specific:
            candidates.append(specific)
        if ex is not None:
            match = _match_exercise_name(ex.name, exercises_in(category))
            if match:
                candidates.append(match)
        candidates.append(None)  # category-only fallback (always valid)

        last_err: Exception | None = None
        for name in candidates:
            try:
                return StrengthExercise(
                    display_name=presc.display_name,
                    category=category,
                    exercise_name=name,
                    sets=presc.sets,
                    reps=reps,
                    weight_kg=None,  # prescriptions carry no load target for the watch yet
                    duration_seconds=duration,
                    rest_seconds=presc.rest_seconds,
                    rest_after_seconds=presc.rest_after_seconds,
                    per_side=presc.per_side,
                    superset_with_next=superset_with_next,
                    notes=presc.notes,
                )
            except Exception as exc:  # noqa: BLE001 - try the next candidate mapping; the final failure is re-raised below
                last_err = exc
                continue
        raise ValueError(
            f"Could not map '{presc.display_name}' to Garmin category {category!r}: "
            f"{last_err}"
        )


def _warm_up_for_watch(session: Session):
    """The session's warm-up and lighter sets, as the watch workout's warm-up steps
    (app/integrations/garmin/connect_payload.py): the general warm-up's moves go in the
    step's notes, the lighter sets before their exercise."""
    from .connect_payload import LighterSet, WarmUpStep  # lazy (needs FIT SDK)

    warm = session.warm_up
    step = None
    if warm is not None and warm.steps:
        def said(s) -> str:
            t = f"{s.seconds // 60} min" if s.seconds >= 60 and s.seconds % 60 == 0 else f"{s.seconds} s"
            return f"{s.name} {t}"
        step = WarmUpStep(seconds=sum(s.seconds for s in warm.steps),
                          notes=" · ".join(said(s) for s in warm.steps))
    by_id = session.lighter_sets
    lighter = {i: [LighterSet(reps=s.reps, kg=s.kg or None, rest_seconds=s.rest_seconds)
                   for s in by_id[p.id]]
               for i, p in enumerate(session.prescriptions) if by_id.get(p.id)}
    return step, lighter


def _explain(exc: Exception) -> str:
    """Turn an opaque Garmin/garminconnect error into a plain, actionable message (shown
    to the athlete as is, so no setting names or stack details)."""
    msg = str(exc)
    low = msg.lower()
    if "social profile" in low or "user settings" in low:
        return i18n._(
            "Garmin answered but couldn't load your account, usually because of too many "
            "sign-ins. Wait a few minutes and retry; if it keeps failing, sign in to Garmin "
            "again in Settings → Integrations."
        )
    if "username and password are required" in low or "credentials" in low:
        return i18n._("Garmin isn't connected. Connect it in Settings → Integrations.")
    # Word-anchored: a bare "rate" also matched "strategies", so a failed login was
    # reported as rate limiting.
    if "429" in low or "too many" in low or re.search(r"\brate[- ]?limit", low):
        return i18n._("Garmin is busy right now. Wait a few minutes and try again.")
    if "login strategies exhausted" in low or "login failed" in low:
        return i18n._(
            "Couldn't log in to Garmin. Sign in again in Settings → Integrations, or retry "
            "later if Garmin is down."
        )
    if "401" in low or "unauthorized" in low or "authentication" in low:
        return i18n._("Garmin rejected the login. Sign in again in Settings → Integrations.")
    if "approval required" in low or "blocked by" in low or "network policy" in low:
        return i18n._("Alpeak can't reach Garmin right now. Try again later.")
    return msg


def _match_exercise_name(display_name: str, allowed: list[str]) -> str | None:
    """Best-effort map a human exercise name to a Garmin sub-exercise enum value.

    Exact slug match first (e.g. 'Barbell Back Squat' -> 'barbell_back_squat'), then a
    loose containment match. Returns None when nothing fits (caller uses category-only).
    """
    if not allowed:
        return None
    allowed_set = set(allowed)
    slug = "_".join(display_name.lower().replace("-", " ").replace("/", " ").split())
    if slug in allowed_set:
        return slug
    tokens = set(slug.split("_"))
    best: tuple[int, str] | None = None
    for name in allowed:
        name_tokens = set(name.split("_"))
        overlap = len(tokens & name_tokens)
        # Require a solid overlap so we don't map 'Plank' onto some unrelated plank variant.
        if overlap >= 2 and overlap == len(name_tokens) and (best is None or overlap > best[0]):
            best = (overlap, name)
    return best[1] if best else None


# --------------------------------------------------------------- pull mappers
# These translate Garmin's (loosely-typed, account-varying) JSON into our neutral domain
# types. Kept defensive: unknown shapes degrade to None rather than raising, so one odd
# field never sinks a whole pull.

_STRENGTH_TYPES = {"strength_training", "strength", "indoor_cardio_strength"}


def _safe(fn):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - best-effort per-field pull; absent data = None
        return None


def _to_activity_summary(a: dict) -> ActivitySummary | None:
    external_id = a.get("activityId") or a.get("activityUUID", {}).get("uuid")
    if external_id is None:
        return None
    type_key = ((a.get("activityType") or {}).get("typeKey") or "").lower()
    kind = ActivityKind.strength if type_key in _STRENGTH_TYPES else (
        ActivityKind.cardio if type_key else ActivityKind.other
    )
    start = _parse_dt(a.get("startTimeLocal") or a.get("startTimeGMT"))
    return ActivitySummary(
        provider="garmin",
        external_id=str(external_id),
        start=start,
        day=start.date(),
        kind=kind,
        name=a.get("activityName"),
        sport=type_key or None,
        duration_seconds=_as_int(a.get("duration")),
        calories=_as_int(a.get("calories")),
    )


def _pull_exercise_sets(client, activity_id: str) -> list[PerformedSet]:
    from .sets import parse_exercise_sets

    data = _safe(lambda: client.get_activity_exercise_sets(activity_id)) or {}
    return parse_exercise_sets(data.get("exerciseSets"))


def _parse_dt(value) -> datetime:
    if not value:
        return datetime.now(UTC)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=UTC)
        except (ValueError, TypeError):
            continue
    return datetime.now(UTC)


def _as_int(value):
    try:
        return round(float(value))
    except (TypeError, ValueError):
        return None


def _grams_to_kg(value):
    # Garmin reports strength-set weight in grams.
    g = _as_int(value)
    return round(g / 1000.0, 1) if g else None


def _extract_hrv(data) -> float | None:
    if not data:
        return None
    summary = data.get("hrvSummary") or {}
    return _as_float(summary.get("lastNightAvg") or summary.get("weeklyAvg"))


def _extract_rhr(data) -> int | None:
    if not data:
        return None
    metrics = data.get("allMetrics", {}).get("metricsMap", {})
    rhr_list = metrics.get("WELLNESS_RESTING_HEART_RATE") or []
    if rhr_list:
        return _as_int(rhr_list[0].get("value"))
    return _as_int(data.get("restingHeartRate"))


def _extract_sleep_hours(data) -> float | None:
    dto = data.get("dailySleepDTO") or {}
    secs = dto.get("sleepTimeSeconds")
    return round(secs / 3600.0, 1) if secs else None


def _extract_sleep_score(data) -> int | None:
    dto = data.get("dailySleepDTO") or {}
    scores = dto.get("sleepScores") or {}
    overall = scores.get("overall") or {}
    return _as_int(overall.get("value"))


def _extract_body_battery(data) -> int | None:
    # get_body_battery returns a list of daily entries; take the day's highest reported level.
    if not data:
        return None
    levels: list[int] = []
    for day in data:
        for pair in day.get("bodyBatteryValuesArray") or []:
            if len(pair) >= 2 and pair[1] is not None:
                levels.append(int(pair[1]))
    return max(levels) if levels else None


def _extract_readiness(data) -> int | None:
    if not data:
        return None
    entry = data[0] if isinstance(data, list) else data
    return _as_int(entry.get("score")) if isinstance(entry, dict) else None


def _as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
