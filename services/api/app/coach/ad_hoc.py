"""Ad hoc sessions — workouts outside the planned schedule (DESIGN.md §7, §8).

Two things an athlete asks the coach for that the block structure alone can't express:

* **An extra session on a given day** ("add a workout tomorrow and Saturday"), including
  days before the block starts. The session is built by the deterministic planner (the
  model never writes sets or reps) and offered as an `add_session` diff, so it goes through
  the same preview → validator → apply path as any other plan edit.
* **A workout done on their own and logged after the fact** ("I trained yesterday: reverse
  lunges, lat pulldowns…"). It becomes a `done` ad hoc session with the reported sets as
  Actuals, so volume, recovery checks and the profile all see it.

Placement: a session goes in the plan week covering its calendar week (Monday-Sunday). A
date before the block starts goes in a *lead-in week* (index 0 for the week just before
week 1, -1 before that), so the plan stays the single source of truth and Garmin push,
logging and the validator need no special case. A date after the block ends is refused:
that is a new block, not an edit.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import replace
from datetime import date, timedelta
from typing import TYPE_CHECKING

from app import i18n
from app.coach import planner, rest
from app.data.exercise_db import ExerciseCatalog, current_name
from app.models import (
    Actual,
    Exercise,
    IntensityType,
    MovementPattern,
    Plan,
    PlanningInputs,
    Prescription,
    ProgressionRule,
    Session,
    SessionStatus,
    UserModel,
    Week,
)

if TYPE_CHECKING:
    from app.coach.athlete_state import AthleteState

# How far back a workout done outside the app may be logged.
MAX_LOG_DAYS_BACK = 28
# Sets counted for a logged exercise when the athlete didn't say how many.
ASSUMED_SETS = 3

FOCUS_DAY_TYPES = {
    "full_body": "full", "full": "full", "upper_body": "upper", "upper": "upper",
    "lower_body": "lower", "lower": "lower",
}


class AdHocError(ValueError):
    """A date or request the plan can't take; the message is shown to the model/user."""


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _week_monday(week: Week) -> date | None:
    return monday(min(s.date for s in week.sessions)) if week.sessions else None


def _weeks_by_monday(plan: Plan) -> dict[date, Week]:
    """Each plan week by its Monday. A week left with no workouts (all moved out) takes
    its Monday from a week of the same block by their index, so a workout can still go
    back into it."""
    out: dict[date, Week] = {}
    for b in plan.blocks:
        # Regular weeks first: a lead-in week's index (0 or below) is counted back from
        # wherever the block started when it was made.
        known = sorted(((w.index, m) for w in b.weeks if (m := _week_monday(w)) is not None),
                       key=lambda t: t[0] < 1)
        for w in b.weeks:
            m = _week_monday(w)
            if m is None and known:
                index, anchor = known[0]
                m = anchor + timedelta(weeks=w.index - index)
            if m is not None:
                out.setdefault(m, w)
    return out


# --------------------------------------------------------------------- placement
def check_placeable(plan: Plan, day: date) -> None:
    """Raise AdHocError when `day` falls in no plan week and isn't before the block."""
    if not plan.blocks:
        raise AdHocError("the plan has no blocks yet")
    target = monday(day)
    if target in _weeks_by_monday(plan):
        return
    start = plan.start_date()
    if start is None or target < monday(start):
        return
    raise AdHocError(
        f"{day.isoformat()} is after the current block ends; that needs a new block, "
        "not an extra session"
    )


def place_session(plan: Plan, session: Session) -> None:
    """Insert `session` into the week covering its date (creating a lead-in week before the
    block if needed). Mutates `plan`; sessions stay sorted by date within a week."""
    check_placeable(plan, session.date)
    target = monday(session.date)
    week = _weeks_by_monday(plan).get(target)
    if week is not None:
        week.sessions.append(session)
        week.sessions.sort(key=lambda s: s.date)
        return
    start = plan.start_date()
    assert start is not None  # check_placeable allowed it, so the block has a start
    index = 1 - (monday(start) - target).days // 7
    block = plan.blocks[0]
    block.weeks.append(
        Week(index=index, note=i18n._("Extra workouts before the plan starts"), sessions=[session])
    )
    block.weeks.sort(key=lambda w: w.index)


