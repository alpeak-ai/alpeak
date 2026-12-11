"""Stretches at the end of the workouts, turned on or off from the chat (rule book
`mobility.stretches.v1`).

A new programme builds them in for the people they help most (app/coach/mobility.py). Someone
can also ask in the middle of a programme ("I'd like a few stretches at the end of my
workouts", "no more stretches please"): the coach's `stretches` change adds them to every
workout still to do, picked the way the planner picks them (for what the workout trains,
chair or standing versions when that's what suits the person, nothing an injury keeps out),
or takes them out. What they asked is kept as a coach note, so the next programme does the
same.
"""

from __future__ import annotations

from datetime import date

from app import i18n
from app.coach import mobility, plan_brief, planner
from app.data.exercise_db import ExerciseCatalog
from app.models import Plan, Prescription, Session, SessionStatus, UserModel
from app.models.user import CoachNote

#: What the coach can ask for: stretches closing every workout, or none.
ADD = "end_of_workouts"
REMOVE = "none"
CHANGES = (ADD, REMOVE)
_ALIASES = {"end": ADD, "on": ADD, "add": ADD, "yes": ADD, "finish": ADD,
            "end_of_workout": ADD, "off": REMOVE, "remove": REMOVE, "no": REMOVE,
            "stop": REMOVE, "skip": REMOVE}
#: A session's focus back to the day type the rule's `finish_regions` names.
_DAY_TYPE = {v: k for k, v in planner.DAY_FOCUS.items()}
_TO_DO = (SessionStatus.planned, SessionStatus.synced)
#: The coach note kept for the next programme (shown on Profile).
NOTE_TEXT = i18n.N_("Stretches at the end of each workout")


def change_of(word: str | None) -> str | None:
    """The change the model asked for, in the app's words, or None."""
    w = (word or "").strip().lower().replace(" ", "_").replace("-", "_")
    return w if w in CHANGES else _ALIASES.get(w)


def is_stretch(p: Prescription, catalog: ExerciseCatalog) -> bool:
    ex = catalog.get(p.exercise_id)
    return ex is not None and ex.category == mobility.FOCUS


def workouts_to_do(plan: Plan, today: date, from_day: date | None = None) -> list[Session]:
    """The workouts still to do, from `from_day` (default today), in date order."""
    start = max(today, from_day or today)
    return sorted((s for s in plan.all_sessions()
                   if s.status in _TO_DO and s.date >= start and s.prescriptions),
                  key=lambda s: s.date)


def with_stretches(session: Session, *, catalog: ExerciseCatalog,
                   constraints: planner._Constraints, user: UserModel | None,
                   turn: int) -> list[Prescription] | None:
    """The session's exercises with a few stretches for what it trained at the end, or None
    when it already ends with stretches or none fits."""
    if any(is_stretch(p, catalog) for p in session.prescriptions):
        return None
    own = bool(_own_practice(user))
    window = user.session_minutes if user is not None else None
    count = mobility.finish_count(window=window, own=own)
    picks = planner.mobility_picks(constraints, user) if user is not None else {}
    used = {p.exercise_id for p in session.prescriptions}
    found = mobility.finish_stretches(
        day_type(session), catalog=catalog, count=count, turn=turn,
        seated=bool(picks.get("seated")), standing_first=bool(picks.get("standing_first")),
        no_kneeling=bool(picks.get("no_kneeling")),
        allows=picks.get("allows") or (lambda ex: True),  # type: ignore[arg-type]
    )
    added = [mobility.finish_prescription(ex) for ex in found if ex.id not in used]
    if not added:
        return None
    lifts = [p.model_copy(deep=True) for p in session.prescriptions]
    goal = user.goals[0] if user is not None and user.goals else None
    return fit_lifts(session, lifts, added, window, catalog, goal, can_drop=True)


def day_type(session: Session) -> str:
    """The day type the rule books name for a session ("upper", "push", "full")."""
    return _DAY_TYPE.get(session.focus, "full")


def fit_lifts(session: Session, lifts: list[Prescription], added: list[Prescription],
              window: int | None, catalog: ExerciseCatalog, goal: str | None, *,
              can_drop: bool = False) -> list[Prescription]:
    """What is `added` after the lifts stays inside the athlete's usual workout length, as
    when the planner builds it in: with `can_drop` (stretches) it gives way one by one
    first, then the exercises after the first lose a set (never below two), then a cardio
    finisher gets shorter (never below half). A workout already over its length gets no
    longer than it needs to."""
    from app.coach import session_edit, session_length

    def minutes(ps: list[Prescription]) -> int:
        return session_edit.with_rests(session, ps, catalog, goal).estimated_minutes

    if not window:
        return lifts + added
    limit = max(window, minutes(lifts))

    def over() -> bool:
        return session_length.is_over(minutes(lifts + added), limit)

    while can_drop and len(added) > 1 and over():
        added = added[:-1]
    for p in reversed(lifts[1:]):
        if not over():
            return lifts + added
        ex = catalog.get(p.exercise_id)
        if ex is not None and ex.category == "cardio" and p.work_seconds:
            floor = p.work_seconds // 2
            while p.work_seconds - 60 >= floor and over():
                p.work_seconds -= 60
        elif p.sets > 2:
            p.sets -= 1
    return lifts + added


def without_stretches(session: Session, catalog: ExerciseCatalog) -> list[Prescription] | None:
    """The session's exercises without its stretches, or None when it has none (or is
    nothing but stretches)."""
    kept = [p.model_copy(deep=True) for p in session.prescriptions
            if not is_stretch(p, catalog)]
    if len(kept) == len(session.prescriptions) or not kept:
        return None
    return kept


def remember(user: UserModel, change: str) -> bool:
    """Keep what they asked for the next programme: the "mobility" goal note on, or every
    stretching note off. Returns whether the notes changed (the caller saves the user)."""
    notes = list(user.coach_notes)
    if change == ADD:
        if any(n.kind == "goal_detail" and n.focus == mobility.FOCUS for n in notes):
            return False
        with i18n.use(user.locale):
            text = i18n._(NOTE_TEXT)
        user.coach_notes = [*notes, CoachNote(kind="goal_detail", text=text,
                                              focus=mobility.FOCUS)]
        return True
    kept = [n for n in notes if not (n.kind == "goal_detail"
                                     and n.focus in (mobility.FOCUS, "stretching_days"))]
    if len(kept) == len(notes):
        return False
    user.coach_notes = kept
    return True


def _own_practice(user: UserModel | None) -> list[str]:
    if user is None:
        return []
    return mobility.own_practice(plan_brief.from_notes(user.coach_notes).own_activity)
