"""Durable document-store repositories (M2, DESIGN.md D10/§8/§12).

The app codes against the `Repository` seam. M1 shipped `InMemoryRepository` (still used by
tests). M2 adds durable implementations so the adaptation loop's accumulated signal —
session logs, Actuals, corroborated learnings — survives restarts:

* `SqliteRepository`  — zero-setup dev DB (stdlib `sqlite3`, no extra deps). DESIGN §12.
* `PostgresRepository` — deploy DB (psycopg, from the `db` extra). DESIGN §12.

Both are *document stores*: each aggregate (plan, user model, learning, message, …) is
persisted as a JSON blob of its canonical Pydantic model, keyed by id. This keeps the
plan's versioned/diffable shape byte-for-byte and makes the Postgres↔SQLite swap trivial
(D10 "keep the swap cheap"). pgvector columns for RAG/embeddings slot in later without
reworking this.

The two backends share all CRUD logic in `_DocumentRepository`; they differ only in how a
connection is opened, the parameter placeholder (`?` vs `%s`), and the column type for the
JSON `doc` (TEXT vs JSONB). Everything else is identical.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

from app import clock
from app.data.observation import ObservationQuery
from app.i18n_content import STORE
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
    ReadinessEntry,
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
from app.tenancy import conversation_belongs_to, conversation_key, has_bare_keys


def with_guesses(repo: Any, plan: Plan) -> Plan:
    from app.data.repository import with_guesses as stamp

    return stamp(repo, plan)


def with_guesses_all(repo: Any, user_id: str, plans: list[Plan]) -> list[Plan]:
    from app.data.repository import with_guesses_all as stamp

    return stamp(repo, user_id, plans)

logger = logging.getLogger(__name__)


def _dump(model: Any) -> str:
    # Saved text stays as written; only what a reader is sent is in their language.
    return model.model_dump_json(context=STORE)


def _plan_saved(repo: Any, plan: Plan) -> None:
    from app.data.repository import plan_saved

    plan_saved(repo, plan)


class _DocumentRepository:
    """Shared document-store CRUD. Subclasses supply a DB-API connection and dialect bits.

    `_ph` is the parameter placeholder ("?" for sqlite, "%s" for psycopg). `_doc_type` is
    the SQL type for the JSON column. A single lock serializes access so the repo is safe
    under FastAPI's sync-handler threadpool; a module-global monotonic counter orders
    append-only rows (messages, usage) independent of wall-clock timestamps.
    """

    _ph = "?"
    _doc_type = "TEXT"
    _doc_ph = "?"  # placeholder for the JSON `doc` value (Postgres needs a ::jsonb cast)
    # SQL expression reading the plan's `version` out of the JSON doc, for the
    # compare-and-set in save_plan_versioned (dialect-specific).
    _version_expr = "json_extract(doc, '$.version')"
    # SQL expressions for extracting JSON fields (dialect-specific).
    _json_extract_day = "json_extract(doc, '$.day')"
    _json_extract_timestamp = "json_extract(doc, '$.timestamp')"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seq = 0

    # -- hooks subclasses implement --
    def _execute(self, sql: str, params: tuple = ()) -> Any:  # pragma: no cover - abstract
        raise NotImplementedError

    def _commit(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    # -- schema --
    def _schema(self) -> list[str]:
        d = self._doc_type
        return [
            f"CREATE TABLE IF NOT EXISTS user_models (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            (
                "CREATE TABLE IF NOT EXISTS learnings "
                f"(pk TEXT PRIMARY KEY, user_id TEXT NOT NULL, doc {d} NOT NULL)"
            ),
            (
                "CREATE TABLE IF NOT EXISTS traits "
                f"(pk TEXT PRIMARY KEY, user_id TEXT NOT NULL, key TEXT NOT NULL, doc {d} NOT NULL)"
            ),
            (
                "CREATE TABLE IF NOT EXISTS plans "
                f"(pk TEXT PRIMARY KEY, user_id TEXT NOT NULL, doc {d} NOT NULL)"
            ),
            (
                "CREATE TABLE IF NOT EXISTS messages "
                "(pk TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, seq BIGINT NOT NULL, "
                f"doc {d} NOT NULL)"
            ),
            f"CREATE TABLE IF NOT EXISTS summaries (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            (
                f"CREATE TABLE IF NOT EXISTS readiness "
                f"(pk TEXT PRIMARY KEY, user_id TEXT NOT NULL, doc {d} NOT NULL)"
            ),
            (
                "CREATE TABLE IF NOT EXISTS usage "
                "(pk TEXT PRIMARY KEY, user_id TEXT NOT NULL, seq BIGINT NOT NULL, "
                f"doc {d} NOT NULL)"
            ),
            # Observation store tables
            (
                f"CREATE TABLE IF NOT EXISTS observations "
                f"(user_id TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL, "
                f"external_id TEXT NOT NULL, doc {d} NOT NULL, "
                f"PRIMARY KEY (user_id, kind, source, external_id))"
            ),
            (
                f"CREATE TABLE IF NOT EXISTS sync_cursors "
                f"(user_id TEXT NOT NULL, source TEXT NOT NULL, stream TEXT NOT NULL, "
                f"doc {d} NOT NULL, PRIMARY KEY (user_id, source, stream))"
            ),
            (
                "CREATE TABLE IF NOT EXISTS accounts "
                f"(pk TEXT PRIMARY KEY, user_id TEXT NOT NULL, doc {d} NOT NULL)"
            ),
            f"CREATE TABLE IF NOT EXISTS memberships (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS last_use (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS app_clients (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS subscriptions (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            (
                "CREATE TABLE IF NOT EXISTS store_subscriptions "
                f"(pk TEXT PRIMARY KEY, user_id TEXT NOT NULL, doc {d} NOT NULL)"
            ),
            (
                "CREATE TABLE IF NOT EXISTS coach_passes "
                f"(pk TEXT PRIMARY KEY, user_id TEXT NOT NULL, doc {d} NOT NULL)"
            ),
            f"CREATE TABLE IF NOT EXISTS billing_events (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS app_config (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS consents (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS roles (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS waitlist (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS gifts (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS admin_actions (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            (
                "CREATE TABLE IF NOT EXISTS feedback "
                f"(pk TEXT PRIMARY KEY, user_id TEXT NOT NULL, doc {d} NOT NULL)"
            ),
            f"CREATE TABLE IF NOT EXISTS feedback_asks (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS came_from (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS invites (pk TEXT PRIMARY KEY, code TEXT NOT NULL, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS routines (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS sent_mails (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            f"CREATE TABLE IF NOT EXISTS problems (pk TEXT PRIMARY KEY, doc {d} NOT NULL)",
            # Totals only: a day, a name and a count, never who.
            (
                "CREATE TABLE IF NOT EXISTS use_counts "
                "(day TEXT NOT NULL, name TEXT NOT NULL, n BIGINT NOT NULL, "
                "PRIMARY KEY (day, name))"
            ),
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_invites_code ON invites(code)",
            "CREATE INDEX IF NOT EXISTS ix_feedback_user ON feedback(user_id)",
            "CREATE INDEX IF NOT EXISTS ix_accounts_user ON accounts(user_id)",
            "CREATE INDEX IF NOT EXISTS ix_coach_passes_user ON coach_passes(user_id)",
            "CREATE INDEX IF NOT EXISTS ix_store_subscriptions_user ON store_subscriptions(user_id)",
            "CREATE INDEX IF NOT EXISTS ix_learnings_user ON learnings(user_id)",
            "CREATE INDEX IF NOT EXISTS ix_traits_user ON traits(user_id)",
            "CREATE INDEX IF NOT EXISTS ix_plans_user ON plans(user_id)",
            "CREATE INDEX IF NOT EXISTS ix_messages_convo ON messages(conversation_id, seq)",
            "CREATE INDEX IF NOT EXISTS ix_usage_user ON usage(user_id, seq)",
            "CREATE INDEX IF NOT EXISTS ix_observations_user ON observations(user_id)",
            "CREATE INDEX IF NOT EXISTS ix_observations_day ON observations(user_id, kind, source, external_id)",
            "CREATE INDEX IF NOT EXISTS ix_sync_cursors_user ON sync_cursors(user_id)",
            "CREATE INDEX IF NOT EXISTS ix_readiness_user ON readiness(user_id)",
        ]

    def _init_schema(self) -> None:
        with self._lock:
            for stmt in self._schema():
                self._execute(stmt)
            # Seed the seq counter past any rows already on disk so a restart never reuses
            # ordering values (which would scramble chronological reads).
            row = self._execute(
                "SELECT MAX(seq) FROM (SELECT seq FROM messages UNION ALL SELECT seq FROM usage)"
            ).fetchone()
            self._seq = int(row[0]) if row and row[0] is not None else 0
            self._commit()

    def _sql(self, template: str) -> str:
        """Rewrite placeholders to the backend dialect. `@doc@` marks the JSON `doc` value
        (Postgres casts text→jsonb there); `?` marks every other bound parameter."""
        template = template.replace("@doc@", self._doc_ph)
        return template.replace("?", self._ph) if self._ph != "?" else template

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    # --- user model + learnings (semantic memory) ---
    def get_user_model(self, user_id: str) -> UserModel:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM user_models WHERE pk = ?"), (user_id,)
            ).fetchone()
        if row is None:
            # Nothing is stored for someone until something about them is saved (a
            # waiting or not-yet-consenting person stays rowless).
            return UserModel(user_id=user_id)
        return UserModel.model_validate_json(_text(row[0]))

    def save_user_model(self, model: UserModel) -> UserModel:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO user_models (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (model.user_id, _dump(model)),
            )
            self._commit()
        return model

    def list_learnings(self, user_id: str) -> list[Learning]:
        with self._lock:
            rows = self._execute(
                self._sql("SELECT doc FROM learnings WHERE user_id = ? ORDER BY pk"), (user_id,)
            ).fetchall()
        return [Learning.model_validate_json(_text(r[0])) for r in rows]

    def add_learning(self, learning: Learning) -> Learning:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO learnings (pk, user_id, doc) VALUES (?, ?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc, user_id = excluded.user_id"
                ),
                (learning.id, learning.user_id, _dump(learning)),
            )
            self._commit()
        return learning

    # --- profile traits (DESIGN.md §5; one row per (user_id, key), pk = "user:key") ---
    def list_traits(self, user_id: str) -> list[ProfileTrait]:
        with self._lock:
            rows = self._execute(
                self._sql("SELECT doc FROM traits WHERE user_id = ? ORDER BY key"), (user_id,)
            ).fetchall()
        return [ProfileTrait.model_validate_json(_text(r[0])) for r in rows]

    def save_trait(self, trait: ProfileTrait) -> ProfileTrait:
        # Upsert by (user_id, key); keep the row's original id so evidence/audit
        # references stay stable across profile rebuilds.
        pk = f"{trait.user_id}:{trait.key}"
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM traits WHERE pk = ?"), (pk,)
            ).fetchone()
            if row is not None:
                trait = trait.model_copy(
                    update={"id": ProfileTrait.model_validate_json(_text(row[0])).id}
                )
            self._execute(
                self._sql(
                    "INSERT INTO traits (pk, user_id, key, doc) VALUES (?, ?, ?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc, user_id = excluded.user_id, "
                    "key = excluded.key"
                ),
                (pk, trait.user_id, trait.key, _dump(trait)),
            )
            self._commit()
        return trait

    def delete_trait(self, user_id: str, key: str) -> None:
        with self._lock:
            self._execute(self._sql("DELETE FROM traits WHERE pk = ?"), (f"{user_id}:{key}",))
            self._commit()

    # --- plans ---
    def get_plan(self, plan_id: str) -> Plan | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM plans WHERE pk = ?"), (plan_id,)
            ).fetchone()
        return with_guesses(self, Plan.model_validate_json(_text(row[0]))) if row else None

    def save_plan(self, plan: Plan) -> Plan:
        with_guesses(self, plan)
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO plans (pk, user_id, doc) VALUES (?, ?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc, user_id = excluded.user_id"
                ),
                (plan.id, plan.user_id, _dump(plan)),
            )
            self._commit()
        _plan_saved(self, plan)
        return plan

    def save_plan_versioned(self, plan_id: str, expected_version: int, plan: Plan) -> Plan:
        """Compare-and-set: UPDATE … WHERE pk = ? AND version = expected, atomically under
        the repo lock (and atomically in SQL for Postgres multi-process deploys)."""
        from app.data.repository import PlanNotFoundError, PlanVersionConflict

        with_guesses(self, plan)
        with self._lock:
            cur = self._execute(
                self._sql(
                    f"UPDATE plans SET doc = @doc@, user_id = ? "
                    f"WHERE pk = ? AND {self._version_expr} = ?"
                ),
                (_dump(plan), plan.user_id, plan_id, expected_version),
            )
            if getattr(cur, "rowcount", 1) == 0:
                row = self._execute(
                    self._sql("SELECT doc FROM plans WHERE pk = ?"), (plan_id,)
                ).fetchone()
                if row is None:
                    raise PlanNotFoundError(plan_id)
                current = Plan.model_validate_json(_text(row[0])).version
                raise PlanVersionConflict(plan_id, expected_version, current)
            self._commit()
        _plan_saved(self, plan)
        return plan

    def delete_plans(self, user_id: str) -> int:
        with self._lock:
            cur = self._execute(self._sql("DELETE FROM plans WHERE user_id = ?"), (user_id,))
            self._commit()
        return max(0, int(getattr(cur, "rowcount", 0) or 0))

    def list_plans(self, user_id: str) -> list[Plan]:
        with self._lock:
            rows = self._execute(
                self._sql("SELECT doc FROM plans WHERE user_id = ?"), (user_id,)
            ).fetchall()
        # Oldest first: the whole app reads the last one as the current plan. The key is a
        # random id, so it says nothing about which came first.
        plans = sorted((Plan.model_validate_json(_text(r[0])) for r in rows),
                       key=lambda p: p.created_at)
        return with_guesses_all(self, user_id, plans)

    # --- chat (episodic memory) ---
    def append_message(self, message: ChatMessage) -> ChatMessage:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO messages (pk, conversation_id, seq, doc) "
                    "VALUES (?, ?, ?, @doc@)"
                ),
                (message.id, message.conversation_id, self._next_seq(), _dump(message)),
            )
            self._commit()
        return message

    def get_messages(self, conversation_id: str) -> list[ChatMessage]:
        with self._lock:
            rows = self._execute(
                self._sql("SELECT doc FROM messages WHERE conversation_id = ? ORDER BY seq"),
                (conversation_id,),
            ).fetchall()
        return [ChatMessage.model_validate_json(_text(r[0])) for r in rows]

    def list_conversations(self, user_id: str) -> list[str]:
        with self._lock:
            rows = self._execute(
                self._sql(
                    "SELECT conversation_id FROM messages GROUP BY conversation_id "
                    "UNION SELECT pk FROM summaries"
                )
            ).fetchall()
        return sorted(r[0] for r in rows if conversation_belongs_to(user_id, r[0]))

    def get_messages_page(
        self, conversation_id: str, limit: int, before_id: str | None = None
    ) -> list[ChatMessage]:
        """The `limit` messages just before `before_id` (or the latest), oldest first. An
        unknown `before_id` (pruned or foreign) returns nothing rather than the newest page."""
        with self._lock:
            if before_id is None:
                rows = self._execute(
                    self._sql(
                        "SELECT doc FROM messages WHERE conversation_id = ? "
                        "ORDER BY seq DESC LIMIT ?"
                    ),
                    (conversation_id, limit),
                ).fetchall()
            else:
                rows = self._execute(
                    self._sql(
                        "SELECT doc FROM messages WHERE conversation_id = ? AND seq < "
                        "(SELECT seq FROM messages WHERE pk = ? AND conversation_id = ?) "
                        "ORDER BY seq DESC LIMIT ?"
                    ),
                    (conversation_id, before_id, conversation_id, limit),
                ).fetchall()
        return [ChatMessage.model_validate_json(_text(r[0])) for r in reversed(rows)]

    def delete_messages(self, conversation_id: str, message_ids: list[str]) -> int:
        if not message_ids:
            return 0
        n = 0
        with self._lock:
            for i in range(0, len(message_ids), 500):
                chunk = message_ids[i:i + 500]
                marks = ", ".join("?" for _ in chunk)
                cur = self._execute(
                    self._sql(
                        f"DELETE FROM messages WHERE conversation_id = ? AND pk IN ({marks})"
                    ),
                    (conversation_id, *chunk),
                )
                n += max(cur.rowcount or 0, 0)
            self._commit()
        return n

    def get_summary(self, conversation_id: str) -> ConversationSummary | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM summaries WHERE pk = ?"), (conversation_id,)
            ).fetchone()
        return ConversationSummary.model_validate_json(_text(row[0])) if row else None

    def save_summary(self, summary: ConversationSummary) -> ConversationSummary:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO summaries (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (summary.conversation_id, _dump(summary)),
            )
            self._commit()
        return summary

    # --- readiness (daily self-report; upsert by user_id + day) ---
    def save_readiness(self, entry: ReadinessEntry) -> ReadinessEntry:
        pk = f"{entry.user_id}:{entry.day.isoformat()}"
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO readiness (pk, user_id, doc) VALUES (?, ?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (pk, entry.user_id, _dump(entry)),
            )
            self._commit()
        return entry

    def get_readiness(self, user_id: str, day: str) -> ReadinessEntry | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM readiness WHERE pk = ?"), (f"{user_id}:{day}",)
            ).fetchone()
        return ReadinessEntry.model_validate_json(_text(row[0])) if row else None

    def list_readiness(self, user_id: str, limit: int = 14) -> list[ReadinessEntry]:
        with self._lock:
            rows = self._execute(
                self._sql(
                    f"SELECT doc FROM readiness WHERE user_id = ? "
                    f"ORDER BY {self._json_extract_day} DESC LIMIT ?"
                ),
                (user_id, limit),
            ).fetchall()
        return [ReadinessEntry.model_validate_json(_text(r[0])) for r in rows]

    # --- cost metering ---
    # Usage events aren't user-scoped in the model, but the seam is (list_usage(user_id)).
    # Tag each with the single user so the multi-tenant lift stays a no-op.
    def record_usage(self, event: UsageEvent) -> UsageEvent:
        with self._lock:
            self._execute(
                self._sql("INSERT INTO usage (pk, user_id, seq, doc) VALUES (?, ?, ?, @doc@)"),
                (event.id, event.user_id, self._next_seq(), _dump(event)),
            )
            self._commit()
        return event

    def list_usage(self, user_id: str) -> list[UsageEvent]:
        with self._lock:
            rows = self._execute(
                self._sql("SELECT doc FROM usage WHERE user_id = ? ORDER BY seq"), (user_id,)
            ).fetchall()
        return [UsageEvent.model_validate_json(_text(r[0])) for r in rows]

    # --- observation store (DESIGN.md 76, 716 step 2) ---
    def add_observation(self, observation: Observation) -> Observation | None:
        """Add an observation if not already present (idempotent)."""
        with self._lock:
            # Check if observation already exists
            key = observation.idempotency_key
            row = self._execute(
                self._sql(
                    "SELECT 1 FROM observations WHERE user_id = ? AND kind = ? AND source = ? AND external_id = ?"
                ),
                key,
            ).fetchone()
            if row is not None:
                return None
            
            self._execute(
                self._sql(
                    "INSERT INTO observations (user_id, kind, source, external_id, doc) "
                    "VALUES (?, ?, ?, ?, @doc@)"
                ),
                (key[0], key[1], key[2], key[3], _dump(observation)),
            )
            self._commit()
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
        with self._lock:
            row = self._execute(
                self._sql(
                    "SELECT doc FROM observations WHERE user_id = ? AND kind = ? AND source = ? AND external_id = ?"
                ),
                (user_id, kind, source, external_id),
            ).fetchone()
        if row is None:
            return None
        return Observation.model_validate_json(_text(row[0]))

    def replace_observation(self, observation: Observation) -> None:
        with self._lock:
            self._execute(
                self._sql(
                    "UPDATE observations SET doc = ? "
                    "WHERE user_id = ? AND kind = ? AND source = ? AND external_id = ?"
                ),
                (_dump(observation), *observation.idempotency_key),
            )
            self._commit()

    def delete_observations(self, user_id: str, source: str, external_id_prefix: str) -> int:
        # substr, not LIKE: an id's `_` or `%` must not act as a wildcard.
        with self._lock:
            cur = self._execute(
                self._sql(
                    "DELETE FROM observations WHERE user_id = ? AND source = ? "
                    "AND substr(external_id, 1, ?) = ?"
                ),
                (user_id, source, len(external_id_prefix), external_id_prefix),
            )
            self._commit()
        return max(cur.rowcount or 0, 0)

    def query_observations(self, query: ObservationQuery) -> list[Observation]:
        """Query observations matching the criteria."""
        with self._lock:
            conditions = ["user_id = ?"]
            params: list = [query.user_id]
            
            if query.kind is not None:
                conditions.append("kind = ?")
                params.append(query.kind)
            if query.source is not None:
                conditions.append("source = ?")
                params.append(query.source)
            if query.start_day is not None:
                conditions.append(f"{self._json_extract_day} >= ?")
                params.append(query.start_day.isoformat())
            if query.end_day is not None:
                conditions.append(f"{self._json_extract_day} <= ?")
                params.append(query.end_day.isoformat())
            
            where_clause = " AND ".join(conditions) if len(conditions) > 1 else conditions[0]
            sql = self._sql(f"SELECT doc FROM observations WHERE {where_clause} ORDER BY {self._json_extract_timestamp} DESC")
            
            if query.limit is not None:
                sql += self._sql(" LIMIT ?")
                params.append(query.limit)
            
            rows = self._execute(sql, tuple(params)).fetchall()
        
        results = [Observation.model_validate_json(_text(r[0])) for r in rows]
        return results

    def list_sync_cursors(self, user_id: str) -> list[SyncCursor]:
        with self._lock:
            rows = self._execute(
                self._sql("SELECT doc FROM sync_cursors WHERE user_id = ?"), (user_id,)
            ).fetchall()
        return [SyncCursor.model_validate_json(_text(r[0])) for r in rows]

    def find_sync_cursors(self, source: str, stream: str, value: str) -> list[SyncCursor]:
        with self._lock:
            rows = self._execute(
                self._sql("SELECT doc FROM sync_cursors WHERE source = ? AND stream = ?"),
                (source, stream),
            ).fetchall()
        found = (SyncCursor.model_validate_json(_text(r[0])) for r in rows)
        return [c for c in found if c.cursor_value == value]

    def get_sync_cursor(self, user_id: str, source: str, stream: str) -> SyncCursor | None:
        """Get the sync cursor for a (user_id, source, stream) combination."""
        with self._lock:
            row = self._execute(
                self._sql(
                    "SELECT doc FROM sync_cursors WHERE user_id = ? AND source = ? AND stream = ?"
                ),
                (user_id, source, stream),
            ).fetchone()
        if row is None:
            return None
        return SyncCursor.model_validate_json(_text(row[0]))

    def set_sync_cursor(self, cursor: SyncCursor) -> SyncCursor:
        """Set/update a sync cursor."""
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO sync_cursors (user_id, source, stream, doc) "
                    "VALUES (?, ?, ?, @doc@) "
                    "ON CONFLICT (user_id, source, stream) DO UPDATE SET doc = excluded.doc"
                ),
                (cursor.user_id, cursor.source, cursor.stream, _dump(cursor)),
            )
            self._commit()
        return cursor

    def advance_sync_cursor(
        self, user_id: str, source: str, stream: str, cursor_value: str, backfill_complete: bool = False
    ) -> SyncCursor:
        """Advance a sync cursor to a new value."""
        
        now = clock.now()
        cursor = self.get_sync_cursor(user_id, source, stream)
        if cursor is not None:
            cursor.cursor_value = cursor_value
            cursor.last_sync = now
            cursor.backfill_complete = backfill_complete
            return self.set_sync_cursor(cursor)
        else:
            cursor = SyncCursor(
                user_id=user_id,
                source=source,
                stream=stream,
                last_sync=now,
                cursor_value=cursor_value,
                backfill_complete=backfill_complete,
            )
            return self.set_sync_cursor(cursor)

    def get_account(self, subject: str) -> Account | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM accounts WHERE pk = ?"), (subject,)
            ).fetchone()
        return Account.model_validate_json(_text(row[0])) if row else None

    def save_account(self, account: Account) -> Account:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO accounts (pk, user_id, doc) VALUES (?, ?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc, user_id = excluded.user_id"
                ),
                (account.subject, account.user_id, _dump(account)),
            )
            self._commit()
        return account

    def add_account(self, account: Account) -> Account:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO accounts (pk, user_id, doc) VALUES (?, ?, @doc@) "
                    "ON CONFLICT (pk) DO NOTHING"
                ),
                (account.subject, account.user_id, _dump(account)),
            )
            self._commit()
            row = self._execute(
                self._sql("SELECT doc FROM accounts WHERE pk = ?"), (account.subject,)
            ).fetchone()
        return Account.model_validate_json(_text(row[0]))

    def list_accounts(self) -> list[Account]:
        with self._lock:
            rows = self._execute(self._sql("SELECT doc FROM accounts")).fetchall()
        accounts = [Account.model_validate_json(_text(r[0])) for r in rows]
        return sorted(accounts, key=lambda a: a.created_at)

    def accounts_for_user(self, user_id: str) -> list[Account]:
        with self._lock:
            rows = self._execute(
                self._sql("SELECT doc FROM accounts WHERE user_id = ?"), (user_id,)
            ).fetchall()
        accounts = [Account.model_validate_json(_text(r[0])) for r in rows]
        return sorted(accounts, key=lambda a: a.created_at)

    def get_membership(self, user_id: str) -> Membership | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM memberships WHERE pk = ?"), (user_id,)
            ).fetchone()
        return Membership.model_validate_json(_text(row[0])) if row else None

    def save_membership(self, membership: Membership) -> Membership:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO memberships (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (membership.user_id, _dump(membership)),
            )
            self._commit()
        return membership

    def get_last_use(self, user_id: str) -> LastUse | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM last_use WHERE pk = ?"), (user_id,)
            ).fetchone()
        return LastUse.model_validate_json(_text(row[0])) if row else None

    def save_last_use(self, use: LastUse) -> LastUse:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO last_use (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (use.user_id, _dump(use)),
            )
            self._commit()
        return use

    def get_app_client(self, user_id: str, platform: str) -> AppClient | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM app_clients WHERE pk = ?"), (f"{user_id}|{platform}",)
            ).fetchone()
        return AppClient.model_validate_json(_text(row[0])) if row else None

    def save_app_client(self, client: AppClient) -> AppClient:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO app_clients (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (f"{client.user_id}|{client.platform}", _dump(client)),
            )
            self._commit()
        return client

    def list_app_clients(self) -> list[AppClient]:
        with self._lock:
            rows = self._execute(self._sql("SELECT doc FROM app_clients")).fetchall()
        return [AppClient.model_validate_json(_text(r[0])) for r in rows]

    def _upsert(self, table: str, pk: str, doc: str) -> None:
        with self._lock:
            self._execute(
                self._sql(
                    f"INSERT INTO {table} (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (pk, doc),
            )
            self._commit()

    def get_subscription(self, user_id: str) -> Subscription | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM subscriptions WHERE pk = ?"), (user_id,)
            ).fetchone()
        return Subscription.model_validate_json(_text(row[0])) if row else None

    def save_subscription(self, sub: Subscription) -> Subscription:
        self._upsert("subscriptions", sub.user_id, _dump(sub))
        return sub

    def delete_subscription(self, user_id: str) -> None:
        with self._lock:
            self._execute(self._sql("DELETE FROM subscriptions WHERE pk = ?"), (user_id,))
            self._commit()

    def list_subscriptions(self) -> list[Subscription]:
        with self._lock:
            rows = self._execute(self._sql("SELECT doc FROM subscriptions")).fetchall()
        subs = [Subscription.model_validate_json(_text(r[0])) for r in rows]
        return sorted(subs, key=lambda s: s.created_at)

    def list_store_subscriptions(self, user_id: str | None = None) -> list[Subscription]:
        with self._lock:
            if user_id is None:
                rows = self._execute(self._sql("SELECT doc FROM store_subscriptions")).fetchall()
            else:
                rows = self._execute(
                    self._sql("SELECT doc FROM store_subscriptions WHERE user_id = ?"), (user_id,)
                ).fetchall()
        subs = [Subscription.model_validate_json(_text(r[0])) for r in rows]
        return sorted(subs, key=lambda s: s.created_at)

    def save_store_subscription(self, sub: Subscription) -> Subscription:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO store_subscriptions (pk, user_id, doc) VALUES (?, ?, @doc@) "
                    # A store subscription pays for one account: when the store moves it
                    # to another one, the row moves too.
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc, user_id = excluded.user_id"
                ),
                (store_key(sub), sub.user_id, _dump(sub)),
            )
            self._commit()
        return sub

    def delete_store_subscriptions(self, user_id: str) -> None:
        with self._lock:
            self._execute(
                self._sql("DELETE FROM store_subscriptions WHERE user_id = ?"), (user_id,))
            self._commit()

    def list_passes(self, user_id: str | None = None) -> list[CoachPass]:
        with self._lock:
            if user_id is None:
                rows = self._execute(self._sql("SELECT doc FROM coach_passes")).fetchall()
            else:
                rows = self._execute(
                    self._sql("SELECT doc FROM coach_passes WHERE user_id = ?"), (user_id,)
                ).fetchall()
        passes = [CoachPass.model_validate_json(_text(r[0])) for r in rows]
        return sorted(passes, key=lambda p: p.created_at)

    def save_pass(self, coach_pass: CoachPass) -> CoachPass:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO coach_passes (pk, user_id, doc) VALUES (?, ?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (coach_pass.id, coach_pass.user_id, _dump(coach_pass)),
            )
            self._commit()
        return coach_pass

    def delete_passes(self, user_id: str) -> None:
        with self._lock:
            self._execute(self._sql("DELETE FROM coach_passes WHERE user_id = ?"), (user_id,))
            self._commit()

    def get_billing_event(self, provider: str, event_id: str) -> BillingEvent | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM billing_events WHERE pk = ?"),
                (f"{provider}:{event_id}",),
            ).fetchone()
        return BillingEvent.model_validate_json(_text(row[0])) if row else None

    def save_billing_event(self, event: BillingEvent) -> BillingEvent:
        self._upsert("billing_events", f"{event.provider}:{event.event_id}", _dump(event))
        return event

    def get_role(self, user_id: str) -> UserRole | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM roles WHERE pk = ?"), (user_id,)
            ).fetchone()
        return UserRole.model_validate_json(_text(row[0])) if row else None

    def save_role(self, role: UserRole) -> UserRole:
        self._upsert("roles", role.user_id, _dump(role))
        return role

    def list_roles(self) -> list[UserRole]:
        with self._lock:
            rows = self._execute(self._sql("SELECT doc FROM roles")).fetchall()
        return [UserRole.model_validate_json(_text(r[0])) for r in rows]

    def delete_role(self, user_id: str) -> None:
        with self._lock:
            self._execute(self._sql("DELETE FROM roles WHERE pk = ?"), (user_id,))
            self._commit()

    def get_consent(self, user_id: str) -> Consent | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM consents WHERE pk = ?"), (user_id,)
            ).fetchone()
        return Consent.model_validate_json(_text(row[0])) if row else None

    def save_consent(self, consent: Consent) -> Consent:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO consents (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (consent.user_id, _dump(consent)),
            )
            self._commit()
        return consent

    def get_allowance_config(self) -> AllowanceConfig | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM app_config WHERE pk = ?"), ("allowance",)
            ).fetchone()
        return AllowanceConfig.model_validate_json(_text(row[0])) if row else None

    def save_allowance_config(self, config: AllowanceConfig) -> AllowanceConfig:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO app_config (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                ("allowance", _dump(config)),
            )
            self._commit()
        return config

    def get_join_config(self) -> JoinConfig | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM app_config WHERE pk = ?"), ("join",)
            ).fetchone()
        return JoinConfig.model_validate_json(_text(row[0])) if row else None

    def save_join_config(self, config: JoinConfig) -> JoinConfig:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO app_config (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                ("join", _dump(config)),
            )
            self._commit()
        return config

    def get_feature_switches(self) -> FeatureSwitches | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM app_config WHERE pk = ?"), ("features",)
            ).fetchone()
        return FeatureSwitches.model_validate_json(_text(row[0])) if row else None

    def save_feature_switches(self, switches: FeatureSwitches) -> FeatureSwitches:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO app_config (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                ("features", _dump(switches)),
            )
            self._commit()
        return switches

    def get_throwaway_accounts(self) -> ThrowawayAccounts | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM app_config WHERE pk = ?"), ("throwaway_accounts",)
            ).fetchone()
        return ThrowawayAccounts.model_validate_json(_text(row[0])) if row else None

    def save_throwaway_accounts(self, accounts: ThrowawayAccounts) -> ThrowawayAccounts:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO app_config (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                ("throwaway_accounts", _dump(accounts)),
            )
            self._commit()
        return accounts

    def get_news_state(self) -> NewsState | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM app_config WHERE pk = ?"), ("news",)
            ).fetchone()
        return NewsState.model_validate_json(_text(row[0])) if row else None

    def save_news_state(self, state: NewsState) -> NewsState:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO app_config (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                ("news", _dump(state)),
            )
            self._commit()
        return state

    def get_scheduler_state(self) -> SchedulerState | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM app_config WHERE pk = ?"), ("scheduler",)
            ).fetchone()
        return SchedulerState.model_validate_json(_text(row[0])) if row else None

    def save_scheduler_state(self, state: SchedulerState) -> SchedulerState:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO app_config (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                ("scheduler", _dump(state)),
            )
            self._commit()
        return state

    def hold_scheduler_lease(self) -> bool:
        return True  # SQLite: one process opens the file (previews, local runs)

    def release_scheduler_lease(self) -> None:
        return None

    def add_waitlist_entry(self, entry: WaitlistEntry) -> bool:
        with self._lock:
            cur = self._execute(
                self._sql(
                    "INSERT INTO waitlist (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO NOTHING"
                ),
                (entry.email, _dump(entry)),
            )
            self._commit()
        return cur.rowcount == 1

    def list_waitlist(self) -> list[WaitlistEntry]:
        with self._lock:
            rows = self._execute(self._sql("SELECT doc FROM waitlist")).fetchall()
        entries = [WaitlistEntry.model_validate_json(_text(r[0])) for r in rows]
        return sorted(entries, key=lambda e: e.created_at)

    def delete_waitlist_entry(self, email: str) -> bool:
        with self._lock:
            cur = self._execute(
                self._sql("DELETE FROM waitlist WHERE pk = ?"), (email.strip().lower(),)
            )
            self._commit()
        return cur.rowcount == 1

    def get_gift(self, code: str) -> Gift | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM gifts WHERE pk = ?"), (code,)
            ).fetchone()
        return Gift.model_validate_json(_text(row[0])) if row else None

    def list_gifts(self) -> list[Gift]:
        with self._lock:
            rows = self._execute(self._sql("SELECT doc FROM gifts")).fetchall()
        return sorted((Gift.model_validate_json(_text(r[0])) for r in rows),
                      key=lambda g: g.created_at)

    def save_gift(self, gift: Gift) -> Gift:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO gifts (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (gift.code, _dump(gift)),
            )
            self._commit()
        return gift

    def add_feedback(self, feedback: Feedback) -> Feedback:
        with self._lock:
            self._execute(
                self._sql("INSERT INTO feedback (pk, user_id, doc) VALUES (?, ?, @doc@)"),
                (feedback.id, feedback.user_id, _dump(feedback)),
            )
            self._commit()
        return feedback

    def list_feedback(self, user_id: str | None = None) -> list[Feedback]:
        with self._lock:
            if user_id is None:
                rows = self._execute(self._sql("SELECT doc FROM feedback")).fetchall()
            else:
                rows = self._execute(
                    self._sql("SELECT doc FROM feedback WHERE user_id = ?"), (user_id,)
                ).fetchall()
        items = [Feedback.model_validate_json(_text(r[0])) for r in rows]
        return sorted(items, key=lambda f: f.created_at, reverse=True)

    def get_feedback_asks(self, user_id: str) -> FeedbackAsks | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM feedback_asks WHERE pk = ?"), (user_id,)
            ).fetchone()
        return FeedbackAsks.model_validate_json(_text(row[0])) if row else None

    def save_feedback_asks(self, asks: FeedbackAsks) -> FeedbackAsks:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO feedback_asks (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (asks.user_id, _dump(asks)),
            )
            self._commit()
        return asks

    def get_routine(self, user_id: str) -> Routine | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM routines WHERE pk = ?"), (user_id,)
            ).fetchone()
        return Routine.model_validate_json(_text(row[0])) if row else None

    def save_routine(self, routine: Routine) -> Routine:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO routines (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (routine.user_id, _dump(routine)),
            )
            self._commit()
        return routine

    def get_sent_mails(self, user_id: str) -> SentMails | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM sent_mails WHERE pk = ?"), (user_id,)
            ).fetchone()
        return SentMails.model_validate_json(_text(row[0])) if row else None

    def save_sent_mails(self, mails: SentMails) -> SentMails:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO sent_mails (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (mails.user_id, _dump(mails)),
            )
            self._commit()
        return mails

    def get_problems(self, user_id: str) -> Problems | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM problems WHERE pk = ?"), (user_id,)
            ).fetchone()
        return Problems.model_validate_json(_text(row[0])) if row else None

    def save_problems(self, problems: Problems) -> Problems:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO problems (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (problems.user_id, _dump(problems)),
            )
            self._commit()
        return problems

    def get_came_from(self, user_id: str) -> CameFrom | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM came_from WHERE pk = ?"), (user_id,)
            ).fetchone()
        return CameFrom.model_validate_json(_text(row[0])) if row else None

    def save_came_from(self, came_from: CameFrom) -> CameFrom:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO came_from (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (came_from.user_id, _dump(came_from)),
            )
            self._commit()
        return came_from

    def list_came_from(self) -> list[CameFrom]:
        with self._lock:
            rows = self._execute(self._sql("SELECT doc FROM came_from")).fetchall()
        return [CameFrom.model_validate_json(_text(r[0])) for r in rows]

    def get_invite(self, user_id: str) -> Invite | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM invites WHERE pk = ?"), (user_id,)
            ).fetchone()
        return Invite.model_validate_json(_text(row[0])) if row else None

    def get_invite_by_code(self, code: str) -> Invite | None:
        with self._lock:
            row = self._execute(
                self._sql("SELECT doc FROM invites WHERE code = ?"), (code,)
            ).fetchone()
        return Invite.model_validate_json(_text(row[0])) if row else None

    def list_invites(self) -> list[Invite]:
        with self._lock:
            rows = self._execute(self._sql("SELECT doc FROM invites")).fetchall()
        return [Invite.model_validate_json(_text(r[0])) for r in rows]

    def save_invite(self, invite: Invite) -> Invite:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO invites (pk, code, doc) VALUES (?, ?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (invite.user_id, invite.code, _dump(invite)),
            )
            self._commit()
        return invite

    def count_use(self, day: str, name: str) -> None:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO use_counts (day, name, n) VALUES (?, ?, 1) "
                    "ON CONFLICT (day, name) DO UPDATE SET n = use_counts.n + 1"
                ),
                (day, name),
            )
            self._commit()

    def list_use_counts(self, since_day: str) -> list[UseCount]:
        with self._lock:
            rows = self._execute(
                self._sql("SELECT day, name, n FROM use_counts WHERE day >= ? ORDER BY day, name"),
                (since_day,),
            ).fetchall()
        return [UseCount(day=r[0], name=r[1], count=int(r[2])) for r in rows]

    def save_waitlist_entry(self, entry: WaitlistEntry) -> WaitlistEntry:
        with self._lock:
            self._execute(
                self._sql(
                    "INSERT INTO waitlist (pk, doc) VALUES (?, @doc@) "
                    "ON CONFLICT (pk) DO UPDATE SET doc = excluded.doc"
                ),
                (entry.email, _dump(entry)),
            )
            self._commit()
        return entry

    def add_admin_action(self, action: AdminAction) -> None:
        with self._lock:
            self._execute(
                self._sql("INSERT INTO admin_actions (pk, doc) VALUES (?, @doc@)"),
                (action.id, _dump(action)),
            )
            self._commit()

    def list_admin_actions(self, limit: int = 200) -> list[AdminAction]:
        with self._lock:
            rows = self._execute(self._sql("SELECT doc FROM admin_actions")).fetchall()
        actions = [AdminAction.model_validate_json(_text(r[0])) for r in rows]
        return sorted(actions, key=lambda a: a.at, reverse=True)[:limit]

    def month_spend_by_user(self, month: str) -> dict[str, float]:
        from app.data.repository import _month_spend

        with self._lock:
            rows = self._execute(self._sql("SELECT doc FROM usage")).fetchall()
        return _month_spend((UsageEvent.model_validate_json(_text(r[0])) for r in rows), month)

    def list_user_ids(self) -> list[str]:
        with self._lock:
            rows = self._execute(
                self._sql(
                    "SELECT pk FROM user_models UNION SELECT user_id FROM plans "
                    "UNION SELECT user_id FROM sync_cursors"
                )
            ).fetchall()
        return sorted({r[0] for r in rows})

    def wipe_user_data(self, user_id: str, *, keep_account: bool = False) -> None:
        """Remove all data for a given user (`keep_account`: see the protocol)."""
        with self._lock:
            self._execute(self._sql("DELETE FROM user_models WHERE pk = ?"), (user_id,))
            self._execute(self._sql("DELETE FROM learnings WHERE user_id = ?"), (user_id,))
            self._execute(self._sql("DELETE FROM traits WHERE user_id = ?"), (user_id,))
            self._execute(self._sql("DELETE FROM plans WHERE user_id = ?"), (user_id,))
            # Conversations are keyed by `tenancy.conversation_key`: the first user's are the
            # unscoped keys, anyone else's start with "<user_id>:".
            if has_bare_keys(user_id):
                self._execute(self._sql("DELETE FROM messages WHERE conversation_id NOT LIKE ?"), ("%:%",))
                self._execute(self._sql("DELETE FROM summaries WHERE pk NOT LIKE ?"), ("%:%",))
            else:
                prefix = conversation_key(user_id, "")
                self._execute(
                    self._sql("DELETE FROM messages WHERE substr(conversation_id, 1, ?) = ?"),
                    (len(prefix), prefix),
                )
                self._execute(
                    self._sql("DELETE FROM summaries WHERE substr(pk, 1, ?) = ?"),
                    (len(prefix), prefix),
                )
            self._execute(self._sql("DELETE FROM readiness WHERE user_id = ?"), (user_id,))
            if not keep_account:
                self._execute(self._sql("DELETE FROM last_use WHERE pk = ?"), (user_id,))
                self._execute(self._sql("DELETE FROM app_clients WHERE substr(pk, 1, ?) = ?"),
                              (len(user_id) + 1, f"{user_id}|"))
                self._execute(self._sql("DELETE FROM feedback WHERE user_id = ?"), (user_id,))
                self._execute(self._sql("DELETE FROM feedback_asks WHERE pk = ?"), (user_id,))
                self._execute(self._sql("DELETE FROM came_from WHERE pk = ?"), (user_id,))
                self._execute(self._sql("DELETE FROM invites WHERE pk = ?"), (user_id,))
                self._execute(self._sql("DELETE FROM sent_mails WHERE pk = ?"), (user_id,))
                self._execute(self._sql("DELETE FROM problems WHERE pk = ?"), (user_id,))
            # Usage rows stay: this month's spend counts against the allowance, and starting
            # over must not reset it.
            self._execute(self._sql("DELETE FROM routines WHERE pk = ?"), (user_id,))
            self._execute(self._sql("DELETE FROM observations WHERE user_id = ?"), (user_id,))
            self._execute(self._sql("DELETE FROM sync_cursors WHERE user_id = ?"), (user_id,))
            self._commit()


def _text(value: Any) -> str:
    """psycopg returns JSONB as already-parsed Python objects; sqlite returns the raw TEXT.
    Normalize to a JSON string that `model_validate_json` accepts either way."""
    if isinstance(value, (bytes, bytearray)):
        return value.decode()
    if isinstance(value, str):
        return value
    import json

    return json.dumps(value)


class SqliteRepository(_DocumentRepository):
    """Document store on stdlib sqlite3 (dev / tests). `:memory:` for an ephemeral DB."""

    _ph = "?"
    _doc_type = "TEXT"

    def __init__(self, path: str) -> None:
        super().__init__()
        if path != ":memory:":
            Path(path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def _execute(self, sql: str, params: tuple = ()) -> Any:
        try:
            return self._conn.execute(sql, params)
        except Exception:
            # Drop what this operation wrote so far: the next commit must not keep half of it.
            self._conn.rollback()
            raise

    def _commit(self) -> None:
        self._conn.commit()

    def ping(self) -> None:
        with self._lock:
            self._conn.execute("SELECT 1").fetchone()


# Postgres advisory-lock keys (any bigint, unique to this app's database).
_SCHEMA_LOCK_KEY = 0x616C_7065_616B_0001  # creating the tables at start
_SCHEDULER_LOCK_KEY = 0x616C_7065_616B_0002  # which API copy runs the background jobs
# Orders chat messages and usage rows across every API copy sharing the database.
_ROW_SEQUENCE = "row_seq"


class PostgresRepository(_DocumentRepository):
    """Document store on Postgres via psycopg (deploy). JSONB `doc` column; pgvector
    columns for embeddings can be added later alongside it without touching this logic.

    Two copies of the API can run against one database at once (a rolling deploy starts
    the new copy before the old one stops), so nothing here may count in process memory:
    the order of chat messages and usage rows comes from a database sequence, schema
    creation is serialized by an advisory lock, and only one copy runs the background
    scheduler (`hold_scheduler_lease`)."""

    # The advisory lock that elects the scheduler copy. Every copy against one database must
    # use the same key; tests that share one database across parallel workers pick their own.
    scheduler_lock_key: int = _SCHEDULER_LOCK_KEY

    _ph = "%s"
    _doc_type = "JSONB"
    _doc_ph = "%s::jsonb"
    _version_expr = "(doc::jsonb ->> 'version')::int"
    _json_extract_day = "(doc::jsonb ->> 'day')"
    _json_extract_timestamp = "(doc::jsonb ->> 'timestamp')"

    def __init__(self, dsn: str) -> None:
        super().__init__()
        # psycopg DSN doesn't understand SQLAlchemy's "+psycopg" driver suffix; strip it.
        self._dsn = dsn.replace("postgresql+psycopg://", "postgresql://")
        self._conn = self._connect()
        # The scheduler lease lives on its own connection: a session advisory lock is
        # held for as long as that connection is, and freed by Postgres when it closes or
        # the process dies, so a crashed copy never keeps the jobs.
        self._lease_lock = threading.Lock()
        self._lease_conn: Any = None
        self._init_schema()

    def _connect(self) -> Any:
        import psycopg

        return psycopg.connect(self._dsn, autocommit=False)

    def _schema(self) -> list[str]:
        # The transaction-level lock first: two copies starting together create the
        # tables one after the other (concurrent CREATE ... IF NOT EXISTS can collide).
        return [
            f"SELECT pg_advisory_xact_lock({_SCHEMA_LOCK_KEY})",
            *super()._schema(),
            f"CREATE SEQUENCE IF NOT EXISTS {_ROW_SEQUENCE} AS BIGINT",
        ]

    def _init_schema(self) -> None:
        super()._init_schema()
        # Rows written before the sequence existed (the in-process counter) keep their
        # order: move the sequence past them. Only ever forward, so a copy starting while
        # another one writes never hands out a number twice.
        with self._lock:
            self._execute(
                f"SELECT setval('{_ROW_SEQUENCE}', %s) WHERE %s > ("
                f"SELECT CASE WHEN is_called THEN last_value ELSE last_value - 1 END "
                f"FROM {_ROW_SEQUENCE})",
                (self._seq, self._seq),
            )
            self._commit()

    def _next_seq(self) -> int:
        # Called under `self._lock`, inside the insert's transaction. nextval is never
        # rolled back, so a failed insert leaves a gap, never a repeat.
        row = self._execute(f"SELECT nextval('{_ROW_SEQUENCE}')").fetchone()
        return int(row[0])

    def hold_scheduler_lease(self) -> bool:
        import psycopg

        with self._lease_lock:
            conn = self._lease_conn
            if conn is not None and not conn.closed and not conn.broken:
                try:
                    conn.execute("SELECT 1")
                    return True
                except psycopg.Error:
                    logger.warning("scheduler lease connection lost", exc_info=True)
                    conn.close()
            self._lease_conn = None
            try:
                conn = psycopg.connect(self._dsn, autocommit=True)
            except psycopg.Error:
                logger.warning("scheduler lease: database unreachable", exc_info=True)
                return False
            row = conn.execute(
                "SELECT pg_try_advisory_lock(%s)", (self.scheduler_lock_key,)
            ).fetchone()
            if row is not None and row[0]:
                self._lease_conn = conn
                return True
            conn.close()  # another copy runs the jobs
            return False

    def release_scheduler_lease(self) -> None:
        with self._lease_lock:
            if self._lease_conn is not None:
                try:
                    self._lease_conn.close()
                except Exception:
                    logger.debug("closing the scheduler lease connection failed", exc_info=True)
                self._lease_conn = None

    def _usable(self) -> Any:
        """The connection, replaced when the last one died (database restart, network)."""
        if self._conn.closed or self._conn.broken:
            logger.warning("database connection lost: reconnecting")
            self._conn = self._connect()
        return self._conn

    def _recover(self) -> None:
        """After a failed statement or commit. Postgres refuses every later statement on
        a connection whose transaction failed until it is rolled back, and this one
        connection serves every request: without this, one bad query (or a database
        restart) took the whole API down until it was restarted."""
        try:
            self._conn.rollback()
        except Exception:
            logger.warning("database rollback failed: the next query reconnects", exc_info=True)
            try:
                self._conn.close()
            except Exception:
                logger.debug("closing the dead database connection failed", exc_info=True)

    def _execute(self, sql: str, params: tuple = ()) -> Any:
        conn = self._usable()
        try:
            cur = conn.cursor()
            cur.execute(sql, tuple(_no_nul(p) for p in params))
            return cur
        except Exception:
            self._recover()
            raise

    def _commit(self) -> None:
        try:
            self._conn.commit()
        except Exception:
            self._recover()
            raise

    def ping(self) -> None:
        with self._lock:
            self._execute("SELECT 1").fetchone()
            self._commit()


# A NUL character can't be stored in Postgres text or jsonb (the statement is refused).
# It is never meaningful in what people type, so it is dropped at the door of the store:
# raw in a plain parameter, and as its JSON escape inside a serialized document (an
# escaped backslash before "u0000" is the athlete's own text and stays).
_JSON_NUL = re.compile(r"(?<!\\)((?:\\\\)*)\\u0000")


def _no_nul(param: Any) -> Any:
    if not isinstance(param, str):
        return param
    if "\x00" in param:
        param = param.replace("\x00", "")
    if "\\u0000" in param:
        param = _JSON_NUL.sub(r"\1", param)
    return param
