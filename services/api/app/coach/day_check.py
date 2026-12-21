"""Checks on a proposed edit before it reaches a card: the days the athlete asked to
change, and the exercises they said they'd rather not do.

Live, 2026-12-01: "I just want to push harder tomorrow on upper body" (tomorrow was a
Wednesday) came back as a card adding sets to *Monday's* workout, with a chest-supported
row the athlete had said they'd rather swap for the row machine. The model picked the
next session that looked like upper body instead of the day the athlete named, and an
exercise kept by its id is never screened like a new pick.

The coach says which days the athlete asked about (propose_plan_change `days`,
`every_week`): it reads their words, the code checks the change against them. Both checks
answer the model once per turn (`ToolContext.day_checked` / `dislikes_checked`): it gets
told what is off and proposes again. A second proposal is taken as meant.
Words a model reads, not the athlete: nothing here is shown in the app.
"""

from __future__ import annotations

from datetime import date

from app import clock
from app.models import DiffOpType, Plan, PlanDiff


def _label(d: date, today: date) -> str:
    tag = {0: " (today)", 1: " (tomorrow)"}.get((d - today).days, "")
    return f"{d.strftime('%A')} {d.isoformat()}{tag}"


def _edited(diff: PlanDiff, plan: Plan) -> set[date]:
    dates = {s.id: s.date for s in plan.all_sessions()}
    return {dates[op.session_id] for op in diff.ops if op.session_id in dates}


def _checked(diff: PlanDiff) -> bool:
    # Adding or moving a day carries its own day, so it isn't checked.
    return bool(diff.ops) and not any(
        op.op in (DiffOpType.add_session, DiffOpType.move_session) for op in diff.ops)


def keep_to_named(diff: PlanDiff, plan: Plan, named: set[date], *,
                  every_week: bool = False) -> str | None:
    """An edit for the day the athlete named that also changes other days (later weeks),
    when they never said every week: the other days' edits are left out (`diff.ops` is
    narrowed in place) and the note for the model says so; else None. Doing more than was
    asked is never what they meant, so this holds on every proposal, and it narrows
    instead of refusing so the coach can't loop on it."""
    if not _checked(diff):
        return None
    today = clock.today()
    edited = _edited(diff, plan)
    if not named or not edited & named or every_week:
        return None
    extra = edited - named
    if not extra:
        return None
    dates = {x.id: x.date for x in plan.all_sessions()}
    diff.ops = [op for op in diff.ops
                if op.session_id not in dates or dates[op.session_id] in named]
    asked = ", ".join(_label(d, today) for d in sorted(named))
    also = ", ".join(_label(d, today) for d in sorted(extra))
    return (f"kept to {asked}, the day the athlete named; left {also} as they were "
            "(later weeks change only when they say every week)")


def wrong_day(diff: PlanDiff, plan: Plan, context: dict, named: set[date]) -> str | None:
    """The model's note when an edit changes a different day than the one the athlete
    named (or also other days), else None."""
    if not _checked(diff):
        return None
    today = date.fromisoformat(context.get("today") or clock.today().isoformat())
    if not named:
        return None
    edited = _edited(diff, plan)
    asked = ", ".join(_label(d, today) for d in sorted(named))
    if edited & named or not edited:
        return None
    on_day = [s for s in context.get("sessions") or []
              if date.fromisoformat(s["date"]) in named]
    changed = ", ".join(_label(d, today) for d in sorted(edited))
    if on_day:
        listed = "; ".join(
            f"{_label(date.fromisoformat(s['date']), today)} = session_id {s['session_id']} "
            f"({s.get('focus') or 'workout'}: "
            f"{', '.join(p['exercise'] for p in s.get('prescriptions') or [])})"
            for s in on_day
        )
        what = (f"Put what they asked for into the workout on the day they named: {listed}. "
                "If that workout doesn't train it, "
                "add 2-3 exercises for it there: call propose_plan_change again now with "
                "add_exercise on that session_id (find_exercises for real names), so they "
                "get a card. Don't swap in more of what the day already trains, and never "
                "describe a change without a card.")
    else:
        what = ("They have no workout that day: offer an extra one there (add_session with "
                "`day` as they said it) or ask in one line which workout they mean.")
    return (f"not proposed: the athlete named {asked}, but this change edits {changed}. "
            f"{what} Only if they clearly meant the other day, propose the same change "
            "again.")


def disliked_kept(diff: PlanDiff, avoid_names: tuple[str, ...],
                  preferred: list[str]) -> str | None:
    """The model's note when an edited session still holds an exercise the athlete said
    they'd rather not do, else None (proposing it again keeps it: they may have asked)."""
    avoid = [a for a in avoid_names if a]
    if not avoid:
        return None
    hits: list[str] = []
    for op in diff.ops:
        if op.op != DiffOpType.set_exercises:
            continue
        for p in op.new_prescriptions or []:
            name = (p.display_name or "").lower()
            if any(a in name for a in avoid) and p.display_name not in hits:
                hits.append(p.display_name)
    if not hits:
        return None
    likes = f" They prefer: {', '.join(preferred[:5])}." if preferred else ""
    return (f"not proposed: the session you're changing keeps {', '.join(hits)}, which the "
            f"athlete said they'd rather not do.{likes} Swap it in the same change for one "
            "they like that trains the same muscles (find_exercises lists their preferred "
            "first) and say so in a line. Only if no swap fits, propose the same change "
            "again.")
