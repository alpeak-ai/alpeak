"""Walks on the plan (rule book `cardio.walks.v1`), behind the feature switch `walks`.

A plan that sets a weekly walking target (`planner.walking_target`) puts it on days: a few
brisk walks between the workouts, on `Week.walks`, with the week's minutes on
`Week.walk_minutes`. Like stretching days they stay apart from the workouts: never a
training day, a set or a missed workout.

* **Done** by a tick (with the minutes really walked), or by the walk the phone or watch
  recorded (`fold`). Anything else that gets them moving, a run or a ride, adds to the
  week's minutes without taking a walk's place.
* **Moved** by the athlete to any day; when a workout or a day off lands on a walk's day,
  the walk goes to a free day of its week (`follow`, called by the plan's one write path).
* **Growing** with what they really did: each week's minutes follow last week's
  (`refresh`), and the next programme starts from there (`carried`).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable
from datetime import date, timedelta
from typing import TYPE_CHECKING

from app import features, rulebook
from app.coach import mobility, planner
from app.models import Actual, SessionStatus, utcnow
from app.models.plan import IntensityType, Prescription, ProgressionRule, Session, Week

if TYPE_CHECKING:
    from app.data.exercise_db import ExerciseCatalog
    from app.data.repository import Repository
    from app.models import ActivitySummary, Plan

RULE = rulebook.get().rule("cardio.walks.v1")
FEATURE = "walks"
FOCUS = "walk"
WALK = "brisk_walk"
_WEEK = timedelta(days=7)
_OPEN = (SessionStatus.planned, SessionStatus.synced)


def is_walk(session: Session) -> bool:
    return session.focus == FOCUS


def minutes_of(session: Session) -> int:
    """The minutes a walk takes, or took: what was logged or recorded, else as planned."""
    p = session.prescriptions[0]
    took = p.actuals[-1].duration_seconds if p.actuals else None
    if session.status == SessionStatus.done and took:
        return round(took / 60)
    return round((p.work_seconds or 0) / 60)


def _open(s: Session) -> bool:
    return s.status in _OPEN


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def monday_of(week: Week) -> date | None:
    """The week's Monday, from where most of its workouts and walks sit (one may have been
    moved out of it)."""
    found = Counter(_monday(s.date) for s in [*week.sessions, *week.walks])
    return min(found, key=lambda m: (-found[m], m)) if found else None


def _weeks(plan: Plan) -> list[Week]:
    return [w for b in plan.blocks[:1] for w in b.weeks]


def _week_on(plan: Plan, day: date) -> Week | None:
    return next((w for w in _weeks(plan) if monday_of(w) == _monday(day)), None)


# ------------------------------------------------------------------ the week's walks


def _taken(plan: Plan) -> set[date]:
    """Days a walk makes way for: a workout's, and those they said they can't train on."""
    return ({s.date for s in plan.all_sessions() if s.status != SessionStatus.skipped}
            | {d for e in plan.events if e.unavailable for d in e.days()})


def _lengths(minutes: int, n: int) -> list[int]:
    """`minutes` over `n` walks, in fives, the longer ones first."""
    fives = max(n, round(minutes / 5))
    return [5 * (fives // n + (1 if i < fives % n else 0)) for i in range(n)]


def _count(minutes: int) -> int:
    n = math.ceil(minutes / int(RULE["walk_minutes"]))
    return max(int(RULE["min_walks"]), min(int(RULE["max_walks"]), n))


def _days(plan: Plan, monday: date, n: int, minutes: int, from_day: date,
          walked: Iterable[date] = ()) -> list[date]:
    """`n` days of the week for walks, from `from_day`: rest days first, spread out;
    a workout day too when a walk would get longer than the rule's longest."""
    taken = _taken(plan)
    gone = {i for i in range(7) if monday + timedelta(days=i) < from_day} | {
        d.weekday() for d in walked}
    busy = {i for i in range(7) if monday + timedelta(days=i) in taken}
    days = mobility.days([], n, busy | gone)
    needed = min(n, math.ceil(minutes / int(RULE["longest_walk_minutes"])))
    if len(days) < needed:
        days += mobility.days([], needed - len(days), gone | (set(range(7)) - busy) | set(days))
    return sorted(monday + timedelta(days=i) for i in days)


