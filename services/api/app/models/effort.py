"""What to lift and how hard, in the athlete's words (DESIGN.md §7 first workout; the
onboarding plan's copy rules).

Effort is stored as reps in reserve (RIR) and stays that way inside the app: the planner,
the validator, the progression loop and the coach's tools all reason in it. The athlete
never reads "RIR". They read "2 to 3 reps in the tank", and on an exercise with no known
starting weight a cue for choosing one: "Pick a weight you could lift 2 to 3 more times
than the reps shown". Every prescription gets one line, so no exercise is ever shown with
nothing to go on: a weight, a way to pick one, "Bodyweight", or a hold.

Pure functions over a prescription; the catalog is read lazily for the equipment.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.plan import Prescription

#: Equipment that adds no load to choose: the athlete's own body.
BODYWEIGHT = (None, "", "body only")


def tank(rir: float) -> tuple[int, int] | None:
    """Reps in reserve as the range the athlete feels: RIR 2 -> 2 to 3; None at 0."""
    n = math.floor(rir)
    return None if n <= 0 else (n, n + 1)


def in_the_tank(rir: float | None) -> str | None:
    """'2 to 3 reps in the tank'; 'to your last clean rep' at 0; None with no target."""
    if rir is None:
        return None
    r = tank(rir)
    return "to your last clean rep" if r is None else f"{r[0]} to {r[1]} reps in the tank"


def effort_words(p: Prescription) -> str | None:
    """The prescription's effort target in plain words (never 'RIR' / 'RPE' / '1RM')."""
    from app.models.plan import IntensityType

    if p.intensity_value is None:
        return None
    if p.intensity_type == IntensityType.rir:
        return in_the_tank(p.intensity_value)
    if p.intensity_type == IntensityType.rpe:
        return f"effort {p.intensity_value:g} out of 10"
    if p.intensity_type == IntensityType.percent_1rm:
        return f"{p.intensity_value:g}% of your best single"
    return None


def _equipment(exercise_id: str) -> str | None:
    from app.data.exercise_db import get_catalog  # lazy: the catalog imports the models

    ex = get_catalog().get(exercise_id)
    return ex.equipment if ex is not None else None


def is_cardio(p: Prescription) -> bool:
    """Easy cardio (bike, walk, rower): timed at a pace, never a weight or a hold."""
    from app.data.exercise_db import get_catalog  # lazy: the catalog imports the models

    ex = get_catalog().get(p.exercise_id)
    return ex is not None and ex.category == "cardio"


def is_bodyweight(p: Prescription) -> bool:
    return _equipment(p.exercise_id) in BODYWEIGHT


def _secs(n: int) -> str:
    if n < 60:
        return f"{n} s"
    if n % 60 == 0:
        return f"{n // 60} min"
    return f"{n // 60}:{n % 60:02d} min"


def needs_weight(p: Prescription) -> bool:
    """A weighted exercise with no starting weight yet: its cue says how to pick one."""
    from app.models.plan import is_timed

    return p.start_kg is None and not is_timed(p) and not is_bodyweight(p)


def pick_a_weight(p: Prescription) -> str:
    """How to choose a weight with nothing measured: from the reps in reserve."""
    from app.models.plan import IntensityType

    if p.intensity_type == IntensityType.rir and p.intensity_value is not None:
        r = tank(p.intensity_value)
        if r is None:
            return "Pick a weight you can lift for the reps shown, and no more"
        return f"Pick a weight you could lift {r[0]} to {r[1]} more times than the reps shown"
    return "Pick a weight that makes the last reps hard but clean"


def cue(p: Prescription) -> str:
    """What to lift, one line per exercise: 'Start at 42.5 kg · 2 to 3 reps in the tank',
    'Pick a weight you could lift 2 to 3 more times than the reps shown', 'Bodyweight ·
    2 to 3 reps in the tank', 'Hold steady for 30 s'."""
    from app.models.plan import HOLD_SECONDS, is_timed

    effort = effort_words(p)
    if is_timed(p) and is_cardio(p):
        # Moving more (cardio.weekly_minutes.v1): an easy pace, not a load or a hold.
        return f"Easy pace for {_secs(p.work_seconds or HOLD_SECONDS)}: you can still talk"
    if is_timed(p):
        seconds = p.work_seconds or HOLD_SECONDS
        side = " each side" if p.per_side else ""
        if is_bodyweight(p) or p.start_kg is None:
            if is_bodyweight(p):
                return f"Hold steady for {_secs(seconds)}{side}"
            return f"Pick a weight you can keep moving for {_secs(seconds)}{side}"
        return f"Start at {p.start_kg:g} kg for {_secs(seconds)}{side}"
    if p.start_kg is not None:
        each = f" per {p.load_per}" if p.load_per else ""
        return " · ".join(x for x in (f"Start at {p.start_kg:g} kg{each}", effort) if x)
    if is_bodyweight(p):
        return " · ".join(x for x in ("Bodyweight", effort) if x)
    return pick_a_weight(p)
