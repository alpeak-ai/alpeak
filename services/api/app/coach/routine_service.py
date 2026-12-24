"""What the app and the coach do with someone's daily routine (app/coach/daily_routine.py):
say where they feel it today, tick it off with how it feels after, change its settings. Saved
on its own (`models/routine.py`), apart from the programme: it goes on between programmes too.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from app import features, i18n
from app.coach import change_commit, daily_routine, plan_brief, readiness_ease, safety
from app.coach.routine_moves import AREAS, HOW_NOW, MOVES, PICKS
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.i18n_content import exercise_name
from app.models import Plan, SessionStatus, UserModel
from app.models.readiness import ReadinessEntry
from app.models.routine import After, Limit, Routine, RoutineDay

MINUTES = (3, 5, 8, 10)
#: How sore "worse than usual" is on the check-in's scale (5 the worst): a rough sign
#: (readiness.ease_today.v1).
_WORSE = 4
#: The areas a declared injury names (safety.body_regions), as the routine's.
_FROM_REGION = {"neck": "neck", "shoulder": "shoulder", "back": "upper_back",
                "lower back": "low_back", "hip": "hip", "knee": "knee", "ankle": "ankle",
                "wrist": "hand"}


class RoutineError(ValueError):
    """What was asked can't be done; the message is for the person, in their language."""


def on(repo: Repository, user_id: str) -> bool:
    return features.is_on(daily_routine.FEATURE, user_id, repo)


def routine_of(repo: Repository, user: UserModel, day: date) -> Routine:
    """Their routine; before the first one, what the app knows already."""
    found = repo.get_routine(user.user_id)
    if found is not None:
        return found
    routine = Routine(user_id=user.user_id, started=day)
    regions = safety.injury_regions(user.injuries)
    routine.areas = [a for r in regions if (a := _FROM_REGION.get(r))]
    if any(n.kind == "condition" and n.text == plan_brief.SEATED_NOTE for n in user.coach_notes):
        routine.limits.append(Limit.seated)
    return routine


def _known(areas: Iterable[str]) -> list[str]:
    return [a for a in AREAS if a in set(areas)]


def settings(repo: Repository, user: UserModel, day: date, *, minutes: int | None = None,
             limits: list[Limit] | None = None, unhide: bool = False,
             stopped: bool = False) -> Routine:
    """Change how long it is or what to plan around, turn it off or back on."""
    if minutes is not None and minutes not in MINUTES:
        raise RoutineError(i18n._("Pick 3, 5, 8 or 10 minutes."))
    routine = routine_of(repo, user, day)
    routine.minutes = minutes or routine.minutes
    if limits is not None:
        routine.limits = list(dict.fromkeys(limits))
    if unhide:
        routine.hidden = []
    routine.stopped = stopped
    return repo.save_routine(routine)


# ------------------------------------------------------------------ a day


def todays_plan(repo: Repository, user_id: str) -> Plan | None:
    plans = repo.list_plans(user_id)
    return plans[-1] if plans else None


def strength_today(plan: Plan | None, day: date) -> bool:
    return plan is not None and any(
        s.date == day and s.status != SessionStatus.skipped and s.prescriptions
        for s in plan.all_sessions())


@dataclass(frozen=True)
class Said:
    eased: readiness_ease.Eased | None = None
    #: The plan, with today's workout put back as it was.
    back: Plan | None = None
    #: Why it couldn't be put back.
    stays: str = ""


def _feels(routine: Routine, user: UserModel, day: date, areas: Iterable[str],
           worse: bool) -> tuple[Routine, RoutineDay]:
    """Where they feel it that day, and what the routine works towards for it."""
    routine.areas = _known(areas)
    routine = daily_routine.with_picks(routine, daily_routine.person(routine, user), day)
    today = routine.day(day)
    today.areas, today.worse = routine.areas, worse and bool(routine.areas)
    return routine, today


def say(repo: Repository, catalog: ExerciseCatalog, user: UserModel, day: date,
        areas: Iterable[str], worse: bool, *, adapting: bool) -> Said:
    """Where they feel it today (nothing: all over), and whether it's worse than usual. Then
    today's workout goes easier on it too; a corrected answer puts it back."""
    routine = routine_of(repo, user, day)
    was = routine.on(day)
    before = (was.areas, was.worse) if was else ([], False)
    routine, today = _feels(routine, user, day, areas, worse)
    back, stays = None, ""
    if today.eased_version is not None and before != (today.areas, today.worse):
        back = _put_back(repo, user, today, day)
        if back is None:
            stays = i18n._("Your plan changed since, so today's workout stays as it is.")
    repo.save_routine(routine)
    eased = None
    if adapting and today.worse:
        rough = ReadinessEntry(user_id=user.user_id, day=day, soreness=_WORSE)
        eased = readiness_ease.ease_today(repo, catalog, repo.get_user_model(user.user_id), rough,
                                          day, areas=today.areas)
        if eased is not None:
            today.eased_version = eased.undo_version
            repo.save_routine(routine)
    return Said(eased, back, stays)


def _put_back(repo: Repository, user: UserModel, today: RoutineDay, day: date) -> Plan | None:
    """Today's workout as it was before it was made easier, unless the plan changed since."""
    version, today.eased_version = today.eased_version, None
    plan = todays_plan(repo, user.user_id)
    if plan is None:
        return None
    # Either way another answer may ease it again.
    ids = {s.id for s in plan.all_sessions() if s.date == day}
    fresh = repo.get_user_model(user.user_id)
    fresh.readiness_eased = [i for i in fresh.readiness_eased if i not in ids]
    repo.save_user_model(fresh)
    try:
        return change_commit.undo(repo, user.user_id, plan.id, version)
    except change_commit.UndoError:
        return None


