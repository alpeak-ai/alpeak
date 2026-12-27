"""Journey — "the workouts fit what I can actually do" (DESIGN.md §5 capability model, §7
onboarding and first workout, §9 calibration bridge, §10 dose).

A tester's 2026-11-27 report: a new account with a fat-loss goal got "Push-Up 3 × 10–15" as
the first exercise of its first workout. Many people starting out can't do one push-up,
let alone fifteen. That is one case of a wider gap: the app should estimate what each
person can do from onboarding and any synced data, pick exercises and doses that match it
in both directions (easier for a novice, harder for someone with years of training), hedge
when the estimate is only a guess, and let every workout correct it.

These tests pin that promise across a spread of athletes: novices with no data (gym, home
with no kit, 64 and starting out), a lifter of many years with no data, and a seasoned
lifter whose watch history says more than their onboarding answer. Plans are built from
three start days, because the short first week decides which workout comes first.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest

from app import clock
from app.coach import capability, onboarding
from app.models.user import ExperienceLevel

from .gaps import gap
from .harness import Scenario

#: Monday, Wednesday, Friday: the day the athlete finishes onboarding and builds the plan.
START_DAYS = {"monday": 0, "wednesday": 2, "friday": 4}

#: With only a guess at their level, the hardest bodyweight rung a plan may open with:
#: the variant nearly anyone starting out can do for a few clean reps (incline push-ups
#: against a bench, not floor push-ups; a bench dip, not a bar dip). Families that start on
#: their second rung have a first rung that is a drill rather than an exercise (a scapular
#: pull-up; a ring row needs rings). The push-up and row ladders gained a rung below
#: (wall push-up, door-frame row, 2026-11-28) for people who need it: a guess still opens
#: on the incline push-up and the inverted row, or anything easier.
GUESSED_START_RUNG = {
    "push_up": 1, "dip": 0, "single_leg": 0, "hamstring_curl": 0,
    "anti_extension": 0, "leg_raise": 0, "vertical_pull": 1, "bodyweight_row": 2,
}

#: The most reps a set may ask for, at its low end, on a bodyweight exercise whose level is
#: a guess: anyone who can't reach it fails the first set of their first workout.
GUESSED_MAX_REP_LOW = 8

#: Words in an exercise name that mean kit someone with "body only" doesn't have.
KIT_WORDS = re.compile(
    r"\b(sled|band(ed)?|ball|physioball|medicine|rope|ropes|cable|barbell|dumbbell|"
    r"kettlebell|ring|rings|strap|straps|suspension|trx|pull-?up|chin-?up|hanging|bar)\b",
    re.IGNORECASE,
)

NOVICES = ["new_to_training_fat_loss", "home_no_kit", "older_beginner"]


def _build(s: Scenario, start_day: str) -> dict:
    """The athlete finishes onboarding on `start_day` and builds their first plan, as from
    the recap: a short first week from that day to the block's first Monday."""
    wd = START_DAYS[start_day]
    s.declare_intake()
    if wd == 0:
        return s.build_plan(starts_in_weeks=1)
    monday = clock.today() - timedelta(days=clock.today().weekday()) + timedelta(weeks=1)
    return s.build_plan(starts_in_weeks=1, from_day=monday - timedelta(days=7 - wd))


def _first_week(s: Scenario, plan: dict) -> list[dict]:
    """The workouts up to the end of the block's first full week (short first week too)."""
    sessions = sorted(s.sessions(plan), key=lambda x: x["date"])
    weeks = s.weeks(plan)
    full = next(w for w in weeks if w.get("index", 1) >= 1)
    last = max(x["date"] for x in full["sessions"])
    return [x for x in sessions if x["date"] <= last]


def _rungs(prescriptions: list[dict]) -> list[tuple[str, str, int]]:
    """(exercise, family, rung) of every bodyweight-ladder exercise among `prescriptions`."""
    out = []
    for p in prescriptions:
        placed = capability.place(p["exercise_id"])
        if placed is not None and placed.family.reps_based:
            out.append((p["display_name"], placed.family.key, placed.rung))
    return out


