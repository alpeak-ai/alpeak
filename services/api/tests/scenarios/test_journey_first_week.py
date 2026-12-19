"""Journey — "my first workout is this week, and the plan knows who I am" (DESIGN.md §7
cold start, §10 rule book; onboarding plan PR C).

- The first plan starts this week: the chosen days still ahead become a short lead-in week
  (index 0) before the block's first Monday (schedule.start_this_week.v1). Today when today
  is a chosen day.
- Age shapes the plan, modestly and on the trace: from 60 an extra rep in reserve for the
  first two weeks, joint-friendly picks and a balance finisher every workout
  (age.older_adults.v1, claim older_adults_progressive); 45 to 59 a gentler first week
  (age.midlife.v1, convention). Under 45 nothing changes.
- Sex changes nothing about the exercises: no claim in the rule book backs a
  sex-specific program (sex.same_program.v1 says so on the trace).
- After "Build my plan" the reply offers "See my first workout" (opens Today).
"""

from __future__ import annotations

from datetime import date, timedelta
from itertools import pairwise

import pytest

from app import clock
from app.coach.planner import BALANCE_FINISHER, generate_plan
from app.data.exercise_db import get_catalog
from app.models import ExperienceLevel, UserModel
from app.models.profile import WEEKDAYS, PlanningInputs

from .harness import Scenario

GYM = ["barbell", "dumbbell", "machine", "cable", "kettlebell", "body only"]


def _user(**over) -> UserModel:
    base = {"goals": ["get stronger"], "experience_level": ExperienceLevel.beginner,
            "days_per_week": 3, "session_minutes": 60, "equipment": GYM,
            "constraints_asked": True}
    return UserModel(**{**base, **over})


def _plan(**over):
    return generate_plan(_user(**over), get_catalog(), weeks=4, start=date(2026, 11, 30))


def _block_weeks(plan):
    return [w for w in plan.blocks[0].weeks if w.index > 0]


def _rir(week) -> set[float]:
    return {p.intensity_value for s in week.sessions for p in s.prescriptions
            if p.intensity_type.value == "rir"}


# ------------------------------------------------------------------ age


def test_from_60_a_gentler_start_joint_friendly_picks_and_a_balance_finisher():
    # Intermediates: a beginner of any age eases in already (effort.beginner_start.v1).
    old, young = _plan(age=65, experience_level=ExperienceLevel.intermediate), \
        _plan(age=25, experience_level=ExperienceLevel.intermediate)
    o, y = _block_weeks(old), _block_weeks(young)
    # An extra rep in reserve for the first two weeks, then the usual effort.
    assert _rir(o[0]) == _rir(o[1]) == {r + 1 for r in _rir(y[0])}
    assert _rir(o[2]) == _rir(y[2])
    # A balance finisher closes every workout (deload included), then only the stretches
    # (mobility.stretches.v1); never for a 25-year-old.
    for s in old.all_sessions():
        lifts = [p for p in s.prescriptions if p.why[0].rule != "mobility.stretches.v1"]
        assert lifts[-1].exercise_id == BALANCE_FINISHER
        assert lifts[-1].why[0].rule == "age.older_adults.v1"
        assert s.prescriptions[:len(lifts)] == lifts
    assert not any(p.exercise_id == BALANCE_FINISHER
                   for s in young.all_sessions() for p in s.prescriptions)
    # Joint-friendly picks: no jumps, Olympic lifts or expert-level skills.
    catalog = get_catalog()
    for s in old.all_sessions():
        for p in s.prescriptions:
            ex = catalog.get(p.exercise_id)
            assert ex is not None
            assert ex.category not in ("plyometrics", "olympic weightlifting", "strongman")
            assert (ex.level or "") not in ("expert", "advanced")
    # On the trace, so "Why?" can show it; the session still fits the window.
    rules = [w.rule for w in old.blocks[0].why]
    assert "age.older_adults.v1" in rules and "age.older_adults.v1" not in [
        w.rule for w in young.blocks[0].why]
    text = next(w.text for w in old.blocks[0].why if w.rule == "age.older_adults.v1")
    assert "60 to 69" in text and "balance" in text
    assert all(s.estimated_minutes <= 60 for s in old.all_sessions())
    assert any(w.rule == "age.older_adults.v1" for p in o[0].sessions[0].prescriptions
               for w in p.why)


def test_45_to_59_gets_one_gentler_week_only():
    inter = ExperienceLevel.intermediate
    mid = _block_weeks(_plan(age_band="45_59", experience_level=inter))
    young = _block_weeks(_plan(age=30, experience_level=inter))
    assert _rir(mid[0]) == {r + 1 for r in _rir(young[0])}
    assert _rir(mid[1]) == _rir(young[1])
    assert not any(p.exercise_id == BALANCE_FINISHER for w in mid for s in w.sessions
                   for p in s.prescriptions)


def test_new_to_training_gets_two_easier_weeks_at_any_age():
    """A beginner keeps an extra rep in the tank for two weeks while they learn the lifts;
    at 45-59 that replaces the one easier week instead of stacking on it."""
    inter = ExperienceLevel.intermediate
    for over in ({"age": 25}, {"age_band": "45_59"}):
        new, used = _block_weeks(_plan(**over)), _block_weeks(_plan(**over, experience_level=inter))
        base = {r for r in _rir(used[2])}
        assert _rir(new[0]) == _rir(new[1]) == {r + 1 for r in base}, over
        assert _rir(new[2]) == base, over
    plan = _plan(age=25)
    assert "effort.beginner_start.v1" in [w.rule for w in plan.blocks[0].why]


@pytest.mark.parametrize("age", [None, 25, 40])
def test_under_45_or_unknown_age_changes_nothing(age):
    assert [w.rule for w in _plan(age=age).blocks[0].why if w.kind == "age"] == []


