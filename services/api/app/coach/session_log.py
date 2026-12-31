"""Session logging service (M2, Chunk 2).

The Plan is the single source of truth (DESIGN §5), and it already carries
`Session.status` and `Prescription.actuals`. Logging is therefore a *mutation of the plan
document*, not a separate store: load the plan, apply the change to the nested
session/prescription, bump `version` + `updated_at`, and persist. This keeps one coherent,
versioned artifact that the calendar, Garmin sync, and (next) the adaptation loop all read
from.

The functions here are pure plan→plan transforms (plus a repo save) so they're easy to
test and reuse from the router.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime

from app import clock
from app.models import (
    Actual,
    Exercise,
    IntensityType,
    Plan,
    Prescription,
    ProgressionRule,
    Session,
    SessionStatus,
    utcnow,
)

#: What a sync adds to the focus of a workout done on another day ("Upper body (done 2026-11-26)").
DONE_NOTE = re.compile(r"\s*\(done \d{4}-\d{2}-\d{2}\)")


class LogError(ValueError):
    """Raised when a log request references a session/prescription not in the plan, or
    carries incoherent values. The router maps this to a 404/422."""


def find_session(plan: Plan, session_id: str) -> Session | None:
    """A workout or a mobility session (logged and marked done the same way)."""
    return plan.find_session(session_id)


def bump(plan: Plan) -> None:
    plan.version += 1
    plan.updated_at = utcnow()


def performed_at_for(session: Session) -> datetime:
    """When a logged set happened: a session logged after the fact happened on its own
    day, not when it was typed in, so date the evidence to the session (midday UTC) and
    recency, weekday patterns and load timelines stay true (§5, §6). Today's or a future
    session is stamped now."""
    now = utcnow()
    if session.date >= now.date():
        return now
    return datetime(session.date.year, session.date.month, session.date.day, 12, 0, tzinfo=UTC)


def name_done(presc: Prescription, done: Exercise) -> bool:
    """The athlete did `done` in this slot: the slot takes its name (the plan, the history,
    the profile and the next weights then follow what was really done) and remembers the
    planned exercise (`planned_exercise_id`), so Garmin sets recorded under the planned
    name still match it and deleting the log puts it back. Naming the planned exercise
    again undoes it. True when the slot changed."""
    if done.id == presc.exercise_id:
        return False
    if presc.planned_exercise_id == done.id:
        presc.planned_exercise_id = presc.planned_display_name = None
    elif presc.planned_exercise_id is None and not presc.added_in_log:
        presc.planned_exercise_id = presc.exercise_id
        presc.planned_display_name = presc.display_name
    presc.exercise_id = done.id
    presc.display_name = done.name
    # A weight the coach set for the planned exercise is not one for this one.
    presc.start_kg = presc.start_from = presc.first_guess_kg = None
    presc.easier = presc.harder = None
    return True


def log_session(
    plan: Plan,
    session_id: str,
    entries: dict[str, Actual],
    *,
    mark_done: bool = True,
    warm_up: str | None = None,
    done_instead: dict[str, Exercise] | None = None,
    added: dict[str, Exercise] | None = None,
) -> Session:
    """Attach performed `Actual`s to prescriptions in a session.

    `entries` maps prescription_id → Actual. Each referenced prescription must exist in the
    session. Logging a session marks it `done` by default (the common case: you log it when
    you've finished it). An exercise logged again with its sets is a correction: it replaces
    what was logged by hand before, on the day that says. A watch's records stay.

    `done_instead` maps prescription_id → the exercise really done in that slot, when it
    wasn't the planned one (the log screen's "did another exercise"): see `name_done`.

    `added` maps the app's own key of an exercise done on top of the plan (the live
    workout's "Add an exercise" once the workout is done) → that exercise: it joins the
    session (`add_on_top`) with its entry as its numbers; `entries` is re-keyed to the new
    slot's id, so what reads it next (the profile) finds the slot.
    """
    session = find_session(plan, session_id)
    if session is None:
        raise LogError(f"session {session_id!r} not in plan {plan.id!r}")

    by_id = {p.id: p for p in session.prescriptions}
    for key, ex in (added or {}).items():
        actual = entries.pop(key, None)
        presc = add_on_top(session, ex, [actual] if actual else [])
        by_id[presc.id] = presc
        if actual is not None:
            entries[presc.id] = actual
    unknown = (set(entries) | set(done_instead or {})) - set(by_id)
    if unknown:
        raise LogError(f"prescriptions not in session: {sorted(unknown)}")
    for presc_id, done in (done_instead or {}).items():
        name_done(by_id[presc_id], done)

    when = performed_at_for(session)
    for presc_id, actual in entries.items():
        presc = by_id[presc_id]
        before = [a for a in presc.actuals if a.source != "garmin"]
        if actual.performed_at is None:
            actual.performed_at = before[0].performed_at or when if before else when
        if actual.sets is not None:
            presc.actuals = [a for a in presc.actuals if a.source == "garmin"]
        presc.actuals.append(actual)

    if warm_up is not None:
        session.warm_up_done = warm_up == "done"
    if mark_done:
        session.status = SessionStatus.done
    bump(plan)
    return session


def back_to_planned(session: Session) -> None:
    """A workout a sync marked done is still to do: everything the sync wrote on it goes,
    what was logged by hand stays."""
    session.focus = DONE_NOTE.sub("", session.focus or "").strip() or "full_body"
    for p in session.prescriptions:
        p.actuals = [a for a in p.actuals if a.source != "garmin"]
    session.activity_id = None
    session.status = SessionStatus.planned


def set_session_status(plan: Plan, session_id: str, status: SessionStatus) -> Session:
    """Mark a session planned / synced / done / skipped without logging numbers
    (e.g. "I skipped leg day", or reopening a session logged by mistake). A workout a sync
    wrongly marked done goes back to planned for good: that activity never counts again."""
    session = find_session(plan, session_id)
    if session is None:
        raise LogError(f"session {session_id!r} not in plan {plan.id!r}")
    if session.status == SessionStatus.done and status == SessionStatus.planned:
        if session.activity_id:
            session.not_activity_ids.append(session.activity_id)
        back_to_planned(session)
    session.status = status
    bump(plan)
    return session


def find_session_on_date(plan: Plan, target_date, exclude_id: str | None = None) -> Session | None:
    """Return the first session on a given date, optionally excluding a specific session id.
    Used for conflict detection during rescheduling."""
    for s in plan.all_sessions():
        if s.date == target_date and (exclude_id is None or s.id != exclude_id):
            return s
    return None


def reschedule_session(plan: Plan, session_id: str, new_date) -> Session:
    """Change a session's date. Updates the plan version."""
    session = find_session(plan, session_id)
    if session is None:
        raise LogError(f"session {session_id!r} not in plan {plan.id!r}")
    session.date = new_date
    bump(plan)
    return session


