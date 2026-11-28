"""Bounded periodic synthesis into the curation gate (DESIGN.md §9 long loop, §16 step 7).

The background scheduler calls `run_periodic_synthesis` once a day; it only does work when
the cadence (`SynthesisConfig.cadence_days`, weekly by default) has elapsed since the last
successful run. Bounds on every run:

- **cadence** — at most one run per `cadence_days`; the last run is a durable
  `SyncCursor(source="knowledge", stream="synthesis")`, so restarts don't re-run it;
- **input** — only observations since the last run (first run: `FIRST_RUN_WINDOW_DAYS`),
  capped to the most recent `max_observations`;
- **spend** — skipped when the user's monthly LLM budget is reached; one metered call
  (`Feature.synthesis`) per run;
- **nothing new ⇒ no call** — no observations in the window, no synthesis.

Results never reach chat directly. Every insight waits in the curation gate for a manual
review (no auto-approval here); an approved insight is applied into a `synthesized-*`
pack, which starts `pending_review` and only becomes citable in chat once explicitly
promoted to `approved` (`PersistentCurationGate.promote_pack`,
`POST /knowledge/packs/{id}/promote`).

`PersistentCurationGate` keeps the queue, the audit log and the synthesized packs in one
JSON file (`KNOWLEDGE_STATE_PATH`) so a review queue survives a restart; with no path it
stays in memory (tests, ephemeral runs).
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.data.dedupe import effective_observations
from app.data.observation import ObservationQuery
from app.models.knowledge import (
    CurationItem,
    CurationStatus,
    KnowledgePack,
    PackStatus,
    ReviewAction,
    SynthesisResult,
)
from app.models.observation import SyncCursor

from .curation import CurationConfig, CurationGate
from .models import SynthesisConfig
from .repository import KnowledgePackRepository

logger = logging.getLogger(__name__)

SYNTHESIS_SOURCE = "knowledge"
SYNTHESIS_STREAM = "synthesis"
# Look-back for the very first run (no cursor yet).
FIRST_RUN_WINDOW_DAYS = 28
# Packs the curation gate writes synthesized entries into are curated by this name.
SYNTHESIZER_CURATOR = "synthesizer"


class PersistentCurationGate(CurationGate):
    """The curation gate with its state saved to a JSON file after every change."""

    def __init__(
        self,
        repository: KnowledgePackRepository,
        path: str | Path | None = None,
        config: CurationConfig | None = None,
        get_now: Callable[[], datetime] | None = None,
    ) -> None:
        # No auto-approval by default: a model's self-reported confidence must not bypass
        # manual review (DESIGN §9 guardrail). Approving an item into an already-promoted
        # pack makes it citable at once — that approval *is* the human review.
        config = config or CurationConfig(auto_approve_confidence=float("inf"))
        super().__init__(
            repository, config=config, get_now=get_now or (lambda: datetime.now(UTC))
        )
        self.path = Path(path) if path else None
        self._load()

    # ------------------------------------------------------------- changes
    def submit_for_review(self, synthesis_result: SynthesisResult) -> list[CurationItem]:
        items = super().submit_for_review(synthesis_result)
        self._save()
        return items

    def review(
        self,
        item_id: str,
        action: ReviewAction,
        reviewer: str,
        notes: str | None = None,
        changes: dict[str, Any] | None = None,
    ) -> CurationItem | None:
        if item_id not in self._pending:
            return None
        item = super().review(item_id, action, reviewer, notes=notes, changes=changes)
        if item is None:
            # The base class only returns the item on request_changes; find it.
            item = self._reviewed.get(item_id)
        self._save()
        return item

    def forget_athlete(self, athlete_id: str) -> None:
        """Drop everything synthesized from this athlete's data: their queue items and
        their own synthesized pack. Other athletes' packs stay (security review M10)."""
        from .chat_context import pack_owner

        self._pending = {k: v for k, v in self._pending.items() if v.athlete_id != athlete_id}
        self._reviewed = {
            k: v for k, v in self._reviewed.items() if v.athlete_id != athlete_id
        }
        self._audit_log = [a for a in self._audit_log if a.get("athlete_id") != athlete_id]
        for pack in self.synthesized_packs():
            if pack_owner(pack) == athlete_id:
                self.repository.delete(pack.id)
        self._save()

    def synthesized_packs(self) -> list[KnowledgePack]:
        return [p for p in self.repository.list() if p.curator == SYNTHESIZER_CURATOR]

    def promote_pack(self, pack_id: str, reviewer: str) -> KnowledgePack:
        """Promote a reviewed synthesized pack to `approved` so chat can cite it.
        Raises KeyError for an unknown/bundled pack, ValueError if it isn't pending."""
        pack = self.repository.get(pack_id)
        if pack is None or pack.curator != SYNTHESIZER_CURATOR:
            raise KeyError(pack_id)
        if pack.status != PackStatus.pending_review:
            raise ValueError(f"pack {pack_id} is {pack.status.value}, not pending_review")
        now = self._get_now()
        promoted = pack.model_copy(update={"status": PackStatus.approved, "updated_at": now})
        self.repository.update(promoted)
        self._log_audit("promote_pack", pack_id, None, now, {"reviewer": reviewer})
        self._save()
        return promoted

    # --------------------------------------------------------- persistence
    def _state(self) -> dict[str, Any]:
        return {
            "version": 1,
            "pending": [i.model_dump(mode="json") for i in self._pending.values()],
            "reviewed": [i.model_dump(mode="json") for i in self._reviewed.values()],
            "audit": self._audit_log,
            "packs": [p.model_dump(mode="json") for p in self.synthesized_packs()],
        }

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(self._state(), default=str, indent=1)
        # Atomic replace: a crash mid-write never leaves a truncated state file.
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".curation-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.exception("unreadable curation state %s — starting empty", self.path)
            return
        for raw in state.get("packs", []):
            pack = KnowledgePack.model_validate(raw)
            if self.repository.get(pack.id) is None:
                self.repository.add(pack)
            else:
                self.repository.update(pack)
        for raw in state.get("pending", []):
            item = CurationItem.model_validate(raw)
            self._pending[item.id] = item
        for raw in state.get("reviewed", []):
            item = CurationItem.model_validate(raw)
            self._reviewed[item.id] = item
        self._audit_log = list(state.get("audit", []))


