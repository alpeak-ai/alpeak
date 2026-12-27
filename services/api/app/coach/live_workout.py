"""The workout the athlete is in the middle of, as the coach reads it (DESIGN.md §7).

It lives on the phone until it's saved, so the plan doesn't say what is already done, nor
which exercises they added on top. The app sends it with a message to the coach. The coach
then knows where they are, and what it says about the workout's length counts the added
exercises too.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.coach.schemas import LiveExerciseIn, LiveWorkoutIn
from app.data.exercise_db import ExerciseCatalog
from app.models import Plan, Prescription
from app.models.plan import estimate_session_seconds


@dataclass(frozen=True)
class Live:
    session_id: str
    #: Exercises with a set done or skipped: never offered as the one to drop.
    started: frozenset[str]
    #: Minutes the exercises added on top of the plan take.
    extra_minutes: int
    #: What the coach reads.
    note: str


def _line(name: str, x: LiveExerciseIn) -> str:
    return (f"{name}: {x.done} of {x.sets} sets done"
            + (f", {x.skipped} skipped" if x.skipped else ""))


def read(sent: LiveWorkoutIn | None, plan: Plan, catalog: ExerciseCatalog) -> Live | None:
    """What the app sent, checked against the plan and the catalog (names come from there,
    never from the phone); None when it isn't a workout of this plan."""
    session = next((s for s in plan.all_sessions() if sent and s.id == sent.session_id), None)
    if sent is None or session is None:
        return None
    planned = {p.id: p for p in session.prescriptions}
    lines: list[str] = []
    extra: list[str] = []
    added: list[Prescription] = []
    started: set[str] = set()
    for x in sent.exercises:
        slot = planned.get(x.prescription_id)
        ex = catalog.get(x.exercise_id) if x.exercise_id else None
        if slot is None and (ex is None or not x.added):
            continue  # the coach took it out of the workout since
        name = ex.name if ex else slot.display_name if slot else ""
        if slot is not None:
            lines.append(_line(name, x) + (
                f" (in place of {slot.display_name})" if ex and ex.id != slot.exercise_id else ""))
            if x.done or x.skipped:
                started.add(slot.exercise_id)
        elif ex is not None:
            extra.append(_line(name, x))
            added.append(Prescription(
                exercise_id=ex.id, display_name=name, sets=x.sets, rep_low=x.rep_low,
                rep_high=x.rep_high, work_seconds=x.work_seconds, rest_seconds=x.rest_seconds,
                per_side=x.per_side))
    if not lines and not extra:
        return None
    note = (
        f"THE WORKOUT THEY ARE IN THE MIDDLE OF (session {session.id}, not saved yet): "
        + "; ".join(lines) + "."
        + (" Added by them on top of the plan, so get_plan doesn't list them: "
           + "; ".join(extra) + "." if extra else "")
        + " An exercise you add to this workout comes after everything already started. Leave "
        "what's done as it is, and don't log this workout: it's saved when they finish it."
    )
    return Live(session.id, frozenset(started), -(-estimate_session_seconds(added) // 60), note)
