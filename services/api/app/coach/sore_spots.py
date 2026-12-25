"""Working around a sore spot in a normal workout (rule book `readiness.sore_spot.v1`).

The check-in asks where it is sore today, and "It hurts" on an exercise asks the same. What
loads that spot is swapped for something that spares it, for this workout only; the rest of
the workout stays. Which exercises load a spot is what an injury there keeps out of a plan
(`safety.REGION_*`); what comes in is from a short list per spot, `KIND`: the one closest to
what leaves, so a sore shoulder never costs someone their leg work.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Literal, get_args

from app import i18n, i18n_content, rulebook
from app.coach import athlete_state, planner, safety, session_edit
from app.data.exercise_db import ExerciseCatalog
from app.models import DiffOp, DiffOpType, Exercise, MovementPattern, Prescription, UserModel
from app.models.plan import Session
from app.models.profile import PlanningInputs

RULE = rulebook.get().rule("readiness.sore_spot.v1")

#: The spots on the body drawing (the mobility programme's, app/coach/routine_moves.py).
Spot = Literal["neck", "shoulder", "upper_back", "low_back", "hip", "knee", "ankle", "hand"]
SPOTS: tuple[Spot, ...] = get_args(Spot)

#: The injury region each one stands for.
REGION: dict[Spot, str] = {
    "neck": "neck", "shoulder": "shoulder", "upper_back": "back", "low_back": "lower back",
    "hip": "hip", "knee": "knee", "ankle": "ankle", "hand": "wrist",
}

#: What spares each spot, the first choice first: what anyone finds in a gym or does at
#: home, then the versions holding a chair, for someone who needs them (`_CHAIR`).
KIND: dict[Spot, tuple[str, ...]] = {
    "neck": ("chest_supported_db_row", "seated_machine_row", "machine_chest_press",
             "leg_press", "leg_extensions", "dumbbell_curl", "triceps_pushdown",
             "incline_push_up", "kneeling_push_up", "band_row", "doorway_row", "wall_push_up"),
    "shoulder": ("chest_supported_db_row", "seated_machine_row", "seated_cable_row",
                 "dumbbell_curl", "triceps_pushdown", "band_row", "doorway_row", "dead_bug",
                 "reverse_crunch", "butt_lift_bridge"),
    "upper_back": ("machine_chest_press", "dumbbell_curl", "triceps_pushdown", "seated_leg_curl",
                   "leg_press", "seated_band_hamstring_curl", "incline_push_up",
                   "kneeling_push_up", "butt_lift_bridge", "dead_bug", "wall_push_up",
                   "sit_to_stand"),
    "low_back": ("leg_extensions", "seated_leg_curl", "chest_supported_db_row",
                 "seated_machine_row", "standing_calf_raise", "wall_sit", "butt_lift_bridge",
                 "seated_band_hamstring_curl", "dumbbell_curl", "band_row", "doorway_row",
                 "side_lying_clam", "dead_bug", "supported_squat", "sit_to_stand",
                 "supported_calf_raise"),
    "hip": ("leg_extensions", "seated_leg_curl", "standing_calf_raise",
            "seated_band_hamstring_curl", "calf_raise_on_a_dumbbell", "wall_sit", "crunches",
            "dead_bug", "kneeling_push_up",
            "supported_squat", "sit_to_stand", "supported_calf_raise"),
    "knee": ("hip_thrust", "seated_leg_curl", "butt_lift_bridge", "seated_band_hamstring_curl",
             "standing_calf_raise", "calf_raise_on_a_dumbbell", "side_lying_clam",
             "supported_squat", "sit_to_stand", "supported_calf_raise"),
    "ankle": ("leg_extensions", "seated_leg_curl", "hip_thrust", "butt_lift_bridge",
              "seated_band_hamstring_curl", "side_lying_clam", "dead_bug", "sit_to_stand"),
    "hand": ("butterfly", "leg_extensions", "seated_leg_curl", "butt_lift_bridge",
             "bodyweight_squat", "crunches", "dead_bug", "side_lying_clam", "sit_to_stand"),
}
_CHAIR = frozenset({"supported_squat", "sit_to_stand", "supported_calf_raise", "wall_push_up"})

#: Work a sore spot can change; stretches and balance moves are gentle already.
_WORK = frozenset({"strength", "powerlifting", "olympic weightlifting", "plyometrics",
                   "strongman", "cardio"})

#: Cardio that is hard on a spot (jumps, fast steps, punches, pulls), and what to do
#: instead: the moves of a circuit for a circuit, something steady for something steady.
_JUMPS = {"burpee", "step_back_burpee", "jumping_jacks", "skater_steps", "outdoor_run",
          "treadmill_run", "run_walk"}
_ARMS = {"burpee", "step_back_burpee", "rowing_machine", "easy_swim", "arm_ergometer"}
_CARDIO: dict[Spot, frozenset[str]] = {
    "neck": frozenset(_ARMS | {"shadow_boxing", "jumping_jacks"}),
    "shoulder": frozenset(_ARMS | {"shadow_boxing", "seated_punches", "jumping_jacks",
                                   "step_jacks"}),
    "upper_back": frozenset(_ARMS | {"shadow_boxing"}),
    "low_back": frozenset(_JUMPS | {"rowing_machine"}),
    "hip": frozenset(_JUMPS | {"step_jacks", "incline_treadmill_walk"}),
    "knee": frozenset(_JUMPS | {"step_jacks", "incline_treadmill_walk"}),
    "ankle": frozenset(_JUMPS | {"step_jacks", "incline_treadmill_walk", "brisk_walk"}),
    "hand": frozenset({"burpee", "step_back_burpee", "rowing_machine", "arm_ergometer"}),
}
_CIRCUIT = ("shadow_boxing", "marching_in_place", "step_jacks", "seated_punches")
_STEADY = ("stationary_bike", "elliptical", "brisk_walk")

#: Rows held bent over: the catalog files them under the upper back alone.
_BENT_OVER = ("bent_over", "barbell_row", "pendlay", "t_bar_row")


def loads(ex: Exercise, spot: Spot) -> bool:
    """`ex` works or strains `spot`: it leaves the workout on a sore day. What an injury
    there keeps out of a plan, and what a sore day is no time for."""
    if ex.id in KIND[spot] or ex.category not in _WORK:
        return False
    if ex.category == "cardio":
        return ex.id in _CARDIO[spot]
    only = planner._constraints_for(UserModel(injuries=[REGION[spot]]), None)
    if only.region_reason(ex) is not None:
        return True
    pattern, core = ex.movement_pattern, ex.movement_pattern == MovementPattern.core
    free_squat = pattern == MovementPattern.squat and ex.equipment != "machine"
    match spot:
        case "neck":  # the bar rests on it
            return free_squat and ex.equipment == "barbell"
        case "shoulder":  # arms overhead, taking the weight
            return pattern == MovementPattern.vertical_pull
        case "low_back":  # holds the body up, though it isn't what the exercise is for
            return not core and ("lower back" in ex.secondary_muscles
                                 or any(b in ex.id for b in _BENT_OVER))
        case "hip" | "ankle":  # bent all the way
            return free_squat
        case "hand":  # a hard grip
            return not core and "forearms" in ex.secondary_muscles
    return False


def spares(ex: Exercise, spot: Spot) -> bool:
    """`ex` can come in for something that hurts `spot`: it doesn't work it at all."""
    return ex.id in KIND[spot] or not (loads(ex, spot) or (
        {*ex.primary_muscles, *ex.secondary_muscles} & safety.REGION_MUSCLES[REGION[spot]]))


