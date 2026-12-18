"""Does a proposed change still fit the athlete's workout length? (DESIGN.md §7 short loop)

The coach used to judge this itself: it added an exercise and said the workout "still fits
your ~30 min", while the workout detail, which counts every set and rest, said 44 min. The
estimate is the plan's own (`Session.estimated_minutes`, the number the workout detail
shows), read from the plan *after* the change is applied to a copy, so the coach, the card
and the workout detail always agree.

Running over is the athlete's call, not a refusal: an over-time session comes back to the
coach with the numbers and the exercise that would bring it back in (never one the athlete
just asked for), the coach says so and asks, the card shows the length, and if the reply
still misses it the server adds the line itself (`ensure_flagged`).
"""

from __future__ import annotations

import re
from datetime import date

from app import i18n
from app.data.exercise_db import ExerciseCatalog
from app.models import DiffOpType, MovementPattern, Plan, PlanDiff, Session
from app.models.plan import session_seconds

# Minutes over the athlete's usual length before it's worth a word: the estimate is to the
# minute and a 32-minute workout in a 30-minute window is not a different workout.
GRACE_MINUTES = 4
MAX_DROP_OPTIONS = 2


def window_minutes(user, inputs=None) -> int | None:
    """The athlete's usual workout length: what they told us, else what their data says
    (the planner reads it the same way)."""
    minutes = user.session_minutes or (inputs.session_minutes if inputs else None)
    return int(minutes) if minutes else None


def is_over(estimated: int, window: int) -> bool:
    return estimated > window + GRACE_MINUTES


def _label(d: date) -> str:
    return f"{d.strftime('%A')} {d.day} {d.strftime('%b')}"


def _touched(diff: PlanDiff, before: Plan, plan: Plan) -> list[tuple[str, set[str]]]:
    """The sessions a change puts work into, with the exercises it brought in (which are
    never offered back as the thing to drop)."""
    out: dict[str, set[str]] = {}
    by_presc = {p.id: s.id for s in plan.all_sessions() for p in s.prescriptions}
    had = {s.id: {p.exercise_id for p in s.prescriptions} for s in before.all_sessions()}
    for op in diff.ops:
        if not op.session_id and op.prescription_id in by_presc:
            op = op.model_copy(update={"session_id": by_presc[op.prescription_id]})
        if op.op == DiffOpType.add_session and op.new_session is not None:
            out.setdefault(op.new_session.id, set())
        elif op.op == DiffOpType.set_exercises and op.session_id:
            out.setdefault(op.session_id, set()).update(
                p.exercise_id for p in op.new_prescriptions or []
                if p.exercise_id not in had.get(op.session_id, set())
            )
        elif op.op == DiffOpType.swap_exercise and op.session_id and op.new_exercise_id:
            out.setdefault(op.session_id, set()).add(op.new_exercise_id)
        elif op.session_id and (
            op.op == DiffOpType.move_session
            or (op.op == DiffOpType.adjust_sets and (op.sets_delta or 0) > 0)
        ):
            out.setdefault(op.session_id, set())
    return list(out.items())


def _without(session: Session, i: int, catalog: ExerciseCatalog, goal: str | None) -> Session:
    """`session` with its i-th exercise removed, as removing it would leave it: a superset
    left with one exercise comes apart and every rest is worked out again."""
    from app.coach.session_edit import fix_supersets, with_rests

    left = [p.model_copy(deep=True) for p in session.prescriptions]
    del left[i]
    fix_supersets(left)
    return with_rests(session, left, catalog, goal)


def _cardio_is_the_goal(goal: str | None) -> bool:
    """Whether this goal's cardio finisher keeps its full length (losing fat): trimming a
    long workout takes lift sets, never those minutes."""
    from app.coach import planner, rest

    return rest.goal_kind(goal).value in planner._CARDIO.then.get("full_finisher_goals", [])


