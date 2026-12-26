"""The plan change the coach is making this turn, and the last one it saved
(DESIGN.md §7 short loop, §8 chat spine).

A change is saved at the end of the turn it is made in (app/coach/change_commit.py; there
is no Apply step since 2026-12-05). Within the turn it is still a preview: the model can
revise it before replying, and this module keeps that revision coherent. The history:
before 2026-12-05 nothing was persisted until the athlete tapped Apply. Extra sessions
(`add_session`) therefore don't exist in the plan while the card is on screen, so a
follow-up like "one-arm chin-ups are too hard" had no session or prescription id to
address. The coach tried, every attempt was dropped as an unknown id, and the tool loop ran
out of rounds ("I started working on that — let me pull it together and get back to you").

This module remembers the last applicable proposal on the user (`UserModel.
pending_proposal`), lays its extra sessions over the plan so the coach can see and address
them, and folds edits aimed at them back into a *revised* proposal: the athlete gets a new
card with the change made, instead of a dead end.
"""

from __future__ import annotations

import base64
import zlib
from datetime import UTC, date, datetime, timedelta

from app import clock, i18n
from app.coach import ad_hoc, rest
from app.data.exercise_db import ExerciseCatalog
from app.models import Plan, UserModel
from app.models.diff import DiffOp, DiffOpType

# A card older than this is no longer what the athlete is talking about.
TTL = timedelta(hours=24)


def remember(user: UserModel, out: dict) -> None:
    """Keep an applicable proposal (the propose_plan_change tool result) as the pending one."""
    user.pending_proposal = {
        "plan_id": out["plan_id"],
        "expected_version": out["expected_version"],
        "ops": out["ops"],
        "created_at": clock.now().isoformat(),
    }


def clear(user: UserModel, plan_id: str | None = None) -> bool:
    """Forget the pending proposal (all of it, or only one on `plan_id`). True if it changed."""
    p = user.pending_proposal
    if p is None or (plan_id is not None and p.get("plan_id") != plan_id):
        return False
    user.pending_proposal = None
    return True


def applied(user: UserModel, plan_id: str, changes: list[str], *,
            before: Plan | None = None, after_version: int | None = None) -> None:
    """The change is in the plan now (saved by the coach, or applied by an older app).
    Kept in place of the pending proposal so the coach's next turn knows it (after a
    change, "Pick another day" got "I'll keep today's workout where it is", as if nothing
    had changed), with the plan as it was before, so Undo can put it back
    (app/coach/change_commit.py)."""
    user.pending_proposal = {
        "plan_id": plan_id,
        "applied_at": clock.now().isoformat(),
        # The same change to several workouts is one line.
        "changes": [c for c in dict.fromkeys(changes) if c][:8],
        **({"before": pack(before), "after_version": after_version}
           if before is not None and after_version is not None else {}),
    }


def pack(plan: Plan) -> str:
    """A plan, compressed (a whole plan is ~140 KB of JSON; this rides on the user model)."""
    return base64.b64encode(zlib.compress(plan.model_dump_json().encode(), 6)).decode()


def unpack(packed: str) -> Plan:
    return Plan.model_validate_json(zlib.decompress(base64.b64decode(packed)))


def applied_note(user: UserModel, plan: Plan,
                 earlier_message_at: datetime | None = None) -> str | None:
    """The context line for the last change saved (or undone) in the last day, or None.

    Only for the athlete's first message after it (`earlier_message_at`: when they wrote
    the message before this one): later on, the plan summary and the conversation show
    it, and a note that kept coming back turned into a reminder about the change tacked
    onto unrelated answers (live chat 2026-12-05)."""
    p = user.pending_proposal
    if not p or p.get("plan_id") != plan.id:
        return None
    stamp = p.get("applied_at") or p.get("undone_at")
    if not stamp:
        return None
    try:
        at = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    if clock.now() - at > TTL:
        return None
    if earlier_message_at is not None and _aware(earlier_message_at) > _aware(at):
        return None
    changes = "; ".join(p.get("changes") or []) or "your last change"
    if p.get("undone_at"):
        return ("The athlete tapped Undo on your last change, so the plan is back as it was "
                f"before it: {changes} is NOT in the plan. Don't speak as if it were; a "
                "follow-up about it is a new change on the plan as it is now. Bring it up only if "
                "their message is about it.")
    return ("Your last change is saved in the plan: "
            f"{changes}. Don't make it again or speak as if it were still to come; a "
            "follow-up about it (another day, put it back, something else) is a new change on "
            "the plan as it is now. Bring it up only if their message is about it.")