def instead(ex: Exercise, spots: Sequence[Spot], session: Sequence[Prescription],
            user: UserModel, inputs: PlanningInputs | None, catalog: ExerciseCatalog,
            limit: int = 4, *, steady: bool = False) -> list[Exercise]:
    """What can take `ex`'s place, the closest first: the same muscles, else the same half of
    the body, on something the workout doesn't already work."""
    screen = session_edit.Screen.for_user(user, injuries=tuple(user.injuries), inputs=inputs)
    here = {p.exercise_id for p in session}
    worked = [m for i in here if (e := catalog.get(i)) is not None and i != ex.id
              for m in set(e.primary_muscles)]
    main, helped = set(ex.primary_muscles), set(ex.secondary_muscles)
    upper = bool(main & planner._UPPER_MUSCLES)
    cardio = _STEADY if steady else _CIRCUIT
    pool = cardio if ex.category == "cardio" else [i for s in spots for i in KIND[s]]
    found = [c for i in dict.fromkeys(pool)
             if i not in here and (c := catalog.get(i)) is not None
             and all(spares(c, s) for s in spots) and screen.why_not(c) is None]

    def far(c: Exercise) -> tuple:
        trains = set(c.primary_muscles)
        return (-2 * len(main & trains) - len(helped & trains),
                bool(trains & planner._UPPER_MUSCLES) != upper, sum(worked.count(m) for m in trains))

    # Holding a chair is for those who need it, or when there is nothing else.
    best = [c for c in found if screen.constraints.older or c.id not in _CHAIR]
    return sorted(best or found, key=far)[:limit]


@dataclass
class Around:
    """A workout that goes around the sore spots."""

    prescriptions: list[Prescription]
    #: What came in, for what.
    swapped: list[tuple[Exercise, Exercise]] = field(default_factory=list)
    #: Loads the spot, but nothing they have can take its place: to go easier on.
    kept: list[Prescription] = field(default_factory=list)
    #: Moves of a circuit left out: the others are enough.
    dropped: list[Prescription] = field(default_factory=list)


