"""Correcting a logged workout from chat, and exercise preferences (DESIGN.md §5, §7, §8).

"I did the row machine instead of the chest-supported row", "it was 4 sets of 10 at 30 kg",
"I skipped the curls", "I also did face pulls": the coach corrects what a session already
trained records, including one matched from a Garmin pull. The slot then names what was
really done (the plan, the 14-day history and the profile say so), the planned exercise is
remembered so the watch's sets still match it, Garmin's per-set records that the athlete's
numbers replace are kept aside, and the profile evidence is rewritten so nothing counts
twice (manual wins, §2.6). Deleting the log (DELETE /plans/{id}/sessions/{sid}/log) undoes
all of it.

"I like the row machine better, the chest-supported row feels unstable" is a declared
exercise preference: the liked exercise is picked first (planner, find_exercises), the
disliked one is kept out of automatic picks (planner, the novelty budget, the coach's
screen) until the athlete asks for it.
"""

from __future__ import annotations

import logging
from datetime import date

from app.coach import ad_hoc, athlete_state, session_edit, session_log
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import Repository
from app.models import Actual, Plan, ProfileTrait, Session, SessionStatus, TraitSource, TraitStatus
from app.models.structured_profile import LIKED_EXERCISES_KEY

logger = logging.getLogger("alpeak.log_correction")

AVOIDED_KEY = "avoided_exercises"


class CorrectionError(ValueError):
    """The correction names no session/exercise we can find; the message says what to ask."""


# ----------------------------------------------------------------------------- finding it
def trained_sessions_on(plan: Plan, day: date) -> list[Session]:
    """Sessions trained (or due) on `day`: done ones first, by their real training day."""
    hits = [s for s in plan.all_sessions()
            if (athlete_state.session_day(s) if s.status == SessionStatus.done else s.date) == day]
    hits.sort(key=lambda s: (s.status != SessionStatus.done, s.ad_hoc))
    return hits


def _done_list(plan: Plan, today: date, days: int = 7) -> str:
    recent = sorted(
        (s for s in plan.all_sessions() if s.status == SessionStatus.done
         and 0 <= (today - athlete_state.session_day(s)).days <= days),
        key=athlete_state.session_day, reverse=True,
    )
    if not recent:
        return "no session was logged in the last week"
    return "; ".join(
        f"{athlete_state.session_day(s):%a %d %b} = {s.id} "
        f"({', '.join(p.display_name for p in s.prescriptions[:6])})"
        for s in recent[:5]
    )


def find_session(plan: Plan, session_id: str, day_text: str, iso: str, today: date,
                 hints: list[str], catalog: ExerciseCatalog) -> Session:
    """The trained session the athlete means: a real id, else the day they said (default
    today), else (one session that day) it; several that day -> the one with the exercise."""
    if session_id:
        s = session_log.find_session(plan, session_id)
        if s is not None:
            return s
    try:
        day, _ = ad_hoc.resolve_op_day(day_text or ("" if iso else "today"), iso, today,
                                       past=True)
    except ad_hoc.AdHocError as exc:
        raise CorrectionError(str(exc)) from exc
    hits = trained_sessions_on(plan, day)
    if not hits:
        raise CorrectionError(
            f"no session on {day:%A %d %b}. Logged lately: {_done_list(plan, today)}")
    if len(hits) > 1:
        for s in hits:
            if session_edit.match_prescription(s.prescriptions, hints, catalog) is not None:
                return s
    return hits[0]


# ------------------------------------------------------------------------------ evidence
def refresh_evidence(repo: Repository, user_id: str, session: Session, presc_ids: list[str]
                     ) -> None:
    """Rewrite a corrected slot's profile evidence and rebuild the profile. Best-effort:
    the plan correction has landed already."""
    try:
        from app.coach.profile import ProfileService
        from app.data.observation import slot_observations

        day = athlete_state.session_day(session)
        by_id = {p.id: p for p in session.prescriptions}
        for pid in presc_ids:
            repo.delete_observations(user_id, "manual", f"manual:{session.id}:{pid}:")
            presc = by_id.get(pid)
            if presc is not None:
                repo.add_observations(slot_observations(user_id, session, presc, day))
        ProfileService(repo).build_profile(user_id)
    except Exception:
        logger.exception("profile update after a log correction failed")


# ---------------------------------------------------------------------------- preferences
def _names(catalog: ExerciseCatalog, names: list[str]) -> list[str]:
    """Catalog names where the athlete's words resolve to one ("row machine" -> "Seated
    Machine Row"), else their own words."""
    out: list[str] = []
    for n in names:
        n = (n or "").strip()
        if not n:
            continue
        ex = ad_hoc.resolve_exercise(catalog, n)
        out.append(ex.name if ex is not None else n)
    return list(dict.fromkeys(out))


