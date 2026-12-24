"""What the app and the coach do with someone's daily routine (app/coach/daily_routine.py):
set it up, answer how they feel, tick it off, look back every four weeks. Saved on its own
(`models/routine.py`), apart from the programme: it goes on between programmes too.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from app import features, i18n
from app.coach import change_commit, daily_routine, plan_brief, readiness_ease, safety
from app.coach.routine_moves import AREAS, MOVES, PICKS
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.i18n_content import exercise_name
from app.models import Plan, SessionStatus, UserModel
from app.models.readiness import ReadinessEntry
from app.models.routine import (
    Ease,
    Effort,
    Feel,
    Limit,
    Routine,
    RoutineCheck,
    RoutineDay,
    RoutinePick,
)

MINUTES = (5, 8, 10)
MOST_PICKS = 3
#: The day's answer on the check-in's soreness scale (5 the worst): only "sore" is a rough
#: sign (readiness.ease_today.v1).
_SORENESS = {Feel.good: 1, Feel.stiff: 3, Feel.sore: 4}
#: The areas a declared injury names (safety.body_regions), as the routine's.
_FROM_REGION = {"neck": "neck", "shoulder": "shoulder", "back": "upper_back",
                "lower back": "low_back", "hip": "hip", "knee": "knee", "ankle": "ankle",
                "wrist": "hand"}


class RoutineError(ValueError):
    """What was asked can't be done; the message is for the person, in their language."""


def on(repo: Repository, user_id: str) -> bool:
    return features.is_on(daily_routine.FEATURE, user_id, repo)


def current(repo: Repository, user_id: str) -> Routine | None:
    """The routine they have now, if it's on."""
    found = repo.get_routine(user_id)
    return None if found is None or found.stopped else found


# ------------------------------------------------------------------ setting it up


def known(repo: Repository, user: UserModel) -> dict[str, Any]:
    """What the setup ticks already, from what they've told the app before."""
    notes = [n for n in user.coach_notes if n.kind == "condition"]
    limits = [Limit.seated.value] if any(n.text == plan_brief.SEATED_NOTE for n in notes) else []
    regions = safety.injury_regions(user.injuries)
    sore = [a for r in regions if (a := _FROM_REGION.get(r))]
    before = repo.get_routine(user.user_id)
    if before is not None:
        limits, sore = [x.value for x in before.limits], list(before.sore)
    return {"sore": list(dict.fromkeys(sore)), "limits": limits,
            "minutes": before.minutes if before else 8,
            "picks": [p.id for p in before.picks] if before else [],
            "hidden": len(before.hidden) if before else 0}


def options() -> dict[str, Any]:
    """Everything the setup can offer; the app leaves out what their limits rule out."""
    return {
        "picks": [{"id": p.id, "title": i18n._(p.title), "common": p.common, "only": p.only,
                   "standing": p.standing, "figure": p.picture or p.ladder[-1]} for p in PICKS.values()],
        "areas": [{"id": a, "name": i18n._(name)} for a, name in AREAS.items()],
    }


def set_up(repo: Repository, user: UserModel, day: date, *, picks: dict[str, Ease],
           sore: list[str], limits: list[Limit], minutes: int,
           unhide: bool = False) -> Routine:
    """Start the routine, or change what it's for. Someone who had one keeps their days,
    and where they are on the things they keep."""
    if minutes not in MINUTES:
        raise RoutineError(i18n._("Pick 5, 8 or 10 minutes."))
    had = repo.get_routine(user.user_id)
    routine = had.model_copy(deep=True) if had else Routine(user_id=user.user_id, started=day)
    kept = {} if routine.stopped else {p.id: p for p in routine.picks}
    if not kept:
        routine.started = day
    routine.stopped = False
    if unhide:
        routine.hidden = []
    routine.minutes = minutes
    routine.sore = [a for a in dict.fromkeys(sore) if a in AREAS]
    routine.limits = list(dict.fromkeys(limits))
    who = daily_routine.person(routine, user)
    wanted = [p for p in picks if p in PICKS and daily_routine.possible(PICKS[p], who)][:MOST_PICKS]
    if not wanted:
        raise RoutineError(i18n._("None of these fit what you've told us to plan around. Pick something else."))
    routine.picks = [kept.get(p) or RoutinePick(id=p, since=day, start=picks[p]) for p in wanted]
    return repo.save_routine(routine)


def stop(repo: Repository, user_id: str) -> None:
    routine = repo.get_routine(user_id)
    if routine is not None and not routine.stopped:
        routine.stopped = True
        repo.save_routine(routine)