def remove_session(plan: Plan, session_id: str, *, keep_empty_weeks: bool = False
                   ) -> Session | None:
    """Take a session out of its week (dropping a lead-in week left empty, unless
    `keep_empty_weeks`: a caller putting sessions back into the same weeks keeps them, then
    calls `drop_empty_lead_in`)."""
    for b in plan.blocks:
        for w in b.weeks:
            for s in w.sessions:
                if s.id == session_id:
                    w.sessions.remove(s)
                    if not w.sessions and w.index <= 0 and not keep_empty_weeks:
                        b.weeks.remove(w)
                    return s
    return None


def drop_empty_lead_in(plan: Plan) -> None:
    """Drop lead-in weeks (index <= 0) that no longer hold a session."""
    for b in plan.blocks:
        b.weeks = [w for w in b.weeks if w.sessions or w.index > 0]


def session_on(plan: Plan, day: date, *, exclude: str | None = None) -> Session | None:
    """An open or done session already on `day` (skipped ones free the day)."""
    for s in plan.all_sessions():
        if s.date == day and s.id != exclude and s.status != SessionStatus.skipped:
            return s
    return None


# --------------------------------------------------------------------- dates
_WEEKDAYS = {
    "monday": 0, "mon": 0, "lundi": 0, "montag": 0, "lunedi": 0,
    "tuesday": 1, "tue": 1, "tues": 1, "mardi": 1, "dienstag": 1, "martedi": 1,
    "wednesday": 2, "wed": 2, "mercredi": 2, "mittwoch": 2, "mercoledi": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "jeudi": 3, "donnerstag": 3, "giovedi": 3,
    "friday": 4, "fri": 4, "vendredi": 4, "freitag": 4, "venerdi": 4,
    "saturday": 5, "sat": 5, "samedi": 5, "samstag": 5, "sonnabend": 5, "sabato": 5,
    "sunday": 6, "sun": 6, "dimanche": 6, "sonntag": 6, "domenica": 6,
}


