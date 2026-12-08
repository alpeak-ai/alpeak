"""PlanDiff \u2014 the previewable, applyable unit of change (M2, Chunk 5; DESIGN \u00a75/\u00a76/\u00a77).

The Plan is a versioned, diffable document. Chat edits (short loop) and auto-adaptations
(medium loop) are expressed as a `PlanDiff`: a list of typed operations plus a
plain-language rationale. "The LLM proposes, the validator disposes" \u2014 the model drafts a
diff; the deterministic adaptation engine applies it to a copy of the plan and re-runs the
safety validator, rejecting anything that introduces a new coherence/safety issue.

Most operations are small and targeted (a single exercise or session), so the medium loop
can nudge a block without rewriting it. `set_exercises` is the coach's free-form edit: the
whole ordered exercise list of one session, so a chat ask like "more arms" can add, remove
and re-dose exercises; it is screened and built server-side and the validator still runs.

Evidence trails (DESIGN.md): Every diff carries evidence links to the
observations, traits, or sessions that motivated it, enabling auditability and reversal.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum

from pydantic import Field

from .common import Base, utcnow
from .plan import Prescription, Session, WarmUpStyle


class LoopType(str, Enum):
    """The adaptation loop that generated this diff (DESIGN.md \u00a79)."""
    short = "short"  # in-the-moment, per message
    medium = "medium"  # scheduled weekly + post-pull
    long = "long"  # monthly/quarterly
    manual = "manual"  # user-initiated edit


class DiffOpType(str, Enum):
    swap_exercise = "swap_exercise"  # replace one prescription's exercise with another
    adjust_sets = "adjust_sets"  # +/- sets on a prescription
    adjust_intensity = "adjust_intensity"  # nudge RIR/RPE/%1RM target
    set_session_status = "set_session_status"  # e.g. skip today
    add_session = "add_session"  # add a one-off session (built server-side) on a date
    move_session = "move_session"  # move a planned session to another date
    # Replace a session's exercises with a list the coach wrote (add / remove / reorder /
    # new sets, reps, RIR), built and screened server-side at proposal time.
    set_exercises = "set_exercises"
    # Change a session's warm-up (skip it, shorter, longer, moves only): the new style.
    set_warm_up = "set_warm_up"


class DiffOp(Base):
    """One atomic change. Only the fields relevant to `op` are populated.

    Targets are addressed by id (session_id / prescription_id) so a diff is unambiguous and
    survives plan re-serialization. `rationale` is per-op so previews explain each change.
    """

    op: DiffOpType
    session_id: str | None = None
    prescription_id: str | None = None

    # swap_exercise
    new_exercise_id: str | None = None
    new_display_name: str | None = None

    # adjust_sets (delta, may be negative) / absolute floor is enforced on apply
    sets_delta: int | None = None

    # adjust_intensity (delta applied to intensity_value, e.g. +1 RIR = easier)
    intensity_delta: float | None = None

    # set_session_status
    new_status: str | None = None

    # add_session (the full session, built and validated server-side at proposal time so
    # the applied change is exactly the previewed one) / move_session (the target date)
    new_date: date | None = None
    new_session: Session | None = None

    # set_exercises: the session's full, ordered prescriptions after the change
    new_prescriptions: list[Prescription] | None = None

    # set_warm_up: the session's warm-up style after the change
    warm_up_style: WarmUpStyle | None = None

    rationale: str = ""
    evidence: list[str] = Field(default_factory=list, description="Links to observations/traits that motivated this op")
    confidence: float = Field(ge=0.0, le=1.0, default=1.0, description="Confidence score for this operation")


class PlanDiff(Base):
    """A coherent set of operations proposed together, with an overall rationale and a
    scope tag (so the UI can label a change as 'today only' vs 'this block').
    
    Evidence trails (DESIGN.md): Every diff carries evidence links and loop type.
    """

    ops: list[DiffOp] = Field(default_factory=list)
    scope: str = "session"  # "session" (short loop) | "block" (medium loop)
    rationale: str = ""
    evidence: list[str] = Field(default_factory=list, description="Links to observations/traits/sessions that motivated this diff")
    loop_type: LoopType = LoopType.manual
    timestamp: datetime = Field(default_factory=utcnow)