def _declared(user_id: str, key: str, value: list[str], reason: str) -> ProfileTrait:
    return ProfileTrait(
        user_id=user_id, key=key, value=value, source=TraitSource.declared,
        confidence=1.0, status=TraitStatus.active, evidence=["declared_by_user"],
        metadata={"declared_via": "chat", **({"reason": reason} if reason else {})},
    )


def current_list(repo: Repository, user_id: str, key: str) -> list[str]:
    t = next((t for t in repo.list_traits(user_id) if t.key == key), None)
    if t is None or t.status in (TraitStatus.rejected, TraitStatus.superseded):
        return []
    v = t.value
    return [str(x) for x in (v if isinstance(v, list) else [v]) if str(x).strip()]


def record_preference(repo: Repository, catalog: ExerciseCatalog, user_id: str, *,
                      prefer: list[str], avoid: list[str], reason: str = "") -> dict:
    """Save declared exercise likes/dislikes: liked ones join `liked_exercises` (picked
    first), disliked ones `avoided_exercises` + the user model's dislikes (kept out of
    automatic picks). A name moves between the lists; it is never in both."""
    liked_new = _names(catalog, prefer)
    avoid_new = _names(catalog, avoid)

    def low(xs: list[str]) -> set[str]:
        return {x.lower() for x in xs}

    liked = [x for x in current_list(repo, user_id, LIKED_EXERCISES_KEY)
             if x.lower() not in low(avoid_new)]
    liked = list(dict.fromkeys([*liked, *liked_new]))
    avoided = [x for x in current_list(repo, user_id, AVOIDED_KEY) if x.lower() not in low(liked_new)]
    avoided = list(dict.fromkeys([*avoided, *avoid_new]))
    if liked_new or avoid_new:
        repo.save_trait(_declared(user_id, LIKED_EXERCISES_KEY, liked, reason))
        repo.save_trait(_declared(user_id, AVOIDED_KEY, avoided, reason))
        user = repo.get_user_model(user_id)
        user.dislikes = [d for d in user.dislikes if d.lower() not in low(liked_new)]
        user.dislikes = list(dict.fromkeys([*user.dislikes, *avoid_new]))
        user.preferred_exercises = [p for p in user.preferred_exercises
                                    if p.lower() not in low(avoid_new)]
        user.preferred_exercises = list(dict.fromkeys([*liked_new, *user.preferred_exercises]))
        repo.save_user_model(user)
        try:
            from app.coach.profile import ProfileService

            ProfileService(repo).build_profile(user_id)
        except Exception:
            logger.exception("profile rebuild after an exercise preference failed")
    return {"liked": liked_new, "avoided": avoid_new}


def upcoming_with(plan: Plan, names: list[str], today: date) -> list[str]:
    """Upcoming planned sessions that still run one of `names` (to offer a swap)."""
    wanted = {n.lower() for n in names}
    return [
        f"{s.date:%a %d %b} = {s.id}"
        for s in sorted(plan.all_sessions(), key=lambda s: s.date)
        if s.date >= today and s.status == SessionStatus.planned
        and any(p.display_name.lower() in wanted for p in s.prescriptions)
    ][:6]


def actual_from(sets: int | None, reps: int | None, weight_kg: float | None,
                rpe: float | None, seconds: int | None) -> Actual | None:
    if all(v is None for v in (sets, reps, weight_kg, rpe, seconds)):
        return None
    return Actual(sets=sets, reps=reps, weight_kg=weight_kg, rpe=rpe,
                  duration_seconds=seconds, source="manual")


def merged_numbers(existing: list[Actual], given: Actual | None) -> list[Actual]:
    """The slot's records after the athlete's numbers: what they gave, the rest kept from
    what was recorded. "It was 35 kg" keeps the watch's sets and reps at 35 kg; "4 sets of
    10" is one record of 4×10 (at the recorded weight when they don't say one)."""
    if given is None:
        return []
    if not existing:
        return [given]
    if given.sets is None:
        new = {k: v for k, v in (("reps", given.reps), ("weight_kg", given.weight_kg),
                                 ("duration_seconds", given.duration_seconds)) if v is not None}
        return [
            a.model_copy(update=new | ({"rpe": given.rpe} if given.rpe is not None else {}) | {
                "source": "manual",
                "each_set": [x.model_copy(update=new) for x in a.each_set] if a.each_set else None,
            })
            for a in existing
        ]
    last = existing[-1]
    return [given.model_copy(update={
        "reps": given.reps if given.reps is not None else last.reps,
        "weight_kg": given.weight_kg if given.weight_kg is not None else last.weight_kg,
        "rpe": given.rpe if given.rpe is not None else last.rpe,
        "duration_seconds": (given.duration_seconds if given.duration_seconds is not None
                             else last.duration_seconds),
        "performed_at": last.performed_at,
    })]