def _params(cases: list[tuple[str, str]], fails: set[tuple[str, str]], reason: str,
            design: str) -> list:
    return [
        pytest.param(*c, id="-".join(c), marks=[gap(reason, design)] if c in fails else [])
        for c in cases
    ]


# ------------------------------------------------------------ a guessed level starts easy
_ALL = [(p, d) for p in NOVICES for d in START_DAYS]


@pytest.mark.parametrize("name,start_day", _ALL)
def test_a_guessed_level_opens_on_the_easiest_bodyweight_rung(scenario, name, start_day):
    s: Scenario = scenario(name)
    plan = _build(s, start_day)
    too_hard = [
        (ex, fam, rung) for ses in _first_week(s, plan)
        for ex, fam, rung in _rungs(ses["prescriptions"])
        if rung > GUESSED_START_RUNG.get(fam, 0)
    ]
    assert not too_hard, f"{name} from {start_day}: {too_hard}"


@pytest.mark.parametrize("name,start_day", _ALL)
def test_a_guessed_level_asks_for_reps_a_beginner_can_reach(scenario, name, start_day):
    s: Scenario = scenario(name)
    plan = _build(s, start_day)
    out_of_reach = [
        (p["display_name"], p["rep_low"], p["rep_high"])
        for ses in _first_week(s, plan) for p in ses["prescriptions"]
        if (placed := capability.place(p["exercise_id"])) is not None
        and placed.family.reps_based and p["intensity_type"] == "bodyweight"
        and p["rep_low"] is not None and p["rep_low"] > GUESSED_MAX_REP_LOW
        # A step below the entry rung (an older beginner's wall push-up) keeps the dose's
        # reps: that step is where they are reachable (selection.start_below_entry.v1).
        and placed.rung >= GUESSED_START_RUNG.get(placed.family.key, 0)
    ]
    assert not out_of_reach, f"{name} from {start_day}: {out_of_reach}"


def _harder_fits(s: Scenario, placed: capability.Placement) -> bool:
    """Some rung above `placed` has an exercise the athlete's kit allows (a door-frame row
    at home with nothing has no harder row: every one above needs rings or a bar)."""
    from app.data.exercise_db import fits

    kit = s.persona.intake.equipment
    return any(
        (ex := s.container.catalog.get(i)) is not None and fits(ex, kit)
        for ids in placed.family.rungs[placed.rung + 1:] for i in ids
    )


@pytest.mark.parametrize("name,start_day", _ALL)
def test_every_bodyweight_exercise_offers_an_easier_and_a_harder_option(
    scenario, name, start_day,
):
    s: Scenario = scenario(name)
    plan = _build(s, start_day)
    missing = []
    for ses in _first_week(s, plan):
        for p in ses["prescriptions"]:
            placed = capability.place(p["exercise_id"])
            if placed is None or not placed.family.reps_based:
                continue
            if placed.rung > 0 and not p.get("easier"):
                missing.append((p["display_name"], "easier"))
            if _harder_fits(s, placed) and not p.get("harder"):
                missing.append((p["display_name"], "harder"))
    assert not missing, f"{name} from {start_day}: {missing}"


# ------------------------------------------------------------- the first-ever workout
@pytest.mark.parametrize("start_day", list(START_DAYS))
def test_the_first_ever_workout_is_the_plan_s_first_workout(scenario, start_day):
    """Whatever day they start, the first workout someone does is the one the plan was
    designed to open with, not the template that happens to fall on that weekday."""
    s: Scenario = scenario("new_to_training_fat_loss")
    plan = _build(s, start_day)
    first = min(s.sessions(plan), key=lambda x: x["date"])
    week_one = next(w for w in s.weeks(plan) if w.get("index", 1) == 1)
    opener = min(week_one["sessions"], key=lambda x: x["date"])
    assert [p["exercise_id"] for p in first["prescriptions"]] == \
        [p["exercise_id"] for p in opener["prescriptions"]], (
        [p["display_name"] for p in first["prescriptions"]],
        [p["display_name"] for p in opener["prescriptions"]],
    )


