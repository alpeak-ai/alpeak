"""Persistence seam.

`Repository` is the interface the app codes against. `InMemoryRepository` is the M1
implementation (zero setup, keeps the scaffold runnable and testable). The Postgres +
pgvector implementation lands next behind the *same* interface — see DESIGN.md §13.
"""

from __future__ import annotations

import logging
from datetime import UTC
from typing import Protocol

from app import clock
from app.data.observation import ObservationQuery
from app.models import (
    Account,
    AdminAction,
    AllowanceConfig,
    AppClient,
    BillingEvent,
    CameFrom,
    ChatMessage,
    CoachPass,
    Consent,
    ConversationSummary,
    FeatureSwitches,
    Feedback,
    FeedbackAsks,
    Gift,
    Invite,
    JoinConfig,
    LastUse,
    Learning,
    Membership,
    NewsState,
    Observation,
    Plan,
    Problems,
    ProfileTrait,
    Routine,
    SchedulerState,
    SentMails,
    Subscription,
    SyncCursor,
    ThrowawayAccounts,
    UsageEvent,
    UseCount,
    UserModel,
    UserRole,
    WaitlistEntry,
)
from app.models.billing import store_key
from app.models.readiness import ReadinessEntry
from app.tenancy import conversation_belongs_to


def plan_saved(repo: object, plan: Plan) -> None:
    """Tell whoever listens (`on_plan_saved`, set by the container: the auto-send to the
    connected workout app) that a plan was just stored. Never fails the write."""
    listener = getattr(repo, "on_plan_saved", None)
    if listener is None:
        return
    try:
        listener(plan.user_id)
    except Exception:
        logging.getLogger(__name__).exception("plan saved listener failed")


class PlanNotFoundError(Exception):
    """Raised when a versioned plan write targets a plan id that doesn't exist."""


class PlanVersionConflict(Exception):
    """Optimistic-concurrency failure: the stored plan's version moved past the
    expected version, so the write was refused instead of clobbering a concurrent
    writer (chat / scheduler / manual logging)."""

    def __init__(self, plan_id: str, expected_version: int, current_version: int) -> None:
        self.plan_id = plan_id
        self.expected_version = expected_version
        self.current_version = current_version
        super().__init__(
            f"plan {plan_id} version conflict: expected v{expected_version}, "
            f"stored v{current_version}"
        )


