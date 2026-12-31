"""How far they've come: the screen that opens by itself about once a month, after a workout,
when something went up (switch progress_moment).

It says what training has brought since the first workout, for any goal: workouts, hours,
weeks in a row, and how much stronger each part of the body got. Then it acts on it: the
progress review (`adaptation.propose_medium_loop`) goes into the workouts ahead, with Undo.

* **Strength** compares like with like: the best estimated single of the last four weeks with
  the best of an exercise's first two (the first days are for finding the right weight, and
  counting from them would flatter). Without a weight, reps count the same way against the
  body's own. Holds and cardio have no such estimate and are left out; the Progress screen
  has them.
* **When**: `due`. The workout can come from anywhere (live, logged, a watch), so Today asks.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app import clock, entitlements, features, i18n_content
from app.coach import adaptation, forecast, plan_fix, red_flags, session_length
from app.coach.athlete_state import session_day
from app.coach.extractors import E1RMExtractor, ExtractedSet
from app.models import Plan, SessionStatus, TraitStatus, UserModel

if TYPE_CHECKING:
    from app.config import Settings
    from app.data.exercise_db import ExerciseCatalog
    from app.data.repository import Repository

SWITCH = "progress_moment"
#: Days between two, and before the first.
EVERY_DAYS = 28
#: The workout that brings it: today's, or yesterday's (a watch synced in the morning).
FRESH_DAYS = 1
#: An exercise's first days, where its starting strength is read.
START_DAYS = 14
#: Days an exercise must have been done, and how long ago it must have started.
MIN_DAYS = 3
MIN_SPAN_DAYS = 21
#: Past this many reps a set says little about strength.
MAX_REPS_WEIGHTED = 12
MAX_REPS_BODY = 30
#: Parts of the body shown, the most improved first.
MAX_AREAS = 4

AREAS: dict[str, tuple[str, ...]] = {
    "legs": ("quadriceps", "hamstrings", "glutes", "calves", "adductors", "abductors", "hip flexors"),
    "back": ("lats", "middle back", "lower back", "traps"),
    "chest": ("chest",),
    "shoulders": ("shoulders",),
    "arms": ("biceps", "triceps", "forearms"),
    "core": ("abdominals", "obliques"),
}
_AREA_OF = {m: area for area, muscles in AREAS.items() for m in muscles}


def area_of(ex: Any) -> str | None:
    """The part of the body an exercise is for."""
    return next((_AREA_OF[m] for m in (ex.primary_muscles or []) if m in _AREA_OF), None) if ex else None


def _strength(s: ExtractedSet, *, weighted: bool) -> float:
    reps = s.reps or 0
    if weighted:
        return E1RMExtractor.estimate_1rm(reps, s.weight_kg) if s.weight_kg and 0 < reps <= MAX_REPS_WEIGHTED else 0.0
    return 1 + reps / 30 if 0 < reps <= MAX_REPS_BODY else 0.0


def strength_by_area(sets: list[ExtractedSet], catalog: ExerciseCatalog, as_of: date) -> list[dict[str, Any]]:
    """How much stronger each part of the body is, in percent: the average over its
    exercises, those that went down included. Only the parts that went up are listed."""
    from app.coach.planner import _catalog_by_name, _norm

    by_name = _catalog_by_name(catalog)
    by_exercise: dict[str, list[ExtractedSet]] = defaultdict(list)
    for s in sets:
        if s.exercise_name:
            by_exercise[_norm(s.exercise_name)].append(s)
    gains: dict[str, list[float]] = defaultdict(list)
    for name, done in by_exercise.items():
        ex = by_name.get(name)
        area = area_of(ex)
        # With an assisted exercise, less weight is the progress.
        if ex is None or area is None or "assisted" in ex.id:
            continue
        weighted = any(s.weight_kg for s in done)
        scores = [(s.day, v) for s in done if (v := _strength(s, weighted=weighted))]
        days = {d for d, _ in scores}
        if len(days) < MIN_DAYS or (max(days) - min(days)).days < MIN_SPAN_DAYS:
            continue
        start = [v for d, v in scores if d < min(days) + timedelta(days=START_DAYS)]
        now = [v for d, v in scores if d > as_of - timedelta(days=EVERY_DAYS)]
        if now:
            gains[area].append(100 * (max(now) / max(start) - 1))
    areas = [{"area": a, "percent": round(sum(g) / len(g))} for a, g in gains.items()]
    return sorted((a for a in areas if a["percent"] >= 1), key=lambda a: -a["percent"])[:MAX_AREAS]


def summary(sets: list[ExtractedSet], trained: set[date], plans: list[Plan], catalog: ExerciseCatalog,
            as_of: date) -> dict[str, Any] | None:
    """What the screen says, or None: too early, or nothing went up."""
    if not trained or (as_of - min(trained)).days < EVERY_DAYS:
        return None
    areas = strength_by_area(sets, catalog, as_of)
    if not areas:
        return None
    since = min(trained)
    minutes = sum(s.estimated_minutes for p in plans for s in p.all_sessions()
                  if s.status == SessionStatus.done and since <= session_day(s) <= as_of)
    return {"since": since.isoformat(), "hours": round(minutes / 60), "areas": areas}


def due(repo: Repository, user_id: str, progress: dict[str, Any], plans: list[Plan], as_of: date) -> bool:
    """Should it open by itself now? After a workout, at most every `EVERY_DAYS`, only with a
    new best since, and while there are workouts ahead to change (a finished plan has its
    own ending)."""
    if not progress["moment"] or not progress["records"] or not features.is_on(SWITCH, user_id, repo):
        return False
    if (as_of - date.fromisoformat(progress["last_trained"])).days > FRESH_DAYS:
        return False
    if not plans or not any(s.status == SessionStatus.planned and s.date >= as_of for s in plans[-1].all_sessions()):
        return False
    user = repo.get_user_model(user_id)
    shown = user.progress_moment_on
    return (shown is None or (as_of - shown).days >= EVERY_DAYS) and red_flags.plan_pause(user) is None


# ------------------------------------------------------------------------------ the review


@dataclass
class Review:
    result: adaptation.DiffResult
    adjusted: str = ""  # what was left out of it to pass the plan checks


def review(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan) -> Review:
    """What the logged workouts say to change in the ones ahead, checked, not saved."""
    from app.coach.profile import ProfileService

    profile = ProfileService(repo)
    hrv = profile.get_trait("hrv_readiness", user.user_id)
    diff = adaptation.propose_medium_loop(
        plan, catalog,
        hrv_readiness_z=(hrv.numeric_value() if hrv is not None and hrv.status == TraitStatus.active
                         and hrv.is_numeric() else None),
        forecast_status=forecast.statuses_for(plan, repo, catalog),
        window_minutes=session_length.window_minutes(user, profile.get_planning_inputs(user.user_id)),
    )
    return checked(plan, diff, catalog)


def checked(plan: Plan, diff: Any, catalog: ExerciseCatalog) -> Review:
    """The change as the plan checks allow it: refused as asked, the closest that passes."""
    result = adaptation.validate_and_apply(plan, diff, catalog, today=clock.today())
    if diff.ops and not result.applied and not result.conflict \
            and (fix := plan_fix.find(plan, diff, result, catalog, today=clock.today())):
        return Review(fix.result, fix.words)
    return Review(result)


def act(repo: Repository, catalog: ExerciseCatalog, settings: Settings, user_id: str
        ) -> tuple[Plan, list[dict[str, Any]]] | None:
    """The screen opened: it won't again for `EVERY_DAYS`, and the review is saved in the
    plan (part of a membership). Returns the plan and what changed, None when nothing did."""
    from app.coach import change_commit
    from app.coach.schemas import AdaptPreviewOut

    user = repo.get_user_model(user_id)
    user.progress_moment_on = clock.today()
    repo.save_user_model(user)
    plans = repo.list_plans(user_id)
    if not plans or not entitlements.has(repo, user_id, settings, entitlements.Entitlement.adapting):
        return None
    before = plans[-1]
    found = review(repo, catalog, user, before)
    diff = found.result.diff
    if not diff.ops or not found.result.applied:
        return None
    saved = change_commit.commit(repo, catalog, user_id, AdaptPreviewOut(
        plan_id=before.id, loop="medium", scope=diff.scope, rationale=diff.rationale,
        ops=[op.model_dump() for op in diff.ops], applicable=True, expected_version=before.version))
    after = repo.get_plan(before.id) if saved else None
    return (after, changes(before, after, catalog)) if after else None


def changes(before: Plan, after: Plan, catalog: ExerciseCatalog) -> list[dict[str, Any]]:
    """What changed in the workouts ahead, more sets first: the parts of the body, the
    exercises, and the first day it shows."""
    was = {p.id: p for s in before.all_sessions() for p in s.prescriptions}
    found: dict[bool, dict[str, Any]] = {}
    for s in sorted(after.all_sessions(), key=lambda s: s.date):
        for p in s.prescriptions:
            old = was.get(p.id)
            if old is None or old.sets == p.sets:
                continue
            c = found.setdefault(p.sets > old.sets, {"more": p.sets > old.sets, "since": s.date.isoformat(),
                                                     "areas": [], "exercises": []})
            name = i18n_content.exercise_name(p.exercise_id, p.display_name)
            area = area_of(catalog.get(p.exercise_id))
            if name not in c["exercises"]:
                c["exercises"].append(name)
            if area and area not in c["areas"]:
                c["areas"].append(area)
    return [found[k] for k in (True, False) if k in found]
