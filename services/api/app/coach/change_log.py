"""What a plan change did to each workout, in plain words (AGENTS.md rule 13: every change
the app makes says it is done and what it did, with Undo).

`describe` compares a workout before and after a change and keeps the facts
(`ChangeItem`); `lines` writes them in the reader's language. `mark` puts them on the
changed workouts of a plan, so the workout itself shows what changed, and the card that
made the change can list the same lines."""

from __future__ import annotations

from collections.abc import Iterable

from app import i18n, i18n_content
from app.models import ChangeItem, Plan, Session, SessionChange, SessionStatus
from app.models.plan import LOOSEN_UP, IntensityType, Prescription


def _reps(p: Prescription) -> str:
    if p.rep_low is None and p.rep_high is None:
        return ""
    if p.rep_low == p.rep_high or p.rep_high is None:
        return str(p.rep_low)
    if p.rep_low is None:
        return str(p.rep_high)
    return f"{p.rep_low}-{p.rep_high}"


def _effort(before: Prescription, after: Prescription) -> str | None:
    """'easier' / 'harder' when the effort target moved (more reps in reserve is easier; a
    higher RPE or %1RM is harder)."""
    if before.intensity_value is None or after.intensity_value is None:
        return None
    if after.intensity_type != before.intensity_type:
        return None
    delta = after.intensity_value - before.intensity_value
    if not delta:
        return None
    easier = delta > 0 if after.intensity_type == IntensityType.rir else delta < 0
    return "easier" if easier else "harder"


def describe(before: Session | None, after: Session) -> list[ChangeItem]:
    """The facts of what changed from `before` to `after` (the same workout)."""
    if before is None:
        return []
    items: list[ChangeItem] = []
    if after.status == SessionStatus.skipped and before.status != SessionStatus.skipped:
        return [ChangeItem(kind="skipped")]
    if before.status == SessionStatus.skipped and after.status == SessionStatus.planned:
        items.append(ChangeItem(kind="unskipped"))
    if after.date != before.date:
        items.append(ChangeItem(kind="moved", day_from=before.date))
    if after.focus == LOOSEN_UP:
        return items  # its exercises follow how it felt, every time
    old = {p.id: p for p in before.prescriptions}
    new_ids = {p.id for p in after.prescriptions}
    for p in after.prescriptions:
        o = old.get(p.id)
        if o is None:
            items.append(ChangeItem(kind="added", exercise_id=p.exercise_id, name=p.display_name))
            continue
        if o.exercise_id != p.exercise_id:
            items.append(ChangeItem(kind="swapped", exercise_id=o.exercise_id, name=o.display_name,
                                    new_exercise_id=p.exercise_id, new_name=p.display_name))
            continue
        sets = (o.sets, p.sets) if o.sets != p.sets else None
        reps = (_reps(o), _reps(p)) if _reps(o) != _reps(p) and _reps(o) and _reps(p) else None
        effort = _effort(o, p)
        if sets or reps or effort:
            items.append(ChangeItem(kind="adjusted", exercise_id=p.exercise_id, name=p.display_name,
                                    sets=sets, reps=reps, effort=effort))  # type: ignore[arg-type]
    for p in before.prescriptions:
        if p.id not in new_ids:
            items.append(ChangeItem(kind="removed", exercise_id=p.exercise_id, name=p.display_name))
    if after.warm_up_style != before.warm_up_style:
        items.append(ChangeItem(kind="warm_up"))
    return items


def mark(before: Plan, after: Plan, session_ids: Iterable[str]) -> list[Session]:
    """Put on each of `session_ids` in `after` what the change did to it (replacing an
    earlier mark); returns the workouts that changed."""
    old = {s.id: s for s in before.all_sessions()}
    changed: list[Session] = []
    for s in after.all_sessions():
        if s.id not in session_ids:
            continue
        items = describe(old.get(s.id), s)
        if items:
            s.change = SessionChange(items=items)
            changed.append(s)
    return changed


def _name(exercise_id: str | None, saved: str | None) -> str:
    return i18n_content.exercise_name(exercise_id, saved or "")


def line(item: ChangeItem) -> str:
    """One change in plain words, in the current language."""
    if item.kind == "skipped":
        return i18n._("Skipped")
    if item.kind == "unskipped":
        return i18n._("Back in your week")
    if item.kind == "moved" and item.day_from is not None:
        return i18n._("Moved from {day}", day=i18n_content.short_date(item.day_from))
    if item.kind == "added":
        return i18n._("Added {exercise}", exercise=_name(item.exercise_id, item.name))
    if item.kind == "removed":
        return i18n._("Removed {exercise}", exercise=_name(item.exercise_id, item.name))
    if item.kind == "swapped":
        return i18n._("{new} instead of {old}", new=_name(item.new_exercise_id, item.new_name),
                      old=_name(item.exercise_id, item.name))
    if item.kind == "warm_up":
        return i18n._("Warm-up changed")
    parts: list[str] = []
    if item.sets:
        parts.append(i18n.ngettext("{n} set instead of {old}", "{n} sets instead of {old}",
                                   item.sets[1], old=item.sets[0]))
    if item.reps:
        parts.append(i18n._("{new} reps instead of {old}", new=item.reps[1], old=item.reps[0]))
    if item.effort == "easier":
        parts.append(i18n._("a bit easier"))
    elif item.effort == "harder":
        parts.append(i18n._("a bit harder"))
    return i18n._("{exercise}: {what}", exercise=_name(item.exercise_id, item.name),
                  what=i18n.pgettext("between changes to one exercise", ", ").join(parts))


def lines(items: list[ChangeItem]) -> list[str]:
    return [line(i) for i in items]


def tag(items: list[ChangeItem]) -> str:
    kinds = {i.kind for i in items}
    if kinds == {"skipped"}:
        return "skipped"
    if kinds == {"moved"}:
        return "moved"
    if kinds <= {"adjusted", "moved"} and "adjusted" in kinds:
        down = all((not i.sets or i.sets[1] < i.sets[0]) and i.effort != "harder"
                   for i in items if i.kind == "adjusted")
        up = all((not i.sets or i.sets[1] > i.sets[0]) and i.effort != "easier"
                 for i in items if i.kind == "adjusted")
        if down:
            return "lighter"
        if up:
            return "harder"
    return "changed"