def did(repo: Repository, user: UserModel, day: date, *, areas: Iterable[str], done: list[str],
        minutes: int, finished: bool, after: After | None, changed: dict[str, int],
        liked: dict[str, bool], hidden: list[str]) -> Routine:
    """Tick off what they did that day, for where they felt it. Sent again, it adds to the
    same day."""
    routine = routine_of(repo, user, day)
    was = routine.on(day)
    if was is None:
        routine, today = _feels(routine, user, day, areas, False)
    else:
        today = was
    today.done = list(dict.fromkeys([*today.done, *(i for i in done if i in MOVES)]))
    steps = {p.id: set(PICKS[p.id].ladder) | set(daily_routine.BONES_LADDERS.get(p.id, ()))
             for p in routine.picks if p.id in PICKS}
    today.practised = [p for p, ids in steps.items() if ids & set(today.done)]
    today.finished = today.finished or finished
    today.minutes = max(today.minutes, minutes)
    today.after = after or today.after
    today.changed = {**today.changed, **{i: max(-2, min(2, by)) for i, by in changed.items()
                                         if i in MOVES and by}}
    routine.liked = [i for i in dict.fromkeys([*routine.liked, *liked])
                     if i in MOVES and liked.get(i, True)]
    routine.hidden = list(dict.fromkeys([*routine.hidden, *(i for i in hidden if i in MOVES)]))
    return repo.save_routine(routine)


# ------------------------------------------------------------------ what the app shows


def _name(catalog: ExerciseCatalog, exercise_id: str) -> str:
    ex = catalog.get(exercise_id)
    return exercise_name(exercise_id, ex.name if ex else exercise_id)


def _items(built: daily_routine.Today, catalog: ExerciseCatalog, routine: Routine,
           areas: list[str]) -> list[dict[str, Any]]:
    out = []
    for i in built.items:
        m = i.move
        gentle = next((m.gentle[a] for a in areas if a in m.gentle), "")
        note = gentle or m.note
        out.append({
            "exercise_id": m.id, "name": _name(catalog, m.id), "role": i.role,
            "reps": i.reps or None, "seconds": i.seconds, "sides": m.sides, "rounds": i.rounds,
            "own_time": "own_time" in m.flags, "pos": m.pos, "note": i18n._(note) if note else "",
            "gentle": bool(gentle), "liked": m.id in routine.liked,
        })
    return out


def _changed(built: daily_routine.Today, catalog: ExerciseCatalog) -> str:
    if built.changed is None:
        return ""
    what, about = built.changed
    if what == "keeps":
        return i18n._("It has felt worse after several routines. Show it to a doctor or a physio "
                      "before you go on.")
    if what == "since":
        return i18n._("Gentler today, as it felt worse after the last one.")
    if what == "worse":
        return i18n._("Only gentle moves for it today. Stop anything that makes it hurt more.")
    if what == "away":
        return i18n._("A gentler start today.")
    if what == "liked" and about:
        return i18n._("With {exercise}, which felt good", exercise=_name(catalog, about))
    new = next((i.move for i in built.items if i.pick == about), None)
    return i18n._("New today: {exercise}", exercise=_name(catalog, new.id)) if new else ""


def view(repo: Repository, catalog: ExerciseCatalog, user: UserModel, day: date) -> dict[str, Any]:
    """Everything the app shows of it."""
    routine = routine_of(repo, user, day)
    today = routine.on(day) or RoutineDay(day=day, areas=routine.areas)
    strength = strength_today(todays_plan(repo, user.user_id), day)
    built = daily_routine.build(routine, daily_routine.person(routine, user, today.areas), day,
                                catalog, worse=today.worse, strength_day=strength)
    looser, answered = daily_routine.looser(routine, day)
    return {
        "on": not routine.stopped, "started": bool(routine.days),
        "areas": [{"id": a, "name": i18n._(name)} for a, name in AREAS.items()],
        "minutes": routine.minutes, "limits": routine.limits, "hidden": len(routine.hidden),
        "looser": looser, "answered": answered, "days": daily_routine.week_days(routine, day),
        "today": {
            "day": day, "areas": today.areas, "worse": today.worse, "done": today.done,
            "finished": today.finished, "minutes": today.minutes, "after": today.after,
            "eased": today.eased_version is not None, "seconds": built.seconds,
            "ask": _how_now(today.areas), "changed": _changed(built, catalog),
            "items": _items(built, catalog, routine, today.areas),
        },
    }


def _how_now(areas: list[str]) -> str:
    if not areas:
        return i18n._("How do you feel now?")
    return i18n._(HOW_NOW[areas[0]]) if len(areas) == 1 else i18n._("How does it feel now?")


def for_coach(repo: Repository, catalog: ExerciseCatalog, user: UserModel,
              day: date) -> dict[str, Any] | None:
    """The routine as the chat's coach reads it. None when the switch is off."""
    if not on(repo, user.user_id):
        return None
    seen = view(repo, catalog, user, day)
    if not seen["on"]:
        return {"on": False}
    today = seen["today"]
    return {
        "on": True, "minutes": seen["minutes"], "plan_around": [x.value for x in seen["limits"]],
        "where_they_feel_it": today["areas"] or "all over",
        "today": {"worse_than_usual": today["worse"], "done": today["finished"],
                  "after": today["after"], "exercises": [i["name"] for i in today["items"]]},
        "looser_after": f"{seen['looser']} of the last {seen['answered']}",
        "days_done_this_week": len(seen["days"]),
    }