class Repository(Protocol):
    def ping(self) -> None:
        """Raise when the store can't answer a query (the health check)."""
        ...

    # --- user model + learnings (semantic memory) ---
    def get_user_model(self, user_id: str) -> UserModel: ...
    def save_user_model(self, model: UserModel) -> UserModel: ...
    def list_learnings(self, user_id: str) -> list[Learning]: ...
    def add_learning(self, learning: Learning) -> Learning: ...

    # --- profile traits (DESIGN.md §5; one row per (user_id, key)) ---
    def list_traits(self, user_id: str) -> list[ProfileTrait]: ...
    def save_trait(self, trait: ProfileTrait) -> ProfileTrait: ...
    def delete_trait(self, user_id: str, key: str) -> None: ...

    # --- plans ---
    def get_plan(self, plan_id: str) -> Plan | None: ...
    def save_plan(self, plan: Plan) -> Plan: ...
    def save_plan_versioned(self, plan_id: str, expected_version: int, plan: Plan) -> Plan:
        """Persist `plan` only if the stored plan's version is still `expected_version`
        (compare-and-set). Raises PlanNotFoundError / PlanVersionConflict otherwise, so
        concurrent writers can't clobber each other (DESIGN.md §4)."""
        ...
    def list_plans(self, user_id: str) -> list[Plan]:
        """Every plan of `user_id`, oldest first: the last one is the current plan."""
        ...
    def delete_plans(self, user_id: str) -> int:
        """Remove every plan of `user_id` (Start over); returns how many."""
        ...

    # --- chat (episodic memory) ---
    def append_message(self, message: ChatMessage) -> ChatMessage: ...
    def get_messages(self, conversation_id: str) -> list[ChatMessage]: ...
    def list_conversations(self, user_id: str) -> list[str]:
        """Storage keys of every conversation of `user_id` (messages or a summary)."""
        ...
    def get_messages_page(
        self, conversation_id: str, limit: int, before_id: str | None = None
    ) -> list[ChatMessage]: ...
    def delete_messages(self, conversation_id: str, message_ids: list[str]) -> int: ...
    def get_summary(self, conversation_id: str) -> ConversationSummary | None: ...
    def save_summary(self, summary: ConversationSummary) -> ConversationSummary: ...

    # --- readiness (Phase 2.7) ---
    def save_readiness(self, entry: ReadinessEntry) -> ReadinessEntry: ...
    def get_readiness(self, user_id: str, day: str) -> ReadinessEntry | None: ...
    def list_readiness(self, user_id: str, limit: int = 14) -> list[ReadinessEntry]: ...

    # --- cost metering ---
    def record_usage(self, event: UsageEvent) -> UsageEvent: ...
    def list_usage(self, user_id: str) -> list[UsageEvent]: ...

    # --- observation store (DESIGN.md §6) ---
    def add_observation(self, observation: Observation) -> Observation | None: ...
    def add_observations(self, observations: list[Observation]) -> list[Observation]: ...
    def get_observation(
        self, user_id: str, kind: str, source: str, external_id: str
    ) -> Observation | None: ...
    def query_observations(self, query: ObservationQuery) -> list[Observation]: ...
    def replace_observation(self, observation: Observation) -> None:
        """Store `observation` over the one with its idempotency key (nothing when there is none)."""
        ...
    def delete_observations(self, user_id: str, source: str, external_id_prefix: str) -> int:
        """Remove a user's observations from `source` whose external id starts with
        `external_id_prefix` (e.g. every set of one manually logged session, when the user
        deletes that log). Returns how many were removed."""
        ...
    def get_sync_cursor(self, user_id: str, source: str, stream: str) -> SyncCursor | None: ...
    def set_sync_cursor(self, cursor: SyncCursor) -> SyncCursor: ...
    def list_sync_cursors(self, user_id: str) -> list[SyncCursor]: ...
    def find_sync_cursors(self, source: str, stream: str, value: str) -> list[SyncCursor]:
        """Every user's cursor for (source, stream) holding this value: who an outside
        service's own id (a Garmin user id, a sign-in state) belongs to."""
        ...
    def advance_sync_cursor(
        self, user_id: str, source: str, stream: str, cursor_value: str, backfill_complete: bool = False
    ) -> SyncCursor: ...

    # --- tenancy ---
    def get_account(self, subject: str) -> Account | None:
        """The sign-in identity `subject` ("<issuer>|<sub>"), if it signed in before."""
        ...

    def save_account(self, account: Account) -> Account: ...

    def add_account(self, account: Account) -> Account:
        """Store `account` unless its subject is already stored; the stored one either way
        (two first requests of one new identity agree on one user)."""
        ...

    def list_accounts(self) -> list[Account]:
        """Every sign-in identity, oldest first (the admin view)."""
        ...

    def accounts_for_user(self, user_id: str) -> list[Account]:
        """The sign-ins of one user (a deleted one and its successor), oldest first."""
        ...

    def get_membership(self, user_id: str) -> Membership | None: ...

    def save_membership(self, membership: Membership) -> Membership: ...

    def get_last_use(self, user_id: str) -> LastUse | None: ...

    def get_subscription(self, user_id: str) -> Subscription | None: ...

    def save_subscription(self, sub: Subscription) -> Subscription: ...

    def delete_subscription(self, user_id: str) -> None: ...

    def list_subscriptions(self) -> list[Subscription]: ...

    def list_store_subscriptions(self, user_id: str | None = None) -> list[Subscription]:
        """Subscriptions bought in the phone app through Apple or Google, oldest first:
        a person's own, or everyone's with no `user_id`. Several per person can exist (one
        per store, or a new one after the old ended), unlike the website's one."""
        ...

    def save_store_subscription(self, sub: Subscription) -> Subscription: ...

    def delete_store_subscriptions(self, user_id: str) -> None: ...

    def list_passes(self, user_id: str | None = None) -> list[CoachPass]:
        """A person's fixed offers (3, 6 or 12 months), oldest first; everyone's with no
        `user_id` (a refund names only the purchase)."""
        ...

    def save_pass(self, coach_pass: CoachPass) -> CoachPass: ...

    def delete_passes(self, user_id: str) -> None: ...

    def get_billing_event(self, provider: str, event_id: str) -> BillingEvent | None: ...

    def save_billing_event(self, event: BillingEvent) -> BillingEvent: ...

    def save_last_use(self, use: LastUse) -> LastUse: ...

    def get_app_client(self, user_id: str, platform: str) -> AppClient | None: ...

    def save_app_client(self, client: AppClient) -> AppClient: ...

    def list_app_clients(self) -> list[AppClient]:
        """Everyone's apps, one per person and kind of device (app.app_clients)."""
        ...

    def get_role(self, user_id: str) -> UserRole | None: ...

    def save_role(self, role: UserRole) -> UserRole: ...

    def list_roles(self) -> list[UserRole]: ...

    def delete_role(self, user_id: str) -> None: ...

    def get_consent(self, user_id: str) -> Consent | None: ...

    def save_consent(self, consent: Consent) -> Consent: ...

    def get_allowance_config(self) -> AllowanceConfig | None: ...

    def save_allowance_config(self, config: AllowanceConfig) -> AllowanceConfig: ...

    def get_join_config(self) -> JoinConfig | None: ...

    def save_join_config(self, config: JoinConfig) -> JoinConfig: ...

    def get_feature_switches(self) -> FeatureSwitches | None: ...

    def save_feature_switches(self, switches: FeatureSwitches) -> FeatureSwitches: ...

    def get_throwaway_accounts(self) -> ThrowawayAccounts | None: ...

    def save_throwaway_accounts(self, accounts: ThrowawayAccounts) -> ThrowawayAccounts: ...

    def get_news_state(self) -> NewsState | None: ...

    def save_news_state(self, state: NewsState) -> NewsState: ...

    def get_scheduler_state(self) -> SchedulerState | None: ...

    def save_scheduler_state(self, state: SchedulerState) -> SchedulerState: ...

    def hold_scheduler_lease(self) -> bool:
        """True while this process is the one that runs the background jobs. Two API
        copies share the database during a rolling deploy; only the holder runs the
        scheduler's work (Postgres: a session advisory lock, freed when its holder exits).
        A store only one process opens (memory, SQLite) always holds it."""
        ...

    def release_scheduler_lease(self) -> None:
        """Hand the background jobs to another copy (on shutdown)."""
        ...

    def add_waitlist_entry(self, entry: WaitlistEntry) -> bool:
        """Store a landing-page sign-up; False (and nothing changes) if the address is
        already on the list."""
        ...

    def list_waitlist(self) -> list[WaitlistEntry]:
        """Everyone on the waiting list, oldest first."""
        ...

    def delete_waitlist_entry(self, email: str) -> bool: ...

    def get_gift(self, code: str) -> Gift | None: ...

    def list_gifts(self) -> list[Gift]: ...

    def save_gift(self, gift: Gift) -> Gift: ...

    # --- feedback about the app + how it's used (app.coach.feedback, app.coach.app_use) ---
    def add_feedback(self, feedback: Feedback) -> Feedback: ...

    def list_feedback(self, user_id: str | None = None) -> list[Feedback]:
        """Feedback answers, newest first (one person's, or everyone's)."""
        ...

    def get_feedback_asks(self, user_id: str) -> FeedbackAsks | None: ...

    def save_feedback_asks(self, asks: FeedbackAsks) -> FeedbackAsks: ...

    def get_routine(self, user_id: str) -> Routine | None:
        """Their daily mobility routine (app/coach/daily_routine.py)."""
        ...

    def save_routine(self, routine: Routine) -> Routine: ...

    def get_sent_mails(self, user_id: str) -> SentMails | None: ...

    def save_sent_mails(self, mails: SentMails) -> SentMails: ...

    def get_problems(self, user_id: str) -> Problems | None: ...

    def save_problems(self, problems: Problems) -> Problems: ...

    def get_came_from(self, user_id: str) -> CameFrom | None: ...

    def save_came_from(self, came_from: CameFrom) -> CameFrom: ...

    def list_came_from(self) -> list[CameFrom]: ...

    # --- inviting friends (app.billing.invites) ---
    def get_invite(self, user_id: str) -> Invite | None: ...

    def get_invite_by_code(self, code: str) -> Invite | None: ...

    def list_invites(self) -> list[Invite]: ...

    def save_invite(self, invite: Invite) -> Invite: ...

    def count_use(self, day: str, name: str) -> None:
        """Add one to the day's total for `name` (no user: totals only)."""
        ...

    def list_use_counts(self, since_day: str) -> list[UseCount]:
        """Every day's totals from `since_day` (YYYY-MM-DD) on."""
        ...

    def save_waitlist_entry(self, entry: WaitlistEntry) -> WaitlistEntry:
        """Store an entry, replacing the one with the same address (e.g. marked invited)."""
        ...

    def add_admin_action(self, action: AdminAction) -> None:
        """Record one change an admin made in Admin."""
        ...

    def list_admin_actions(self, limit: int = 200) -> list[AdminAction]:
        """The latest admin changes, newest first."""
        ...

    def month_spend_by_user(self, month: str) -> dict[str, float]:
        """LLM spend (USD) per user for the UTC month "YYYY-MM"."""
        ...

    def list_user_ids(self) -> list[str]:
        """Every user with stored state (a profile, a plan or a sync cursor), sorted: the
        users the scheduler's daily work runs for."""
        ...

    # --- debug / wipe ---
    def wipe_user_data(self, user_id: str, *, keep_account: bool = False) -> None:
        """Remove all data for a given user. `keep_account` (Settings → Start over) keeps
        what belongs to the account rather than to their training: when they last used
        the app and the feedback they sent us."""
        ...


