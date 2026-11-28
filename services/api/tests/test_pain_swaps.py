"""Pain swaps survive made-up ids and refused picks (DESIGN.md §7 short loop).

Live recheck (Mistral coach): for "my knee hurts on lunges" / "sharp shoulder pain" the
coach wrote its own prescription_ids ("deadlift_monday_3011") so every swap was dropped,
then picked substitutes that load the protected region, ran out of tool rounds and gave no
card. The disposer now resolves an unknown id to the plan exercise it names, and a refused
pick comes back with safe alternatives to choose from.

Real catalog, real planner; no mocks.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.coach import adaptation, planner, session_edit
from app.coach.adaptation import ShortLoopOp, ShortLoopProposal, _resolve_short_loop
from app.data.exercise_db import get_catalog
from app.models import DiffOpType, UserModel

TODAY = date(2026, 11, 25)  # Wednesday; sessions Mon 30 Nov, Wed 2 Dec, Fri 4 Dec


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


def _context(plan, catalog, injuries=()):
    return adaptation.short_loop_context(plan, catalog, injuries=list(injuries), on=TODAY)


def _session(context, weekday):
    return next(s for s in context["sessions"] if s["weekday"] == weekday)


def _presc(session, name):
    return next(p for p in session["prescriptions"] if p["exercise"] == name)


def _dispose(plan, catalog, user, context, *ops, injuries=()):
    notes: list[str] = []
    diff = _resolve_short_loop(
        plan, catalog, ShortLoopProposal(is_edit=True, ops=list(ops)), context,
        injuries=tuple(injuries), user=user, notes=notes, today=TODAY,
    )
    return diff, notes


def test_an_invented_id_naming_the_exercise_and_day_is_resolved(plan, catalog, user):
    context = _context(plan, catalog, ["lower back"])
    monday = _session(context, "Monday")
    rdl = _presc(monday, "Romanian Deadlift")
    diff, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="swap", prescription_id="deadlift_monday_3011"),
        injuries=["lower back"],
    )
    swaps = [o for o in diff.ops if o.op == DiffOpType.swap_exercise]
    assert [o.prescription_id for o in swaps] == [rdl["prescription_id"]], notes
    assert swaps[0].session_id == monday["session_id"]


def test_the_exercise_name_resolves_when_the_id_is_wrong(plan, catalog, user):
    context = _context(plan, catalog)
    wednesday = _session(context, "Wednesday")
    press = _presc(wednesday, "Seated Dumbbell Shoulder Press")
    diff, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="remove", session_id=wednesday["session_id"],
                    prescription_id="p_42", exercise="Seated Dumbbell Shoulder Press"),
    )
    assert diff.ops, notes
    kept = [p.display_name for p in diff.ops[0].new_prescriptions or []]
    assert press["exercise"] not in kept and len(kept) == 4


def test_a_catalog_exercise_id_resolves_to_its_prescription(plan, catalog, user):
    context = _context(plan, catalog)
    monday = _session(context, "Monday")
    squat = next(p for s in plan.all_sessions() if s.id == monday["session_id"]
                 for p in s.prescriptions if p.display_name == "Barbell Back Squat")
    diff, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="ease", session_id=monday["session_id"],
                    prescription_id=squat.exercise_id),
    )
    assert [o.prescription_id for o in diff.ops] == [squat.id], notes


def test_an_ambiguous_or_unmatched_id_is_dropped_with_the_real_ids(plan, catalog, user):
    context = _context(plan, catalog)
    monday = _session(context, "Monday")
    diff, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="swap", session_id=monday["session_id"],
                    prescription_id="barbell_monday_1"),  # squat, bench and row all match
        ShortLoopOp(action="swap", session_id=monday["session_id"],
                    prescription_id="zercher_carry_9"),
    )
    assert diff.ops == []
    assert len(notes) == 2
    assert all(_presc(monday, "Lat Pulldown")["prescription_id"] in n for n in notes)


def test_a_refused_swap_lists_safe_alternatives(plan, catalog, user):
    context = _context(plan, catalog, ["shoulder"])
    wednesday = _session(context, "Wednesday")
    press = _presc(wednesday, "Seated Dumbbell Shoulder Press")
    diff, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="swap", prescription_id=press["prescription_id"],
                    swap_to="Barbell Shoulder Press"),
        injuries=["shoulder"],
    )
    assert diff.ops == []
    (note,) = notes
    assert "protect" in note and "pick one as swap_to" in note
    names = note.split("these pass for", 1)[1].split(":", 1)[1].split("(pick")[0]
    screen = session_edit.Screen.for_user(user, injuries=("shoulder",))
    for name in [n.strip() for n in names.split(",")]:
        ex = session_edit.resolve_name(catalog, name)
        assert ex is not None and screen.why_not(ex) is None, name


def test_the_listed_alternative_goes_through_on_the_next_round(plan, catalog, user):
    """The point of the list: the model's next pick from it lands on the card."""
    context = _context(plan, catalog, ["knee"])
    friday = _session(context, "Friday")
    leg_press = _presc(friday, "Leg Press")  # the day-3 squat slot
    _, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="swap", prescription_id=leg_press["prescription_id"],
                    swap_to="Reverse Lunge"),
        injuries=["knee"],
    )
    pick = notes[0].split("these pass for", 1)[1].split(":", 1)[1].split(",")[0].strip()
    diff, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="swap", prescription_id=leg_press["prescription_id"], swap_to=pick),
        injuries=["knee"],
    )
    assert [o.new_display_name for o in diff.ops] == [pick], notes


