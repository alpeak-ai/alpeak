"""Life stretches: being sick, and a busy stretch that keeps what they've built.

Two things life does to training that the day-by-day tools don't cover:

* **Sick** (`Plan.sick_since`): "I'm sick" on Today or the Plan. While it lasts nothing is
  moved or asked: a missed workout isn't moved, no check-in, no email about time away.
  "I'm feeling better" ends it: the workouts left on the sick days become skipped, and the
  next few workouts ease them back in (ramp.after_sick.v1), saved with Undo. A workout
  logged as done on a sick day or after it ends it too: they're back.
* **Keep what you've built** (`Plan.keep`): busy weeks ahead. Each week keeps a couple of
  short workouts with the main exercises at their usual weights; the others become rest
  days (skipped ahead, they can come back). Strength and fitness hold on about one workout
  a week as long as the effort stays up (maintenance.keep_built.v1). New weeks and the
  next plan follow it until "Back to full training", which puts every workout ahead back
  as it was.

Behind the feature switch `life_stretches`; off, nothing here runs and nothing is shown.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

from app import features, i18n, rulebook
from app.coach import pending_proposal, plan_service
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import IntensityType, KeepStretch, Plan, SessionStatus, UserModel, new_id
from app.models.plan import Prescription, Session

logger = logging.getLogger(__name__)

FEATURE = "life_stretches"
SICK_RULE = "ramp.after_sick.v1"
KEEP_RULE = "maintenance.keep_built.v1"

#: Exercises that aren't the main work: cardio, mobility, balance.
_FINISHERS = frozenset({"cardio", "mobility", "balance"})
#: The rules that make a cardio piece hard intervals (app/coach/hard_efforts.py).
_INTERVALS = frozenset({"cardio.hard_efforts.v1", "cardio.intervals_fat_loss.v1"})
_OPEN = (SessionStatus.planned, SessionStatus.synced)


@dataclass
class Changed:
    """What a life stretch did: the plan after it, one line saying so, and the plan
    version Undo goes back from (None: no Undo, the stretch's own button undoes it)."""

    plan: Plan
    note: str
    undo_version: int | None = None


def on(repo: Repository, user_id: str) -> bool:
    return features.is_on(FEATURE, user_id, repo)


def _open(s: Session) -> bool:
    return s.status in _OPEN and not s.ad_hoc and not any(p.actuals for p in s.prescriptions)


# ------------------------------------------------------------------ sick

def sick(plan: Plan | None) -> bool:
    """Sick now: said so, and no workout done since (doing one means they're back)."""
    if plan is None or plan.sick_since is None:
        return False
    since = plan.sick_since
    return not any(s.status == SessionStatus.done and s.date >= since
                   for s in plan.all_sessions())


def start_sick(repo: Repository, plan: Plan, today: date) -> Plan:
    """They're sick from today (an earlier start is kept)."""

    def _put(p: Plan) -> None:
        if not sick(p):
            p.sick_since = today
            p.version += 1

    return plan_service.update_plan(repo, plan.id, _put)


def ramp_length(days_sick: int) -> int:
    """How many workouts ease them back in after `days_sick` days."""
    then = rulebook.get().rule(SICK_RULE).then
    if days_sick >= int(then["long_from_days"]):
        return int(then["workouts_long"])
    if days_sick >= int(then["mid_from_days"]):
        return int(then["workouts_mid"])
    return int(then["workouts_short"])


def _is_lift(p: Prescription, catalog: ExerciseCatalog) -> bool:
    ex = catalog.get(p.exercise_id)
    return ex is None or ex.category not in _FINISHERS


def _intervals(p: Prescription) -> bool:
    return any(w.rule in _INTERVALS for w in p.why)


def ease(s: Session, catalog: ExerciseCatalog, rule: rulebook.Rule, *, first: bool,
         version: int) -> None:
    """Make a workout easier by `rule` (ramp.after_sick.v1, ramp.after_gap.v1)."""
    minus, extra, floor = (int(rule.then["main_sets_minus"]), float(rule.then["extra_rir"]),
                           int(rule.then["min_sets"]))
    dropped = False
    if first and any(_intervals(p) for p in s.prescriptions) \
            and not all(_intervals(p) for p in s.prescriptions):
        s.prescriptions = [p for p in s.prescriptions if not _intervals(p)]
        dropped = True
    fewer = False
    for p in s.prescriptions:
        if not _is_lift(p, catalog):
            continue
        if p.sets > floor:
            p.sets = max(floor, p.sets - minus)
            fewer = True
        if p.intensity_type == IntensityType.rir and p.intensity_value is not None:
            p.intensity_value += extra
    # The line says what changed, no more: a set fewer only where one came off.
    variant = ("first" if first else "next") + ("_sets" if fewer else "") \
        + ("_intervals" if dropped else "")
    s.why = [w for w in s.why if w.rule != rule.id]
    s.why.append(rule.trace(variant, kind="load", version=version))


def better(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
           today: date) -> Changed:
    """They're better: the workouts left on the sick days are skipped, and the next few
    ease them back in, saved with Undo."""
    since = plan.sick_since or today
    days = max(1, (today - since).days)
    n = ramp_length(days)
    eased: list[str] = []

    def _put(p: Plan) -> None:
        eased.clear()
        if p.sick_since is None:
            return
        p.version += 1
        for s in p.all_sessions():
            if since <= s.date < today and _open(s):
                s.status = SessionStatus.skipped
        ahead = sorted((s for s in p.all_sessions() if s.date >= today and _open(s)
                        and s.prescriptions), key=lambda s: s.date)[:n]
        for i, s in enumerate(ahead):
            ease(s, catalog, rulebook.get().rule(SICK_RULE), first=i == 0, version=p.version)
            eased.append(s.id)
        p.sick_since = None

    before = plan
    after = plan_service.update_plan(repo, plan.id, _put)
    with i18n.use(user.locale):
        if eased:
            note = i18n.ngettext(
                "Welcome back! Your next workout is lighter to ease you back in.",
                "Welcome back! Your next {n} workouts are lighter to ease you back in.",
                len(eased))
        else:
            note = i18n._("Welcome back!")
    undo = None
    if eased:
        pending_proposal.applied(user, plan.id, [note], before=before, after_version=after.version)
        repo.save_user_model(user)
        undo = after.version
    logger.info("back from sick after %d days: %d workouts eased", days, len(eased))
    return Changed(plan=after, note=note, undo_version=undo)


# ------------------------------------------------------------------ keep what you've built

def per_week(user: UserModel) -> int:
    """Workouts a week a busy stretch keeps."""
    then = rulebook.get().rule(KEEP_RULE).then
    days = user.days_per_week or 3
    n = int(then["per_week_two_days"]) if days <= 2 else int(then["per_week"])
    if user.age is not None and user.age >= int(then["older_from"]):
        n = max(n, 2)
    return max(1, min(n, days))


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _pattern(p: Prescription, catalog: ExerciseCatalog) -> str | None:
    ex = catalog.get(p.exercise_id)
    if ex is None or ex.category in _FINISHERS or ex.mechanic != "compound":
        return None
    return ex.movement_pattern.value if ex.movement_pattern else ex.id


def _main(s: Session, catalog: ExerciseCatalog) -> list[Prescription]:
    return [p for p in s.prescriptions if _pattern(p, catalog) is not None]


def _patterns(s: Session, catalog: ExerciseCatalog) -> set[str]:
    return {pt for p in s.prescriptions if (pt := _pattern(p, catalog)) is not None}


def _pick(cands: list[Session], n: int, keep_dates: list[date],
          catalog: ExerciseCatalog) -> list[Session]:
    """The `n` workouts that cover the most movements between them, spread out."""
    chosen: list[Session] = []
    covered: set[str] = set()
    dates = list(keep_dates)
    left = list(cands)
    while left and len(chosen) < n:
        best = max(left, key=lambda s, covered=frozenset(covered), dates=tuple(dates): (
            len(_patterns(s, catalog) - covered),
            min((abs((s.date - d).days) for d in dates), default=7),
            -s.date.toordinal()))
        chosen.append(best)
        covered |= _patterns(best, catalog)
        dates.append(best.date)
        left.remove(best)
    return sorted(chosen, key=lambda s: s.date)


def main_only(s: Session, catalog: ExerciseCatalog, keep_sets: int | None = None
              ) -> list[Prescription]:
    """A workout's main exercises, `keep_sets` each at most, and its cardio piece."""
    main = [p.model_copy(update={"sets": min(p.sets, keep_sets or p.sets)}, deep=True)
            for p in _main(s, catalog)]
    if not main:
        # Nothing heavy to keep (a cardio or mobility workout): it stays as it is.
        return [p.model_copy(deep=True) for p in s.prescriptions]
    cardio = next((p for p in s.prescriptions
                   if (ex := catalog.get(p.exercise_id)) is not None and ex.category == "cardio"),
                  None)
    if cardio is not None:
        main.append(cardio.model_copy(deep=True))
    # A pair whose partner was left out is done on its own.
    groups = [p.superset_group for p in main if p.superset_group]
    for p in main:
        if p.superset_group and groups.count(p.superset_group) < 2:
            p.superset_group = None
    return main


def _keep_weeks(p: Plan, catalog: ExerciseCatalog, today: date) -> int:
    """Apply the busy stretch to every workout ahead it hasn't seen yet. Returns how many
    workouts it changed."""
    keep = p.keep
    if keep is None:
        return 0
    then = rulebook.get().rule(KEEP_RULE).then
    keep_sets, cap = int(then["keep_sets"]), int(then["max_exercises"])
    rule = rulebook.get().rule(KEEP_RULE)
    seen = set(keep.kept) | set(keep.dropped)
    sessions = p.all_sessions()
    fresh = [s for s in sessions if s.date >= today and _open(s) and s.id not in seen
             and s.prescriptions]
    changed = 0
    for monday in sorted({_monday(s.date) for s in fresh}):
        week = [s for s in sessions if _monday(s.date) == monday and not s.ad_hoc]
        done = [s for s in week if s.status == SessionStatus.done]
        kept = [s for s in week if s.id in keep.kept]
        cands = [s for s in fresh if _monday(s.date) == monday]
        slots = max(0, keep.per_week - len(done) - len(kept))
        chosen = _pick(cands, slots, [s.date for s in done + kept], catalog)
        dropped = [s for s in cands if s not in chosen]
        new = {s.id: main_only(s, catalog, keep_sets) for s in chosen}
        # A movement only the dropped workouts had joins a kept one, so the week still
        # trains every main movement.
        have = {pt for s in chosen for p in new[s.id] if (pt := _pattern(p, catalog))}
        have |= {pt for s in kept for p in s.prescriptions if (pt := _pattern(p, catalog))}
        for d in dropped:
            for extra in _main(d, catalog):
                pt = _pattern(extra, catalog)
                if pt in have or not chosen:
                    continue
                target = min(chosen, key=lambda s: len(new[s.id]))
                if len(new[target.id]) >= cap:
                    continue
                # After the main exercises, before the cardio piece.
                at = sum(1 for q in new[target.id] if _pattern(q, catalog))
                new[target.id].insert(at, extra.model_copy(
                    update={"id": new_id(), "sets": min(extra.sets, keep_sets),
                            "superset_group": None, "actuals": []}, deep=True))
                have.add(pt)  # type: ignore[arg-type]
        from app.coach.days import stand_for

        for s in chosen:
            keep.kept.append(s.id)
            if s.base_prescriptions is None:  # its programme version, back with full training
                s.base_date = s.base_date or s.date
                s.base_prescriptions = [x.model_copy(deep=True) for x in s.prescriptions]
            s.prescriptions = stand_for(s.prescriptions, new[s.id])
            s.why = [w for w in s.why if w.rule != KEEP_RULE]
            s.why.append(rule.trace(kind="volume", sets=keep_sets))
            changed += 1
        for s in dropped:
            keep.dropped.append(s.id)
            s.status = SessionStatus.skipped
            changed += 1
    return changed


def keeping(plan: Plan | None) -> bool:
    return plan is not None and plan.keep is not None


def start_keep(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
               today: date) -> Changed:
    """Busy for a few weeks: keep what they've built until they go back to full training."""
    n = per_week(user)

    def _put(p: Plan) -> None:
        if p.keep is None:
            p.keep = KeepStretch(since=today, per_week=n)
        _keep_weeks(p, catalog, today)
        p.version += 1

    after = plan_service.update_plan(repo, plan.id, _put)
    with i18n.use(user.locale):
        note = i18n.ngettext(
            "One short workout a week from now on, with the main exercises at your usual "
            "weights. That keeps what you've built.",
            "{n} short workouts a week from now on, with the main exercises at your usual "
            "weights. That keeps what you've built.",
            n)
    pending_proposal.applied(user, plan.id, [note])
    repo.save_user_model(user)
    logger.info("keep what you've built started: %d a week", n)
    return Changed(plan=after, note=note)


def keep_up(repo: Repository, catalog: ExerciseCatalog, plan: Plan, today: date) -> Plan | None:
    """New workouts ahead (a new week, the next plan) follow the busy stretch. None when
    nothing changed."""
    if plan.keep is None:
        return None
    probe = plan.model_copy(deep=True)
    if not _keep_weeks(probe, catalog, today):
        return None

    def _put(p: Plan) -> None:
        if _keep_weeks(p, catalog, today):
            p.version += 1

    return plan_service.update_plan(repo, plan.id, _put)


def carry(repo: Repository, catalog: ExerciseCatalog, old: Plan, new: Plan, today: date) -> Plan:
    """The next plan starts in the same stretch the last one ended in."""
    if old.keep is None and not sick(old):
        return new

    def _put(p: Plan) -> None:
        if sick(old):
            p.sick_since = old.sick_since
        if old.keep is not None and p.keep is None:
            p.keep = KeepStretch(since=old.keep.since, per_week=old.keep.per_week)
            _keep_weeks(p, catalog, today)
        p.version += 1

    return plan_service.update_plan(repo, new.id, _put)


def end_keep(repo: Repository, user: UserModel, plan: Plan, today: date) -> Changed:
    """Back to full training: every workout ahead is back as it was."""

    def _put(p: Plan) -> None:
        keep = p.keep
        if keep is None:
            return
        for s in p.all_sessions():
            if s.date < today or s.status == SessionStatus.done:
                continue
            if s.id in keep.kept and _open(s) and s.base_prescriptions is not None:
                s.prescriptions = [x.model_copy(deep=True) for x in s.base_prescriptions]
                s.why = [w for w in s.why if w.rule != KEEP_RULE]
            elif s.id in keep.dropped and s.status == SessionStatus.skipped:
                s.status = SessionStatus.planned
        p.keep = None
        p.version += 1

    after = plan_service.update_plan(repo, plan.id, _put)
    with i18n.use(user.locale):
        note = i18n._("Back to full training: your workouts are back as they were.")
    pending_proposal.applied(user, plan.id, [note])
    repo.save_user_model(user)
    logger.info("keep what you've built ended")
    return Changed(plan=after, note=note)


# ------------------------------------------------------------------ what the coach reads

def summary_lines(plan: Plan) -> list[str]:
    """Lines for the coach's view of the plan (app/coach/memory/store.py)."""
    out = []
    if sick(plan) and plan.sick_since is not None:
        out.append(
            f"The athlete said they're sick since {plan.sick_since.strftime('%A')} "
            f"{plan.sick_since.isoformat()}: nothing is moved or asked until they tap "
            "\"I'm feeling better\" on Today (or log a workout). Don't push training; if "
            "they say they're better, tell them to tap it so their next workouts ease them "
            "back in.")
    if plan.keep is not None:
        out.append(
            f"Since {plan.keep.since.isoformat()} the athlete is keeping what they've built "
            f"through a busy stretch: {plan.keep.per_week} short workout(s) a week, the main "
            "exercises at their usual weights; the other workouts are rest days. It lasts "
            "until they tap \"Back to full training\" on the Plan screen.")
    return out