# ------------------------------------------------------------------ a day


def todays_plan(repo: Repository, user_id: str) -> Plan | None:
    plans = repo.list_plans(user_id)
    return plans[-1] if plans else None


def strength_today(plan: Plan | None, day: date) -> bool:
    return plan is not None and any(
        s.date == day and s.status != SessionStatus.skipped and s.prescriptions
        for s in plan.all_sessions())


@dataclass(frozen=True)
class Answered:
    eased: readiness_ease.Eased | None = None
    #: The plan, with today's workout put back as it was.
    back: Plan | None = None
    #: Why it couldn't be put back.
    stays: str = ""


def answer(repo: Repository, catalog: ExerciseCatalog, user: UserModel, day: date, feel: Feel,
           area: str | None, *, adapting: bool) -> Answered:
    """How they feel today: it shapes today's routine and is the day's check-in. Sore
    somewhere, today's workout goes easier on it; a corrected answer puts it back (the plan
    then, second)."""
    routine = current(repo, user.user_id)
    if routine is None:
        raise RoutineError(i18n._("There's no routine to answer for."))
    if feel == Feel.sore and area not in AREAS:
        raise RoutineError(i18n._("Say where it's sore."))
    today = routine.day(day)
    back, stays = None, ""
    if today.eased_version is not None and (feel != Feel.sore or area != today.area):
        back = _put_back(repo, user, today, day)
        if back is None:
            stays = i18n._("Your plan changed since, so today's workout stays as it is.")
    today.feel, today.area = feel, area if feel == Feel.sore else None
    repo.save_routine(routine)
    entry = _check_in(repo, user.user_id, day, feel)
    eased = None
    if adapting and feel == Feel.sore and area is not None:
        eased = readiness_ease.ease_today(repo, catalog, repo.get_user_model(user.user_id), entry,
                                          day, area=area)
        if eased is not None:
            routine = repo.get_routine(user.user_id) or routine
            routine.day(day).eased_version = eased.undo_version
            repo.save_routine(routine)
    return Answered(eased, back, stays)


def _check_in(repo: Repository, user_id: str, day: date, feel: Feel) -> ReadinessEntry:
    """The day's check-in with this soreness, whatever else they answered kept."""
    before = repo.get_readiness(user_id, day.isoformat())
    entry = before.model_copy(update={"soreness": _SORENESS[feel]}) if before else ReadinessEntry(
        user_id=user_id, day=day, soreness=_SORENESS[feel])
    return repo.save_readiness(entry)


def _put_back(repo: Repository, user: UserModel, today: RoutineDay, day: date) -> Plan | None:
    """Today's workout as it was before the sore answer, unless the plan changed since."""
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


def did(repo: Repository, user_id: str, day: date, *, done: list[str], minutes: int,
        finished: bool, short: bool, effort: Effort | None, changed: dict[str, int],
        hidden: list[str]) -> Routine:
    """Tick off what they did that day. Sent again, it adds to the same day."""
    routine = current(repo, user_id)
    if routine is None:
        raise RoutineError(i18n._("There's no routine to answer for."))
    today = routine.day(day)
    today.done = list(dict.fromkeys([*today.done, *(i for i in done if i in MOVES)]))
    mine = {p.id: set(PICKS[p.id].ladder) | set(daily_routine.BONES_LADDERS.get(p.id, ()))
            for p in routine.picks if p.id in PICKS}
    today.practised = [p for p, steps in mine.items() if steps & set(today.done)]
    today.finished = today.finished or finished
    today.minutes = max(today.minutes, minutes)
    today.short = short if not today.finished else today.short and short
    today.effort = effort or today.effort
    today.changed = {**today.changed, **{i: max(-2, min(2, by)) for i, by in changed.items()
                                         if i in MOVES and by}}
    routine.hidden = list(dict.fromkeys([*routine.hidden, *(i for i in hidden if i in MOVES)]))
    return repo.save_routine(routine)


def look_back(repo: Repository, user_id: str, day: date, answers: dict[str, Ease]) -> Routine:
    """How each thing is now, every four weeks."""
    routine = current(repo, user_id)
    if routine is None:
        raise RoutineError(i18n._("There's no routine to answer for."))
    mine = {p.id for p in routine.picks}
    routine.checks = [*(c for c in routine.checks if c.day != day), RoutineCheck(
        day=day, answers={p: a for p, a in answers.items() if p in mine})]
    return repo.save_routine(routine)


# ------------------------------------------------------------------ what the app shows