def _live_ops(user: UserModel, plan: Plan) -> list[dict]:
    """The pending proposal's raw ops, if it is on `plan` and recent (not yet applied)."""
    p = user.pending_proposal
    if not p or p.get("plan_id") != plan.id or p.get("applied_at"):
        return []
    try:
        created = datetime.fromisoformat(p["created_at"])
    except (KeyError, TypeError, ValueError):
        return []
    if clock.now() - created > TTL:
        return []
    return list(p.get("ops") or [])


def reshapes(user: UserModel, plan: Plan, today: date | None = None) -> list[DiffOp]:
    """The pending proposal's reshaped plan sessions (set_exercises ops), still upcoming.

    "Add hammer curls" put a card on screen; "too long, drop something else" has to be
    worked out on the session *with* the curls, or the revised card silently loses them
    (it was proposed against the plan, which doesn't have them until Apply)."""
    today = today or clock.today()
    planned = {s.id: s for s in plan.all_sessions()
               if s.date >= today and s.status.value == "planned"}
    ops: list[DiffOp] = []
    for raw in _live_ops(user, plan):
        if raw.get("op") != DiffOpType.set_exercises.value:
            continue
        op = DiffOp.model_validate(raw)
        if op.session_id in planned and op.new_prescriptions:
            ops.append(op)
    return ops


def extra_sessions(user: UserModel, plan: Plan, today: date | None = None) -> list[DiffOp]:
    """The pending proposal's add_session ops, if it is on `plan`, recent, and its
    sessions are not in the past (or already taken by a session in the plan).

    Applying it clears it (routers/adapt.py). Any other write to the plan (a Garmin pull
    marking a session done, a logged workout) bumps the version but leaves the card's
    extra sessions as meaningful as before, so they stay addressable: a version check here
    made them vanish after a background sync, and the coach then had no ids for the
    sessions the athlete was asking about. A revision is proposed on the current version;
    the old card's Apply is still version-checked."""
    today = today or clock.today()
    ops: list[DiffOp] = []
    for raw in _live_ops(user, plan):
        if raw.get("op") != DiffOpType.add_session.value:
            continue
        op = DiffOp.model_validate(raw)
        if (
            op.new_session is not None and op.new_session.date >= today
            and ad_hoc.session_on(plan, op.new_session.date) is None
        ):
            ops.append(op)
    return ops


def overlay(plan: Plan, extras: list[DiffOp], reshaped: list[DiffOp] | None = None) -> Plan:
    """A copy of `plan` with the pending extra sessions placed and the pending reshapes
    laid over their sessions, so the coach's context and the disposer see them with their
    real ids. Never persisted."""
    out = plan.model_copy(deep=True)
    by_id = {s.id: s for s in out.all_sessions()}
    for op in reshaped or []:
        session = by_id.get(op.session_id or "")
        if session is not None and op.new_prescriptions:
            session.prescriptions = [p.model_copy(deep=True) for p in op.new_prescriptions]
    for op in extras:
        assert op.new_session is not None
        if ad_hoc.session_on(out, op.new_session.date) is not None:
            continue
        try:
            ad_hoc.place_session(out, op.new_session.model_copy(deep=True))
        except ad_hoc.AdHocError:
            continue
    return out


def _day(d: date) -> str:
    from app.coach.session_edit import day_label

    return day_label(d)


