"""What to lift and how hard, in the athlete's words (DESIGN.md §7 first workout; the
onboarding plan's copy rules).

Effort is stored as reps in reserve (RIR) and stays that way inside the app: the planner,
the validator, the progression loop and the coach's tools all reason in it. The athlete
never reads "RIR" or gym slang like "reps in the tank". They read "stop when you could
do 2 to 3 more", the way the website says it, and on an exercise with no known
starting weight a cue for choosing one: "Pick a weight you could lift 2 to 3 more times
than the reps shown". Every prescription gets one line, so no exercise is ever shown with
nothing to go on: a weight, a way to pick one, "Bodyweight", or a hold.

Pure functions over a prescription; the catalog is read lazily for the equipment.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

from app.i18n import _

if TYPE_CHECKING:
    from app.models.plan import Prescription

#: Effort jargon, per language: the abbreviations ("RIR", "RPE") and gym slang ("reps in
#: the tank", "to failure"). Effort is said the way mainstream fitness apps spell it out:
#: "2–3 reps in reserve", « 2–3 répétitions en réserve ». Read by the copy tests over every
#: catalog and by the coach's reply check (reply_guard.effort_jargon).
JARGON = {
    "en": re.compile(r"\b(RIR|RPE|reps? (left )?in the tank|in the tank|"
                     r"(short of|close to|to) failure)\b", re.IGNORECASE),
    "fr": re.compile(r"(?<!\w)(RIR|RPE|de l[’']échec|jusqu[’']à l[’']échec)(?!\w)",
                     re.IGNORECASE),
    "de": re.compile(r"(?<!\w)(RIR|RPE|Muskelversagen)(?!\w)"),
    "it": re.compile(r"(?<!\w)(RIR|RPE|di riserva|cedimento)(?!\w)", re.IGNORECASE),
}

#: Equipment that adds no load to choose: the athlete's own body.
BODYWEIGHT = (None, "", "body only")


def tank(rir: float) -> tuple[int, int] | None:
    """Reps in reserve as the range the athlete feels: RIR 2 -> 2 to 3; None at 0."""
    n = math.floor(rir)
    return None if n <= 0 else (n, n + 1)


def in_the_tank(rir: float | None) -> str | None:
    """'2–3 reps in reserve' (as Fitbod and most apps say it); '0 reps in reserve' at 0; None with no target."""
    if rir is None:
        return None
    r = tank(rir)
    return _("0 reps in reserve") if r is None else _("{low}–{high} reps in reserve", low=r[0], high=r[1])


def effort_words(p: Prescription) -> str | None:
    """The prescription's effort target in plain words (never 'RIR' / 'RPE' / '1RM')."""
    from app.models.plan import IntensityType

    if p.intensity_value is None:
        return None
    if p.intensity_type == IntensityType.rir:
        return in_the_tank(p.intensity_value)
    if p.intensity_type == IntensityType.rpe:
        return _("effort {value} out of 10", value=p.intensity_value)
    if p.intensity_type == IntensityType.percent_1rm:
        return _("{value}% of your best single", value=p.intensity_value)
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


def keeps_moving(p: Prescription) -> bool:
    """Short hard efforts on cardio (cardio.intervals_fat_loss.v1): the time between them
    is easy moving, not a rest. Marked by its effort target (steady cardio has none), so a
    coach's "3 x 5 min on the bike" stays steady."""

    return p.sets > 1 and p.superset_group is None and hard_effort(p)


def hard_effort(p: Prescription) -> bool:
    """Short hard efforts on cardio (cardio.hard_efforts.v1): intervals, or a move of a
    circuit done for time. Marked by its effort target (steady cardio has none)."""
    from app.models.plan import IntensityType, is_timed

    return p.intensity_type == IntensityType.rpe and is_timed(p) and is_cardio(p)


def _is_hold(p: Prescription) -> bool:
    """Held still (a plank), not repeated (a Russian twist); an unknown exercise counts as held."""
    from app.data.exercise_db import get_catalog  # lazy: the catalog imports the models

    ex = get_catalog().get(p.exercise_id)
    return ex is None or ex.force == "static"


def is_bodyweight(p: Prescription) -> bool:
    return _equipment(p.exercise_id) in BODYWEIGHT