class InMemoryRepository:
    """Dict-backed store. Process-local; fine for M1 and tests."""

    def ping(self) -> None:
        """Nothing to reach: the data lives in this process."""

    def __init__(self) -> None:
        self._users: dict[str, UserModel] = {}
        self._learnings: dict[str, list[Learning]] = {}
        self._traits: dict[tuple[str, str], ProfileTrait] = {}
        self._plans: dict[str, Plan] = {}
        self._messages: dict[str, list[ChatMessage]] = {}
        self._summaries: dict[str, ConversationSummary] = {}
        self._usage: list[UsageEvent] = []
        self._readiness: list[ReadinessEntry] = []
        # Observation store
        self._observations: dict[tuple[str, str, str, str], Observation] = {}
        self._sync_cursors: dict[tuple[str, str, str], SyncCursor] = {}
        self._accounts: dict[str, Account] = {}
        self._memberships: dict[str, Membership] = {}
        self._last_use: dict[str, LastUse] = {}
        self._app_clients: dict[tuple[str, str], AppClient] = {}
        self._subscriptions: dict[str, Subscription] = {}
        self._store_subscriptions: dict[str, Subscription] = {}
        self._passes: dict[str, CoachPass] = {}
        self._billing_events: dict[tuple[str, str], BillingEvent] = {}
        self._allowance_config: AllowanceConfig | None = None
        self._join_config: JoinConfig | None = None
        self._feature_switches: FeatureSwitches | None = None
        self._throwaway_accounts: ThrowawayAccounts | None = None
        self._news_state: NewsState | None = None
        self._scheduler_state: SchedulerState | None = None
        self._consents: dict[str, Consent] = {}
        self._roles: dict[str, UserRole] = {}
        self._waitlist: dict[str, WaitlistEntry] = {}
        self._gifts: dict[str, Gift] = {}
        self._feedback: list[Feedback] = []
        self._feedback_asks: dict[str, FeedbackAsks] = {}
        self._came_from: dict[str, CameFrom] = {}
        self._invites: dict[str, Invite] = {}
        self._sent_mails: dict[str, SentMails] = {}
        self._routines: dict[str, Routine] = {}
        self._problems: dict[str, Problems] = {}
        self._use_counts: dict[tuple[str, str], int] = {}
        self._admin_actions: list[AdminAction] = []

    def get_user_model(self, user_id: str) -> UserModel:
        # Not stored until saved, like the SQL store.
        return self._users.get(user_id) or UserModel(user_id=user_id)

    def save_user_model(self, model: UserModel) -> UserModel:
        self._users[model.user_id] = model
        return model

    def list_learnings(self, user_id: str) -> list[Learning]:
        return list(self._learnings.get(user_id, []))

    def add_learning(self, learning: Learning) -> Learning:
        # Upsert by id (matches the SQL backends' ON CONFLICT behaviour) so crystallization
        # can update a learning in place (confidence/last_seen/status) by reusing its id.
        bucket = self._learnings.setdefault(learning.user_id, [])
        for i, existing in enumerate(bucket):
            if existing.id == learning.id:
                bucket[i] = learning
                return learning
        bucket.append(learning)
        return learning

    def list_traits(self, user_id: str) -> list[ProfileTrait]:
        return [t for (uid, _), t in self._traits.items() if uid == user_id]

    def save_trait(self, trait: ProfileTrait) -> ProfileTrait:
        # Upsert by (user_id, key): one governed row per trait key. Keep the row's
        # original id so evidence/audit references stay stable across rebuilds.
        key = (trait.user_id, trait.key)
        existing = self._traits.get(key)
        if existing is not None:
            trait = trait.model_copy(update={"id": existing.id})
        self._traits[key] = trait
        return trait

    def delete_trait(self, user_id: str, key: str) -> None:
        self._traits.pop((user_id, key), None)

    def get_plan(self, plan_id: str) -> Plan | None:
        plan = self._plans.get(plan_id)
        return with_guesses(self, plan) if plan else None

    def save_plan(self, plan: Plan) -> Plan:
        self._plans[plan.id] = with_guesses(self, plan)
        plan_saved(self, plan)
        return plan

    def save_plan_versioned(self, plan_id: str, expected_version: int, plan: Plan) -> Plan:
        with_guesses(self, plan)
        current = self._plans.get(plan_id)
        if current is None:
            raise PlanNotFoundError(plan_id)
        if current.version != expected_version:
            raise PlanVersionConflict(plan_id, expected_version, current.version)
        self._plans[plan_id] = plan
        plan_saved(self, plan)
        return plan

    def delete_plans(self, user_id: str) -> int:
        doomed = [pid for pid, p in self._plans.items() if p.user_id == user_id]
        for pid in doomed:
            self._plans.pop(pid, None)
        return len(doomed)

    def list_plans(self, user_id: str) -> list[Plan]:
        plans = [p for p in self._plans.values() if p.user_id == user_id]
        return with_guesses_all(self, user_id, plans)

    def append_message(self, message: ChatMessage) -> ChatMessage:
        self._messages.setdefault(message.conversation_id, []).append(message)
        return message

    def get_messages(self, conversation_id: str) -> list[ChatMessage]:
        return list(self._messages.get(conversation_id, []))

    def list_conversations(self, user_id: str) -> list[str]:
        keys = [*self._messages, *(k for k in self._summaries if k not in self._messages)]
        return [k for k in keys if conversation_belongs_to(user_id, k)]

    def get_messages_page(
        self, conversation_id: str, limit: int, before_id: str | None = None
    ) -> list[ChatMessage]:
        msgs = self._messages.get(conversation_id, [])
        end = len(msgs)
        if before_id is not None:
            end = next((i for i, m in enumerate(msgs) if m.id == before_id), 0)
        return list(msgs[max(0, end - limit):end])

    def delete_messages(self, conversation_id: str, message_ids: list[str]) -> int:
        drop = set(message_ids)
        msgs = self._messages.get(conversation_id, [])
        kept = [m for m in msgs if m.id not in drop]
        self._messages[conversation_id] = kept
        return len(msgs) - len(kept)

    def get_summary(self, conversation_id: str) -> ConversationSummary | None:
        return self._summaries.get(conversation_id)

    def save_summary(self, summary: ConversationSummary) -> ConversationSummary:
        self._summaries[summary.conversation_id] = summary
        return summary

    def record_usage(self, event: UsageEvent) -> UsageEvent:
        self._usage.append(event)
        return event

    def list_usage(self, user_id: str) -> list[UsageEvent]:
        return [e for e in self._usage if e.user_id == user_id]

    # --- readiness ---
    def save_readiness(self, entry: ReadinessEntry) -> ReadinessEntry:
        # Upsert by user_id + day
        for i, existing in enumerate(self._readiness):
            if existing.user_id == entry.user_id and existing.day == entry.day:
                self._readiness[i] = entry
                return entry
        self._readiness.append(entry)
        return entry

    def get_readiness(self, user_id: str, day: str) -> ReadinessEntry | None:
        for r in self._readiness:
            if r.user_id == user_id and str(r.day) == day:
                return r
        return None

    def list_readiness(self, user_id: str, limit: int = 14) -> list[ReadinessEntry]:
        entries = [r for r in self._readiness if r.user_id == user_id]
        entries.sort(key=lambda x: str(x.day), reverse=True)
        return entries[:limit]

    # --- observation store ---
    def add_observation(self, observation: Observation) -> Observation | None:
        """Add an observation if not already present (idempotent)."""
        key = observation.idempotency_key
        if key in self._observations:
            return None
        self._observations[key] = observation
        return observation

    def add_observations(self, observations: list[Observation]) -> list[Observation]:
        """Add multiple observations. Returns the list of observations that were actually added."""
        added = []
        for obs in observations:
            result = self.add_observation(obs)
            if result is not None:
                added.append(result)
        return added

    def get_observation(
        self, user_id: str, kind: str, source: str, external_id: str
    ) -> Observation | None:
        """Get an observation by its idempotency key."""
        key = (user_id, kind, source, external_id)
        return self._observations.get(key)

    def replace_observation(self, observation: Observation) -> None:
        if observation.idempotency_key in self._observations:
            self._observations[observation.idempotency_key] = observation

    def delete_observations(self, user_id: str, source: str, external_id_prefix: str) -> int:
        doomed = [
            k for k, o in self._observations.items()
            if o.user_id == user_id and o.source == source
            and o.external_id.startswith(external_id_prefix)
        ]
        for k in doomed:
            del self._observations[k]
        return len(doomed)

    def query_observations(self, query: ObservationQuery) -> list[Observation]:
        """Query observations matching the criteria."""
        results = []
        for obs in self._observations.values():
            if obs.user_id != query.user_id:
                continue
            if query.kind is not None and obs.kind != query.kind:
                continue
            if query.source is not None and obs.source != query.source:
                continue
            if query.start_day is not None and obs.day < query.start_day:
                continue
            if query.end_day is not None and obs.day > query.end_day:
                continue
            results.append(obs)

        # Sort by timestamp descending
        results.sort(key=lambda o: o.timestamp, reverse=True)
        if query.limit is not None:
            results = results[: query.limit]
        return results

    def get_sync_cursor(self, user_id: str, source: str, stream: str) -> SyncCursor | None:
        """Get the sync cursor for a (user_id, source, stream) combination."""
        key = (user_id, source, stream)
        return self._sync_cursors.get(key)

    def list_sync_cursors(self, user_id: str) -> list[SyncCursor]:
        return [c for k, c in self._sync_cursors.items() if k[0] == user_id]

    def find_sync_cursors(self, source: str, stream: str, value: str) -> list[SyncCursor]:
        return [c for k, c in self._sync_cursors.items()
                if k[1] == source and k[2] == stream and c.cursor_value == value]

    def set_sync_cursor(self, cursor: SyncCursor) -> SyncCursor:
        """Set/update a sync cursor."""
        self._sync_cursors[cursor.sync_key] = cursor
        return cursor

    def advance_sync_cursor(
        self, user_id: str, source: str, stream: str, cursor_value: str, backfill_complete: bool = False
    ) -> SyncCursor:
        """Advance a sync cursor to a new value."""
        key = (user_id, source, stream)
        now = clock.now()
        if key in self._sync_cursors:
            cursor = self._sync_cursors[key]
            cursor.cursor_value = cursor_value
            cursor.last_sync = now
            cursor.backfill_complete = backfill_complete
        else:
            cursor = SyncCursor(
                user_id=user_id,
                source=source,
                stream=stream,
                last_sync=now,
                cursor_value=cursor_value,
                backfill_complete=backfill_complete,
            )
        self._sync_cursors[key] = cursor
        return cursor

    def get_account(self, subject: str) -> Account | None:
        return self._accounts.get(subject)

    def save_account(self, account: Account) -> Account:
        self._accounts[account.subject] = account
        return account

    def add_account(self, account: Account) -> Account:
        return self._accounts.setdefault(account.subject, account)

    def list_accounts(self) -> list[Account]:
        return sorted(self._accounts.values(), key=lambda a: a.created_at)

    def accounts_for_user(self, user_id: str) -> list[Account]:
        return [a for a in self.list_accounts() if a.user_id == user_id]

    def get_membership(self, user_id: str) -> Membership | None:
        return self._memberships.get(user_id)

    def save_membership(self, membership: Membership) -> Membership:
        self._memberships[membership.user_id] = membership
        return membership

    def get_last_use(self, user_id: str) -> LastUse | None:
        return self._last_use.get(user_id)

    def save_last_use(self, use: LastUse) -> LastUse:
        self._last_use[use.user_id] = use
        return use

    def get_app_client(self, user_id: str, platform: str) -> AppClient | None:
        return self._app_clients.get((user_id, platform))

    def save_app_client(self, client: AppClient) -> AppClient:
        self._app_clients[(client.user_id, client.platform)] = client
        return client

    def list_app_clients(self) -> list[AppClient]:
        return list(self._app_clients.values())

    def get_subscription(self, user_id: str) -> Subscription | None:
        return self._subscriptions.get(user_id)

    def save_subscription(self, sub: Subscription) -> Subscription:
        self._subscriptions[sub.user_id] = sub
        return sub

    def delete_subscription(self, user_id: str) -> None:
        self._subscriptions.pop(user_id, None)

    def list_subscriptions(self) -> list[Subscription]:
        return sorted(self._subscriptions.values(), key=lambda s: s.created_at)

    def list_store_subscriptions(self, user_id: str | None = None) -> list[Subscription]:
        return sorted((s for s in self._store_subscriptions.values()
                       if user_id is None or s.user_id == user_id), key=lambda s: s.created_at)

    def save_store_subscription(self, sub: Subscription) -> Subscription:
        self._store_subscriptions[store_key(sub)] = sub
        return sub

    def delete_store_subscriptions(self, user_id: str) -> None:
        self._store_subscriptions = {k: s for k, s in self._store_subscriptions.items()
                                     if s.user_id != user_id}

    def list_passes(self, user_id: str | None = None) -> list[CoachPass]:
        return sorted((p for p in self._passes.values() if user_id is None or p.user_id == user_id),
                      key=lambda p: p.created_at)

    def save_pass(self, coach_pass: CoachPass) -> CoachPass:
        self._passes[coach_pass.id] = coach_pass
        return coach_pass

    def delete_passes(self, user_id: str) -> None:
        self._passes = {k: p for k, p in self._passes.items() if p.user_id != user_id}

    def get_billing_event(self, provider: str, event_id: str) -> BillingEvent | None:
        return self._billing_events.get((provider, event_id))

    def save_billing_event(self, event: BillingEvent) -> BillingEvent:
        self._billing_events[(event.provider, event.event_id)] = event
        return event

    def get_role(self, user_id: str) -> UserRole | None:
        return self._roles.get(user_id)

    def save_role(self, role: UserRole) -> UserRole:
        self._roles[role.user_id] = role
        return role

    def list_roles(self) -> list[UserRole]:
        return list(self._roles.values())

    def delete_role(self, user_id: str) -> None:
        self._roles.pop(user_id, None)

    def get_consent(self, user_id: str) -> Consent | None:
        return self._consents.get(user_id)

    def save_consent(self, consent: Consent) -> Consent:
        self._consents[consent.user_id] = consent
        return consent

    def get_allowance_config(self) -> AllowanceConfig | None:
        return self._allowance_config

    def save_allowance_config(self, config: AllowanceConfig) -> AllowanceConfig:
        self._allowance_config = config
        return config

    def get_join_config(self) -> JoinConfig | None:
        return self._join_config

    def save_join_config(self, config: JoinConfig) -> JoinConfig:
        self._join_config = config
        return config

    def get_feature_switches(self) -> FeatureSwitches | None:
        return self._feature_switches

    def save_feature_switches(self, switches: FeatureSwitches) -> FeatureSwitches:
        self._feature_switches = switches
        return switches

    def get_throwaway_accounts(self) -> ThrowawayAccounts | None:
        return self._throwaway_accounts

    def save_throwaway_accounts(self, accounts: ThrowawayAccounts) -> ThrowawayAccounts:
        self._throwaway_accounts = accounts
        return accounts

    def get_news_state(self) -> NewsState | None:
        return self._news_state

    def save_news_state(self, state: NewsState) -> NewsState:
        self._news_state = state
        return state

    def get_scheduler_state(self) -> SchedulerState | None:
        return self._scheduler_state

    def save_scheduler_state(self, state: SchedulerState) -> SchedulerState:
        self._scheduler_state = state
        return state

    def hold_scheduler_lease(self) -> bool:
        return True  # one process owns an in-memory store

    def release_scheduler_lease(self) -> None:
        return None

    def add_waitlist_entry(self, entry: WaitlistEntry) -> bool:
        if entry.email in self._waitlist:
            return False
        self._waitlist[entry.email] = entry
        return True

    def list_waitlist(self) -> list[WaitlistEntry]:
        return sorted(self._waitlist.values(), key=lambda e: e.created_at)

    def delete_waitlist_entry(self, email: str) -> bool:
        return self._waitlist.pop(email.strip().lower(), None) is not None

    def get_gift(self, code: str) -> Gift | None:
        return self._gifts.get(code)

    def list_gifts(self) -> list[Gift]:
        return sorted(self._gifts.values(), key=lambda g: g.created_at)

    def save_gift(self, gift: Gift) -> Gift:
        self._gifts[gift.code] = gift
        return gift

    def add_feedback(self, feedback: Feedback) -> Feedback:
        self._feedback.append(feedback)
        return feedback

    def list_feedback(self, user_id: str | None = None) -> list[Feedback]:
        rows = [f for f in self._feedback if user_id is None or f.user_id == user_id]
        return sorted(rows, key=lambda f: f.created_at, reverse=True)

    def get_feedback_asks(self, user_id: str) -> FeedbackAsks | None:
        return self._feedback_asks.get(user_id)

    def save_feedback_asks(self, asks: FeedbackAsks) -> FeedbackAsks:
        self._feedback_asks[asks.user_id] = asks
        return asks

    def get_routine(self, user_id: str) -> Routine | None:
        found = self._routines.get(user_id)
        return found.model_copy(deep=True) if found else None

    def save_routine(self, routine: Routine) -> Routine:
        self._routines[routine.user_id] = routine.model_copy(deep=True)
        return routine

    def get_sent_mails(self, user_id: str) -> SentMails | None:
        return self._sent_mails.get(user_id)

    def save_sent_mails(self, mails: SentMails) -> SentMails:
        self._sent_mails[mails.user_id] = mails
        return mails

    def get_problems(self, user_id: str) -> Problems | None:
        return self._problems.get(user_id)

    def save_problems(self, problems: Problems) -> Problems:
        self._problems[problems.user_id] = problems
        return problems

    def get_came_from(self, user_id: str) -> CameFrom | None:
        return self._came_from.get(user_id)

    def save_came_from(self, came_from: CameFrom) -> CameFrom:
        self._came_from[came_from.user_id] = came_from
        return came_from

    def list_came_from(self) -> list[CameFrom]:
        return list(self._came_from.values())

    def get_invite(self, user_id: str) -> Invite | None:
        return self._invites.get(user_id)

    def get_invite_by_code(self, code: str) -> Invite | None:
        return next((i for i in self._invites.values() if i.code == code), None)

    def list_invites(self) -> list[Invite]:
        return list(self._invites.values())

    def save_invite(self, invite: Invite) -> Invite:
        self._invites[invite.user_id] = invite
        return invite

    def count_use(self, day: str, name: str) -> None:
        self._use_counts[(day, name)] = self._use_counts.get((day, name), 0) + 1

    def list_use_counts(self, since_day: str) -> list[UseCount]:
        return [UseCount(day=d, name=n, count=c) for (d, n), c in sorted(self._use_counts.items())
                if d >= since_day]

    def save_waitlist_entry(self, entry: WaitlistEntry) -> WaitlistEntry:
        self._waitlist[entry.email] = entry
        return entry

    def add_admin_action(self, action: AdminAction) -> None:
        self._admin_actions.append(action)

    def list_admin_actions(self, limit: int = 200) -> list[AdminAction]:
        return sorted(self._admin_actions, key=lambda a: a.at, reverse=True)[:limit]

    def month_spend_by_user(self, month: str) -> dict[str, float]:
        return _month_spend(self._usage, month)

    def list_user_ids(self) -> list[str]:
        ids = set(self._users) | {p.user_id for p in self._plans.values()}
        ids |= {k[0] for k in self._sync_cursors}
        return sorted(ids)

    def wipe_user_data(self, user_id: str, *, keep_account: bool = False) -> None:
        """Remove all data for a given user (`keep_account`: see the protocol)."""
        self._users.pop(user_id, None)
        self._learnings.pop(user_id, None)
        self._traits = {k: t for k, t in self._traits.items() if k[0] != user_id}
        self._readiness = [r for r in self._readiness if r.user_id != user_id]
        self._routines.pop(user_id, None)
        if not keep_account:
            self._last_use.pop(user_id, None)
            self._app_clients = {k: v for k, v in self._app_clients.items() if k[0] != user_id}
            self._feedback = [f for f in self._feedback if f.user_id != user_id]
            self._feedback_asks.pop(user_id, None)
            self._came_from.pop(user_id, None)
            self._invites.pop(user_id, None)
            self._sent_mails.pop(user_id, None)
            self._problems.pop(user_id, None)
        # Usage rows stay: they are this month's spend against the allowance, and starting
        # over must not reset it.
        plan_ids_to_remove = [p.id for p in self._plans.values() if p.user_id == user_id]
        for plan_id in plan_ids_to_remove:
            self._plans.pop(plan_id, None)
        self._messages = {
            k: v for k, v in self._messages.items() if not conversation_belongs_to(user_id, k)
        }
        self._summaries = {
            k: v for k, v in self._summaries.items() if not conversation_belongs_to(user_id, k)
        }
        keys_to_remove = [
            key for key, obs in self._observations.items()
            if obs.user_id == user_id
        ]
        for key in keys_to_remove:
            self._observations.pop(key, None)
        keys_to_remove = [
            key for key in self._sync_cursors
            if key[0] == user_id
        ]
        for key in keys_to_remove:
            self._sync_cursors.pop(key, None)