def _name(catalog: ExerciseCatalog, exercise_id: str) -> str:
    ex = catalog.get(exercise_id)
    return exercise_name(exercise_id, ex.name if ex else exercise_id)


def _items(built: daily_routine.Today, catalog: ExerciseCatalog, sore: str | None,
           usual: list[str]) -> list[dict[str, Any]]:
    out = []
    for i in built.items:
        m = i.move
        area = sore if sore in m.gentle else next((a for a in usual if a in m.gentle), None)
        note = m.gentle[area] if area and area in m.gentle else ""
        out.append({
            "exercise_id": m.id, "name": _name(catalog, m.id), "role": i.role, "pick": i.pick,
            "reps": i.reps or None, "seconds": i.seconds, "sides": m.sides, "rounds": i.rounds,
            "own_time": "own_time" in m.flags, "pos": m.pos,
            "note": i18n._(note or m.note) if note or m.note else "", "gentle": bool(note),
        })
    return out


def _changed(built: daily_routine.Today, catalog: ExerciseCatalog) -> str:
    if built.changed is None:
        return ""
    what, about = built.changed
    if what == "sore":
        if any(about in i.move.moves for i in built.items):
            return i18n._("A gentler routine for it today. Stop anything that makes it hurt more.")
        return i18n._("Nothing that works it today.")
    if what == "stiff":
        return i18n._("A longer warm-up today.")
    if what == "away":
        return i18n._("A gentler start today.")
    new = next((i.move for i in built.items if i.pick == about), None)
    if new is None:
        return ""
    return i18n._("New today: {exercise}", exercise=_name(catalog, new.id))


def day_view(repo: Repository, catalog: ExerciseCatalog, user: UserModel, routine: Routine,
             day: date) -> dict[str, Any]:
    who = daily_routine.person(routine, user)
    today = routine.on(day) or RoutineDay(day=day)
    plan = todays_plan(repo, user.user_id)
    strength = strength_today(plan, day)
    sore = today.area if today.feel == Feel.sore else None

    def built(short: bool) -> dict[str, Any]:
        b = daily_routine.build(routine, who, day, catalog, feel=today.feel, area=today.area,
                                short=short, strength_day=strength)
        return {"seconds": b.seconds, "items": _items(b, catalog, sore, routine.sore),
                "changed": _changed(b, catalog)}

    return {
        "day": day, "feel": today.feel, "area": today.area, "done": today.done,
        "finished": today.finished, "minutes": today.minutes, "strength_day": strength,
        "eased": today.eased_version is not None,
        "full": built(False), "short": built(True),
    }


def picks_view(catalog: ExerciseCatalog, user: UserModel, routine: Routine,
               day: date) -> list[dict[str, Any]]:
    """Each thing they picked: how it was at first, and what they practise now."""
    who = daily_routine.person(routine, user)
    now = daily_routine.progress(routine, who, day)
    out = []
    for p in routine.picks:
        steps = daily_routine.ladder(PICKS[p.id], who) if p.id in PICKS else []
        if p.id not in now.steps or not steps:
            continue
        first = daily_routine.progress(
            routine.model_copy(update={"days": []}), who, day).steps[p.id]
        out.append({
            "id": p.id, "title": i18n._(PICKS[p.id].title), "since": p.since, "start": p.start,
            "first": _name(catalog, steps[first].id),
            "now": _name(catalog, steps[now.steps[p.id]].id),
            "reached": p.id in now.reached,
            "answers": [{"day": c.day, "ease": c.answers[p.id]} for c in routine.checks
                        if p.id in c.answers and c.day >= p.since],
        })
    return out


def for_coach(repo: Repository, catalog: ExerciseCatalog, user: UserModel,
              day: date) -> dict[str, Any] | None:
    """The routine as the chat's coach reads it. None when the switch is off."""
    if not on(repo, user.user_id):
        return None
    routine = current(repo, user.user_id)
    if routine is None:
        return {"on": False}
    view = day_view(repo, catalog, user, routine, day)
    return {
        "on": True, "minutes": routine.minutes, "sore_most_days": routine.sore,
        "plan_around": [x.value for x in routine.limits],
        "wants": [{"id": p["id"], "title": p["title"], "practising_now": p["now"]}
                  for p in picks_view(catalog, user, routine, day)],
        "today": {"feel": view["feel"], "sore": view["area"], "done": view["finished"],
                  "exercises": [i["name"] for i in view["full"]["items"]]},
        "days_done_this_week": len(daily_routine.week_days(routine, day)),
    }
