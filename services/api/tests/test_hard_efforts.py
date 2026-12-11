"""Short hard efforts (HIIT) inside the programme (rule cardio.hard_efforts.v1).

Thib (2026-12-10) picked HIIT inside the programme, not a HIIT track: a few minutes of
short hard efforts at the end of some workouts for people getting fitter or losing fat, and
for anyone who asks, whatever their goal. After the lifting, never the day before a leg
workout, low-impact by default, their own HIIT class counted. Fixed dates: the planner
takes `start`.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.coach import hard_efforts, plan_brief, planner, safety
from app.coach.plan_brief import PlanBrief
from app.data.exercise_db import get_catalog
from app.models import CoachNote, Prescription, UserModel
from app.models.effort import cue

MONDAY = date(2026, 12, 14)
GYM = ["barbell", "dumbbell", "machine", "cable", "body only"]
HOME = ["body only", "dumbbell"]
RULE_IDS = {hard_efforts.RULE.id, hard_efforts.FAT_LOSS_RULE}
HIIT = PlanBrief(focus=("hiit",))


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


@pytest.fixture(autouse=True)
def switched_on(monkeypatch):
    """Members get it once the "hard_efforts" feature is on (admins only by default)."""
    monkeypatch.setenv("FEATURE_HARD_EFFORTS", "on")


def _plan(catalog, goal="get fitter", brief=None, inputs=None, **kw):
    user = UserModel(
        user_id="u",
        days_per_week=kw.pop("days", 3),
        goals=[goal],
        equipment=kw.pop("equipment", GYM),
        session_minutes=kw.pop("minutes", 45),
        **kw,
    )
    return planner.generate_plan(user, catalog, start=MONDAY, brief=brief, inputs=inputs)


def _hard(session) -> list[Prescription]:
    return [p for p in session.prescriptions if p.why and p.why[0].rule in RULE_IDS]


def _regular_week(plan):
    return next(w for w in plan.blocks[0].weeks if not w.is_deload and w.index > 1)


def test_getting_fitter_ends_every_other_workout_with_hard_efforts(catalog):
    plan = _plan(catalog)
    week = _regular_week(plan)
    kinds = ["hard" if _hard(s) else "steady" for s in week.sessions]
    assert kinds == ["steady", "hard", "steady"], kinds
    [p] = _hard(week.sessions[1])
    assert p.keep_moving and not p.steady_cardio
    assert p.why[0].variant == "fitness"
    # Last in the workout: after the lifting.
    assert week.sessions[1].prescriptions[-1] is p
    assert any(w.rule == hard_efforts.RULE.id for w in plan.blocks[0].why)


def test_a_lighter_week_stays_steady(catalog):
    plan = _plan(catalog)
    for week in plan.blocks[0].weeks:
        if week.is_deload:
            assert not any(_hard(s) for s in week.sessions)


def test_never_the_day_before_a_leg_workout(catalog):
    # Upper/lower on Mon, Tue, Thu, Fri: Monday's (upper) would be the day before
    # Tuesday's legs, so the hard efforts go elsewhere.
    for days in (4, 5):
        plan = _plan(catalog, days=days)
        for week in plan.blocks[0].weeks:
            sessions = week.sessions
            for i, s in enumerate(sessions):
                if not _hard(s) or i + 1 >= len(sessions):
                    continue
                nxt = sessions[i + 1]
                assert (nxt.date - s.date).days > 1 or nxt.focus == "upper_body", (
                    days,
                    s.date,
                    nxt.date,
                    nxt.focus,
                )


def test_slots_move_off_the_day_before_legs_or_a_hard_class():
    # Mon upper, Tue lower, Thu upper, Fri lower: slot 1 (Tue) fits, slot 3 (Fri) too.
    types = ["upper", "lower", "upper", "lower"]
    assert hard_efforts.slots([0, 1, 3, 4], types, goal_kind="fitness") == [1, 3]
    # A hard class on Saturday: not on Friday any more, Thursday is the day before Friday's
    # legs and Monday next to Tuesday's, so it's left out.
    assert hard_efforts.slots([0, 1, 3, 4], types, goal_kind="fitness", hard_class_days=[5]) == [1]
    # Their own HIIT counts: one fewer.
    assert hard_efforts.slots([0, 2, 4], ["full"] * 3, goal_kind="fitness", own=1) == []
    # Building muscle: none unless asked; prefers steady: none at all.
    assert hard_efforts.slots([0, 2, 4], ["full"] * 3, goal_kind="muscle") == []
    assert hard_efforts.slots([0, 2, 4], ["full"] * 3, goal_kind="muscle", asked=True) == [1]
    assert hard_efforts.slots([0, 2, 4], ["full"] * 3, goal_kind="fat_loss", steady=True) == []


def test_anyone_who_asks_gets_them_whatever_the_goal(catalog):
    plan = _plan(catalog, goal="build muscle", brief=HIIT)
    week = _regular_week(plan)
    hard = [s for s in week.sessions if _hard(s)]
    assert len(hard) == 1
    assert _hard(hard[0])[0].why[0].variant == "asked"
    # Building muscle has no steady cardio: the other workouts end with the lifting.
    for s in week.sessions:
        if s not in hard:
            assert not any(catalog.get(p.exercise_id).category == "cardio" for p in s.prescriptions)
    assert any(w.variant == "block_asked" for w in plan.blocks[0].why)


def test_at_home_the_hard_efforts_are_a_low_impact_circuit(catalog):
    plan = _plan(catalog, goal="lose fat", equipment=HOME)
    session = next(s for s in _regular_week(plan).sessions if _hard(s))
    moves = [p for p in session.prescriptions if hard_efforts.in_circuit(p)]
    assert len(moves) == hard_efforts.RULE["circuit_moves"]
    assert {p.superset_group for p in moves} == {hard_efforts.CIRCUIT_TAG}
    assert session.prescriptions[-len(moves) :] == moves
    for p in moves:
        assert p.work_seconds == 40 and p.sets >= 2
        assert p.exercise_id in hard_efforts.RULE["circuit_picks"]
        assert "jump" not in p.display_name.lower() and p.exercise_id != "burpee"
        assert not p.keep_moving and not p.steady_cardio
        assert cue(p) == "Hard for 40 s: you can only say a few words"
    # 20 s between moves, a minute between rounds.
    assert [p.rest_after_seconds for p in moves[:-1]] == [20] * (len(moves) - 1)
    assert moves[-1].rest_seconds == 60
    # A few minutes, inside the workout's time.
    assert session.estimated_minutes <= 45


def test_asked_with_a_cardio_machine_alternates_intervals_and_circuits(catalog):
    plan = _plan(catalog, goal="build muscle", days=4, brief=HIIT)
    hard = [s for s in _regular_week(plan).sessions if _hard(s)]
    kinds = ["circuit" if hard_efforts.in_circuit(_hard(s)[0]) else "intervals" for s in hard]
    assert kinds == ["intervals", "circuit"], kinds


def test_circuits_are_not_hard_sets(catalog):
    plan = _plan(catalog, goal="lose fat", equipment=HOME, days=4)
    # No muscle counted for the circuit moves, and no recovery clash from them.
    for p in (
        p for s in plan.all_sessions() for p in s.prescriptions if hard_efforts.in_circuit(p)
    ):
        assert not catalog.get(p.exercise_id).primary_muscles
    assert safety.validate_plan(plan, catalog) == []


@pytest.mark.parametrize(
    "who",
    [
        {"age": 67},
        {"life_stage": "after_birth"},
    ],
)
def test_no_circuit_from_60_or_after_a_birth(catalog, who):
    plan = _plan(catalog, goal="get fitter", equipment=HOME, **who)
    assert not any(hard_efforts.in_circuit(p) for s in plan.all_sessions() for p in s.prescriptions)


def test_preferring_steady_cardio_means_none(catalog):
    plan = _plan(catalog, goal="lose fat", brief=PlanBrief(focus=("steady_cardio",)))
    assert not any(_hard(s) for s in plan.all_sessions())
    assert any(w.variant == "block_steady" for w in plan.blocks[0].why)


def test_their_own_hiit_class_counts(catalog):
    brief = PlanBrief(own_activity=("HIIT class on Tuesdays",))
    plan = _plan(catalog, brief=brief)
    assert not any(_hard(s) for s in plan.all_sessions())
    assert any(w.variant == "block_own" for w in plan.blocks[0].why)


def test_newest_cardio_preference_wins():
    notes = [
        CoachNote(kind="goal_detail", text="Likes HIIT", focus="hiit"),
        CoachNote(kind="goal_detail", text="Wants better posture", focus="posture"),
        CoachNote(kind="goal_detail", text="Prefers steady cardio", focus="steady_cardio"),
    ]
    assert plan_brief.from_notes(notes).focus == ("posture", "steady_cardio")
    assert plan_brief.from_notes(notes[:2]).focus == ("posture", "hiit")


def test_jumping_versions_exist_for_those_who_ask(catalog):
    for i in ("jumping_jacks", "burpee"):
        ex = catalog.get(i)
        assert ex is not None and ex.category == "cardio" and ex.garmin_exercise_name
        assert i not in hard_efforts.RULE["circuit_picks"]


def test_switched_off_only_the_fat_loss_intervals_stay(catalog, monkeypatch):
    monkeypatch.setenv("FEATURE_HARD_EFFORTS", "off")
    fitter = _regular_week(_plan(catalog, brief=HIIT))
    assert not any(_hard(s) for s in fitter.sessions)
    fat_loss = _plan(catalog, goal="lose fat", equipment=HOME)
    week = _regular_week(fat_loss)
    kinds = ["hard" if _hard(s) else "steady" for s in week.sessions]
    assert kinds == ["steady", "hard", "steady"], kinds
    assert not any(hard_efforts.in_circuit(p) for s in week.sessions for p in s.prescriptions)
    assert not any(w.rule == hard_efforts.RULE.id for w in fat_loss.blocks[0].why)


def test_admins_try_it_first():
    from app import features

    f = features.get("hard_efforts")
    assert f is not None and f.default == "admins"
