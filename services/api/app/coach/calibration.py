"""The first logged sets move a bodyweight exercise up or down its ladder (DESIGN.md §5
capability model, §9 calibration bridge; rule progression.first_log_rung.v1).

A plan built on a guessed level is a starting point. When someone logs a workout:

- **missed the bottom of the range** (3 push-ups a set against a target of 5–10): the same
  exercise in the workouts ahead becomes the step easier on its ladder, or, on the
  easiest step already, asks for what they did;
- **cleared the top easily** (RPE 7 or less, or well past the top) while the level was
  only a guess: it becomes the step harder (a known level steps up through the block's
  stretch instead).

A move that would break a plan invariant is skipped.

Weighted lifts are not touched here: their next weights follow the log (start_loads).
The weekly review (adaptation) still adds or trims sets later; this is the one-workout
correction a guess needs.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date

from app.coach import capability
from app.data.exercise_db import ExerciseCatalog
from app.models import Actual, Exercise, IntensityType, Plan, Prescription, SessionStatus
from app.models.plan import set_why

RULE = "progression.first_log_rung.v1"
#: The dose rule a prescription carries while its level is only a guess.
GUESSED = "dose.guessed_level.v1"
#: Past the top of the range by this many reps counts as easy, whatever the logged effort.
WELL_PAST_TOP = 5


def _direction(p: Prescription, a: Actual, easy_rpe: float) -> str | None:
    """"down", "up" or None for a logged set against its prescription."""
    if a.reps is None or a.reps <= 0 or p.rep_low is None:
        return None
    if a.reps < p.rep_low:
        return "down"
    top = p.rep_high or p.rep_low
    if a.reps >= top and ((a.rpe is not None and a.rpe <= easy_rpe)
                          or a.reps >= top + WELL_PAST_TOP):
        return "up"
    return None


def calibrate(
    plan: Plan,
    session_id: str,
    entries: Mapping[str, Actual],
    catalog: ExerciseCatalog,
    equipment: list[str] | None,
    ok: Callable[[Exercise], bool] | None = None,
    *,
    today: date | None = None,
) -> int:
    """Move the bodyweight-ladder exercises of the workouts after `session_id` by what was
    just logged (`entries`: prescription id -> the logged set). Returns how many
    prescriptions changed. Pure (mutates `plan`)."""
    from app.coach import planner
    from app.rulebook import get as rulebook

    rule = rulebook().rule(RULE)
    easy_rpe = float(rule["easy_rpe"])
    logged = next((s for s in plan.all_sessions() if s.id == session_id), None)
    if logged is None:
        return 0
    moves: dict[str, tuple[str, Prescription, Actual]] = {}
    for p in logged.prescriptions:
        a = entries.get(p.id)
        placed = capability.place(p.exercise_id)
        if a is None or placed is None or not placed.family.reps_based \
                or p.intensity_type != IntensityType.bodyweight:
            continue
        way = _direction(p, a, easy_rpe)
        if way == "down" and a.weight_kg:
            # Fewer reps because they added weight, not because the exercise is too hard.
            way = None
        if way == "up" and not any(w.rule == GUESSED for w in p.why):
            # A known level steps up through the block's stretch (DESIGN.md §5), not here.
            way = None
        if way is not None:
            moves[p.exercise_id] = (way, p, a)
    if not moves:
        return 0

    since = max(logged.date, today) if today else logged.date
    changed = 0
    for s in plan.all_sessions():
        if s.date <= since or s.status not in (SessionStatus.planned, SessionStatus.synced):
            continue
        for p in s.prescriptions:
            move = moves.get(p.exercise_id)
            if move is None:
                continue
            way, done, a = move
            ex = catalog.get(p.exercise_id)
            if ex is None:
                continue
            easier, harder = planner.ladder_options(ex, catalog, equipment, ok)
            option = easier if way == "down" else harder
            if option is not None:
                new = catalog.get(option.exercise_id)
                if new is None:
                    continue
                p.exercise_id, p.display_name = new.id, new.name
                p.per_side = new.unilateral
                p.easier, p.harder = planner.ladder_options(new, catalog, equipment, ok)
                set_why(p.why, rule.trace(way, kind="progression", done=a.reps or 0,
                                          old=done.display_name))
                changed += 1
            elif way == "down" and a.reps is not None and p.rep_low is not None \
                    and a.reps < p.rep_low:
                # The easiest step already: the target starts at what they did.
                p.rep_low = max(1, a.reps)
                p.rep_high = max(p.rep_low, p.rep_high or p.rep_low)
                set_why(p.why, rule.trace("down_reps", kind="progression", done=a.reps))
                changed += 1
    return changed


def calibrate_latest(repo, user_id: str, plan_id: str, session_id: str,
                     entries: Mapping[str, Actual]) -> int:
    """I/O wrapper around `calibrate` for a just-logged workout: the athlete's kit and
    limits from their profile, version-checked write, no write when nothing moves."""
    from app.coach import plan_service, planner, safety
    from app.coach.profile import ProfileService
    from app.data.exercise_db import get_catalog

    plan = repo.get_plan(plan_id)
    if plan is None or plan.user_id != user_id:
        return 0
    user = repo.get_user_model(user_id)
    inputs = ProfileService(repo).get_planning_inputs(user_id)
    ok = planner._constraints_for(user, inputs).option_ok
    catalog = get_catalog()
    trial = plan.model_copy(deep=True)
    if not calibrate(trial, session_id, entries, catalog, user.equipment, ok):
        return 0
    # Never trade a coherent plan for a step on the ladder: a move that would break a
    # plan invariant (a weekly volume jump on the new exercise's muscles) is skipped.
    if set(safety.validate_plan(trial, catalog)) - set(safety.validate_plan(plan, catalog)):
        return 0
    count = 0

    def _mut(p: Plan) -> None:
        nonlocal count
        count = calibrate(p, session_id, entries, catalog, user.equipment, ok)

    plan_service.update_plan(repo, plan_id, _mut)
    return count