def _drop_options(session: Session, window: int, keep: set[str],
                  catalog: ExerciseCatalog, goal: str | None = None) -> list[dict]:
    """Exercises whose removal saves the most toward the window, accessories first; the
    first exercise of the session (its main lift), the ones just added and, when losing fat,
    the cardio at the end (part of the goal: cardio.weekly_minutes.v1) stay."""
    full = session_seconds(session)
    cardio_stays = _cardio_is_the_goal(goal)
    options: list[tuple[tuple, dict]] = []
    for i, p in enumerate(session.prescriptions):
        if i == 0 or p.exercise_id in keep:
            continue
        ex = catalog.get(p.exercise_id)
        if cardio_stays and ex is not None and ex.category == "cardio":
            continue
        left = session_seconds(_without(session, i, catalog, goal))
        after = -(-left // 60)
        saves = max(1, round((full - left) / 60))
        accessory = ex is not None and (
            ex.mechanic != "compound"
            or ex.movement_pattern in (MovementPattern.isolation, MovementPattern.core)
        )
        fits = after <= window  # the athlete's own number, no grace: that's what they asked
        # Fits first; then accessories before compounds; then, among those that fit, the
        # one that takes least out, else the one that saves most.
        key = (not fits, not accessory, saves if fits else -saves)
        options.append((key, {
            "prescription_id": p.id, "exercise": p.display_name,
            "saves_minutes": saves, "minutes_after": after,
        }))
    return [o for _, o in sorted(options, key=lambda kv: kv[0])[:MAX_DROP_OPTIONS]]


def check(before: Plan, after: Plan, diff: PlanDiff, window: int | None,
          catalog: ExerciseCatalog) -> tuple[list[dict], list[dict]]:
    """(lengths, over_time) for the sessions the change touches, read from the applied
    copy `after`: every touched session's estimate, and the ones past the window with what
    to drop to bring them back in. Sessions over before the change and not made longer
    aren't flagged again."""
    if not window:
        return [], []
    sessions = {s.id: s for s in after.all_sessions()}
    goals = {s.id: b.goal for b in after.blocks for w in b.weeks for s in w.sessions}
    previous = {s.id: s.estimated_minutes for s in before.all_sessions()}
    lengths: list[dict] = []
    over: list[dict] = []
    for sid, keep in _touched(diff, before, after):
        session = sessions.get(sid)
        if session is None:
            continue
        minutes = session.estimated_minutes
        was = previous.get(sid)
        entry = {
            "session_id": sid, "day": _label(session.date), "date": session.date.isoformat(),
            "minutes": minutes, "window_minutes": window,
            **({"minutes_before": was} if was is not None else {}),
        }
        lengths.append(entry)
        if is_over(minutes, window) and (was is None or minutes > was):
            over.append({
                **entry, "over_by": minutes - window,
                "drop_options": _drop_options(session, window, keep, catalog, goals.get(sid)),
                **({"cardio_stays": True} if _cardio_is_the_goal(goals.get(sid)) else {}),
            })
    lengths.sort(key=lambda e: e["date"])
    over.sort(key=lambda e: e["date"])
    return lengths, over


def for_model(lengths: list[dict], over: list[dict]) -> dict:
    """What the coach reads about length: the numbers, and what to say when it's over."""
    if not lengths:
        return {}
    out: dict = {"session_length": [
        f"{e['day']}: about {e['minutes']} min after this change"
        + (f" (was {e['minutes_before']})" if "minutes_before" in e else "")
        + f"; the athlete's usual is {e['window_minutes']} min"
        for e in lengths
    ]}
    if over:
        first = over[0]
        drops = first["drop_options"]
        offer = (
            f" If not, offer to drop {drops[0]['exercise']} (saves about "
            f"{drops[0]['saves_minutes']} min)"
            + (f" or {drops[1]['exercise']} (about {drops[1]['saves_minutes']} min)"
               if len(drops) > 1 else "")
            + " and propose that only once they say so."
            if drops else " If not, offer to trim sets."
        )
        if first.get("cardio_stays"):
            offer += (" The cardio at the end keeps its full minutes (part of their fat-loss "
                      "goal): never shorten or drop it to make room.")
        more = f" ({len(over) - 1} more session(s) run over the same way.)" if len(over) > 1 else ""
        out["over_time"] = (
            f"RUNS OVER TIME: {first['day']} would take about {first['minutes']} min, "
            f"{first['over_by']} min over the athlete's usual {first['window_minutes']}.{more} "
            "In your reply say that plainly with these numbers (never say it fits or stays "
            f"within their time) and ask if they're OK with the longer workout.{offer}"
        )
    return out


def flag_line(over: list[dict]) -> str:
    """The server's own sentence for an over-time proposal the reply didn't mention. Every
    weekday that runs over is named, with the longest workout: a change to Wednesdays and
    Fridays told as "your Wednesday workout runs about 35 min" left the Fridays at 37
    unsaid (live, 2026-12-06)."""
    first = over[0]
    days: list[str] = []
    for o in over:
        name = i18n.day_name(o["day"].split(" ")[0])  # "Wednesday 9 Dec", read as a weekday
        if name not in days:
            days.append(name)
    longest = max(o["minutes"] for o in over)
    if len(days) == 1:
        text = i18n._("Heads-up: with this change your {day} workout runs about {minutes} min, "
                      "over your usual {usual}. Are you OK with that?", day=days[0],
                      minutes=longest, usual=first["window_minutes"])
    else:
        text = i18n._("Heads-up: with this change your {days} workouts run up to {minutes} "
                      "min, over your usual {usual}. Are you OK with that?",
                      days=i18n.join_and(days), minutes=longest,
                      usual=first["window_minutes"])
    drops = first.get("drop_options") or []
    if drops and len(days) == 1:
        # The drop is worked out on the first workout: only offered when it's the one day.
        text += " " + i18n._("If not, I can drop the {exercise} (saves about {minutes} min).",
                             exercise=drops[0]["exercise"].lower(),
                             minutes=drops[0]["saves_minutes"])
    return text


# A sentence that says the workout fits ("still fits within your ~30 min", "keeps you
# under 30 minutes", "well within your window").
_FITS = re.compile(
    r"[^.!?\n]*\b(fits?|within|under|inside)\b[^.!?\n]*"
    r"(\d+\s*(-|–)?\s*min|minutes|window|time slot|time frame|timeframe)[^.!?\n]*[.!?]?",
    re.IGNORECASE,
)


def ensure_flagged(reply: str, over: list[dict]) -> str:
    """A reply on an over-time proposal must say it runs over. One that already gives the
    estimate is left alone; otherwise a claim that it fits is cut and the server's line
    is added."""
    if not over:
        return reply
    # The first workout that runs over (what the coach is told, and the line below) or the
    # longest one (a change to several workouts is told as "up to 55 min"). Another
    # workout's number undersells it: "the workouts run about 65 minutes" on a card whose
    # Wednesday runs 72 (live, 2026-12-02).
    told = {over[0]["minutes"], max(o["minutes"] for o in over)}
    if any(re.search(rf"\b{m}\s*(-|–)?\s*min", reply) for m in told):
        return reply
    text = _FITS.sub("", reply)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return f"{text}\n\n{flag_line(over)}" if text else flag_line(over)