def _walk(day: date, minutes: int, catalog: ExerciseCatalog) -> Session:
    ex = catalog.get(WALK)
    assert ex is not None
    return Session(date=day, focus=FOCUS, prescriptions=[Prescription(
        exercise_id=ex.id, display_name=ex.name, sets=1, rep_low=None, rep_high=None,
        work_seconds=minutes * 60, intensity_type=IntensityType.none, intensity_value=None,
        tempo=None, rest_seconds=0, rest_after_seconds=0, progression=ProgressionRule.none)])


def _set_week(plan: Plan, week: Week, minutes: int, variant: str, catalog: ExerciseCatalog,
              from_day: date, *, on_days: int | None = None, **facts) -> None:
    """The week's walking minutes and the walks still ahead for them: walks already on a
    day keep it, with their new length; one is added or left out when the number changes."""
    monday = monday_of(week)
    if monday is None:
        return
    week.walk_minutes = minutes
    past = [s for s in week.walks if not _open(s) or s.date < from_day]
    ahead = sorted((s for s in week.walks if s not in past), key=lambda s: s.date)
    want = max(0, (_count(minutes) if on_days is None else on_days) - len(past))
    left = max(0, minutes - sum(minutes_of(s) for s in past if s.status != SessionStatus.skipped))
    ahead = ahead[:want]
    if len(ahead) < want:
        ahead += [_walk(d, 0, catalog) for d in _days(
            plan, monday, want - len(ahead), left, from_day, [s.date for s in week.walks])]
    why = RULE.trace(variant, kind="cardio", minutes=minutes, **facts)
    lengths = _lengths(left, len(ahead)) if ahead else []
    for s, m in zip(sorted(ahead, key=lambda s: s.date), lengths, strict=True):
        s.prescriptions[0].work_seconds = m * 60
        s.why = [why]
    week.walks = sorted([*past, *ahead], key=lambda s: s.date)


def _ahead(plan: Plan, weeks: list[Week], minutes: int, goal: int, catalog: ExerciseCatalog,
           from_day: date) -> None:
    """The weeks after one set to `minutes`, a step further each until `goal`; a lighter
    week doesn't go up. What they really do sets each one again when it starts."""
    for w in weeks:
        if w.walk_minutes_asked and w.walk_minutes is not None:
            minutes = w.walk_minutes
            continue
        if not w.is_deload:
            minutes = max(minutes, min(goal, minutes + int(RULE["step_minutes"])))
        _set_week(plan, w, minutes, "goal" if minutes >= goal else "ahead", catalog, from_day,
                  goal=goal)


def add(plan: Plan, catalog: ExerciseCatalog, from_day: date) -> None:
    """Put the plan's weekly walking target on days, week by week from `from_day`."""
    target = planner.walking_target(plan)
    if target is None or not planner.walks_wanted(plan):
        return
    start, goal = target
    weeks = [w for w in _weeks(plan) if (m := monday_of(w)) is not None and m + _WEEK > from_day]
    variant = "goal" if start >= goal else "start"
    if weeks and weeks[0].index < 1:
        # A short lead-in week: its share of the minutes, on the days left.
        lead, weeks = weeks[0], weeks[1:]
        left = 7 - from_day.weekday()
        n = max(1, round(_count(start) * left / 7))
        _set_week(plan, lead, 5 * round(start * n / _count(start) / 5), variant, catalog,
                  from_day, on_days=n)
    elif weeks and (m := monday_of(weeks[0])) is not None and m < from_day:
        weeks = weeks[1:]  # joining a week half gone: from the next one
    if weeks:
        _set_week(plan, weeks[0], start, variant, catalog, from_day)
        _ahead(plan, weeks[1:], start, goal, catalog, from_day)


# ------------------------------------------------------------------ what they really did


def did(repo: Repository, user_id: str, plan: Plan, monday: date,
        catalog: ExerciseCatalog) -> int:
    """The minutes they were on the move that week: walks done, and whatever else a phone or
    watch recorded that gets them moving (activity_feed `moving`). The app adds the same."""
    from app.coach import activity_feed

    sunday = monday + timedelta(days=6)
    rows = activity_feed.activities(repo, user_id, monday, sunday, plan=plan, catalog=catalog,
                                    provider_names={})
    return (sum(minutes_of(s) for s in plan.walk_sessions()
                if s.status == SessionStatus.done and monday <= s.date <= sunday)
            + sum(r["minutes"] or 0 for r in rows if r["moving"]))