_MONTHS = {
    **{m: i + 1 for i, m in enumerate((
        "january", "february", "march", "april", "may", "june", "july", "august",
        "september", "october", "november", "december"))},
    **{m: i + 1 for i, m in enumerate((
        "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))},
    "sept": 9,
    **{m: i + 1 for i, m in enumerate((
        "janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
        "septembre", "octobre", "novembre", "decembre"))},
    "janv": 1, "fevr": 2, "fev": 2, "avr": 4, "juil": 7, "oct": 10, "nov": 11, "dec": 12,
    **{m: i + 1 for i, m in enumerate((
        "januar", "februar", "marz", "april", "mai", "juni", "juli", "august",
        "september", "oktober", "november", "dezember"))},
    "janner": 1, "okt": 10, "dez": 12,
    **{m: i + 1 for i, m in enumerate((
        "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
        "settembre", "ottobre", "novembre", "dicembre"))},
    "gen": 1, "apr": 4, "mag": 5, "lug": 7, "ott": 10, "dic": 12,
}


def _on_calendar(raw: str, today: date, past: bool) -> date | None:
    """A calendar date as people write it: "27/12", "27.12.2026", "27 Dec", "December 27th",
    "27 décembre", "27. Dezember", "27 dicembre" (accents already folded). Numbers read day first (as written in Europe)
    unless that can't be a date. With no year: the next such day from today (the last one
    with `past`)."""
    day = month = year = None
    if m := re.search(r"\b(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?\b", raw):
        a, b = int(m.group(1)), int(m.group(2))
        day, month = (a, b) if b <= 12 else (b, a)
        year = int(m.group(3)) if m.group(3) else None
    else:
        for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th|er|\.)?\s+(?:of\s+)?([a-z]+)\b", raw):
            if m.group(2) in _MONTHS:
                day, month = int(m.group(1)), _MONTHS[m.group(2)]
                break
    for m in re.finditer(r"\b([a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?\b", raw):
        if day is None and m.group(1) in _MONTHS:
            day, month = int(m.group(2)), _MONTHS[m.group(1)]
    if day is None or month is None:
        return None
    if year is not None and year < 100:
        year += 2000
    try:
        if year is not None:
            return date(year, month, day)
        found = date(today.year, month, day)
    except ValueError:
        return None
    if past and found > today:
        return date(today.year - 1, month, day)
    if not past and found < today:
        return date(today.year + 1, month, day)
    return found


def resolve_day(text: str | None, today: date, *, past: bool = False) -> date:
    """Turn what the athlete said into a date, in code (models get weekday arithmetic
    wrong). Accepts an ISO date, today / tomorrow / yesterday, or a weekday name, optionally
    prefixed by "this", "next" or "last". A bare weekday is its next occurrence from today
    (today counts), or with `past` its latest occurrence up to today. "next <day>" is that
    day in the following calendar week; "last <day>" the one in the previous week.
    Raises AdHocError when it can't tell."""
    raw = (text or "").strip().lower()
    if not raw:
        raise AdHocError("no day given")
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        pass
    # Accents folded, so "après-demain" reads as one phrase, not "apr", "s", "demain".
    raw = "".join(ch for ch in unicodedata.normalize("NFKD", raw) if not unicodedata.combining(ch))
    words = re.findall(r"[a-z]+", raw)
    if re.search(r"\bapres[- ]demain\b|\bday after tomorrow\b|\bubermorgen\b|\bdopodomani\b", raw):
        return today + timedelta(days=2)
    if re.search(r"\bavant[- ]hier\b|\bday before yesterday\b|\bvorgestern\b|\bl'?altro ?ieri\b", raw):
        return today - timedelta(days=2)
    # German "heute Morgen" is this morning (today), "morgen" alone is tomorrow.
    if ("today" in words or "aujourd" in raw or "heute" in words
            or any(w in words for w in ("oggi", "stamattina", "stasera", "stanotte"))):
        return today
    if "tomorrow" in words or "demain" in words or "morgen" in words or "domani" in words:
        return today + timedelta(days=1)
    if "yesterday" in words or "hier" in words or "gestern" in words or "ieri" in words:
        return today - timedelta(days=1)
    if (on := _on_calendar(raw, today, past)) is not None:
        return on
    wd = next((_WEEKDAYS[w] for w in words if w in _WEEKDAYS), None)
    if wd is None:
        raise AdHocError(f"can't tell which day {text!r} is")
    this_week = monday(today) + timedelta(days=wd)
    if "next" in words or "prochain" in words or any(w.startswith("nachste") for w in words) \
            or any(w.startswith("prossim") for w in words):
        return this_week + timedelta(weeks=1)
    if "last" in words or "dernier" in words or any(w.startswith("letzte") for w in words) \
            or any(w.startswith("scors") for w in words):
        return this_week - timedelta(weeks=1)
    if past:
        return this_week if this_week <= today else this_week - timedelta(weeks=1)
    return this_week if this_week >= today else this_week + timedelta(weeks=1)


def resolve_op_day(day: str | None, iso: str | None, today: date, *, past: bool = False
                   ) -> tuple[date, str | None]:
    """The day for an op given as a weekday/relative `day` and/or an ISO `iso` date. The
    weekday wins when both are given and disagree (the model's own date arithmetic is the
    usual culprit); the second value is a note saying so."""
    if day:
        resolved = resolve_day(day, today, past=past)
        if iso:
            try:
                given = date.fromisoformat(iso.strip()[:10])
            except ValueError:
                given = None
            if given is not None and given != resolved:
                return resolved, (
                    f"{iso} is a {given.strftime('%A')}, not {day}; used "
                    f"{resolved.strftime('%A')} {resolved.isoformat()}"
                )
        return resolved, None
    return resolve_day(iso, today, past=past), None


def calendar(today: date, days: int = 14) -> list[str]:
    """'Wednesday 2026-11-25 (today)', … — so the model copies dates instead of computing
    them."""
    out = []
    for i in range(-2, days):
        d = today + timedelta(days=i)
        tag = {0: " (today)", 1: " (tomorrow)", -1: " (yesterday)"}.get(i, "")
        out.append(f"{d.strftime('%A')} {d.isoformat()}{tag}")
    return out


# --------------------------------------------------------------------- extra session
MP = MovementPattern
# Main patterns of a full-body session, in priority order; core/isolation only fill in.
_FULL_PATTERNS = [MP.squat, MP.hinge, MP.horizontal_push, MP.horizontal_pull,
                  MP.vertical_pull, MP.vertical_push, MP.lunge]
_FILL_PATTERNS = [MP.core, MP.isolation]
_LOWER_PATTERNS = {MP.squat, MP.hinge, MP.lunge}
MAX_LOWER = 2  # an extra full-body session isn't a leg day
# A pattern trained this many days before counts as recent (moved to the back).
RECENT_PATTERN_DAYS = 2
# An exercise done in the last few days, or planned in the next two, isn't repeated
# (a planned lift four days later is fine; the same lift two days running is not).
RECENT_EXERCISE_DAYS_BACK = 4
RECENT_EXERCISE_DAYS_AHEAD = 2


def _nearby(plan: Plan, day: date, before: int, after: int) -> list[Session]:
    return [
        s for s in plan.all_sessions()
        if s.status != SessionStatus.skipped and s.date != day
        and -before <= (s.date - day).days <= after
    ]


def _muscles_around(plan: Plan, catalog: ExerciseCatalog, day: date) -> frozenset[str]:
    """Primary muscles trained the day before or after `day` (kept out of a new session so
    it respects ~48h recovery, the validator's invariant)."""
    out: set[str] = set()
    for s in _nearby(plan, day, 1, 1):
        for p in s.prescriptions:
            ex = catalog.get(p.exercise_id)
            if ex is not None:
                out.update(ex.primary_muscles)
    return frozenset(out)


def build_session(
    plan: Plan,
    user: UserModel,
    catalog: ExerciseCatalog,
    day: date,
    *,
    focus: str | None = None,
    inputs: PlanningInputs | None = None,
    state: AthleteState | None = None,
) -> Session:
    """A one-off session on `day` that fits around recent training:

    * muscles trained the day before/after are left out (~48h recovery);
    * movement patterns trained in the last two days go to the back of the queue, so
      after a lunge/pulldown/press day the extra session leads with squat, hinge, row…;
    * no exercise done in the last four days, or planned in the next two, is repeated;
    * among the candidates, lifts already in the athlete's plan come first (familiar,
      staple movements), then conventional strength movements;
    * at most two lower-body patterns, so a full-body extra isn't a leg day.

    Equipment, injuries, dislikes, starting loads and a layoff ramp come from the same
    constraints the planner uses. With the athlete's `state`, muscles trained outside the
    plan the day before/after (a run, a sport, a Garmin workout) are left out too, and a
    session on a stretched-recovery day keeps an extra rep in reserve."""
    day_type = FOCUS_DAY_TYPES.get((focus or "full_body").strip().lower(), "full")
    constraints = planner._constraints_for(user, inputs)
    around = _muscles_around(plan, catalog, day)
    if state is not None:
        for e in state.off_plan_near(day, 1):
            around = around | e.muscles
    ease = state is not None and state.stretched and 0 <= (day - state.today).days <= 1
    if around:
        constraints = replace(
            constraints, excluded_muscles=constraints.excluded_muscles | around,
            back_only_muscles=constraints.back_only_muscles - around,
        )
    recent_ex = {
        p.exercise_id
        for s in _nearby(plan, day, RECENT_EXERCISE_DAYS_BACK, RECENT_EXERCISE_DAYS_AHEAD)
        for p in s.prescriptions
    }
    recent_patterns = set()
    for s in _nearby(plan, day, RECENT_PATTERN_DAYS, 0):
        for p in s.prescriptions:
            ex = catalog.get(p.exercise_id)
            if ex is not None and ex.movement_pattern is not None:
                recent_patterns.add(ex.movement_pattern)
    familiar: dict[str, int] = {}
    for i, s in enumerate(plan.all_sessions()):
        for j, p in enumerate(s.prescriptions):
            familiar.setdefault(p.exercise_id, i * 10 + j)

    if day_type == "upper":
        allowed = planner._UPPER_MUSCLES
        main = [MP.horizontal_push, MP.horizontal_pull, MP.vertical_pull, MP.vertical_push]
    elif day_type == "lower":
        allowed = planner._LOWER_MUSCLES
        main = [MP.squat, MP.hinge, MP.lunge]
    else:
        allowed = None
        main = list(_FULL_PATTERNS)
    order = [p for p in main if p not in recent_patterns] + [p for p in main if p in recent_patterns]
    order += _FILL_PATTERNS
    max_lower = MAX_LOWER if day_type == "full" else len(main)

    params = planner.params_for(user.training_goal())
    prescriptions: list[Prescription] = []
    used: set[str] = set()
    lower = 0
    for pattern in order:
        if len(prescriptions) >= params.exercises_per_session:
            break
        if pattern in _LOWER_PATTERNS and lower >= max_lower:
            continue
        candidates = [
            ex for ex in catalog.by_pattern(pattern, planner.implied_kit(user.equipment, inputs))
            if ex.id not in used and ex.id not in recent_ex and constraints.allows(ex)
            and (allowed is None or (ex.primary_muscles and set(ex.primary_muscles) <= allowed))
        ]
        if not candidates:
            continue
        ex = min(
            candidates,
            key=lambda e: (familiar.get(e.id, 10_000), planner._selection_rank(e)),
        )
        used.add(ex.id)
        lower += pattern in _LOWER_PATTERNS
        presc = planner._prescribe(ex, params, is_deload=False, power=False)
        if constraints.ramp and presc.intensity_type == IntensityType.rir:
            presc.intensity_value = (presc.intensity_value or 0) + 1
        if ease and presc.intensity_type == IntensityType.rir:
            presc.intensity_value = (presc.intensity_value or 0) + 1
        load = planner._starting_load(ex, presc, constraints)
        if load:
            planner.set_start(presc, ex, load, constraints)
        prescriptions.append(presc)
    # Two of the last lifts back to back, when two share a spot (time.same_spot_pairs.v1).
    prescriptions = planner.superset_trailing(prescriptions, catalog) or prescriptions
    session = Session(
        date=day,
        focus={"upper": "upper_body", "lower": "lower_body"}.get(day_type, "full_body"),
        prescriptions=prescriptions,
        ad_hoc=True,
    )
    rest.assign_rests(session, catalog, user.training_goal())
    if plan.lighter_weekdays:
        # An extra session on a day the athlete is tired on is lighter too (lighter_day.py).
        from app.coach import lighter_day

        lighter_day.follow(session, plan.lighter_weekdays, catalog)
    return session


# --------------------------------------------------------------------- exercise names
_EQUIPMENT_WORDS = {
    "dumbbell": "dumbbell", "barbell": "barbell",
    "cable": "cable", "machine": "machine", "kettlebell": "kettlebells",
    "band": "bands", "bodyweight": "body only", "smith": "machine",
}


_ABBREVIATIONS = {
    "db": "dumbbell", "bb": "barbell", "kb": "kettlebell", "rdl": "romanian deadlift",
    "ohp": "overhead press", "bw": "bodyweight",
}


def _tokens(text: str) -> list[str]:
    out = []
    words = re.findall(r"[a-z0-9]+", text.lower())
    words = [w for word in words for w in (_ABBREVIATIONS.get(word) or word).split()]
    for raw in words:
        if raw.endswith("sses"):
            raw = raw[:-2]
        elif raw.endswith("s") and not raw.endswith("ss") and len(raw) > 3:
            raw = raw[:-1]
        out.append(raw)
    return out


def _equipment_ok(query_equipment: set[str], ex: Exercise) -> bool:
    if not query_equipment:
        return True
    name = ex.name.lower()
    return any(
        (ex.equipment or "").lower().startswith(eq.split()[0]) or eq.split()[0] in name
        for eq in query_equipment
    )


def resolve_exercise(catalog: ExerciseCatalog, name: str) -> Exercise | None:
    """Best catalog match for a free-text exercise name ("lat pulldowns", "DB chest
    press"): an exact name wins; otherwise token overlap (plurals folded), with any
    equipment the athlete named required to match. None when nothing is close enough."""
    wanted = current_name(name.strip()).lower()
    if not wanted:
        return None
    for ex in catalog.all():
        if ex.name.lower() == wanted:
            return ex
    q = set(_tokens(wanted))
    q_equipment = {_EQUIPMENT_WORDS[t] for t in q if t in _EQUIPMENT_WORDS}
    best: tuple[float, int, int, int, str] | None = None
    best_ex: Exercise | None = None
    for ex in catalog.all():
        if ex.category not in ("strength", "powerlifting", "olympic weightlifting"):
            continue
        n = set(_tokens(ex.name))
        overlap = len(q & n)
        if overlap == 0 or not _equipment_ok(q_equipment, ex):
            continue
        score = overlap / len(q | n)
        # As close by name: the well-known one ("row machine" is the seated row).
        key = (-score, planner._selection_rank(ex), planner.staple_rank(ex), len(ex.name), ex.name)
        if best is None or key < best:
            best, best_ex = key, ex
    if best is None or -best[0] < 0.5:
        return None
    return best_ex


def suggestions(catalog: ExerciseCatalog, name: str, limit: int = 3) -> list[str]:
    """Closest catalog names for an unresolved one, to offer back to the athlete."""
    q = set(_tokens(name))
    scored = sorted(
        ((len(q & set(_tokens(ex.name))), ex.name) for ex in catalog.all()),
        key=lambda t: (-t[0], len(t[1])),
    )
    return [n for score, n in scored[:limit] if score > 0]


# --------------------------------------------------------------------- logged workout
def logged_session(
    plan: Plan,
    catalog: ExerciseCatalog,
    day: date,
    exercises: list[dict],
    *,
    today: date,
) -> tuple[Session, dict[str, Actual], list[str]]:
    """Build a `done` ad hoc session for a workout done outside the app.

    `exercises` items carry `name` plus optional `sets`, `reps` (or `seconds` for timed
    work), `weight_kg`, `rpe`.
    Returns the session, prescription_id → Actual for the logged sets, and the names that
    matched no catalog exercise. Raises AdHocError for a bad date, a day that already has
    a session, or nothing recognisable."""
    if day > today:
        raise AdHocError(f"{day.isoformat()} is in the future; add it as a session instead")
    if (today - day).days > MAX_LOG_DAYS_BACK:
        raise AdHocError(f"{day.isoformat()} is more than {MAX_LOG_DAYS_BACK} days ago")
    existing = session_on(plan, day)
    if existing is not None:
        raise AdHocError(
            f"there is already a session on {day.isoformat()} (session_id "
            f"{existing.id!r}); log against it with log_session"
        )
    check_placeable(plan, day)

    prescriptions: list[Prescription] = []
    actuals: dict[str, Actual] = {}
    unresolved: list[str] = []
    for item in exercises:
        name = str(item.get("name") or "").strip()
        ex = resolve_exercise(catalog, name)
        if ex is None:
            unresolved.append(name)
            continue
        sets = item.get("sets")
        reps = item.get("reps")
        seconds = item.get("seconds")
        presc = Prescription(
            exercise_id=ex.id,
            display_name=ex.name,
            sets=int(sets) if sets else ASSUMED_SETS,
            rep_low=int(reps) if reps and not seconds else None,
            rep_high=int(reps) if reps and not seconds else None,
            work_seconds=int(seconds) if seconds else None,
            intensity_type=IntensityType.none,
            progression=ProgressionRule.none,
            per_side=ex.unilateral,
            notes=None if sets else i18n._("Logged without a set count (counted as {sets})", sets=ASSUMED_SETS),
        )
        prescriptions.append(presc)
        actuals[presc.id] = Actual(
            sets=int(sets) if sets else None,
            reps=int(reps) if reps and not seconds else None,
            duration_seconds=int(seconds) if seconds else None,
            weight_kg=item.get("weight_kg"),
            rpe=item.get("rpe"),
            source="manual",
        )
    if not prescriptions:
        raise AdHocError(
            "none of the exercises matched the catalog: " + ", ".join(unresolved or ["(none)"])
        )
    session = Session(
        date=day, focus="logged_workout", status=SessionStatus.done,
        prescriptions=prescriptions, ad_hoc=True,
    )
    rest.assign_rests(session, catalog, None)
    return session, actuals, unresolved


# --------------------------------------------------------------------- more after the workout
_MORE_AFTER = planner.BOOK.rule("selection.more_after.v1")
MORE_AFTER_LIMIT = 5


def more_after(
    plan: Plan,
    session: Session,
    user: UserModel,
    catalog: ExerciseCatalog,
    *,
    inputs: PlanningInputs | None = None,
    query: list[Exercise] | None = None,
) -> list[Prescription]:
    """Exercises to add once the workout is done and the athlete feels like more
    (selection.more_after.v1), each with its sets, reps, rest and weight to start at.

    Without a `query`: the smaller exercises the planner adds when a workout has time
    left (time.exercise_count.v1's groups, the workout's own kind of day first), then core
    work: they tire the body least. One per group, inside the athlete's equipment,
    injuries and dislikes, the one already in their plan first; none for a job the workout
    already did, none for a muscle the next day's workout trains, so tomorrow stays as
    planned. With a `query` (exercises found by name): those, dosed the same way; what
    they pick is theirs to do."""
    from app.coach import start_loads
    from app.data.exercise_db import fits

    constraints = planner._constraints_for(user, inputs)
    goal = user.training_goal()
    if query is None:
        kit = planner.implied_kit(user.equipment, inputs)
        in_workout = {p.exercise_id for p in session.prescriptions}
        tomorrow = {m for s in _nearby(plan, session.date, 0, 1) if s.date > session.date
                    for p in s.prescriptions if (ex := catalog.get(p.exercise_id))
                    for m in ex.primary_muscles}
        in_plan = {p.exercise_id for s in plan.all_sessions() for p in s.prescriptions}
        day = FOCUS_DAY_TYPES.get(session.focus, session.focus)
        fill = planner._FILL
        groups = [*fill.get(day, []), *(g for k in fill for g in fill[k])]
        groups = [g for i, g in enumerate(groups) if g not in groups[:i]]
        core = [e.id for pattern in _MORE_AFTER.then["patterns"]
                for e in catalog.by_pattern(MovementPattern(pattern), kit)]

        def pick(ids: list[str]) -> Exercise | None:
            ok = [ex for i in ids if (ex := catalog.get(i)) is not None
                  and ex.id not in in_workout and fits(ex, kit) and constraints.allows(ex)
                  and not set(ex.primary_muscles) & tomorrow]
            return min(ok, key=lambda e: e.id not in in_plan) if ok else None

        smaller: list[Exercise] = []
        for g in groups:
            ex = pick(g) if not set(g) & in_workout else None
            # One per muscle: no hammer curl after the biceps curl.
            if ex and not any(set(ex.primary_muscles) & set(o.primary_muscles) for o in smaller):
                smaller.append(ex)
        trunk = [ex for ex in [pick(core)] if ex]
        # Core work always has a place.
        picks = [*smaller[:MORE_AFTER_LIMIT - 1], *trunk, *smaller[MORE_AFTER_LIMIT - 1:]]
        picks = picks[:MORE_AFTER_LIMIT]
    else:
        picks = query
    params = planner.params_for(goal)
    lifted = start_loads.last_lifted(plan)
    out: list[Prescription] = []
    for ex in picks:
        presc = planner._prescribe(ex, params, is_deload=False, power=False)
        load = planner._starting_load(ex, presc, constraints)
        if load:
            planner.set_start(presc, ex, load, constraints)
        else:
            presc.first_guess_kg = start_loads.weight_to_try(presc, user, lifted, session.date)
        out.append(presc)
    # Rests as in any workout: worked out on the exercises together.
    rest.assign_rests(Session(date=session.date, focus=session.focus, prescriptions=out),
                      catalog, goal)
    return out