def with_guesses(repo: Repository, plan: Plan) -> Plan:
    """`plan` with the first guess at each lift's weight worked out for its athlete's
    current profile (load.first_guess.v2), so a guess follows a body weight or level the
    athlete changed. Every store does this on each plan read and save."""
    from app.coach.start_loads import stamp_guesses

    return stamp_guesses(plan, repo.get_user_model(plan.user_id))


def with_guesses_all(repo: Repository, user_id: str, plans: list[Plan]) -> list[Plan]:
    """`with_guesses` for one athlete's plans, reading their profile once."""
    from app.coach.start_loads import stamp_guesses

    if not plans:
        return plans
    user = repo.get_user_model(user_id)
    return [stamp_guesses(p, user) for p in plans]


def make_repository(settings) -> Repository:
    """Pick the repository implementation from `settings.database_url` (DESIGN §12).

    * ``memory://`` (or empty)     → in-process store (tests, ephemeral runs)
    * ``sqlite:///path`` / ``.db`` → durable local dev DB (stdlib sqlite3)
    * ``postgresql://…``          → deploy DB (psycopg, from the `db` extra)

    The whole app depends only on the `Repository` protocol; this is the one place that
    knows which concrete store is live.
    """
    url = (settings.database_url or "").strip()
    if not url or url.startswith("memory:"):
        return InMemoryRepository()
    if url.startswith("sqlite"):
        from app.data.repository_sql import SqliteRepository

        # sqlite:///rel/path → "rel/path" (relative); sqlite:////abs → "/abs" (absolute);
        # a bare path is taken as-is.
        if url.startswith("sqlite:////"):
            path = "/" + url[len("sqlite:////") :]
        elif url.startswith("sqlite:///"):
            path = url[len("sqlite:///") :]
        elif "://" in url:
            path = url.split("://", 1)[1]
        else:
            path = url
        return SqliteRepository(path or "./data/coach.db")
    if url.startswith("postgres"):
        from app.data.repository_sql import PostgresRepository

        return PostgresRepository(url)
    raise ValueError(f"Unsupported database_url: {url!r}")


def _month_spend(events, month: str) -> dict[str, float]:
    """Sum `cost_usd` per user over the usage events created in UTC month `month`."""
    out: dict[str, float] = {}
    for e in events:
        if e.created_at is not None and e.created_at.astimezone(UTC).strftime("%Y-%m") == month:
            out[e.user_id] = out.get(e.user_id, 0.0) + e.cost_usd
    return {k: round(v, 6) for k, v in out.items()}
