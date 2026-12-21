"""A lighter weekday that stays lighter (plan doc "Coach that acts on everything athletes
say", PR 6).

"Fridays I'm always wiped" makes the planner take one set off each lift on Fridays (the
plan brief, PR 4). The plan keeps the weekdays (`Plan.lighter_weekdays`), so the paths that
change the plan later keep the promise without asking the model:

- a session moved **onto** a lighter weekday (the weeks written around their days, a move in
  chat) is lightened the same way;
- a session moved **off** one gets back the sets it lost;
- an extra session added on a lighter weekday is built lighter.

The trace (`volume.lighter_day.v1`) records which prescriptions lost a set, so giving it
back is exact.
"""

from __future__ import annotations

from app.data.exercise_db import ExerciseCatalog
from app.models import Session
from app.rulebook import get as rulebook

RULE = "volume.lighter_day.v1"
_FINISHER_CATEGORIES = frozenset({"cardio", "mobility", "balance"})


def is_lightened(session: Session) -> bool:
    return any(w.rule == RULE for w in session.why)


def lighten(session: Session, catalog: ExerciseCatalog | None) -> None:
    """One set fewer on every lift with more than two, finishers and cardio left as they
    are. Does nothing to a session already lightened."""
    if is_lightened(session):
        return
    cut: list[str] = []
    for p in session.prescriptions:
        ex = catalog.get(p.exercise_id) if catalog is not None else None
        if (ex is not None and ex.category in _FINISHER_CATEGORIES) or p.sets <= 2:
            continue
        p.sets -= 1
        cut.append(p.id)
    session.why.append(rulebook().rule(RULE).trace(
        kind="volume", weekday=session.date.strftime("%A"), lightened=",".join(cut)))


def below(session: Session, others: int, catalog: ExerciseCatalog | None) -> None:
    """A lightened session that still has as many hard sets as the athlete's other days
    (more exercises on it) loses one more set at a time, from the lift with the most,
    never below two, until it has fewer: a lighter day is lighter than the rest of the
    week, not only lighter than it would have been (coach eval heard_tired_fridays,
    2026-12-03: Friday 24 sets against 22)."""
    trace = next((w for w in session.why if w.rule == RULE), None)
    if trace is None:
        return

    def lifts():
        return [p for p in session.prescriptions if p.sets > 2 and not (
            catalog is not None and (ex := catalog.get(p.exercise_id)) is not None
            and ex.category in _FINISHER_CATEGORIES)]

    cut = [i for i in str(trace.facts.get("lightened") or "").split(",") if i]
    while sum(p.sets for p in session.prescriptions) >= others and (open_ := lifts()):
        p = max(open_, key=lambda q: q.sets)
        p.sets -= 1
        cut.append(p.id)
    trace.facts["lightened"] = ",".join(cut)


def restore(session: Session) -> None:
    """Give back the sets `lighten` took (the session left the lighter weekday)."""
    traces = [w for w in session.why if w.rule == RULE]
    if not traces:
        return
    cut = [i for w in traces for i in str(w.facts.get("lightened") or "").split(",") if i]
    for p in session.prescriptions:
        p.sets += cut.count(p.id)
    session.why = [w for w in session.why if w.rule != RULE]


def follow(session: Session, lighter_weekdays: list[int] | set[int],
           catalog: ExerciseCatalog | None, *, is_deload: bool = False) -> None:
    """Make the session match its weekday: lighter on a lighter weekday, as built elsewhere."""
    if is_deload:
        return
    if session.date.weekday() in lighter_weekdays:
        lighten(session, catalog)
    else:
        restore(session)