def _secs(n: int) -> str:
    if n < 60:
        return _("{n} s", n=n)
    if n % 60 == 0:
        return _("{n} min", n=n // 60)
    return _("{time} min", time=f"{n // 60}:{n % 60:02d}")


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
            return _("Pick a weight you can manage for the reps shown, and no more")
        return _("Pick a weight that leaves {low}–{high} reps in reserve", low=r[0], high=r[1])
    return _("Pick a weight that makes the last reps hard but clean")


def _weight(p: Prescription, kg: float, *, known: bool) -> str:
    """The weight in words, said the way it's picked up (blind user review 2026-12-18):
    one dumbbell or kettlebell is "a 14 kg dumbbell" (a goblet squat "per dumbbell" read
    as holding two), a pair is "14 kg per dumbbell", a barbell says the bar counts.
    `known`: a weight the athlete gave or lifted ("Start at"), else a first guess ("Try")."""
    from app.models.plan import equipment_of

    per, one = p.load_per, p.one_implement
    if known:
        if per == "dumbbell":
            return _("Start with a {kg} kg dumbbell", kg=kg) if one else _("Start at {kg} kg per dumbbell", kg=kg)
        if per == "kettlebell":
            return _("Start with a {kg} kg kettlebell", kg=kg) if one else _("Start at {kg} kg per kettlebell", kg=kg)
        if equipment_of(p.exercise_id) == "barbell":
            return _("Start at {kg} kg, bar included", kg=kg)
        return _("Start at {kg} kg", kg=kg)
    if per == "dumbbell":
        return _("Try a {kg} kg dumbbell", kg=kg) if one else _("Try {kg} kg per dumbbell", kg=kg)
    if per == "kettlebell":
        return _("Try a {kg} kg kettlebell", kg=kg) if one else _("Try {kg} kg per kettlebell", kg=kg)
    if equipment_of(p.exercise_id) == "barbell":
        return _("Try {kg} kg, bar included", kg=kg)
    return _("Try {kg} kg", kg=kg)


def cue(p: Prescription) -> str:
    """What to lift, one line per exercise: 'Start at 42.5 kg · 2–3 reps in reserve',
    'Try 10 kg per dumbbell · 2–3 reps in reserve' (a first guess), 'Pick a
    weight you could lift 2 to 3 more times than the reps shown', 'Bodyweight ·
    2–3 reps in reserve', 'Hold steady for 30 s', 'Keep moving for 30 s'."""
    from app.models.plan import HOLD_SECONDS, is_timed

    effort = effort_words(p)
    if keeps_moving(p):
        # Short hard efforts (cardio.intervals_fat_loss.v1): the rest between them is easy
        # moving, not stopping.
        return _(
            "{rounds} times: hard for {work}, so you can only say a few words, then easy for {easy}",
            rounds=p.sets,
            work=_secs(p.work_seconds or HOLD_SECONDS),
            easy=_secs(p.rest_seconds or 0),
        )
    if hard_effort(p):
        # A move of a hard-efforts circuit (cardio.hard_efforts.v1): hard, for time.
        return _(
            "Hard for {time}: you can only say a few words",
            time=_secs(p.work_seconds or HOLD_SECONDS),
        )
    if is_timed(p) and is_cardio(p):
        # Moving more (cardio.weekly_minutes.v1): an easy pace, not a load or a hold.
        return _("Easy pace for {time}: you can still talk", time=_secs(p.work_seconds or HOLD_SECONDS))
    if is_timed(p):
        time = _secs(p.work_seconds or HOLD_SECONDS)
        if is_bodyweight(p) or p.start_kg is None:
            if is_bodyweight(p) and not _is_hold(p):
                return (_("Keep moving for {time} each side", time=time) if p.per_side
                        else _("Keep moving for {time}", time=time))
            if is_bodyweight(p):
                return (_("Hold steady for {time} each side", time=time) if p.switch_sides
                        else _("Hold steady for {time}", time=time))
            return (_("Pick a weight you can keep moving for {time} each side", time=time) if p.switch_sides
                    else _("Pick a weight you can keep moving for {time}", time=time))
        kg = p.start_kg
        return (_("Start at {kg} kg for {time} each side", kg=kg, time=time) if p.switch_sides
                else _("Start at {kg} kg for {time}", kg=kg, time=time))
    if p.start_kg is not None:
        start = _weight(p, p.start_kg, known=True)
        return " · ".join(x for x in (start, effort) if x)
    if is_bodyweight(p):
        return " · ".join(x for x in (_("Bodyweight"), effort) if x)
    guess = p.guess_kg
    if guess is not None:
        # Nothing known yet: a first guess to try, never "Start at" (load.first_guess.v2).
        start = _weight(p, guess, known=False)
        return " · ".join(x for x in (start, effort) if x)
    return pick_a_weight(p)
