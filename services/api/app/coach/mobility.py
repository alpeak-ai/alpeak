"""Mobility sessions: short stretching sessions on rest days, built into the plan for the
people they help most (rule book `mobility.sessions.v1`).

Lifting through a full range already improves range of motion about as much as stretching
does, so these are not for everyone by default. They are built in from 60, after a birth,
and when the athlete asked to work on mobility; a yoga, Pilates or stretching practice the
athlete already has counts as one of them. Anyone can ask the coach for one on a given day
(`session_for`).

A mobility session sits on its week's `Week.mobility`, apart from the workouts: it never
counts as a training day, in weekly sets, in adherence or in the recovery rules, and
moving it moves nothing else. Each one is a few holds, one per body region, picked to suit
the person: chair versions for someone who trains seated, standing ones first from 60 or at
a high body weight, no kneeling for a sore knee, nothing an injury keeps out.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from itertools import combinations
from typing import TYPE_CHECKING

from app import rulebook
from app.models.plan import IntensityType, Prescription, ProgressionRule, Session, Week, Why

if TYPE_CHECKING:
    from app.data.exercise_db import ExerciseCatalog
    from app.models import Exercise

RULE = rulebook.get().rule("mobility.sessions.v1")
FOCUS = "mobility"


def is_mobility(session: Session) -> bool:
    return session.focus == FOCUS


def own_practice(activities: Iterable[str]) -> list[str]:
    """The athlete's own stretching practices among what they told the coach they do
    ("Yoga on Sundays", "pilates class"): each counts as one mobility session."""
    return [a for a in activities if practice_word(a)]


def practice_word(activity: str) -> str | None:
    """The practice an activity names, as the coach says it ("Yoga on Sundays" -> "yoga",
    "pilates class" -> "Pilates"), or None. Shown translated (app.i18n_content.PRACTICES)."""
    low = activity.lower()
    return next((str(shown) for word, shown in RULE["own_practice_words"].items()
                 if word in low), None)


def who(*, older: bool, after_birth: bool, asked: bool) -> str | None:
    """Why this athlete gets mobility sessions built in (the rule's text variant), or None."""
    if asked:
        return "focus"
    if after_birth:
        return "after_birth"
    if older:
        return "older"
    return None


def days(schedule: list[int], n: int, busy: Iterable[int] = ()) -> list[int]:
    """`n` weekdays (0 = Monday) for the sessions: off the training days and the athlete's
    busy days, spread as far apart as the week allows (earliest first on a tie)."""
    free = [d for d in range(7) if d not in set(schedule) | set(busy)]
    n = min(n, len(free))
    if n <= 0:
        return []

    def gap(combo: tuple[int, ...]) -> int:
        if len(combo) < 2:
            return 7
        return min(min((b - a) % 7, (a - b) % 7) for a, b in combinations(combo, 2))

    return list(max(combinations(free, n), key=lambda c: (gap(c), [-d for d in c])))


def _mode(*, seated: bool, standing_first: bool) -> tuple[str, ...]:
    if seated:
        return ("chair",)
    if standing_first:
        return ("standing", "chair", "floor")
    return ("floor", "standing")


def session_for(day: date, *, catalog: ExerciseCatalog, variant: str | None, turn: int = 0,
                seated: bool = False, standing_first: bool = False, after_birth: bool = False,
                no_kneeling: bool = False, allows=lambda ex: True,
                hold_seconds: int | None = None) -> Session | None:
    """One mobility session on `day`: one hold per body region in the rule's order, the
    `turn`-th fitting pick in each (so a week's two sessions differ), then breathing to
    close; cut from the end (the closing breath stays) to fit the rule's minutes. None when
    nothing fits (every move kept out)."""
    hold = hold_seconds or int(RULE["hold_seconds"])
    kneeling = set(RULE["kneeling"]) if no_kneeling else set()
    order = _mode(seated=seated, standing_first=standing_first)
    picks: list[Exercise] = []
    if after_birth and not seated:
        opener = catalog.get(str(RULE["after_birth_opener"]))
        if opener is not None and allows(opener):
            picks.append(opener)
    for region in RULE["regions"]:
        pool = [ex for kind in order for i in region[kind]
                if (ex := catalog.get(i)) is not None and i not in kneeling and allows(ex)
                and ex not in picks]
        if pool:
            picks.append(pool[turn % len(pool)])
    if not picks:
        return None
    prescriptions = [_prescribe(ex, hold) for ex in picks]
    session = Session(date=day, focus=FOCUS, prescriptions=prescriptions,
                      why=[RULE.trace(variant, kind="mobility", hold=hold)] if variant else [])
    max_s = int(RULE["max_minutes"]) * 60
    while len(session.prescriptions) > 3 and session.estimated_minutes * 60 > max_s:
        del session.prescriptions[-2]  # the closing breath stays last
    return session


def _prescribe(ex: Exercise, hold: int) -> Prescription:
    return Prescription(
        exercise_id=ex.id, display_name=ex.name, sets=int(RULE["rounds"]),
        rep_low=None, rep_high=None, work_seconds=hold,
        intensity_type=IntensityType.none, intensity_value=None, tempo=None,
        rest_seconds=int(RULE["rest_seconds"]), rest_after_seconds=int(RULE["rest_seconds"]),
        progression=ProgressionRule.none, per_side=ex.unilateral,
        why=[RULE.trace("exercise", kind="mobility", hold=hold)],
    )


def add_to_weeks(weeks: list[Week], block_start: date, weekdays: list[int], *,
                 catalog: ExerciseCatalog, variant: str, rest_from: date | None = None,
                 **picks) -> None:
    """The block's mobility sessions: one on each of `weekdays` in every week (not on or
    just before a big day the plan builds up to, from `rest_from`)."""
    for w, week in enumerate(weeks):
        monday = block_start + timedelta(weeks=w)
        week.mobility = []
        for turn, wd in enumerate(weekdays):
            day = monday + timedelta(days=wd)
            if rest_from is not None and day >= rest_from:
                continue
            session = session_for(day, catalog=catalog, variant=variant, turn=turn, **picks)
            if session is not None:
                week.mobility.append(session)


def block_why(variant: str, *, hold: int, own: list[str], built: int) -> list[Why]:
    """What the plan's "Why?" says about its mobility sessions."""
    out: list[Why] = []
    if built:
        out.append(RULE.trace(variant, kind="mobility", hold=hold))
    if own:
        out.append(RULE.trace("own" if built else "own_all", kind="mobility",
                              activity=practice_word(own[0]) or own[0].lower()))
    return out
