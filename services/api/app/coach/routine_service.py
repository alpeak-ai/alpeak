"""What the app and the coach do with the routine of someone on the mobility programme
(app/coach/routine_programme.py): say where they feel it today, tick it off with how it feels
after, change its settings. Each of them writes the programme's workouts ahead again.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from app import features, i18n
from app.coach import daily_routine, plan_service, planner, routine_programme, safety
from app.coach.routine_moves import AREAS, HOW_NOW, MOVES
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.i18n_content import exercise, exercise_name
from app.models import Actual, Plan, SessionStatus, UserModel
from app.models.plan import LOOSEN_UP
from app.models.routine import After, Limit, Routine, RoutineDay

MINUTES = (3, *routine_programme.MINUTES)
#: The areas a declared injury names (safety.body_regions), as the routine's.
_FROM_REGION = {"neck": "neck", "shoulder": "shoulder", "back": "upper_back",
                "lower back": "low_back", "hip": "hip", "knee": "knee", "ankle": "ankle",
                "wrist": "hand"}


class RoutineError(ValueError):
    """What was asked can't be done; the message is for the person, in their language."""


def offered(repo: Repository, user_id: str) -> bool:
    """Setup can offer the mobility programme."""
    return features.is_on(daily_routine.FEATURE, user_id, repo)


def on(repo: Repository, user_id: str) -> bool:
    """They are on the mobility programme."""
    return offered(repo, user_id) and routine_programme.is_one(todays_plan(repo, user_id))


def routine_of(repo: Repository, user: UserModel, day: date) -> Routine:
    """Their routine; before the first one, what the app knows already."""
    return repo.get_routine(user.user_id) or _known_already(
        user, Routine(user_id=user.user_id, started=day), routine_programme.first_limits(user))


def _known_already(user: UserModel, routine: Routine, limits: list[Limit]) -> Routine:
    routine.areas = _known(a for r in safety.injury_regions(user.injuries)
                           if (a := _FROM_REGION.get(r)))
    routine.limits = limits
    if user.session_minutes in MINUTES:
        routine.minutes = user.session_minutes
    return routine


def set_up(repo: Repository, user: UserModel, day: date, limits: list[Limit] | None) -> None:
    """Setup's answers, on the routine they had before too: what felt good to them stays.
    `limits` None: it wasn't asked."""
    routine = repo.get_routine(user.user_id) or Routine(user_id=user.user_id, started=day)
    repo.save_routine(_known_already(
        user, routine, routine_programme.first_limits(user) if limits is None else limits))


def _known(areas: Iterable[str]) -> list[str]:
    named = set(areas)
    return [a for a in AREAS if a in named]


def settings(repo: Repository, catalog: ExerciseCatalog, user: UserModel, day: date, *,
             minutes: int | None = None, limits: list[Limit] | None = None,
             unhide: bool = False) -> Plan | None:
    """Change how long it is or what to plan around."""
    if minutes is not None and minutes not in MINUTES:
        raise RoutineError(i18n._("Pick 3, 5, 8 or 10 minutes."))
    routine = routine_of(repo, user, day)
    routine.minutes = minutes or routine.minutes
    if limits is not None:
        routine.limits = list(dict.fromkeys(limits))
    if unhide:
        routine.hidden = []
    return _save(repo, catalog, user, routine, day)


# ------------------------------------------------------------------ a day


def todays_plan(repo: Repository, user_id: str) -> Plan | None:
    plans = repo.list_plans(user_id)
    return plans[-1] if plans else None


def _save(repo: Repository, catalog: ExerciseCatalog, user: UserModel, routine: Routine,
          day: date, did: Iterable[daily_routine.Item] = ()) -> Plan | None:
    """Keep the routine, and the programme in step with it: that day's workout done once the
    routine is, with what they `did`, and the ones ahead written again."""
    repo.save_routine(routine)
    plan = todays_plan(repo, user.user_id)
    if plan is None or not routine_programme.is_one(plan):
        return None

    def follow(p: Plan) -> None:
        said = routine.on(day)
        session = next((s for s in p.all_sessions() if s.date == day and s.focus == LOOSEN_UP
                        and s.status in (SessionStatus.planned, SessionStatus.synced)), None)
        if said is not None and said.finished and session is not None:
            session.status = SessionStatus.done
            done = [routine_programme.prescribe(i, catalog) for i in did]
            for x in done:
                x.actuals = [Actual(sets=x.sets, reps=x.rep_low, duration_seconds=x.work_seconds)]
            session.prescriptions = done or session.prescriptions
        routine_programme.project(p, routine, user, catalog, day)

    return plan_service.update_plan(repo, plan.id, follow)


def say(repo: Repository, catalog: ExerciseCatalog, user: UserModel, day: date,
        areas: Iterable[str], worse: bool) -> Plan | None:
    """Where they feel it today (nothing: all over), and whether it's worse than usual."""
    routine = routine_of(repo, user, day)
    routine.areas = _known(areas)
    today = routine.day(day)
    today.areas, today.worse = routine.areas, worse and bool(routine.areas)
    daily_routine.said_on(routine, user, day)
    return _save(repo, catalog, user, routine, day)


