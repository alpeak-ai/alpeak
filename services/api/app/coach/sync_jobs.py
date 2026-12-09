"""Observable sync jobs: stages, progress, warnings, a clear outcome (DESIGN.md §9, §11).

A sync (the two-way "Sync", sending the plan to a watch, or the scheduled daily pull) used to
be one opaque blocking call: the UI showed a spinner for up to minutes and then a raw
error string or a one-line detail, and best-effort failures (one extractor crashing, a day
of recovery data missing, the LLM suggestion pass failing) were only in the server logs.

A `SyncJob` is the run's live record. The code doing the work reports into it (`begin`,
`add_total`, `advance`, `finish`, `warn`) and the UI polls `GET /sync/jobs/latest`
to show which stage is running, how far it got, and how it ended: `succeeded`,
`partial` (finished, but with warnings the user should see) or `failed` (with a plain
reason). Jobs live in process memory (`SyncJobRegistry` on the container): they describe
runs in flight and the last outcome, not history — `last_sync` stays the durable record.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from app import i18n
from app.i18n import N_, _

StageStatus = Literal["pending", "running", "done", "warning", "error", "skipped"]
JobState = Literal["running", "succeeded", "partial", "failed"]
# "sync" is the user's one Sync: pull every connected source, then bring the watch up to
# date. "import" is the pull alone (the scheduled daily pull; older app versions ask for it
# and get the two-way sync). "push" only sends the plan.
JobKind = Literal["sync", "import", "push"]

# Stage keys + labels, in run order. Labels are the user-facing copy (English here,
# written in the job's language when it starts).
IMPORT_STAGES: list[tuple[str, str]] = [
    ("activities", N_("Fetch activities")),
    ("recovery", N_("Fetch sleep & recovery")),
    ("plan", N_("Match workouts to plan")),
    ("profile", N_("Update profile")),
    ("coach", N_("Coach review")),
]
PUSH_STAGES: list[tuple[str, str]] = [
    ("upload", N_("Send workouts to {target}")),
]
# The last stage of a two-way sync, present only when an account can receive workouts.
SEND_STAGE: tuple[str, str] = ("send", N_("Update workouts in {target}"))

_MAX_WARNINGS = 20


@dataclass
class Stage:
    key: str
    label: str
    status: StageStatus = "pending"
    detail: str = ""
    done: int = 0
    total: int = 0


@dataclass
class SyncJob:
    kind: JobKind
    user_id: str
    stages: list[Stage]
    trigger: Literal["manual", "scheduled"] = "manual"
    session_id: str | None = None  # push of one workout rather than the plan's window
    # Where workouts go, by the app's own name ("Garmin Connect™"); "" when none.
    target: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    state: JobState = "running"
    summary: str = ""
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    # The workouts this sync brought in, newest first (name, day, minutes, source), so
    # its sheet can say what came in, not only how many.
    activities: list[dict[str, Any]] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    # The language its stages and messages are written in: the request's when someone
    # taps Sync, the person's saved one for the scheduled pull.
    locale: str = field(default_factory=i18n.current)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def create(
        cls, kind: JobKind, user_id: str, *, trigger: Literal["manual", "scheduled"] = "manual",
        session_id: str | None = None, send: bool = False, target: str = "",
    ) -> SyncJob:
        if kind == "push":
            spec = PUSH_STAGES
        else:
            spec = IMPORT_STAGES + ([SEND_STAGE] if send and kind == "sync" else [])
        return cls(kind=kind, user_id=user_id, trigger=trigger, session_id=session_id,
                   target=target,
                   stages=[Stage(k, _(label, target=target)) for k, label in spec])

    # ------------------------------------------------------------------ reporting
    def _stage(self, key: str) -> Stage:
        for s in self.stages:
            if s.key == key:
                return s
        raise KeyError(f"unknown sync stage {key!r}")

    def begin(self, key: str, detail: str = "") -> None:
        """Mark a stage running (no-op if it already is, so chunked work can call it per
        chunk)."""
        with self._lock:
            s = self._stage(key)
            if s.status == "pending":
                s.status = "running"
            if detail:
                s.detail = detail

    def add_total(self, key: str, n: int) -> None:
        with self._lock:
            self._stage(key).total += max(0, n)

    def advance(self, key: str, n: int = 1) -> None:
        with self._lock:
            s = self._stage(key)
            s.done = min(s.done + n, s.total) if s.total else s.done + n

    def set_progress(self, key: str, done: int, total: int) -> None:
        with self._lock:
            s = self._stage(key)
            if s.status == "pending":
                s.status = "running"
            s.total, s.done = max(0, total), max(0, min(done, total))

    def finish(self, key: str, detail: str = "", status: StageStatus = "done") -> None:
        with self._lock:
            s = self._stage(key)
            # A stage that already warned stays "warning" when it finishes normally.
            s.status = "warning" if status == "done" and s.status == "warning" else status
            if detail:
                s.detail = detail
            if s.total and status == "done":
                s.done = s.total

    def skip(self, key: str, detail: str = "") -> None:
        self.finish(key, detail, status="skipped")

    def warn(self, message: str, stage: str | None = None) -> None:
        """Record something the user should know about that did not stop the sync."""
        with self._lock:
            if message not in self.warnings and len(self.warnings) < _MAX_WARNINGS:
                self.warnings.append(message)
            if stage is not None:
                s = self._stage(stage)
                if s.status != "error":
                    s.status = "warning"

    def fail(self, message: str, stage: str | None = None) -> None:
        """End the job as failed: the running (or named) stage errors, the rest stays
        pending so the UI shows exactly where it stopped."""
        with self._lock:
            target = None
            if stage is not None:
                target = self._stage(stage)
            else:
                target = next((s for s in self.stages if s.status == "running"), None)
            if target is not None:
                target.status = "error"
                target.detail = message
            for s in self.stages:
                if s.status == "running":
                    s.status = "error"
            self.state = "failed"
            self.error = message
            self.finished_at = datetime.now(UTC)

    def complete(self, summary: str) -> None:
        with self._lock:
            for s in self.stages:
                if s.status == "running":
                    s.status = "done"
                elif s.status == "pending":
                    s.status = "skipped"
            self.summary = summary
            has_warnings = bool(self.warnings) or any(
                s.status in ("warning", "error") for s in self.stages
            )
            self.state = "partial" if has_warnings else "succeeded"
            self.finished_at = datetime.now(UTC)

    @property
    def running(self) -> bool:
        return self.state == "running"

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "id": self.id,
                "kind": self.kind,
                "trigger": self.trigger,
                "state": self.state,
                "stages": [
                    {"key": s.key, "label": s.label, "status": s.status, "detail": s.detail,
                     "done": s.done, "total": s.total}
                    for s in self.stages
                ],
                "summary": self.summary,
                "error": self.error,
                "warnings": list(self.warnings),
                "activities": list(self.activities),
                "started_at": self.started_at.isoformat(),
                "finished_at": self.finished_at.isoformat() if self.finished_at else None,
                "session_id": self.session_id,
                "target": self.target,
            }


def same_family(a: JobKind, b: JobKind) -> bool:
    """A sync and an import both pull: a tap on Sync during the scheduled pull attaches to
    it instead of being refused."""
    return (a == "push") == (b == "push")


class SyncAlreadyRunning(Exception):
    def __init__(self, job: SyncJob) -> None:
        super().__init__(f"a {job.kind} sync is already running")
        self.job = job


class SyncJobRegistry:
    """Process-local job table: at most one running job per user (a second tap attaches
    to the running one instead of starting a parallel Garmin session).

    Each person keeps their own last few jobs, so a busy hour for everyone else can't push
    theirs out of the table while they watch it. A running job is never dropped."""

    _KEEP = 5  # per person
    _MAX_TOTAL = 5000  # everyone together, so the table can't grow without bound

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, SyncJob] = {}
        self._order: list[str] = []

    def start(
        self, kind: JobKind, user_id: str, *, trigger: Literal["manual", "scheduled"] = "manual",
        session_id: str | None = None, send: bool = False, target: str = "",
    ) -> SyncJob:
        with self._lock:
            current = self._latest_locked(user_id)
            if current is not None and current.running:
                raise SyncAlreadyRunning(current)
            job = SyncJob.create(kind, user_id, trigger=trigger, session_id=session_id, send=send,
                                 target=target)
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._prune_locked(user_id)
            return job

    def _prune_locked(self, user_id: str) -> None:
        mine = [jid for jid in self._order if self._jobs[jid].user_id == user_id]
        drop = {jid for jid in mine[: max(0, len(mine) - self._KEEP)] if not self._jobs[jid].running}
        excess = len(self._order) - len(drop) - self._MAX_TOTAL
        for jid in self._order:
            if excess <= 0:
                break
            if jid not in drop and not self._jobs[jid].running:
                drop.add(jid)
                excess -= 1
        if drop:
            self._order = [jid for jid in self._order if jid not in drop]
            for jid in drop:
                del self._jobs[jid]

    def get(self, job_id: str) -> SyncJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def latest(self, user_id: str) -> SyncJob | None:
        with self._lock:
            return self._latest_locked(user_id)

    def _latest_locked(self, user_id: str) -> SyncJob | None:
        for jid in reversed(self._order):
            job = self._jobs.get(jid)
            if job is not None and job.user_id == user_id:
                return job
        return None
