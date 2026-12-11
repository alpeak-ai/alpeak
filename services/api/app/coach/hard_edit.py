"""Short hard efforts at the end of some workouts, turned on or off from the chat (rule book
`cardio.hard_efforts.v1`).

A new programme builds them in for the goals they serve and for whoever asked
(app/coach/hard_efforts.py). Someone can also ask in the middle of a programme ("I'd like
some short hard efforts at the end of my workouts", "no more intervals"): the coach's
`hard_efforts` change puts them on the workouts still to do the way the planner would
(every other workout, never the day before a leg workout, intervals or a circuit, low
impact), or turns them back into easy cardio. What they asked is kept as a coach note, so
the next programme does the same.
"""

from __future__ import annotations

from datetime import date

from app import features, i18n
from app.coach import hard_efforts, planner, rest, stretch_edit
from app.data.exercise_db import ExerciseCatalog
from app.models import Plan, Prescription, Session, UserModel
from app.models.user import CoachNote

ADD = "add"
REMOVE = "none"
CHANGES = (ADD, REMOVE)
_ALIASES = {"on": ADD, "yes": ADD, "end_of_workouts": ADD, "hiit": ADD,
            "off": REMOVE, "remove": REMOVE, "no": REMOVE, "stop": REMOVE, "steady": REMOVE}
NOTE_ON = i18n.N_("Short hard efforts at the end of some workouts")
NOTE_OFF = i18n.N_("Steady cardio rather than hard efforts")
_FINISHERS = {planner.BALANCE_FINISHER, planner.PELVIC_FLOOR_FINISHER}


def change_of(word: str | None) -> str | None:
    w = (word or "").strip().lower().replace(" ", "_").replace("-", "_")
    return w if w in CHANGES else _ALIASES.get(w)


def is_hard(p: Prescription) -> bool:
    """A hard-efforts interval or circuit move."""
    return hard_efforts.in_circuit(p) or any(
        w.rule in (hard_efforts.RULE.id, hard_efforts.FAT_LOSS_RULE) for w in p.why)


def _easy_cardio(p: Prescription, catalog: ExerciseCatalog) -> bool:
    ex = catalog.get(p.exercise_id)
    return ex is not None and ex.category == "cardio" and not is_hard(p)


def changes(plan: Plan, today: date, *, change: str, catalog: ExerciseCatalog,
            constraints: planner._Constraints, user: UserModel | None,
            from_day: date | None = None) -> dict[str, list[Prescription]]:
    """The workouts still to do whose exercises change: session id -> new exercises."""
    workouts = stretch_edit.workouts_to_do(plan, today, from_day)
    goal = user.goals[0] if user is not None and user.goals else None
    if change == REMOVE:
        out: dict[str, list[Prescription]] = {}
        for s in workouts:
            new = _without(s, catalog, goal)
            if new is not None:
                out[s.id] = new
        return out
    if user is not None and not features.is_on("hard_efforts", user.user_id):
        return {}
    if any(is_hard(p) for s in workouts for p in s.prescriptions):
        return {}  # the programme already has them, where it placed them
    left = {s.id for s in workouts}
    # Week by week, as the planner places them; none in a lighter week.
    weeks = [[s for s in sorted(w.sessions, key=lambda s: s.date) if s.id in left]
             for b in plan.blocks for w in b.weeks if not w.is_deload]
    return _added([w for w in weeks if w], catalog=catalog, constraints=constraints,
                  user=user, goal=goal)


def _added(weeks: list[list[Session]], *, catalog: ExerciseCatalog,
           constraints: planner._Constraints, user: UserModel | None,
           goal: str | None) -> dict[str, list[Prescription]]:
    window = user.session_minutes if user is not None else None
    goal_kind = rest.goal_kind(goal).value
    minutes_new = hard_efforts.finisher_minutes(window)
    circuit_ok = not (constraints.seated or constraints.after_birth)
    out: dict[str, list[Prescription]] = {}
    for week in weeks:
        chosen = hard_efforts.slots(
            [s.date.weekday() for s in week],
            [stretch_edit.day_type(s) for s in week],
            goal_kind=goal_kind, asked=True, own=len(constraints.own_hard),
            hard_class_days=constraints.hard_class_days,
        )
        for turn, slot in enumerate(chosen):
            session = week[slot]
            new = _with_hard(session, turn=turn, slot=slot, catalog=catalog,
                             constraints=constraints, user=user, goal=goal,
                             minutes_new=minutes_new, circuit_ok=circuit_ok, window=window)
            if new is not None:
                out[session.id] = new
    return out