def fill(slot: Prescription, new: Exercise) -> Prescription:
    """`new` in `slot`'s place, with its own reps and effort: three heavy reps suit a bench
    press, not a curl. Cardio takes the time and effort of what it stands in for."""
    if new.category == "cardio":
        return slot.model_copy(deep=True, update={
            "exercise_id": new.id, "display_name": new.name, "notes": None,
            "easier": None, "harder": None,
            "stands_for": slot.stands_for or {slot.exercise_id: slot.sets}})
    p = planner._prescribe(new, planner.DEFAULT_PARAMS, is_deload=False, power=False)
    p.id, p.superset_group = slot.id, slot.superset_group
    # The programme stays the same: the weekly checks count today as what was planned.
    p.stands_for = slot.stands_for or {slot.exercise_id: slot.sets}
    # Every exercise of a superset is done for the same number of rounds.
    p.sets = slot.sets if slot.superset_group else min(slot.sets, int(RULE["sets_most"]))
    return p


def around(session: Session, spots: Sequence[Spot], user: UserModel,
           inputs: PlanningInputs | None, catalog: ExerciseCatalog) -> Around:
    out = Around(list(session.prescriptions))
    for i, p in enumerate(session.prescriptions):
        ex = catalog.get(p.exercise_id)
        if ex is None or p.actuals or not any(loads(ex, s) for s in spots):
            continue
        new = next(iter(instead(ex, spots, out.prescriptions, user, inputs, catalog, 1,
                                steady=p.superset_group is None)), None)
        if new is None:
            left = [q for q in out.prescriptions if q.superset_group == p.superset_group]
            enough = p.superset_group is not None and ex.category == "cardio" and (
                len(left) - len(out.dropped) > 2)
            (out.dropped if enough else out.kept).append(p)
            continue
        out.prescriptions[i] = _with_note(fill(p, new), new, spots)
        out.swapped.append((new, ex))
    out.prescriptions = [p for p in out.prescriptions if p not in out.dropped]
    return out


def _with_note(p: Prescription, new: Exercise, spots: Sequence[Spot]) -> Prescription:
    if "knee" in spots and safety.spares_knee(new):
        p.notes = i18n._(safety.KNEE_FRIENDLY_NOTE)
    return p


def replace(session: Session, slot: Prescription, new: Exercise, spots: Sequence[Spot]) -> list[Prescription]:
    """The workout with `new` in `slot`'s place."""
    return [_with_note(fill(p, new), new, spots) if p.id == slot.id else p
            for p in session.prescriptions]


def change(session: Session, prescriptions: list[Prescription], user: UserModel,
           catalog: ExerciseCatalog, why: str) -> DiffOp:
    """The plan change that gives `session` these exercises, with their rests."""
    goal = user.goals[0] if user.goals else None
    built = session_edit.with_rests(session, prescriptions, catalog, goal)
    return DiffOp(op=DiffOpType.set_exercises, session_id=session.id,
                  new_prescriptions=built.prescriptions, rationale=why)


def remember(user: UserModel, spots: Sequence[Spot], today: date) -> bool:
    """The coach knows, for the days soreness lasts (athlete_state.SORENESS_DAYS)."""
    return athlete_state.record_soreness(user, [REGION[s] for s in spots], today)


#: How the workout's card starts, per spot.
_EASY_ON: dict[Spot, str] = {
    "neck": i18n.N_("Easy on your neck today"),
    "shoulder": i18n.N_("Easy on your shoulders today"),
    "upper_back": i18n.N_("Easy on your upper back today"),
    "low_back": i18n.N_("Easy on your lower back today"),
    "hip": i18n.N_("Easy on your hips today"),
    "knee": i18n.N_("Easy on your knees today"),
    "ankle": i18n.N_("Easy on your ankles and feet today"),
    "hand": i18n.N_("Easy on your wrists and hands today"),
}


def note(spots: Sequence[Spot], done: Around, catalog: ExerciseCatalog) -> str:
    lead = i18n._(_EASY_ON[spots[0]]) if len(spots) == 1 else i18n._("Easy on your sore spots today")
    parts = [i18n._("{new} instead of {old}", new=i18n_content.exercise_name(new.id, new.name),
                    old=i18n_content.exercise_name(old.id, old.name)) for new, old in done.swapped]
    out = i18n._("{lead}: {rest}", lead=lead, rest=", ".join(parts) + ".") if parts else f"{lead}."
    def names(of: list[Prescription]) -> str:
        return ", ".join(i18n_content.exercise_name(p.exercise_id, p.display_name) for p in of)

    if done.dropped:
        out += " " + i18n._("Left out: {names}.", names=names(done.dropped))
    if done.kept:
        out += " " + i18n._("Go light on {names}, or skip it.", names=names(done.kept))
    return out