@dataclass
class SynthesisRunReport:
    ran: bool
    reason: str
    observations: int = 0
    insights: int = 0
    queued: int = 0  # waiting on manual review (pending or needs_revision)
    auto_approved: int = 0
    cost_usd: float = 0.0


def last_synthesis_run(repo, user_id: str) -> datetime | None:
    cursor = repo.get_sync_cursor(user_id, SYNTHESIS_SOURCE, SYNTHESIS_STREAM)
    return _aware(cursor.last_sync) if cursor and cursor.last_sync else None


def synthesis_due(last_run: datetime | None, now: datetime, config: SynthesisConfig) -> bool:
    if last_run is None:
        return True
    return _aware(now) - _aware(last_run) >= timedelta(days=config.cadence_days)


def run_periodic_synthesis(
    *,
    repo,
    synthesizer,
    gate: CurationGate,
    user_id: str,
    settings=None,
    now: datetime | None = None,
    force: bool = False,
) -> SynthesisRunReport:
    """One bounded synthesis pass for `user_id` (see the module docstring for bounds).
    `force` skips only the cadence check (the manual trigger); budget still applies."""
    from app.coach import allowance, budget
    from app.models import Feature

    now = _aware(now or datetime.now(UTC))
    config: SynthesisConfig = getattr(synthesizer, "config", None) or SynthesisConfig()
    last = last_synthesis_run(repo, user_id)
    if not force and not synthesis_due(last, now, config):
        return SynthesisRunReport(ran=False, reason="not_due")
    if budget.budget_status(repo, user_id, settings, now=now).reached:
        return SynthesisRunReport(ran=False, reason="budget_reached")
    if settings is not None and not allowance.status(repo, user_id, settings, now).allows(
        Feature.synthesis
    ):
        return SynthesisRunReport(ran=False, reason="allowance_reached")

    start = (last or now - timedelta(days=FIRST_RUN_WINDOW_DAYS)).date()
    # Newest first from the repository; keep the most recent N, then oldest → newest.
    observations = effective_observations(
        repo, ObservationQuery(user_id=user_id, start_day=start, limit=config.max_observations)
    )
    if last is not None:
        observations = [o for o in observations if _aware(o.timestamp) > last]
    observations = sorted(observations, key=lambda o: _aware(o.timestamp))
    if not observations:
        return SynthesisRunReport(ran=False, reason="no_new_observations")

    result = synthesizer.synthesize(athlete_id=user_id, observations=observations, as_of=now)
    # Insight ids are only unique within one run ("insight:1"); stamp them with the run
    # date so an approved insight never overwrites an earlier run's entry in its pack.
    stamp = now.strftime("%Y%m%d")
    result = result.model_copy(
        update={
            "insights": [
                i.model_copy(update={"id": f"{i.id}:{stamp}"}) for i in result.insights
            ]
        }
    )
    items = gate.submit_for_review(result)
    repo.set_sync_cursor(
        SyncCursor(
            user_id=user_id, source=SYNTHESIS_SOURCE, stream=SYNTHESIS_STREAM,
            last_sync=now, cursor_value=result.synthesis_id,
        )
    )
    report = SynthesisRunReport(
        ran=True,
        reason="ok",
        observations=len(observations),
        insights=len(result.insights),
        queued=sum(
            1 for i in items if i.status in (CurationStatus.pending, CurationStatus.needs_revision)
        ),
        auto_approved=sum(1 for i in items if i.status == CurationStatus.approved),
        cost_usd=result.cost_usd,
    )
    # Counts only: what was read or written about someone's health stays out of the log
    # (third audit L10).
    logger.info(
        "periodic synthesis for %s: %d observation(s), %d insight(s), %d queued",
        user_id, report.observations, report.insights, report.queued,
    )
    return report


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