# ------------------------------------------------------------------ sex


def test_sex_does_not_change_the_exercises():
    def picks(plan):
        return [[p.exercise_id for p in s.prescriptions] for s in plan.all_sessions()]

    male, female, unsaid = _plan(sex="male"), _plan(sex="female"), _plan()
    assert picks(male) == picks(female) == picks(unsaid)
    assert [[(p.sets, p.rep_low, p.rep_high, p.intensity_value) for p in s.prescriptions]
            for s in male.all_sessions()] == [
        [(p.sets, p.rep_low, p.rep_high, p.intensity_value) for p in s.prescriptions]
        for s in female.all_sessions()]
    said = next(w for w in female.blocks[0].why if w.rule == "sex.same_program.v1")
    assert "same principles" in said.text


# ------------------------------------------------------------------ start this week


@pytest.mark.parametrize("today, first, lead_in", [
    (date(2026, 11, 25), date(2026, 11, 25), 2),  # Wednesday: Wed and Fri this week
    (date(2026, 11, 26), date(2026, 11, 27), 1),  # Thursday: Friday this week
    (date(2026, 11, 28), date(2026, 11, 30), 0),  # Saturday: nothing left, Monday
    (date(2026, 11, 30), date(2026, 11, 30), 0),  # Monday: the block starts today
])
def test_the_plan_starts_on_the_next_chosen_day(today, first, lead_in):
    plan = generate_plan(_user(), get_catalog(), weeks=4, from_day=today)
    sessions = sorted(plan.all_sessions(), key=lambda s: s.date)
    assert sessions[0].date == first
    weeks = plan.blocks[0].weeks
    short = [w for w in weeks if w.index == 0]
    assert len(short[0].sessions) == lead_in if lead_in else not short
    assert len(_block_weeks(plan)) == 4, "the block keeps its full weeks"
    if lead_in:
        assert all(s.date < date(2026, 11, 30) for s in short[0].sessions)
        assert any(w.rule == "schedule.start_this_week.v1" for w in short[0].sessions[0].why)


@pytest.mark.parametrize("today, firsts", [
    (date(2026, 11, 25), [date(2026, 11, 25), date(2026, 11, 27)]),  # Wednesday: a spread day
    (date(2026, 11, 24), [date(2026, 11, 24), date(2026, 11, 27)]),  # Tuesday: today, not Wednesday
    (date(2026, 11, 26), [date(2026, 11, 26)]),  # Thursday: today instead of Friday
    (date(2026, 11, 28), [date(2026, 11, 28)]),  # Saturday: today, two days before Monday
    (date(2026, 11, 29), []),  # Sunday: Monday is tomorrow, nothing added
])
def test_any_day_works_starts_today_on_a_first_plan(today, firsts):
    # "Any days work" (no chosen days) on a first plan: the first workout is today, with a
    # day's rest before the next one (schedule.start_today.v1).
    plan = generate_plan(_user(), get_catalog(), weeks=4, from_day=today, start_today=True)
    short = [w for w in plan.blocks[0].weeks if w.index == 0]
    assert [s.date for s in short[0].sessions] == firsts if firsts else not short
    sessions = sorted(plan.all_sessions(), key=lambda s: s.date)
    assert all((b.date - a.date).days >= 2 for a, b in pairwise(sessions))
    if firsts and firsts[0] == today and today.weekday() not in (0, 2, 4):
        assert any(w.rule == "schedule.start_today.v1" for w in short[0].sessions[0].why)
    # Chosen days keep their days; a later plan (start_today off) keeps the spread.
    chosen = generate_plan(_user(), get_catalog(), weeks=4, from_day=today, start_today=True,
                           inputs=PlanningInputs(training_days=["Monday", "Wednesday", "Friday"]))
    assert all(s.date.weekday() in (0, 2, 4) for s in chosen.all_sessions())
    later = generate_plan(_user(), get_catalog(), weeks=4, from_day=today)
    assert all(s.date.weekday() in (0, 2, 4) for s in later.all_sessions())


def test_the_plan_built_from_setup_starts_today_on_a_chosen_day_and_offers_today(scenario):
    s: Scenario = scenario("steady_intermediate")
    today = clock.today()
    days = sorted({today.weekday(), (today.weekday() + 2) % 7, (today.weekday() + 4) % 7})
    answers = {
        "goal": ("get_stronger",), "experience": ("some",), "age": ("60_69",),
        "sex": ("female",), "activity": ("light",), "body": ("skip",), "days_per_week": ("3",),
        "training_days": tuple(WEEKDAYS[d].lower() for d in days),
        "session_minutes": ("45",), "equipment": ("full_gym",), "injuries": ("none",),
    }
    built: dict = {}
    for _ in range(14):
        q = s.onboarding()["question"]
        if q is None:
            break
        built = s.tap(q["step"], *answers[q["step"]])
    # The last answer builds the plan: no recap to confirm.
    assert built["created_plan"] is True
    assert "First workout: **today**" in built["reply"]
    assert built["quick_replies"][0] == {"label": "See my first workout", "action": "open_today",
                                         "card": False}
    plan = s.plan(built["plan_id"])
    first = min(date.fromisoformat(x["date"]) for b in plan["blocks"] for w in b["weeks"]
                for x in w["sessions"])
    assert first == today
    monday = today + timedelta(days=(7 - today.weekday()) % 7 or 7)
    blocks = [w for w in plan["blocks"][0]["weeks"] if w["index"] > 0]
    assert date.fromisoformat(blocks[0]["sessions"][0]["date"]) >= monday - timedelta(days=7)
    assert s.client.get("/usage").json()["event_count"] == 0
