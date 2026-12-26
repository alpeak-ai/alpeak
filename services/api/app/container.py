"""Tiny DI container. Builds the singletons and wires the seams together. Swapping an
implementation (repo, gateway provider, memory, adapter) happens here and nowhere else."""

from __future__ import annotations

import threading

from app import extensions
from app.auth import AppTokenAuthProvider
from app.coach import allowance
from app.coach.memory.store import DefaultMemoryStore
from app.coach.orchestrator import Orchestrator
from app.coach.sync_jobs import SyncJobRegistry
from app.coach.turn_limits import (
    APP_ERRORS_PER_DAY,
    TOO_MANY_SEARCHES_MESSAGE,
    TOO_MUCH_DATA_MESSAGE,
    DailyBudget,
    ReadLimiter,
    TurnLimiter,
    WriteLimiter,
)
from app.config import get_settings
from app.data.exercise_db import get_catalog
from app.data.repository import make_repository
from app.integrations.phone_health import phone_health_providers
from app.integrations.registry import IntegrationRegistry, Provider, integrations_of
from app.knowledge.chat_context import BUNDLED_PACKS_DIR, ChatKnowledge
from app.knowledge.periodic import PersistentCurationGate
from app.knowledge.repository import InMemoryKnowledgeRepository
from app.knowledge.synthesizer import create_synthesizer
from app.llm.gateway import LLMGateway
from app.models import Feature, UsageEvent


class Container:
    def __init__(self) -> None:
        self.settings = get_settings()
        _require_prices(self.settings.llm_provider)
        self.repo = make_repository(self.settings)
        self.catalog = get_catalog()
        self.gateway = LLMGateway(
            self.settings, record_usage=self._record_usage, spend_guard=self._spend_guard,
            on_failure=lambda user_id: self.turns.failed(user_id),
            consented=self._consented,
        )
        self.memory = DefaultMemoryStore(self.repo, self.settings, gateway=self.gateway)
        # The phone's health stores: the store app reads them and uploads (phone_health.py).
        self.phone_health = phone_health_providers(lambda: self.repo)
        # Further live providers: the hosted service's private ones (app.extensions), such
        # as Garmin's official program.
        self.other_providers: list[Provider] = extensions.providers(self)
        # Live sync jobs (stage / progress / outcome the UI polls).
        self.sync_jobs = SyncJobRegistry()
        # Every saved plan goes to the connected workout app right away (app.coach.auto_send);
        # the tests send in the request itself, so a change has arrived when it returns.
        from app.coach.auto_send import AutoSender

        self.auto_sender = AutoSender(
            self, submit=(lambda work, uid: work(uid)) if self.settings.env == "test" else None)
        self.repo.on_plan_saved = self.auto_sender.plan_changed  # pyright: ignore[reportAttributeAccessIssue]
        # One knowledge repository: the bundled packs + the synthesized packs the curation
        # gate restores from KNOWLEDGE_STATE_PATH. Chat only ever sees approved packs.
        self.knowledge_repo = InMemoryKnowledgeRepository()
        self.knowledge_repo.load_packs_from_directory(BUNDLED_PACKS_DIR)
        self.curation = PersistentCurationGate(
            self.knowledge_repo, self.settings.knowledge_state_path or None
        )
        self.synthesizer = create_synthesizer(self.gateway, self.knowledge_repo, self.settings)
        self.knowledge = ChatKnowledge(self.knowledge_repo)
        self.orchestrator = Orchestrator(
            self.settings, self.repo, self.gateway, self.memory, self.catalog,
            connected=lambda user_id: self.integrations.waits_for_sync(user_id),
        )
        self.auth_provider = AppTokenAuthProvider(self.settings)
        # One model turn at a time per user, and a rolling per-member window (not for
        # Included, app.coach.allowance).
        def included(user_id: str) -> bool:
            return allowance.is_included(self.repo, user_id)

        self.turns = TurnLimiter(self.settings, included)
        self.writes = WriteLimiter(self.settings, included)
        self.reads = ReadLimiter(self.settings, included)
        self.upload_rows = DailyBudget(self.settings.upload_rows_per_day, TOO_MUCH_DATA_MESSAGE, included)
        self.gym_searches = DailyBudget(self.settings.gym_searches_per_day, TOO_MANY_SEARCHES_MESSAGE, included)
        self.guest_weeks = DailyBudget(self.settings.guest_weeks_per_day, "")
        self.app_errors = DailyBudget(APP_ERRORS_PER_DAY, "")
        self.place_suggestions = DailyBudget(
            self.settings.place_suggestions_per_day, TOO_MANY_SEARCHES_MESSAGE, included)

    def _record_usage(self, event: UsageEvent) -> None:
        self.repo.record_usage(event)
        allowance.record_spend(self.repo, event)

    def _consented(self, user_id: str) -> bool:
        """May a model read `user_id`'s data: they agreed to the current privacy notice,
        or they're the one user of their own server (app.tenancy)."""
        from app.coach.consent import has_consented
        from app.tenancy import runs_own_server

        return runs_own_server(user_id) or has_consented(self.repo, user_id)

    def _spend_guard(self, user_id: str, feature: Feature, cost_usd: float):
        return allowance.reserve(self.repo, self.settings, user_id, feature, cost_usd)

    @property
    def integrations(self) -> IntegrationRegistry:
        """Every provider the athlete can connect (Garmin, and the ones coming)."""
        return integrations_of(self)


def _require_prices(provider: str) -> None:
    """Refuse to start with a routed model that has no price: it would be metered as free,
    past every allowance and the members ceiling."""
    from app.llm.pricing import price_of
    from app.llm.routing import OPENAI_COMPATIBLE, TIER_MODEL, tier_models

    if provider not in TIER_MODEL and provider != OPENAI_COMPATIBLE:
        return
    for model in tier_models(provider).values():
        price_of(model)


class _OneContainer:
    """The process's one Container, built on first use. Built under a lock: the app's own
    threads (problems, alert mail, the scheduler) and the first request can ask at the
    same moment, and lru_cache alone lets each build its own, so a write lands in a store
    no later read looks at. `cache_clear()` starts over (tests, settings changes)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._built: Container | None = None

    def __call__(self) -> Container:
        built = self._built
        if built is None:
            with self._lock:
                if self._built is None:
                    self._built = Container()
                built = self._built
        return built

    def cache_clear(self) -> None:
        with self._lock:
            self._built = None


get_container = _OneContainer()