def next_minutes(last: int, walked: int, goal: int) -> tuple[int, str]:
    """The week's minutes after one of `last` where they did `walked`, and why."""
    step = int(RULE["step_minutes"])
    if last >= goal and walked >= last:
        return last, "goal"
    if walked >= last:
        most = 5 * int(last * float(RULE["most_growth"]) // 5)
        minutes = min(goal, max(last + step, min(5 * (walked // 5), most)))
        return minutes, "grew"
    if walked and walked < last * float(RULE["hold_from_share"]):
        lower = min(last, max(int(RULE["lowest_minutes"]), last - step))
        return lower, "eased" if lower < last else "held"
    return last, "held" if walked else "goal" if last >= goal else "ahead"


def to_come(plan: Plan, today: date) -> bool:
    """A plan from before walks that gets them from its next week."""
    return (planner.walking_target(plan) is not None and planner.walks_wanted(plan)
            and not any(w.walk_minutes is not None for w in _weeks(plan))
            and any((m := monday_of(w)) is not None and m > today for w in _weeks(plan)))


def refresh(repo: Repository, user_id: str, plan: Plan, catalog: ExerciseCatalog,
            today: date) -> Plan:
    """This week's minutes from what they did last week, and the weeks ahead from there.
    Works out the same all week, so a walk that syncs late still counts. A plan from before
    walks gets them from its next week."""
    from app.coach import plan_service

    if not features.is_on(FEATURE, user_id, repo) or plan.sick_since is not None:
        return plan
    target = planner.walking_target(plan)
    if target is None or not planner.walks_wanted(plan):
        return plan
    if to_come(plan, today):
        return plan_service.update_plan(repo, plan.id, lambda p: _bumped(p, add(p, catalog, today)))
    week, last = _week_on(plan, today), _week_on(plan, today - _WEEK)
    if (week is None or last is None or last.index < 1 or last.walk_minutes is None
            or week.walk_minutes is None or week.walk_minutes_asked):
        return plan
    walked = did(repo, user_id, plan, _monday(today) - _WEEK, catalog)
    goal = target[1]
    minutes, variant = next_minutes(last.walk_minutes, walked, goal)
    if week.is_deload and minutes > last.walk_minutes:
        minutes, variant = last.walk_minutes, "held"
    facts = {"did": walked, "last": last.walk_minutes, "goal": goal}
    said = next((s.why[0] for s in week.walks if s.why and _open(s)), None)
    if minutes == week.walk_minutes and (said is None or (
            said.variant == variant and said.facts.get("did", walked) == walked)):
        return plan

    def _put(p: Plan) -> None:
        now = _week_on(p, today)
        if now is None:
            return
        _set_week(p, now, minutes, variant, catalog, today, **facts)
        _ahead(p, [w for w in _weeks(p) if w.index > now.index], minutes, goal, catalog, today)
        _bumped(p)

    return plan_service.update_plan(repo, plan.id, _put)


def _bumped(plan: Plan, _done: None = None) -> None:
    plan.version += 1
    plan.updated_at = utcnow()


def carried(repo: Repository, user_id: str, previous: Plan | None,
            catalog: ExerciseCatalog) -> int | None:
    """The minutes the next programme starts from: after the last week this one set, from
    what they really did. None without walks on it."""
    if previous is None or not features.is_on(FEATURE, user_id, repo):
        return None
    weeks = [w for w in _weeks(previous) if w.walk_minutes is not None and w.index >= 1]
    target = planner.walking_target(previous)
    monday = monday_of(weeks[-1]) if weeks else None
    if target is None or monday is None or weeks[-1].walk_minutes is None:
        return None
    walked = did(repo, user_id, previous, monday, catalog)
    return next_minutes(weeks[-1].walk_minutes, walked, target[1])[0]


def ask_for(plan: Plan, minutes: int, catalog: ExerciseCatalog, today: date) -> bool:
    """The athlete asked for this many minutes a week: this week and the ones ahead. False
    when no week from now on has walks."""
    weeks = [w for w in _weeks(plan) if w.walk_minutes is not None
             and (m := monday_of(w)) is not None and m + _WEEK > today]
    for w in weeks:
        _set_week(plan, w, minutes, "asked", catalog, today)
        w.walk_minutes_asked = True
    return bool(weeks)


# ------------------------------------------------------------------ done, moved


def finish(session: Session, minutes: int, *, source: str = "manual") -> None:
    from app.coach.session_log import performed_at_for

    session.prescriptions[0].actuals.append(Actual(
        sets=1, duration_seconds=minutes * 60, performed_at=performed_at_for(session),
        source=source))
    session.status = SessionStatus.done


def move(plan: Plan, session: Session, day: date) -> None:
    """A walk on another day, in that day's week (its minutes then count there)."""
    old = next(w for w in _weeks(plan) if session in w.walks)
    session.date = day
    new = _week_on(plan, day)
    if new is not None and new is not old:
        old.walks.remove(session)
        new.walks = sorted([*new.walks, session], key=lambda s: s.date)


def add_done(plan: Plan, day: date, minutes: int, catalog: ExerciseCatalog) -> Session | None:
    """A walk they did on `day`: that day's planned one when there is one, else one of its
    own on that week. None when the plan has no week then."""
    s = next((s for s in plan.walk_sessions() if s.date == day and _open(s)), None)
    if s is None:
        week = _week_on(plan, day)
        if week is None:
            return None
        s = _walk(day, minutes, catalog)
        week.walks = sorted([*week.walks, s], key=lambda s: s.date)
    finish(s, minutes)
    return s


def fold(plan: Plan, activities: list[ActivitySummary]) -> int:
    """Walks the phone or watch recorded fill in the plan's: the one ticked that day, else
    the open one of that day, else the nearest open one of that week, which moves to the
    day it was walked. Returns how many."""
    from app.coach.athlete_state import is_walking

    known = {i for s in plan.walk_sessions() for i in (s.activity_id, *s.not_activity_ids)}
    filled = 0
    for a in sorted(activities, key=lambda a: a.start):
        minutes = round((a.duration_seconds or 0) / 60)
        if a.external_id in known or not minutes or not is_walking(a.sport, a.name):
            continue
        week = _week_on(plan, a.day)
        if week is None:
            continue
        ticked = next((s for s in week.walks if s.date == a.day and s.activity_id is None
                       and s.status == SessionStatus.done), None)
        near = sorted((s for s in week.walks if _open(s)
                       and minutes >= minutes_of(s) * float(RULE["counts_from_share"])),
                      key=lambda s: (abs((s.date - a.day).days), s.date))
        walk = ticked or (near[0] if near else None)
        if walk is None:
            continue
        walk.date = a.day
        walk.activity_id = a.external_id
        finish(walk, minutes, source="garmin")
        filled += 1
    return filled


def follow(before: Plan, after: Plan, today: date) -> None:
    """The week changed: a walk still ahead whose day just got a workout, or became one they
    can't train on, goes to the nearest free day of its week. One already sharing its day
    stays, and so does one with nowhere to go."""
    if not any(w.walks for w in _weeks(after)):
        return
    new = _taken(after) - _taken(before)
    if not new:
        return
    for week in _weeks(after):
        for s in week.walks:
            if not _open(s) or s.date < today or s.date not in new:
                continue
            monday = _monday(s.date)
            blocked = _taken(after) | {x.date for x in week.walks if x is not s}
            free = [d for i in range(7) if (d := monday + timedelta(days=i)) >= today
                    and d not in blocked]
            if free:
                s.date = min(free, key=lambda d, at=s.date: (abs((d - at).days), d))
        week.walks.sort(key=lambda s: s.date)


def for_coach(plan: Plan, today: date) -> dict | None:
    """This week's walks and the next's, for the chat's coach."""
    first = _monday(today)
    weeks = [w for w in _weeks(plan) if w.walk_minutes is not None
             and (m := monday_of(w)) is not None and first <= m <= first + _WEEK]
    if not weeks:
        return None
    return {"note": "walks sit apart from the workouts; log, move, skip or resize them with "
                    "change_walks, never propose_plan_change",
            "weeks": [{"week": w.index, "target_minutes": w.walk_minutes, "walks": [
                {"date": s.date.isoformat(), "weekday": s.date.strftime("%A"),
                 "minutes": minutes_of(s), "status": s.status.value} for s in w.walks]}
                for w in weeks]}
