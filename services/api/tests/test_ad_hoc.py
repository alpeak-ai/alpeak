"""Ad hoc sessions: placement, moves, and free-text exercise names (DESIGN.md §7).

Real catalog, real planner, real validator; no mocks.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.coach import ad_hoc, planner
from app.coach.adaptation import ShortLoopOp, ShortLoopProposal, _resolve_short_loop, apply_diff
from app.data.exercise_db import get_catalog
from app.models import DiffOp, DiffOpType, PlanDiff, UserModel

TODAY = date(2026, 11, 25)  # a Wednesday; the block starts Monday Nov 30


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


@pytest.fixture
def user() -> UserModel:
    return UserModel(
        days_per_week=3, goals=["hypertrophy"],
        equipment=["barbell", "dumbbell", "cable", "machine", "body only"],
    )


@pytest.fixture
def plan(user, catalog):
    return planner.generate_plan(user, catalog, weeks=4, start=TODAY)


@pytest.mark.parametrize(("said", "expected"), [
    ("reverse lunges", "Reverse Lunge"),
    ("lat pulldowns", "Lat Pulldown"),
    ("dumbbell chest press", "Dumbbell Bench Press"),
    ("shoulder cable lateral raises", "Cable Seated Lateral Raise"),
    ("RDL", "Romanian Deadlift"),
    ("Barbell Bench Press", "Barbell Bench Press"),
])
def test_free_text_exercise_names_resolve_to_the_catalog(catalog, said, expected):
    ex = ad_hoc.resolve_exercise(catalog, said)
    assert ex is not None and ex.name == expected


def test_unknown_exercise_name_is_not_guessed(catalog):
    assert ad_hoc.resolve_exercise(catalog, "underwater basket weaving") is None


def test_days_before_the_block_go_in_lead_in_weeks(plan, user, catalog):
    assert plan.start_date() == date(2026, 11, 30)
    thursday = ad_hoc.build_session(plan, user, catalog, date(2026, 11, 26))
    earlier = ad_hoc.build_session(plan, user, catalog, date(2026, 11, 18))
    ad_hoc.place_session(plan, thursday)
    ad_hoc.place_session(plan, earlier)

    weeks = plan.blocks[0].weeks
    assert [w.index for w in weeks[:3]] == [-1, 0, 1]
    assert weeks[1].sessions == [thursday] and thursday.ad_hoc
    assert plan.start_date() == date(2026, 11, 30), "extra sessions don't move the block"


def test_a_day_inside_the_block_joins_that_week(plan, user, catalog):
    tuesday = date(2026, 12, 1)
    extra = ad_hoc.build_session(plan, user, catalog, tuesday)
    ad_hoc.place_session(plan, extra)
    week1 = plan.blocks[0].weeks[0]
    assert week1.index == 1 and extra in week1.sessions
    assert [s.date for s in week1.sessions] == sorted(s.date for s in week1.sessions)


def test_a_day_after_the_block_is_refused(plan):
    with pytest.raises(ad_hoc.AdHocError, match="after the current block"):
        ad_hoc.check_placeable(plan, date(2027, 2, 1))


def test_move_proposal_reschedules_a_session(plan, catalog, user):
    wednesday = plan.blocks[0].weeks[0].sessions[1]
    thursday = wednesday.date + timedelta(days=1)
    context = {"sessions": [{"session_id": s.id, "prescriptions": []} for s in plan.all_sessions()]}
    proposal = ShortLoopProposal(ops=[
        ShortLoopOp(session_id=wednesday.id, action="move", date=thursday.isoformat()),
    ])
    diff = _resolve_short_loop(plan, catalog, proposal, context, user=user, today=TODAY)
    assert [op.op for op in diff.ops] == [DiffOpType.move_session]

    moved = apply_diff(plan, diff, catalog)
    (s,) = [x for x in moved.all_sessions() if x.id == wednesday.id]
    assert s.date == thursday


def test_apply_skips_an_add_whose_day_was_taken_since_the_preview(plan, user, catalog):
    monday = plan.start_date()
    assert monday is not None
    extra = ad_hoc.build_session(plan, user, catalog, monday)
    diff = PlanDiff(ops=[DiffOp(op=DiffOpType.add_session, new_date=monday, new_session=extra)])
    after = apply_diff(plan, diff, catalog)
    assert len(after.all_sessions()) == len(plan.all_sessions())


# ------------------------------------------------------------------ day names → dates
@pytest.mark.parametrize(("said", "expected"), [
    ("thursday", date(2026, 11, 26)),
    ("Saturday", date(2026, 11, 28)),
    ("this saturday", date(2026, 11, 28)),
    ("wednesday", TODAY),
    ("today", TODAY),
    ("tomorrow", date(2026, 11, 26)),
    ("monday", date(2026, 11, 30)),
    ("tuesday", date(2026, 12, 1)),
    ("next thursday", date(2026, 12, 3)),
    ("jeudi", date(2026, 11, 26)),
    ("2026-11-28", date(2026, 11, 28)),
])
def test_days_the_athlete_names_map_to_the_right_dates(said, expected):
    assert ad_hoc.resolve_day(said, TODAY) == expected


@pytest.mark.parametrize(("said", "expected"), [
    ("yesterday", date(2026, 11, 24)),
    ("tuesday", date(2026, 11, 24)),
    ("monday", date(2026, 11, 23)),
    ("last friday", date(2026, 11, 20)),
])
def test_past_days_map_backwards(said, expected):
    assert ad_hoc.resolve_day(said, TODAY, past=True) == expected


def test_the_weekday_wins_over_a_miscounted_date():
    # The live failure: "Thursday (Nov 27)" when Nov 27 is a Friday.
    day, note = ad_hoc.resolve_op_day("thursday", "2026-11-27", TODAY)
    assert day == date(2026, 11, 26)
    assert note is not None and "Friday" in note


def test_add_session_proposal_uses_the_named_day(plan, catalog, user):
    proposal = ShortLoopProposal(ops=[
        ShortLoopOp(action="add_session", day="thursday", date="2026-11-27"),
        ShortLoopOp(action="add_session", day="saturday", date="2026-11-29"),
    ])
    diff = _resolve_short_loop(plan, catalog, proposal, {"sessions": []}, user=user, today=TODAY)
    assert [op.new_date for op in diff.ops] == [date(2026, 11, 26), date(2026, 11, 28)]
    assert [op.rationale for op in diff.ops] == [
        "Add a full body session on Thursday 26 Nov",
        "Add a full body session on Saturday 28 Nov",
    ]


# ------------------------------------------------------------------ exercise choice
def _with_tuesday_workout(plan, catalog):
    session, _, _ = ad_hoc.logged_session(
        plan, catalog, date(2026, 11, 24),
        [{"name": n} for n in ("reverse lunges", "lat pulldowns", "dumbbell chest press",
                               "shoulder cable lateral raises")],
        today=TODAY,
    )
    ad_hoc.place_session(plan, session)
    return session


def test_extra_sessions_build_around_the_workout_already_done(plan, user, catalog):
    tuesday = _with_tuesday_workout(plan, catalog)
    done = {p.exercise_id for p in tuesday.prescriptions}

    thursday = ad_hoc.build_session(plan, user, catalog, date(2026, 11, 26))
    ad_hoc.place_session(plan, thursday)
    saturday = ad_hoc.build_session(plan, user, catalog, date(2026, 11, 28))

    thu = [catalog.get(p.exercise_id) for p in thursday.prescriptions]
    sat = [catalog.get(p.exercise_id) for p in saturday.prescriptions]
    assert all(e is not None for e in thu + sat)
    # Nothing from Tuesday comes back, and the two extras don't repeat each other.
    assert not done & {p.exercise_id for p in thursday.prescriptions + saturday.prescriptions}
    assert not {p.exercise_id for p in thursday.prescriptions} & {
        p.exercise_id for p in saturday.prescriptions
    }
    # Tuesday was lunge / pulldown / press: Thursday leads with what wasn't trained.
    patterns = [e.movement_pattern.value for e in thu if e and e.movement_pattern]
    assert patterns[:3] == ["squat", "hinge", "horizontal_pull"], patterns
    # Familiar staples from the athlete's own plan, not catalog oddities.
    planned = {p.exercise_id for s in plan.all_sessions() if not s.ad_hoc for p in s.prescriptions}
    assert sum(p.exercise_id in planned for p in thursday.prescriptions) >= 4
    # A full-body extra isn't a leg day.
    lower = {"squat", "hinge", "lunge"}
    for s in (thu, sat):
        assert sum(1 for e in s if e and e.movement_pattern and e.movement_pattern.value in lower) <= 2


def test_a_week_emptied_of_its_workouts_still_takes_one_back():
    """Every workout of a week moved out, then one put back: the empty week still knows
    its Monday (from its index), instead of "after the current block ends"."""
    from datetime import date, timedelta

    from app.coach import ad_hoc
    from app.models import Block, Plan, Session, Week

    def day(d: date) -> Session:
        return Session(id=f"s{d.isoformat()}", date=d, focus="full_body", prescriptions=[])

    mon = date(2026, 12, 7)
    plan = Plan(id="p", user_id="u", title="t", blocks=[Block(id="b", name="b", goal="g", weeks=[
        Week(index=1, sessions=[day(mon), day(mon + timedelta(days=2))]),
        Week(index=2, sessions=[day(mon + timedelta(days=7)), day(mon + timedelta(days=9))]),
    ])])
    moved = [ad_hoc.remove_session(plan, s.id) for s in list(plan.blocks[0].weeks[0].sessions)]
    assert plan.blocks[0].weeks[0].sessions == []
    back = moved[0].model_copy(update={"date": mon + timedelta(days=1)})
    ad_hoc.place_session(plan, back)
    assert [s.date for s in plan.blocks[0].weeks[0].sessions] == [mon + timedelta(days=1)]
