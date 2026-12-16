"""Data / workout providers the athlete can connect (DESIGN.md §9, §13).

Garmin is one provider among several. The sync flow (`sync_runner`, the scheduler) never
names a provider: it asks the registry for the connected *sources* (providers that give
workouts / recovery) and the one *workout target* (the provider the plan is sent to).

A provider becomes live by implementing `Provider` (status + the `IntegrationAdapter`
pull/push seam in `base.py`) and being registered in `IntegrationRegistry.__init__`.
Providers that are known but not built yet are listed in `PLANNED` so the Integrations
page can show them. Apple Health / Health Connect (`phone_health.py`) are live providers
whose data the phone app uploads (DESIGN.md).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any, Literal, Protocol

from app.integrations.base import PushResult
from app.models import ActivitySummary, Observation, Plan, RecoverySnapshot, Session

if TYPE_CHECKING:
    from app.coach.sync_jobs import SyncJob

# What a provider gives / does. User-facing labels live in the web app.
Capability = Literal["workouts", "recovery", "send_workouts"]
ConnectionState = Literal["connected", "not_connected", "needs_attention", "coming_soon"]
# How the athlete connects it: the phone app's health permissions (native only), Garmin's
# own consent page, or nothing to do yet.
ConnectMethod = Literal["phone_app", "garmin_consent", "none"]


@dataclass
class ProviderStatus:
    id: str
    name: str
    capabilities: list[Capability]
    state: ConnectionState
    connect_method: ConnectMethod
    # Short, plain line for the athlete ("Synced 2h ago", "Sign in again"), never internals.
    summary: str = ""
    last_sync_at: str | None = None
    last_sync_ok: bool | None = None
    last_sync_detail: str = ""
    # Can the athlete disconnect it from the app?
    can_disconnect: bool = False
    can_send_workouts: bool = False
    # Sync on its own (new data in, plan changes out) or only when the athlete taps Sync.
    # Set from the athlete's switch by the registry, whatever the provider says.
    auto_sync: bool = True
    account: str = ""
    # The provider's own app, by its full name, where it names one ("Garmin Connect™"):
    # shown when connecting and wherever the app says where workouts are sent.
    app_name: str = ""
    # That app's own icon (its "tile"), an address on this server ("/integrations/x/tile.png"),
    # shown next to app_name when connecting; empty = none.
    app_icon: str = ""
    # The brand to credit wherever its data is shown ("Garmin"), when the provider's
    # terms ask for it; empty = no credit asked.
    attribution: str = ""
    # A phone health store exists on one phone platform only ("ios" | "android"); the
    # app shows it there and nowhere else.
    platform: str | None = None


class Provider(Protocol):
    """A live provider. Pull returns provider-neutral domain types only (DESIGN D3)."""

    name: str  # provider id, also the observation `source` and the sync-cursor source
    display_name: str
    capabilities: tuple[Capability, ...]

    def status(self, user_id: str) -> ProviderStatus: ...
    def is_connected(self, user_id: str) -> bool: ...
    def can_send_workouts(self, user_id: str) -> bool: ...

    def pull_activities(self, start: date, end: date) -> list[ActivitySummary]: ...
    def pull_recovery(self, day: date) -> RecoverySnapshot: ...
    def store_activities(self, user_id: str, activities: list[ActivitySummary]) -> list[Observation]: ...
    def pull_and_store_recovery(
        self, user_id: str, start: date, end: date, *, progress: SyncJob | None = None
    ) -> list[Observation]: ...
    def advance_cursors(self, user_id: str, end: date, *, backfill: bool = False) -> None: ...
    def record_last_sync(self, user_id: str, *, ok: bool, detail: str) -> None: ...
    def last_sync_status(self, user_id: str) -> dict | None: ...
    def is_backfill_complete(self, user_id: str) -> bool: ...
    def sync_with_backfill(
        self, user_id: str, *, days: int = 365, progress: SyncJob | None = None
    ) -> list[Observation]: ...
    def pull_and_store_observations(
        self, user_id: str, start: date, end: date, *, backfill: bool = False,
        progress: SyncJob | None = None,
    ) -> list[Observation]: ...
    def explain_error(self, exc: Exception) -> str:
        """A plain reason for a failed call, shown to the athlete as is."""
        ...

    # Sending workouts (only called when `can_send_workouts`).
    def push_plan(
        self, plan: Plan, *, dry_run: bool = False,
        progress: Callable[[int, int], None] | None = None,
    ) -> list[PushResult]: ...
    def push_session(
        self, session: Session, *, dry_run: bool = False, plan_id: str = "", user_id: str = ...,
    ) -> PushResult: ...
    def pushed_plan_ids(self, user_id: str) -> list[str]: ...


def app_name(provider: Provider) -> str:
    """Where a provider keeps the athlete's workouts, by the app's own name ("Garmin
    Connect™"), else the provider's name."""
    return getattr(provider, "app_name", "") or provider.display_name


@dataclass(frozen=True)
class PlannedProvider:
    """Known, not built yet: shown on the Integrations page as coming."""

    id: str
    name: str
    capabilities: tuple[Capability, ...]
    connect_method: ConnectMethod
    summary: str

    def status(self) -> ProviderStatus:
        return ProviderStatus(
            id=self.id, name=self.name, capabilities=list(self.capabilities),
            state="coming_soon", connect_method=self.connect_method, summary=self.summary,
        )


# Known providers not built yet (none right now: Apple Health and Health Connect are live,
# app/integrations/phone_health.py).
PLANNED: tuple[PlannedProvider, ...] = ()


# The athlete's per-connection switch: a sync cursor stream, "off" when they turned it off.
AUTO_SYNC_STREAM = "auto_sync"


@dataclass
class IntegrationRegistry:
    providers: dict[str, Provider] = field(default_factory=dict)
    planned: tuple[PlannedProvider, ...] = PLANNED
    repo: Any = None  # where the athlete's auto-sync switches are kept

    def auto_sync(self, user_id: str, provider_id: str) -> bool:
        """Does this connection sync on its own? On unless the athlete turned it off."""
        if self.repo is None:
            return True
        c = self.repo.get_sync_cursor(user_id, provider_id, AUTO_SYNC_STREAM)
        return not (c and c.cursor_value == "off")

    def set_auto_sync(self, user_id: str, provider_id: str, on: bool) -> None:
        self.repo.advance_sync_cursor(user_id, provider_id, AUTO_SYNC_STREAM, "on" if on else "off")

    def auto_sources(self, user_id: str) -> list[Provider]:
        """The connected sources the background pull may read on its own."""
        return [p for p in self.sources(user_id) if self.auto_sync(user_id, p.name)]

    def auto_target(self, user_id: str) -> Provider | None:
        """The workout target, when it may receive plan changes on its own."""
        target = self.workout_target(user_id)
        return target if target is not None and self.auto_sync(user_id, target.name) else None

    def waits_for_sync(self, user_id: str) -> bool:
        """Does the plan reach the workout target only on a tap on Sync (its switch off)?"""
        target = self.workout_target(user_id)
        return target is not None and not self.auto_sync(user_id, target.name)

    def register(self, provider: Provider) -> None:
        self.providers[provider.name] = provider

    def get(self, provider_id: str) -> Provider | None:
        return self.providers.get(provider_id)

    def attributions(self) -> dict[str, str]:
        """Provider id → the brand its terms ask to credit next to its data ("Garmin")."""
        return {p.name: credit for p in self.providers.values()
                if (credit := getattr(p, "attribution", ""))}

    def statuses(self, user_id: str) -> list[ProviderStatus]:
        # A provider this account can't use at all (Garmin before the official program)
        # isn't listed: showing it as "coming soon" would promise something not built.
        live = [p.status(user_id) for p in self.providers.values()
                if getattr(p, "available_to", lambda _u: True)(user_id)]
        for st in live:
            st.auto_sync = self.auto_sync(user_id, st.id)
        live_ids = {s.id for s in live}
        return live + [p.status() for p in self.planned if p.id not in live_ids]

    def sources(self, user_id: str) -> list[Provider]:
        """Connected providers that give workouts or recovery, in registration order."""
        return [
            p for p in self.providers.values()
            if p.is_connected(user_id) and {"workouts", "recovery"} & set(p.capabilities)
        ]

    def workout_target(self, user_id: str) -> Provider | None:
        """The connected provider the plan's workouts are sent to (the first one that can)."""
        return next(
            (p for p in self.providers.values() if p.is_connected(user_id) and p.can_send_workouts(user_id)),
            None,
        )

    def any_connected(self, user_id: str) -> bool:
        return any(p.is_connected(user_id) for p in self.providers.values())


def integrations_of(container: Any) -> IntegrationRegistry:
    """The registry for a container: built on access so a provider swapped on the
    container (tests, a reconfigured adapter) is the one the sync flow uses."""
    reg = IntegrationRegistry(repo=getattr(container, "repo", None))
    for provider in getattr(container, "phone_health", ()):
        reg.register(provider)
    # Registered last: a provider with the same id (the hosted service's Garmin) takes the
    # place of an earlier one.
    for provider in getattr(container, "other_providers", ()):
        reg.register(provider)
    return reg