def did(repo: Repository, catalog: ExerciseCatalog, user: UserModel, day: date, *,
        areas: Iterable[str], done: list[str], minutes: int, finished: bool,
        after: After | None, changed: dict[str, int], liked: dict[str, bool],
        hidden: list[str]) -> Plan | None:
    """Tick off what they did that day, for where they felt it. Sent again, it adds to the
    same day."""
    routine = routine_of(repo, user, day)
    if routine.on(day) is None:
        routine.areas = _known(areas)
    today = daily_routine.said_on(routine, user, day)
    # Before what they say now changes it.
    items = daily_routine.on_day(routine, user, day, catalog).items
    today.done = list(dict.fromkeys([*today.done, *(i for i in done if i in MOVES)]))
    today.practised = daily_routine.practised(routine, today.done)
    today.finished = today.finished or finished
    today.minutes = max(today.minutes, minutes)
    today.after = after or today.after
    today.changed = {**today.changed, **{i: max(-2, min(2, by)) for i, by in changed.items()
                                         if i in MOVES and by}}
    routine.liked = [i for i in dict.fromkeys([*routine.liked, *liked])
                     if i in MOVES and liked.get(i, True)]
    routine.hidden = list(dict.fromkeys([*routine.hidden, *(i for i in hidden if i in MOVES)]))
    return _save(repo, catalog, user, routine, day, [i for i in items if i.move.id in today.done])


# ------------------------------------------------------------------ what the app shows


def _name(catalog: ExerciseCatalog, exercise_id: str) -> str:
    ex = catalog.get(exercise_id)
    return exercise_name(exercise_id, ex.name if ex else exercise_id)


def _how(catalog: ExerciseCatalog, exercise_id: str) -> str:
    """How to get into it and what to do, read while getting ready (the rest is in the how-to)."""
    ex = catalog.get(exercise_id)
    return " ".join((exercise(exercise_id).get("steps") or (ex.instructions if ex else []))[:2])


def _items(built: daily_routine.Today, catalog: ExerciseCatalog, routine: Routine,
           areas: list[str]) -> list[dict[str, Any]]:
    out = []
    for i in built.items:
        m = i.move
        gentle = next((m.gentle[a] for a in areas if a in m.gentle), "")
        note = " ".join(i18n._(x) for x in (gentle, m.note) if x)
        out.append({
            "exercise_id": m.id, "name": _name(catalog, m.id), "role": i.role,
            "reps": i.reps or None, "seconds": i.seconds, "sides": m.sides, "rounds": i.rounds,
            "own_time": "own_time" in m.flags, "pos": m.pos, "note": note,
            "how": _how(catalog, m.id), "gentle": bool(gentle), "liked": m.id in routine.liked,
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
    built = daily_routine.on_day(routine, user, day, catalog)
    looser, answered = daily_routine.looser(routine, day)
    return {
        "areas": [{"id": a, "name": i18n._(name)} for a, name in AREAS.items()],
        "minutes": routine.minutes, "limits": routine.limits, "asks": _asks(routine, user),
        "hidden": len(routine.hidden), "first": not any(d.done for d in routine.days),
        "looser": looser, "answered": answered,
        "today": {
            "day": day, "areas": today.areas, "worse": today.worse, "done": today.done,
            "finished": today.finished, "minutes": today.minutes, "after": today.after,
            "seconds": built.seconds,
            "ask": _how_now(today.areas), "changed": _changed(built, catalog),
            "items": _items(built, catalog, routine, today.areas),
        },
    }


def _asks(routine: Routine, user: UserModel) -> list[Limit]:
    """What to plan around that fits them: falls and thin bones from 60, the rest only when
    they said so. What they told the coach isn't asked again."""
    older = user.age_group() in planner.OLDER_BANDS
    fits = {Limit.no_floor, *([Limit.balance, Limit.bones] if older else []), *routine.limits}
    return [x for x in Limit if x in fits - daily_routine.told(user)]


def _how_now(areas: list[str]) -> str:
    if not areas:
        return i18n._("How do you feel now?")
    return i18n._(HOW_NOW[areas[0]]) if len(areas) == 1 else i18n._("How does it feel now?")


def for_coach(repo: Repository, catalog: ExerciseCatalog, user: UserModel,
              day: date) -> dict[str, Any] | None:
    """The routine as the chat's coach reads it. None when they are on another programme."""
    if not on(repo, user.user_id):
        return None
    seen = view(repo, catalog, user, day)
    today = seen["today"]
    return {
        "minutes": seen["minutes"], "plan_around": [x.value for x in seen["limits"]],
        "where_they_feel_it": today["areas"] or "all over",
        "today": {"worse_than_usual": today["worse"], "done": today["finished"],
                  "after": today["after"], "exercises": [i["name"] for i in today["items"]]},
        "looser_after": f"{seen['looser']} of the last {seen['answered']}",
    }