def manual_actuals(session: Session) -> int:
    """How many performed records on `session` were entered by hand (the app's log sheet
    or the coach's log tools), as opposed to pulled from Garmin."""
    return sum(1 for p in session.prescriptions for a in p.actuals if a.source != "garmin")


def corrected(p: Prescription) -> bool:
    """True when the athlete corrected this slot's log (another exercise, their own
    numbers over Garmin's, or an exercise added when logging)."""
    return bool(p.planned_exercise_id or p.replaced_actuals or p.added_in_log)


def manual_edits(session: Session) -> int:
    """Manual records plus log corrections on `session`: what deleting the log undoes."""
    return manual_actuals(session) + sum(1 for p in session.prescriptions if corrected(p))


def add_on_top(session: Session, ex: Exercise, actuals: list[Actual]) -> Prescription:
    """An exercise done on top of the plan joins the session (`added_in_log`), shaped by
    what was done: its sets, its reps or seconds. Deleting the log takes it out again."""
    first = actuals[0] if actuals else None
    presc = Prescription(
        exercise_id=ex.id, display_name=ex.name,
        sets=max(1, sum(a.sets or 1 for a in actuals)) if actuals else 3,
        rep_low=first.reps if first else None, rep_high=first.reps if first else None,
        work_seconds=first.duration_seconds if first else None,
        intensity_type=IntensityType.none, progression=ProgressionRule.none,
        per_side=ex.unilateral, added_in_log=True,
    )
    session.prescriptions.append(presc)
    return presc


def correct_logged_exercise(
    plan: Plan,
    session_id: str,
    prescription_id: str | None,
    *,
    done_instead: Exercise | None = None,
    actuals: list[Actual] | None = None,
    not_done: bool = False,
    today=None,
) -> Prescription:
    """Correct what was done in one slot of a session already trained (DESIGN.md §7).

    * `done_instead`: the athlete did this exercise in the slot instead of the planned one.
      The slot takes its name (the plan, the history and the profile then say what was
      really done) and remembers the planned one (`planned_exercise_id`), so Garmin sets
      recorded under the planned name still match it. Naming the planned exercise again
      undoes the swap.
    * `actuals`: the athlete's own numbers for the slot. They replace what is there (a
      Garmin pull's per-set records are moved to `replaced_actuals`, earlier manual
      records are dropped): manual wins (§2.6), and nothing is counted twice.
    * `not_done`: the athlete didn't do this exercise; its records go (Garmin's are kept
      aside the same way).
    * No `prescription_id` with `done_instead`: an exercise done on top of the plan, added
      to the session (`added_in_log`), with `actuals` as its numbers.

    The session is marked done. Only today's or a past session can be corrected. Raises
    LogError on an unknown session/slot, a future session, or nothing to change."""

    session = find_session(plan, session_id)
    if session is None:
        raise LogError(f"session {session_id!r} not in plan {plan.id!r}")
    if session.date > (today or clock.today()) and session.status != SessionStatus.done:
        raise LogError("that session is still ahead: change it with propose_plan_change")
    if done_instead is None and not actuals and not not_done:
        raise LogError("nothing to correct: give done_instead, numbers, or not_done")

    if prescription_id is None:
        if done_instead is None:
            raise LogError("give the prescription_id of the exercise to correct")
        presc = add_on_top(session, done_instead, actuals or [])
    else:
        presc = next((p for p in session.prescriptions if p.id == prescription_id), None)
        if presc is None:
            raise LogError(f"prescription {prescription_id!r} not in session {session_id!r}")
        if done_instead is not None:
            name_done(presc, done_instead)

    if actuals or not_done:
        presc.replaced_actuals.extend(a for a in presc.actuals if a.source == "garmin")
        presc.actuals = []
        for actual in actuals or []:
            actual.source = "manual"
            if actual.performed_at is None:
                actual.performed_at = performed_at_for(session)
            presc.actuals.append(actual)

    session.status = SessionStatus.done
    bump(plan)
    return presc