# --------------------------------------------------------------------- the kit they have
def test_a_no_kit_plan_needs_no_kit(scenario):
    s: Scenario = scenario("home_no_kit")
    plan = _build(s, "monday")
    kit = sorted({p["display_name"] for ses in s.sessions(plan) for p in ses["prescriptions"]
                  if KIT_WORDS.search(p["display_name"])})
    assert not kit, kit


# ----------------------------------------------------- experience shapes the plan, both ways
def test_years_of_training_get_harder_bodyweight_variants_than_a_novice(scenario):
    """With no data on either, someone with many years gets harder rungs than a novice."""
    def best(name: str) -> dict[str, int]:
        s: Scenario = scenario(name)
        plan = _build(s, "monday")
        out: dict[str, int] = {}
        for ses in s.sessions(plan):
            for _, fam, rung in _rungs(ses["prescriptions"]):
                out[fam] = max(out.get(fam, 0), rung)
        return out

    novice, seasoned = best("new_to_training_muscle"), best("many_years_no_data")
    shared = set(novice) & set(seasoned)
    assert shared, (novice, seasoned)
    assert all(seasoned[f] >= novice[f] for f in shared), (novice, seasoned)
    assert any(seasoned[f] > novice[f] for f in shared), (novice, seasoned)


def test_years_of_training_change_the_dose_not_only_the_exercises(scenario):
    def dose(name: str) -> tuple[int, float]:
        s: Scenario = scenario(name)
        plan = _build(s, "monday")
        week = _first_week(s, plan)
        sets = sum(p["sets"] for ses in week for p in ses["prescriptions"])
        rir = [p["intensity_value"] for ses in week for p in ses["prescriptions"]
               if p["intensity_type"] == "rir" and p["intensity_value"] is not None]
        return sets, sum(rir) / max(1, len(rir))

    (novice_sets, novice_rir) = dose("new_to_training_muscle")
    (seasoned_sets, seasoned_rir) = dose("many_years_no_data")
    # A novice does less, further from failure, while they learn the lifts.
    assert novice_sets < seasoned_sets or novice_rir > seasoned_rir, (
        (novice_sets, novice_rir), (seasoned_sets, seasoned_rir))


def test_onboarding_lets_someone_say_they_have_many_years():
    levels = {level for level, _ in onboarding.EXPERIENCE.values()}
    assert ExperienceLevel.advanced in levels, sorted(level.value for level in levels)


def test_the_training_record_beats_a_modest_onboarding_answer(scenario):
    """A year of 135 kg squats and 12 strict pull-ups on the watch outrank a tapped
    'A few years': the plan is built for the lifter the data shows."""
    s: Scenario = scenario("seasoned_lifter")
    s.connect_garmin()
    s.declare_intake()
    assert s.planning_inputs().get("experience_band") == "advanced", s.planning_inputs()
    plan = s.build_plan(starts_in_weeks=1)
    rungs = {fam: rung for ses in s.sessions(plan)
             for _, fam, rung in _rungs(ses["prescriptions"])}
    advanced = capability.levels_for(None, "advanced")
    assert any(rungs.get(f, -1) >= advanced[f].rung for f in rungs), rungs


# ------------------------------------------------------------ every workout corrects it
def _next_time(s: Scenario, plan: dict, session: dict, presc: dict) -> dict | None:
    """The same slot of the same workout one week later: what they do next time in place
    of `presc` (another day's variant of the family is plan variety, not adaptation)."""
    later = date.fromisoformat(session["date"]) + timedelta(weeks=1)
    at = [p["id"] for p in session["prescriptions"]].index(presc["id"])
    nxt = next((x for x in s.sessions(plan) if x["date"] == later.isoformat()), None)
    if nxt is None or at >= len(nxt["prescriptions"]):
        return None
    return nxt["prescriptions"][at]