def fold(
    ops: list[DiffOp],
    extras: list[DiffOp],
    replaced: set[str],
    catalog: ExerciseCatalog,
    goal: str | None,
) -> tuple[list[DiffOp], list[str]]:
    """Fold the ops that target a pending extra session into that session, and return the
    revised proposal's ops (the pending extras, revised, then the rest) plus one plain line
    per revision. Ops that don't touch the pending proposal leave it alone: the result is
    then `ops` unchanged and no revisions."""
    by_id = {op.new_session.id: op.model_copy(deep=True) for op in extras if op.new_session}
    revisions: list[str] = []
    rest_ops: list[DiffOp] = []
    reassign: set[str] = set()
    for op in ops:
        pending = by_id.get(op.session_id or "")
        if pending is None or pending.new_session is None:
            rest_ops.append(op)
            continue
        session = pending.new_session
        presc = next((p for p in session.prescriptions if p.id == op.prescription_id), None)
        if op.op == DiffOpType.swap_exercise and presc is not None and op.new_exercise_id:
            revisions.append(
                f"Swapped {presc.display_name} for {op.new_display_name} on {_day(session.date)}"
            )
            from app.coach import trace

            trace.note_change(presc, op.rationale, exercise_changed=True)
            presc.exercise_id = op.new_exercise_id
            presc.display_name = op.new_display_name or presc.display_name
            presc.notes = None
            reassign.add(session.id)
        elif op.op == DiffOpType.adjust_intensity and presc is not None and op.intensity_delta:
            if presc.intensity_value is not None:
                presc.intensity_value = max(0.0, presc.intensity_value + op.intensity_delta)
            easier = op.intensity_delta > 0
            revisions.append(
                i18n._("Made {exercise} easier on {day}", exercise=presc.display_name, day=_day(session.date))
                if easier else
                i18n._("Made {exercise} harder on {day}", exercise=presc.display_name, day=_day(session.date))
            )
        elif op.op == DiffOpType.set_exercises and op.new_prescriptions:
            # Built with rests on the overlaid session, so it drops straight in.
            session.prescriptions = [p.model_copy(deep=True) for p in op.new_prescriptions]
            revisions.append(op.rationale or i18n._("Changed the exercises on {day}", day=_day(session.date)))
        elif op.op == DiffOpType.set_session_status:
            del by_id[session.id]
            revisions.append(i18n._("Dropped the extra workout on {day}", day=_day(session.date)))
        elif op.op == DiffOpType.move_session and op.new_date is not None:
            revisions.append(i18n._("Moved the extra workout from {day} to {new_day}",
                                    day=_day(session.date), new_day=_day(op.new_date)))
            session.date = op.new_date
            pending.new_date = op.new_date
    for sid in replaced:
        gone = by_id.pop(sid, None)
        if gone is not None and gone.new_session is not None:
            revisions.append(i18n._("Replaced the extra workout on {day}", day=_day(gone.new_session.date)))
    if not revisions:
        return ops, []
    revised: list[DiffOp] = []
    for pending in sorted(by_id.values(), key=lambda o: o.new_date or date.max):
        session = pending.new_session
        assert session is not None
        if session.id in reassign:
            rest.assign_rests(session, catalog, goal)
        pending.new_display_name = ", ".join(p.display_name for p in session.prescriptions)
        from app import i18n_content
        from app.coach.session_edit import day_label

        pending.rationale = i18n._("Add a {focus} workout on {day}",
                                   focus=i18n_content.focus_name(session.focus),
                                   day=day_label(session.date))
        revised.append(pending)
    return revised + rest_ops, revisions


def _aware(t: datetime) -> datetime:
    """Stored times may come back naive (SQLite): they are UTC."""
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def context_note(user: UserModel, plan: Plan,
                 earlier_message_at: datetime | None = None) -> str | None:
    """The working-set line about the coach's last change: saved (or undone). Changes
    are saved at the end of the turn they are made in, so a proposal still pending at the
    start of a turn is one that was never saved (the turn failed): forgotten here."""
    if user.pending_proposal and not (user.pending_proposal.get("applied_at")
                                      or user.pending_proposal.get("undone_at")):
        user.pending_proposal = None
        return None
    return applied_note(user, plan, earlier_message_at)


def fold_reshapes(
    ops: list[DiffOp], reshaped: list[DiffOp], plan: Plan, base: Plan,
    catalog: ExerciseCatalog,
) -> tuple[list[DiffOp], list[str]]:
    """Edits aimed at a session the card on screen reshaped become one set_exercises op
    from the *real* plan session to the edited overlay session, so the revised card keeps
    what the first one added; the card's other reshapes ride along. Ops that don't touch
    a pending reshape leave it alone: `ops` unchanged, no revisions."""
    from app.coach.adaptation import apply_diff
    from app.coach.session_edit import day_label, summarize_change
    from app.models import PlanDiff

    pending = {op.session_id: op for op in reshaped if op.session_id}
    touched = {op.session_id for op in ops if op.session_id in pending}
    if not touched:
        return ops, []
    edited = apply_diff(base, PlanDiff(ops=[op for op in ops if op.session_id in touched]),
                        catalog)
    after = {s.id: s for s in edited.all_sessions()}
    real = {s.id: s for s in plan.all_sessions()}
    out: list[DiffOp] = []
    revisions: list[str] = []
    for sid, op in pending.items():
        session = after.get(sid) if sid in touched else None
        if session is None:
            out.append(op)  # not edited this time: stays as the card had it
            continue
        label = day_label(session.date)
        change = summarize_change(real[sid].prescriptions, session.prescriptions)
        out.append(DiffOp(
            op=DiffOpType.set_exercises, session_id=sid,
            new_prescriptions=[p.model_copy(deep=True) for p in session.prescriptions],
            rationale=f"{label}: {change}",
        ))
        revisions.append(i18n._("Revised {day}: {change}", day=label, change=change))
    out += [op for op in ops if op.session_id not in touched]
    return out, revisions