def delete_manual_log(plan: Plan, session_id: str) -> Session | None:
    """Undo a manual log (DESIGN.md §7, §8).

    * A workout logged after the fact (`ad_hoc` and done, every record manual) exists only
      because it was logged, so the session itself leaves the plan (and an emptied lead-in
      week with it). Returns None.
    * Otherwise the session stays: its manual records go, Garmin-pulled ones are kept, and
      a session left with no records goes back to `planned`. Returns the session.

    Raises LogError when the session isn't there or has nothing logged by hand."""
    from app.coach import ad_hoc

    session = find_session(plan, session_id)
    if session is None:
        raise LogError(f"session {session_id!r} not in plan {plan.id!r}")
    if manual_edits(session) == 0:
        raise LogError("this session has no manually logged sets to delete")

    only_manual = all(a.source != "garmin" for p in session.prescriptions for a in p.actuals)
    if (session.ad_hoc and session.status == SessionStatus.done and only_manual
            and not any(p.replaced_actuals for p in session.prescriptions)):
        ad_hoc.remove_session(plan, session_id)
        bump(plan)
        return None

    # Corrections are undone too: exercises added when logging go, a swapped slot names
    # the planned exercise again, and Garmin records a correction replaced come back.
    session.prescriptions = [p for p in session.prescriptions if not p.added_in_log]
    for p in session.prescriptions:
        if p.planned_exercise_id:
            p.exercise_id = p.planned_exercise_id
            p.display_name = p.planned_display_name or p.display_name
            p.planned_exercise_id = p.planned_display_name = None
        p.actuals = [a for a in p.actuals if a.source == "garmin"] + p.replaced_actuals
        p.replaced_actuals = []
    if not any(p.actuals for p in session.prescriptions):
        session.status = SessionStatus.planned
    bump(plan)
    return session


def record_evidence(repo, user_id: str, session: Session, entries: dict[str, Actual],
                    local_start: datetime | None = None) -> None:
    """The sets just logged as profile evidence, in place of what an earlier log of the same
    exercises had left (as `log_session` does in the plan)."""
    from app.data.observation import session_log_to_observations

    for presc_id, actual in entries.items():
        if actual.sets is not None:
            repo.delete_observations(user_id, "manual", f"manual:{session.id}:{presc_id}:")
    repo.add_observations(session_log_to_observations(user_id, session, entries, local_start))


def forget_session_evidence(repo, user_id: str, session_id: str) -> int:
    """Take a deleted log out of the profile: drop the session's manual set observations
    (`manual:<session_id>:…`, see `session_log_to_observations`) and `forget_evidence`.
    Returns observations removed."""
    return forget_evidence(repo, user_id, lambda: repo.delete_observations(
        user_id, "manual", f"manual:{session_id}:"))


def forget_evidence(repo, user_id: str, remove: Callable[[], int]) -> int:
    """`remove` takes observations out of what the coach reads and says how many; the
    profile is then rebuilt so traits are recomputed from what is left. A data-inferred
    trait that only they produced (its key is extracted before and not after) is removed,
    since the rebuild alone only adds and updates. Declared traits and the user's
    rejected/superseded dispositions are never touched. Returns observations removed."""
    from app.coach.extractors import ExtractionContext, ProfileExtractor
    from app.coach.profile import ProfileService
    from app.data.dedupe import effective_observations
    from app.data.observation import ObservationQuery
    from app.models import TraitSource, TraitStatus

    now = utcnow()

    def extracted_keys() -> set[str] | None:
        obs = effective_observations(repo, ObservationQuery(user_id=user_id))
        ctx = ExtractionContext(user_id=user_id, observations=obs, as_of=now)
        out = ProfileExtractor.extract(ctx, planned_dates=None)
        # An extractor that crashed emits nothing, which would read as "orphaned".
        return None if out.failed else {t.key for t in out.traits}

    before = extracted_keys()
    removed = remove()
    if removed == 0:
        return 0
    after = extracted_keys()
    orphaned = before - after if before is not None and after is not None else set()
    for trait in repo.list_traits(user_id):
        if (
            trait.key in orphaned
            and trait.source != TraitSource.declared
            and trait.status not in (TraitStatus.rejected, TraitStatus.superseded)
        ):
            repo.delete_trait(user_id, trait.key)
    ProfileService(repo).build_profile(user_id)
    return removed
