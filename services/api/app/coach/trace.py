"""Decision-trace upkeep when a plan is edited (DESIGN.md §10).

The planner writes a `why` on every block, session and prescription. An edit the athlete
asks for (a swap, a new dose, a rewritten session) makes the planner's reasons stale, so
the edited prescription loses them and carries the change instead (`change.coach.v1`).
Rests are re-derived with their rule by `rest.assign_rests`.
"""

from __future__ import annotations

from app import i18n, rulebook
from app.coach import output_guard
from app.models import Prescription
from app.models.plan import drop_why, set_why

_DEFAULT_REASON = i18n.N_("Changed since the plan was built.")


def note_change(presc: Prescription, reason: str | None, *, exercise_changed: bool) -> None:
    """Mark `presc` as edited: the planner's pick (and dose, when the exercise changed) no
    longer explain it; the change's own reason does (the athlete's request, or the weekly
    review's note)."""
    drop_why(presc.why, "selection", "load", *(("dose", "volume") if exercise_changed else ()))
    rule = rulebook.get().rule("change.coach.v1")
    # The reason can be the model's words: screened before it lands in the plan's "why"
    # (security review M4).
    text = output_guard.clean((reason or "").strip()) or i18n._(_DEFAULT_REASON)
    set_why(presc.why, rule.trace(kind="change", text=text, reason=text))


def note_rewrite(before: list[Prescription], after: list[Prescription], reason: str | None,
                 ) -> None:
    """A rewritten session (set_exercises): every prescription that is new or changed
    carries the change; untouched ones keep the planner's reasons."""
    old = {p.id: p for p in before}
    for p in after:
        was = old.get(p.id)
        if was is None or was.exercise_id != p.exercise_id:
            note_change(p, reason, exercise_changed=True)
        elif (was.sets, was.rep_low, was.rep_high, was.intensity_value, was.work_seconds) != (
            p.sets, p.rep_low, p.rep_high, p.intensity_value, p.work_seconds
        ):
            note_change(p, reason, exercise_changed=False)