def _first_bodyweight(s: Scenario, plan: dict) -> tuple[dict, dict, str]:
    """The first workout that has a bodyweight-ladder exercise, that exercise, its family."""
    for ses in sorted(s.sessions(plan), key=lambda x: x["date"]):
        for p in ses["prescriptions"]:
            placed = capability.place(p["exercise_id"])
            if placed is not None and placed.family.reps_based \
                    and p["intensity_type"] == "bodyweight":
                return ses, p, placed.family.key
    raise AssertionError("no bodyweight exercise in the plan")


def _harder(new: dict, old: dict) -> bool:
    a, b = capability.place(new["exercise_id"]), capability.place(old["exercise_id"])
    assert a is not None and b is not None
    return a.rung > b.rung or (a.rung == b.rung and (new["rep_low"] or 0) > (old["rep_low"] or 0))


def test_missing_the_target_makes_the_next_one_reachable(scenario):
    """They manage 3 push-ups a set instead of 10: the next push-up work is an easier
    variant, or asks for fewer reps."""
    s: Scenario = scenario("home_no_kit")
    plan = _build(s, "monday")
    ses, p, _ = _first_bodyweight(s, plan)
    s.log_session(plan["id"], ses, reps=3, rpe=10.0, load=0)  # no weight added
    nxt = _next_time(s, s.plan(plan["id"]), ses, p)
    assert nxt is not None
    assert _harder(p, nxt), (p["display_name"], p["rep_low"], nxt["display_name"], nxt["rep_low"])


def test_crushing_the_target_steps_the_next_one_up(scenario):
    s: Scenario = scenario("home_no_kit")
    plan = _build(s, "monday")
    ses, p, _ = _first_bodyweight(s, plan)
    s.log_session(plan["id"], ses, reps=(p["rep_high"] or 15) + 10, rpe=6.0)
    nxt = _next_time(s, s.plan(plan["id"]), ses, p)
    assert nxt is not None
    assert _harder(nxt, p), (p["display_name"], p["rep_low"], nxt["display_name"], nxt["rep_low"])



def test_a_workout_on_target_keeps_the_next_one_as_planned(scenario):
    """Inside the range at a solid effort: nothing to correct, the plan stays as built."""
    s: Scenario = scenario("home_no_kit")
    plan = _build(s, "monday")
    ses, p, _ = _first_bodyweight(s, plan)
    before = _next_time(s, plan, ses, p)
    s.log_session(plan["id"], ses, reps=p["rep_low"] or 5, rpe=8.0)
    after = _next_time(s, s.plan(plan["id"]), ses, p)
    assert before is not None and after is not None
    assert (after["exercise_id"], after["rep_low"]) == (before["exercise_id"], before["rep_low"])


# ------------------------------------------- the simple version of each main lift first
# Thib (2026-11-30): someone new to lifting opened their first plan on Barbell Back Squat,
# Romanian Deadlift and Barbell Bench Press. With nobody there to coach the technique, the
# dumbbell or machine version comes first and the barbell once that has been practised
# (selection.simple_versions_first.v1).

_BARBELL_MAINS = {"barbell_back_squat", "romanian_deadlift", "barbell_bench_press",
                  "overhead_press", "barbell_deadlift"}


@pytest.mark.parametrize("goal", ["build muscle", "get stronger", "get fitter"])
def test_new_to_lifting_starts_on_the_dumbbell_or_machine_versions(scenario, goal):
    s: Scenario = scenario("new_to_training_muscle")
    s.declare_intake(goals=[goal], experience_level=ExperienceLevel.beginner)
    plan = s.build_plan()
    picked = {p["exercise_id"] for ses in s.sessions(plan) for p in ses["prescriptions"]}
    assert not picked & _BARBELL_MAINS, sorted(picked & _BARBELL_MAINS)
    first = s.sessions(plan)[0]["prescriptions"]
    rules = {w["rule"] for p in first for w in p["why"]}
    assert "selection.simple_versions_first.v1" in rules, rules