def _with_hard(session: Session, *, turn: int, slot: int, catalog: ExerciseCatalog,
               constraints: planner._Constraints, user: UserModel | None, goal: str | None,
               minutes_new: int, circuit_ok: bool, window: int | None
               ) -> list[Prescription] | None:
    rows = [p.model_copy(deep=True) for p in session.prescriptions]
    easy = next((i for i, p in enumerate(rows) if _easy_cardio(p, catalog)), None)
    if easy is not None:
        # The day's easy cardio becomes the hard efforts, in the same minutes.
        minutes = max(1, (rows[easy].work_seconds or 0) * max(1, rows[easy].sets) // 60)
        cardio = catalog.get(rows[easy].exercise_id)
    else:
        minutes = minutes_new
        cardio = planner.pick_cardio(catalog, user.equipment if user else None, slot,
                                     constraints)
    machine = cardio is not None and cardio.equipment == "machine"
    kind = hard_efforts.kind_for(turn, asked=True, machine=machine, circuit_ok=circuit_ok)
    hard: list[Prescription] = []
    if kind == "circuit":
        moves = hard_efforts.circuit_moves(catalog, minutes=minutes, turn=turn,
                                           allows=constraints.option_ok)
        hard = hard_efforts.circuit(moves, minutes) if moves else []
    if not hard and cardio is not None:
        hard = [planner.cardio_prescription(cardio, minutes, goal, intervals=True)]
    if not hard:
        return None
    if easy is not None:
        if len(hard) == 1 and hard[0].exercise_id == rows[easy].exercise_id:
            hard[0].id = rows[easy].id  # the same exercise, done hard: one row changes
        return rows[:easy] + hard + rows[easy + 1:]
    # After the lifting, before a balance or pelvic-floor finisher and the stretches.
    at = next((i for i, p in enumerate(rows)
               if p.exercise_id in _FINISHERS or stretch_edit.is_stretch(p, catalog)),
              len(rows))
    lifts, tail = rows[:at], rows[at:]
    fitted = stretch_edit.fit_lifts(session, lifts, hard + tail, window, catalog, goal)
    return fitted


def _without(session: Session, catalog: ExerciseCatalog, goal: str | None
             ) -> list[Prescription] | None:
    """Hard efforts out: intervals go back to easy cardio in the same minutes, a circuit
    comes out. None when there are none."""
    if not any(is_hard(p) for p in session.prescriptions):
        return None
    out: list[Prescription] = []
    for p in session.prescriptions:
        if hard_efforts.in_circuit(p):
            continue
        if is_hard(p):
            ex = catalog.get(p.exercise_id)
            if ex is None:
                continue
            total = (p.work_seconds or 0) * p.sets + (p.rest_seconds or 0) * max(0, p.sets - 1)
            easy = planner.cardio_prescription(ex, max(1, total // 60), goal)
            easy.id = p.id
            out.append(easy)
            continue
        out.append(p.model_copy(deep=True))
    return out or None


def remember(user: UserModel, change: str) -> bool:
    """Keep what they asked for the next programme: liking hard efforts, or preferring
    steady cardio (each replaces the other)."""
    want = hard_efforts.ASKED_FOCUS if change == ADD else hard_efforts.STEADY_FOCUS
    other = hard_efforts.STEADY_FOCUS if change == ADD else hard_efforts.ASKED_FOCUS
    notes = list(user.coach_notes)
    kept = [n for n in notes if not (n.kind == "goal_detail" and n.focus == other)]
    if any(n.kind == "goal_detail" and n.focus == want for n in kept):
        if len(kept) == len(notes):
            return False
        user.coach_notes = kept
        return True
    with i18n.use(user.locale):
        text = i18n._(NOTE_ON if change == ADD else NOTE_OFF)
    user.coach_notes = [*kept, CoachNote(kind="goal_detail", text=text, focus=want)]
    return True