def test_set_exercises_keeps_an_exercise_named_by_an_invented_id(plan, catalog, user):
    context = _context(plan, catalog, ["knee"])
    friday = _session(context, "Friday")
    diff, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="set_exercises", session_id=friday["session_id"], exercises=[
            session_edit.ExerciseSpec(prescription_id="machine_chest_press_friday"),
            session_edit.ExerciseSpec(prescription_id="chest_supported_row_fri"),
            session_edit.ExerciseSpec(exercise="Reverse Lunge"),
        ]),
        injuries=["knee"],
    )
    (op,) = diff.ops
    assert [p.display_name for p in op.new_prescriptions or []] == [
        "Machine Chest Press", "Chest-Supported Dumbbell Row",
    ]
    left_out = [n for n in notes if n.startswith("left out Reverse Lunge")]
    assert left_out and "these pass instead:" in left_out[0], notes


def test_overhead_press_names_the_shoulder_press(plan, catalog, user):
    context = _context(plan, catalog, ["shoulder"])
    wednesday = _session(context, "Wednesday")
    press = _presc(wednesday, "Seated Dumbbell Shoulder Press")
    diff, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="remove", session_id=wednesday["session_id"],
                    prescription_id="overhead_press"),
        injuries=["shoulder"],
    )
    assert diff.ops, notes
    assert press["exercise"] not in [p.display_name for p in diff.ops[0].new_prescriptions or []]


@pytest.mark.parametrize("ref", ["2026-12-02", "full_body_wednesday", "Wednesday 2026-12-02"])
def test_a_session_named_by_date_or_weekday_resolves(plan, catalog, user, ref):
    """Recheck traces: set_exercises with session_id '2026-12-02' / 'full_body_wednesday'
    was dropped two or three times per turn before the coach called get_plan."""
    context = _context(plan, catalog, ["shoulder"])
    wednesday = _session(context, "Wednesday")
    keep = [p["prescription_id"] for p in wednesday["prescriptions"]
            if p["exercise"] != "Seated Dumbbell Shoulder Press"]
    diff, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="set_exercises", session_id=ref, exercises=[
            session_edit.ExerciseSpec(prescription_id=pid) for pid in keep
        ]),
        injuries=["shoulder"],
    )
    assert [o.session_id for o in diff.ops] == [wednesday["session_id"]], notes


def test_a_day_with_no_session_lists_the_real_ones(plan, catalog, user):
    context = _context(plan, catalog)
    diff, notes = _dispose(
        plan, catalog, user, context,
        ShortLoopOp(action="set_exercises", session_id="2026-11-26",
                    exercises=[session_edit.ExerciseSpec(exercise="Push-Up")]),
    )
    assert diff.ops == []
    (note,) = notes
    assert "upcoming sessions (session_id): Mon 30 Nov = " in note
    assert _session(context, "Monday")["session_id"] in note