def test_someone_with_years_of_lifting_keeps_the_barbell(scenario):
    s: Scenario = scenario("new_to_training_muscle")
    s.declare_intake(goals=["get stronger"], experience_level=ExperienceLevel.intermediate)
    plan = s.build_plan()
    picked = {p["exercise_id"] for ses in s.sessions(plan) for p in ses["prescriptions"]}
    assert picked & _BARBELL_MAINS, sorted(picked)


def test_practised_goblet_squats_make_the_barbell_squat_the_next_stretch():
    today = date(2026, 11, 30)
    sets = [capability.PerformedSet("Goblet Squat", today - timedelta(days=2 * i), 12, 20.0)
            for i in range(capability.SIMPLE_READY_SESSIONS)]
    measured = capability.measure(sets, today)["squat"]
    assert measured["rung"] == capability.SIMPLE_ENTRY["squat"]
    assert measured["ready"] is True
    few = capability.measure(sets[:2], today)["squat"]
    assert few["ready"] is False
    # On the barbell already: no automatic stretch to front squats.
    bar = [capability.PerformedSet("Barbell Back Squat", s.day, 8, 60.0) for s in sets]
    assert capability.measure(bar, today)["squat"]["ready"] is False


def test_a_guessed_level_keeps_reachable_reps_when_the_coach_adds_the_exercise(scenario):
    """Live evals, 2026-12-03: the coach's own changes to a first plan asked a
    new account for 10-15 push-ups, past the planner's guessed-level dose. Whoever writes
    the numbers, bodyweight work at a guessed level starts at reps a beginner can reach."""
    s: Scenario = scenario("new_to_training_fat_loss")
    plan = _build(s, "monday")
    session = _first_week(s, plan)[0]
    out = s.coach_tool("propose_plan_change", {"ops": [{
        "action": "add_exercise", "session_id": session["id"],
        "exercises": [{"exercise": "Pushups", "sets": 3, "rep_low": 10, "rep_high": 15}],
    }]}, message="Add some push-ups")
    added = [p for op in out["ops"] for p in op["new_prescriptions"] or []
             if p["display_name"] == "Pushups"]
    assert added and added[0]["rep_low"] <= GUESSED_MAX_REP_LOW, out
    assert any("isn't known yet" in d for d in out.get("dropped") or []), out


def test_a_guessed_level_keeps_reachable_reps_when_the_coach_raises_them(scenario):
    """The same for an exercise already in the workout: the coach raising push-ups to
    10-15 isn't a level anyone knows yet. A number the athlete asked for stays theirs."""
    s: Scenario = scenario("home_no_kit")
    plan = _build(s, "monday")
    session, push = next(
        (x, p) for x in _first_week(s, plan) for p in x["prescriptions"]
        if (placed := capability.place(p["exercise_id"])) is not None
        and placed.family.key == "push_up" and p["rep_low"] is not None)
    op = {"ops": [{"action": "adjust", "session_id": session["id"],
                   "prescription_id": push["id"], "rep_low": 12, "rep_high": 15}]}
    out = s.coach_tool("propose_plan_change", op, message="Make it harder")
    raised = [p for o in out["ops"] for p in o["new_prescriptions"] or [] if p["id"] == push["id"]]
    assert all(p["rep_low"] <= GUESSED_MAX_REP_LOW for p in raised), out
    assert any("isn't known yet" in d for d in out["dropped"]), out
    word = push["display_name"].split()[0].lower()
    out = s.coach_tool("propose_plan_change", {**op, "asked_for": [push["display_name"]]},
                       message=f"I want 12 to 15 {word}s")
    (raised,) = [p for o in out["ops"] for p in o["new_prescriptions"] or []
                 if p["id"] == push["id"]]
    assert raised["rep_low"] == 12, out
