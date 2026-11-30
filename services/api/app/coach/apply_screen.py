"""The last check before a change is written to a plan (third audit M9).

`POST /plans/{id}/adapt/apply` takes the change from the client. The cards the app shows
were built and screened on the server, but nothing tied the body of Apply to a card: a
hand-written body could put any exercise id in the plan (one on the never-list, one that
loads a protected knee, one that doesn't exist). Here every exercise a change brings in is
looked up in the catalog and put through the same screen as the coach's own picks
(`session_edit.Screen`).

What is left alone: exercises the plan already has (the athlete trains them today), and
the ones on the card the coach last showed in chat (screened then, with the athlete's own
words in hand).
"""

from __future__ import annotations

from datetime import date

from app import i18n
from app.coach import adaptation, athlete_state, pending_proposal, session_edit
from app.data.exercise_db import ExerciseCatalog
from app.models import Plan, PlanDiff, UserModel
from app.models.diff import DiffOpType


def _brought_in(plan: Plan, diff: PlanDiff) -> list[str]:
    """Exercise ids the change adds that the plan doesn't have yet, in order."""
    have = {p.exercise_id for s in plan.all_sessions() for p in s.prescriptions}
    ids: list[str] = []
    for op in diff.ops:
        if op.op == DiffOpType.swap_exercise and op.new_exercise_id:
            ids.append(op.new_exercise_id)
        elif op.op == DiffOpType.set_exercises:
            ids.extend(p.exercise_id for p in op.new_prescriptions or [])
        elif op.op == DiffOpType.add_session and op.new_session is not None:
            ids.extend(p.exercise_id for p in op.new_session.prescriptions)
    return [i for i in dict.fromkeys(ids) if i not in have]


def _on_the_card(user: UserModel, plan: Plan) -> set[str]:
    """Exercise ids on the proposal the coach last showed and the athlete hasn't applied."""
    ids: set[str] = set()
    for raw in pending_proposal._live_ops(user, plan):
        if raw.get("new_exercise_id"):
            ids.add(str(raw["new_exercise_id"]))
        for p in raw.get("new_prescriptions") or []:
            if isinstance(p, dict) and p.get("exercise_id"):
                ids.add(str(p["exercise_id"]))
        session = raw.get("new_session")
        if isinstance(session, dict):
            for p in session.get("prescriptions") or []:
                if isinstance(p, dict) and p.get("exercise_id"):
                    ids.add(str(p["exercise_id"]))
    return ids


def refusals(
    user: UserModel, inputs, plan: Plan, diff: PlanDiff, catalog: ExerciseCatalog,
    today: date | None = None,
) -> list[str]:
    """Why this change can't be applied for this athlete, one plain line per exercise;
    empty when it can."""
    new = _brought_in(plan, diff)
    if not new:
        return []
    shown = _on_the_card(user, plan)
    regions = tuple(athlete_state.protected_regions(
        user, today or date.today(), known=set(adaptation._REGION_MUSCLES)))
    screen = session_edit.Screen.for_user(user, injuries=regions, inputs=inputs)
    out: list[str] = []
    for ex_id in new:
        ex = catalog.get(ex_id)
        if ex is None:
            out.append(i18n._("An exercise in this change isn't one the app knows."))
            continue
        if ex_id in shown:
            continue
        why = screen.why_not(ex)
        if why is not None:
            out.append(f"{ex.name}: {why}")
    return out
