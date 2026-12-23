"""Pull → match → Actual (M2, Chunk 6).

Takes provider-neutral `ActivitySummary` objects (from any `IntegrationAdapter`) and folds
them into the Plan: a strength activity on a session's date marks that session `done` and,
where the provider recorded per-set detail, writes `Actual`s on the matching prescriptions.
This is what feeds the medium loop (DESIGN §9 pull → adaptation) without the core ever
touching Garmin-specific JSON.

Deterministic and provider-agnostic: it only reads the neutral types, so it works the same
for Garmin now and Strava/Whoop/Terra later.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date as date_
from typing import TYPE_CHECKING

from app.coach import walks
from app.coach.athlete_state import is_walking, session_day
from app.coach.session_log import DONE_NOTE, back_to_planned, manual_edits
from app.models import (
    ActivityKind,
    ActivitySummary,
    Actual,
    PerformedSet,
    Plan,
    Session,
    SessionStatus,
    utcnow,
)
from app.models.plan import is_timed

if TYPE_CHECKING:
    from app.container import Container

# How many days ± the activity date we search for a matching planned session when the
# exact-date match misses. This handles the common case of doing a Friday workout on
# Saturday (or skipping a session and doing it the next day).
_FUZZY_WINDOW_DAYS = 3
# A recording shorter than this share of the workout isn't that workout: the watch was
# started and stopped, or tried out.
_MIN_SHARE = 1 / 3
# The name Alpeak's own watch app gives its recordings.
_OWN_RECORDING = "alpeak"


@dataclass
class MatchReport:
    matched_sessions: int = 0
    actuals_written: int = 0
    unmatched_activities: int = 0
    rescheduled: int = 0  # activities matched via fuzzy date offset
    repaired: int = 0  # sessions an earlier re-pull wrongly marked done, put back to planned
    walks: int = 0  # walks the phone or watch recorded, ticked off on the plan


def _norm(name: str) -> str:
    return " ".join(name.lower().replace("_", " ").replace("-", " ").split())


def _match_prescription(session: Session, pset: PerformedSet):
    """Best-effort pair a performed set to a prescription by exercise display name; falls
    back to None (caller then can't attribute it to a specific exercise). A slot the
    athlete corrected ("row machine instead") still matches the planned exercise's name,
    which is what the watch was sent and recorded."""
    if not pset.exercise_name:
        return None
    name = _norm(pset.exercise_name)
    # The watch records the Garmin enum the push sent ("lying_straight_leg_raise" for
    # "Lying Leg Raise"): match it to the prescription's own mapping first.
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    for p in session.prescriptions:
        for ex_id in (p.exercise_id, p.planned_exercise_id):
            ex = catalog.get(ex_id) if ex_id else None
            if ex is not None and ex.garmin_exercise_name and _norm(ex.garmin_exercise_name) == name:
                return p
    # exact-ish containment either direction (Garmin names are terse, ours are descriptive;
    # Garmin's enum names use underscores: "barbell_back_squat" ~ "Barbell Back Squat")
    for p in session.prescriptions:
        for shown in (p.display_name, p.planned_display_name):
            dn = _norm(shown or "")
            if dn and (name in dn or dn in name):
                return p
    return None


def _find_session_by_date(plan: Plan, day) -> Session | None:
    """Find the first still-planned session on a given date."""
    for s in plan.all_sessions():
        if s.date == day and s.status == SessionStatus.planned:
            return s
    return None


def _find_session_fuzzy(plan: Plan, day, window: int = _FUZZY_WINDOW_DAYS) -> Session | None:
    """When no session exists on the exact date, search backward/forward within `window`
    days for a still-planned session. Checks the late case first (activity was done AFTER
    the planned date — far more common: Friday's session done Saturday), then the early case
    (activity was done before the planned date — pre-poned). Each session can only be matched
    once: once marked done, _find_session_by_date skips it."""
    # Late: the activity was done 1..N days after the planned date (e.g. Friday session
    # done Saturday). Look BACKWARD from the activity date.
    for offset in range(1, window + 1):
        candidate = day - __import__('datetime').timedelta(days=offset)
        s = _find_session_by_date(plan, candidate)
        if s is not None:
            return s
    # Early / pre-poned: the activity was done 1..N days before the planned date (e.g.
    # Monday's session done Sunday). Look FORWARD from the activity date.
    for offset in range(1, window + 1):
        candidate = day + __import__('datetime').timedelta(days=offset)
        s = _find_session_by_date(plan, candidate)
        if s is not None:
            return s
    return None


def _long_enough(act: ActivitySummary, session: Session) -> bool:
    """Whether the recording lasted long enough to be this workout (unknown length: yes)."""
    return act.duration_seconds is None or (
        act.duration_seconds >= session.estimated_minutes * 60 * _MIN_SHARE)


def _own_recording(act: ActivitySummary) -> bool:
    """Recorded by Alpeak's own watch app. Alpeak knows which workout that was and logs it
    itself, so another day's workout is never guessed from it."""
    return (act.name or "").strip().lower() == _OWN_RECORDING


def _write_actuals(session: Session, act: ActivitySummary) -> int:
    written = 0
    for pset in act.exercise_sets:
        presc = _match_prescription(session, pset)
        if presc is None:
            continue
        presc.actuals.append(
            Actual(
                sets=1,
                reps=pset.reps,
                weight_kg=pset.weight_kg,
                rest_seconds=pset.rest_seconds,
                duration_seconds=pset.duration_seconds if is_timed(presc) else None,
                performed_at=act.start,
                source="garmin",
            )
        )
        written += 1
    return written


def _undo_duplicate_matches(plan: Plan, activities: list[ActivitySummary]) -> int:
    """Repair plans hit by the old re-pull bug: before sessions recorded their activity id,
    every pull folded each activity again, and once its own session was done the fuzzy
    search marked the next open session within 3 days done too (Thursday's workout also
    "did" Saturday's session). When a day has more done sessions than the pull has strength
    activities on it, the surplus fuzzy matches go back to planned: the "(done …)" note and
    their Garmin actuals are removed, manual logs are never touched."""
    per_day = Counter(a.day for a in activities if a.kind == ActivityKind.strength)
    undone = 0
    for day, n_activities in per_day.items():
        done = [s for s in plan.all_sessions()
                if s.status == SessionStatus.done and session_day(s) == day]
        surplus = len(done) - n_activities
        if surplus <= 0:
            continue
        dupes = [s for s in done
                 if s.activity_id is None and s.date != day and DONE_NOTE.search(s.focus or "")]
        dupes.sort(key=lambda s: abs((s.date - day).days), reverse=True)
        for s in dupes[:surplus]:
            back_to_planned(s)
            undone += 1
    return undone


def _undo_wrong_guesses(plan: Plan, activities: list[ActivitySummary]) -> int:
    """Another day's workout marked done from a recording that can't be it (too short, or
    Alpeak's own) goes back to planned, unless the athlete logged something on it."""
    by_id = {a.external_id: a for a in activities}
    undone = 0
    for s in plan.all_sessions():
        act = by_id.get(s.activity_id or "")
        if (act is None or s.status != SessionStatus.done or not DONE_NOTE.search(s.focus or "")
                or manual_edits(s) or (_long_enough(act, s) and not _own_recording(act))):
            continue
        back_to_planned(s)
        undone += 1
    return undone


def _unclaimed_done_on(plan: Plan, day: date_) -> Session | None:
    """A session done on this day, or planned for it and done, that no activity has claimed:
    the athlete logged this workout by hand (maybe days early), or it was matched before sessions kept their activity id. The
    session planned on that day wins over a fuzzy match noted for it."""
    found = [s for s in plan.all_sessions()
             if s.status == SessionStatus.done and s.activity_id is None
             and day in (session_day(s), s.date)]
    found.sort(key=lambda s: (s.date != day, s.date))
    return found[0] if found else None


def _hand_over(plan: Plan, activities: list[ActivitySummary], same_as: dict[str, str]) -> int:
    """A session a phone health store's copy of a workout marked done goes to the same
    workout's richer record (Garmin, with its sets) once that arrives: it takes over the
    claim, so it isn't folded into another session as a second workout."""
    by_id = {a.external_id: a for a in activities}
    handed = 0
    for s in [*plan.all_sessions(), *plan.walk_sessions()]:
        winner = by_id.get(same_as.get(s.activity_id or "", ""))
        if winner is None:
            continue
        s.activity_id = winner.external_id
        if not any(p.actuals for p in s.prescriptions):
            _write_actuals(s, winner)
        handed += 1
    return handed


def apply_activities(
    plan: Plan, activities: list[ActivitySummary], same_as: dict[str, str] | None = None,
) -> MatchReport:
    """Fold strength activities into the plan by date. Mutates + version-bumps the plan when
    anything changed. Returns a report so the endpoint can tell you what landed.

    Every pull re-sends the whole window, so an activity is folded once: the session it
    marks done records its id, and a workout already done that day (logged by hand, or
    matched before ids were kept) claims the activity instead of letting the fuzzy search
    mark another session done. Only an activity with nothing on its day falls through to the
    fuzzy window (a Friday workout done on Saturday); the session's focus then records the
    real date so the adaptation loop has signal. A recording too short to be the workout
    counts as none, and one from Alpeak's own watch app only as its own day's.

    Pass activities through `dedupe.unique_activities` first (with its `same_as`): the
    phone health stores repeat other providers' workouts.
    """
    report = MatchReport()

    report.repaired = _undo_duplicate_matches(plan, activities) + _undo_wrong_guesses(plan, activities)
    changed = report.repaired > 0
    if same_as and _hand_over(plan, activities, same_as):
        changed = True
    report.walks = walks.fold(plan, activities)
    changed = changed or report.walks > 0
    claimed = {s.activity_id for s in plan.all_sessions() if s.activity_id}
    refused = {i for s in plan.all_sessions() for i in s.not_activity_ids}
    claimed |= refused | {(same_as or {}).get(i, i) for i in refused}
    for act in activities:
        if act.kind != ActivityKind.strength or act.external_id in claimed:
            continue

        already = _unclaimed_done_on(plan, act.day)
        if already is not None and _long_enough(act, already):
            already.activity_id = act.external_id
            claimed.add(act.external_id)
            if not any(p.actuals for p in already.prescriptions):
                report.actuals_written += _write_actuals(already, act)
            changed = True
            continue

        session = _find_session_by_date(plan, act.day)
        if session is None and not _own_recording(act):
            # Fuzzy match: look forward/backward for a still-planned session.
            session = _find_session_fuzzy(plan, act.day)
        if session is None or not _long_enough(act, session):
            report.unmatched_activities += 1
            continue
        if session.date != act.day:
            report.rescheduled += 1
            session.focus = f"{session.focus or ''} (done {act.day})"

        report.actuals_written += _write_actuals(session, act)
        session.status = SessionStatus.done
        session.activity_id = act.external_id
        claimed.add(act.external_id)
        report.matched_sessions += 1
        changed = True

    if changed:
        plan.version += 1
        plan.updated_at = utcnow()
    return report


def fold_arrived(c: Container, user_id: str, activities: list[ActivitySummary]) -> int:
    """Workouts a provider just sent (Garmin pushes them) folded into the athlete's plans
    straight away, so a strength workout done on the watch counts as that day's plan
    workout now, not at the next sync, and a run or a match eases the next workout for
    the muscles it worked (`sport_ease`). Skipped for a connection whose "Sync
    automatically" switch is off. Only the plans change (no profile or coach
    review: the next sync does those). Returns how many plan workouts were marked done."""
    from app.coach import plan_service, sport_ease
    from app.data.dedupe import unique_activities
    from app.data.repository import PlanVersionConflict
    from app.integrations.registry import integrations_of

    # A connection switched off "Sync automatically" changes nothing until the athlete taps
    # Sync (which folds what is stored by then).
    reg = integrations_of(c)
    activities = [a for a in activities if reg.auto_sync(user_id, a.provider)]
    if not activities:
        return 0
    unique, same_as = unique_activities(activities, c.repo, user_id)
    matched = 0
    plans = c.repo.list_plans(user_id) if any(
        a.kind == ActivityKind.strength or is_walking(a.sport, a.name) for a in unique) else []
    for plan in plans:
        report = MatchReport()

        def _fold(p: Plan, _report: MatchReport = report) -> None:
            r = apply_activities(p, unique, same_as)
            _report.matched_sessions = r.matched_sessions

        try:
            plan_service.update_plan(c.repo, plan.id, _fold)
        except PlanVersionConflict:
            continue  # the next sync folds it
        matched += report.matched_sessions
    # A run or a match eases the next workout for the muscles it worked.
    sport_ease.ease_after(c, user_id, unique)
    return matched
