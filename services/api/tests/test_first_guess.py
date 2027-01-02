"""A weight on every lift from the first workout (load.first_guess.v2): with nothing known
(no history, no weight given, nothing logged) a weighted lift still gets a first guess to
start from, worked out for the person (body weight, sex, level, age), in a weight the
equipment comes in, shown as a guess and never stored as a starting weight.

The sweep at the bottom checks every weighted exercise in the catalog for a grid of people
and every test persona: a plausible weight, in real equipment steps, that moves the right
way with strength (a 6 kg lat pulldown for a grown man was the bug that started this)."""

from __future__ import annotations

from datetime import date
from itertools import product

import pytest

from app.coach.planner import generate_plan
from app.coach.safety import _TRICEPS_PRESSES
from app.coach.start_loads import _PART_EXTENSION, first_guess, loadable, stamp_guesses
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import Actual, ExperienceLevel, IntensityType, Prescription, UserModel

from .scenarios.personas import PERSONAS

GUESSED = {"barbell", "dumbbell", "kettlebell", "machine", "cable"}
KETTLEBELLS = {4, 6, 8, 10, 12, 14, 16, 20, 24, 28, 32, 36, 40, 48}
LEVELS = list(ExperienceLevel)


def _user(**over) -> UserModel:
    return UserModel(**{"user_id": "u1", "goals": ["get stronger"],
                        "experience_level": ExperienceLevel.beginner, "days_per_week": 3,
                        "session_minutes": 60, "constraints_asked": True,
                        "equipment": ["barbell", "dumbbell", "machine", "cable", "kettlebell",
                                      "body only"], **over})


def _plan(equipment: list[str] | None = None, **over):
    user = _user(**({"equipment": equipment} if equipment else {}), **over)
    return generate_plan(user, get_catalog(), weeks=4, start=date(2026, 11, 30))


def _rx(ex_id: str, rep_low: int = 8, rir: float = 2) -> Prescription:
    ex = get_catalog().get(ex_id)
    assert ex is not None
    return Prescription(exercise_id=ex_id, display_name=ex.name, rep_low=rep_low,
                        rep_high=rep_low + 4, intensity_type=IntensityType.rir,
                        intensity_value=rir)


def _guess(ex_id: str, rep_low: int = 8, rir: float = 2, **who) -> float:
    kg = first_guess(_rx(ex_id, rep_low, rir), _user(**who) if who else None)
    assert kg is not None, ex_id
    return kg


@pytest.mark.parametrize("equipment", [
    ["barbell", "dumbbell", "machine", "cable", "kettlebell", "body only"],
    ["dumbbell"], ["kettlebell", "bands"], ["machine", "cable"],
])
def test_every_weighted_lift_has_a_weight_to_start_from(equipment):
    catalog = get_catalog()
    for s in _plan(equipment).all_sessions():
        for p in s.prescriptions:
            ex = catalog.get(p.exercise_id)
            assert ex is not None
            if loadable(p) and ex.equipment in GUESSED:
                assert p.guess_kg is not None and p.guess_kg > 0, p.display_name
                assert p.start_kg is None
            else:
                assert p.guess_kg is None, p.display_name


def test_a_known_weight_replaces_the_guess():
    plan = _plan(["dumbbell"])
    p = next(p for s in plan.all_sessions() for p in s.prescriptions if p.guess_kg)
    p.start_kg = 14.0
    assert first_guess(p) is None and p.guess_kg is None
    assert p.model_dump()["guess_kg"] is None


def test_the_guess_is_sent_with_the_plan():
    plan = _plan(["dumbbell"])
    dumped = plan.model_dump(mode="json")
    guesses = [p["guess_kg"] for b in dumped["blocks"] for w in b["weeks"]
               for s in w["sessions"] for p in s["prescriptions"]]
    assert any(g for g in guesses)


def test_a_lat_pulldown_fits_the_person():
    """The bug: 6 kg on a lat pulldown. Evidence-shaped ranges for 3 x 8-12, 2 in the tank."""
    assert 25 <= _guess("lat_pulldown", sex="male", body_mass_kg=80) <= 45
    assert 40 <= _guess("lat_pulldown", sex="male", body_mass_kg=80,
                        experience_level=ExperienceLevel.intermediate) <= 65
    assert 10 <= _guess("lat_pulldown", sex="female", body_mass_kg=60) <= 25
    assert 15 <= _guess("lat_pulldown") <= 35  # nothing said about them


def test_other_anchor_lifts_fit_the_person():
    assert 3 <= _guess("dumbbell_bicep_curl", sex="female", body_mass_kg=60) <= 8
    assert 50 <= _guess("barbell_full_squat", 5, 2, sex="male", body_mass_kg=80,
                        experience_level=ExperienceLevel.intermediate) <= 95
    assert 50 <= _guess("leg_press", sex="male", body_mass_kg=80) <= 130


def test_a_press_led_by_the_triceps_is_guessed_as_a_press():
    """The bug: 10 kg on a close-grip dumbbell press, as for a curl, next to 24 kg on the
    incline press. A little under the usual press on the same equipment, never near half."""
    usual = {"dumbbell": "dumbbell_bench_press", "barbell": "barbell_bench_press_medium_grip"}
    who = {"sex": "male", "body_mass_kg": 80, "experience_level": ExperienceLevel.advanced}
    checked = 0
    for ex_id in _TRICEPS_PRESSES - _PART_EXTENSION:
        ex = get_catalog().get(ex_id)
        assert ex is not None
        if ex.equipment in usual and not ex.unilateral:
            press = _guess(usual[ex.equipment], **who)
            assert 0.8 * press <= _guess(ex_id, **who) <= press, ex_id
            checked += 1
    assert checked >= 6


def test_every_row_is_guessed_as_a_row():
    for ex in get_catalog().all():
        if "row" in ex.name.lower().split() and ex.equipment in GUESSED and ex.primary_muscles:
            assert ex.mechanic == "compound", ex.id


def _with_incline(kg: float, *others: str):
    """A plan whose only known weight is the incline dumbbell press, and `others` with none."""
    plan = _plan()
    session = plan.all_sessions()[0]
    incline = _rx("incline_dumbbell_press")
    incline.start_kg = kg
    session.prescriptions = [incline, *(_rx(i) for i in others)]
    for s in plan.all_sessions()[1:]:
        s.prescriptions = []
    return plan, session.prescriptions[1:]


def test_a_known_weight_on_a_similar_lift_moves_the_guess():
    """Someone who said "beginner" but presses 24 kg dumbbells starts a close-grip press near
    that, and a lighter presser lower; a lift of another kind stays as it was."""
    user = _user(sex="male", body_mass_kg=80)
    got = {}
    for kg in (8, 24):
        plan, (close, curl, row) = _with_incline(
            kg, "close_grip_dumbbell_press", "dumbbell_bicep_curl", "bent_over_two_dumbbell_row")
        stamp_guesses(plan, user)
        got[kg] = close.guess_kg
        assert curl.guess_kg == first_guess(curl, user)
        assert row.guess_kg == first_guess(row, user)
    assert got[8] <= 8 and 18 <= got[24] <= 24
    assert got[8] < (_guess("close_grip_dumbbell_press", sex="male", body_mass_kg=80)) < got[24]


def test_an_odd_known_weight_moves_the_guess_only_so_far():
    user = _user(sex="male", body_mass_kg=80)
    plan, (close,) = _with_incline(90, "close_grip_dumbbell_press")
    stamp_guesses(plan, user)
    alone = first_guess(close, user)
    assert alone and close.guess_kg and close.guess_kg <= 2 * alone + 2


def test_the_guess_follows_the_profile_through_the_store():
    repo = InMemoryRepository()
    user = _user(sex="female", body_mass_kg=60)
    repo.save_user_model(user)
    plan = generate_plan(user, get_catalog(), weeks=4, start=date(2026, 11, 30))
    plan.user_id = user.user_id
    repo.save_plan(plan)
    pid = next(p.id for s in plan.all_sessions() for p in s.prescriptions if p.guess_kg)

    def guess() -> float:
        got = repo.get_plan(plan.id)
        assert got is not None
        return next(p.guess_kg for s in got.all_sessions() for p in s.prescriptions
                    if p.id == pid)

    before = guess()
    repo.save_user_model(user.model_copy(update={"sex": "male", "body_mass_kg": 90,
                                                 "experience_level": ExperienceLevel.advanced}))
    assert guess() > before


def test_the_weight_to_try_is_what_they_lifted_last():
    """The live screen fills in the last weight lifted, so the line above it says that one,
    not a guess that ignores it ("Try 8 kg" over a box with 10)."""
    plan = _plan()
    by_lift: dict[str, list] = {}
    for s in sorted(plan.all_sessions(), key=lambda s: s.date):
        for p in s.prescriptions:
            if p.guess_kg:
                by_lift.setdefault(p.display_name, []).append((s.date, p))
    lift = next(v for v in by_lift.values() if v[0][0] < v[1][0] < v[-1][0])
    first, later = lift[0][1], [p for day, p in lift if day > lift[0][0]]
    guess = first.guess_kg
    # No reps noted: no starting weight can be worked out from it.
    first.actuals.append(Actual(weight_kg=guess + 2))
    stamp_guesses(plan, _user())
    assert first.guess_kg == guess  # the day itself: nothing before it
    for p in later:
        assert p.guess_kg == guess + 2
        assert f"{guess + 2:g} kg" in p.cue
    # A starting weight worked out by the coach still wins.
    later[0].start_kg = guess + 4
    stamp_guesses(plan, _user())
    assert later[0].guess_kg is None and f"{guess + 4:g} kg" in later[0].cue


def test_the_heaviest_dumbbell_they_have_caps_the_guess():
    kg = _guess("dumbbell_bench_press", sex="male", body_mass_kg=95, dumbbell_max_kg=8,
                experience_level=ExperienceLevel.advanced)
    assert kg <= 8


# ---- the sweep: every weighted exercise x a grid of people and every test persona -----------

def _weighted() -> list[str]:
    out = []
    for ex in get_catalog().all():
        if ex.equipment in GUESSED and loadable(_rx(ex.id)):
            out.append(ex.id)
    return out


GRID = [{"sex": sex, "body_mass_kg": bw, "experience_level": lvl, "age": age}
        for sex, bw, lvl, age in product(("male", "female", None), (50, 70, 95, 130, None),
                                         LEVELS, (25, 50, 65, 78))]


def _in_steps(kg: float, equipment: str, mechanic: str | None) -> bool:
    if equipment == "kettlebell":
        return kg in KETTLEBELLS
    if equipment == "dumbbell":
        return kg >= 1 and kg == int(kg) and (kg < 10 or kg % 2 == 0)
    lightest = {"barbell": (20, 10), "machine": (10, 5), "cable": (5, 2.5)}[equipment]
    least = lightest[1] if mechanic == "isolation" else lightest[0]
    return kg >= least and (kg / 2.5) == int(kg / 2.5)


def test_every_exercise_for_every_person_is_plausible():
    catalog = get_catalog()
    people = [_user(**who) for who in GRID] + [p.intake for p in PERSONAS.values()]
    problems: list[str] = []
    for ex_id in _weighted():
        ex = catalog.get(ex_id)
        assert ex is not None and ex.equipment
        rx = _rx(ex_id)
        for user in people:
            kg = first_guess(rx, user)
            body = user.body_mass_kg or 80
            who = f"{ex.name} ({ex.equipment}) for {user.sex} {user.body_mass_kg} kg {user.experience_level} {user.age}"
            if kg is None:
                problems.append(f"no guess: {who}")
                continue
            if not _in_steps(kg, ex.equipment, ex.mechanic):
                problems.append(f"not a weight the equipment comes in, {kg}: {who}")
            per_implement = ex.equipment in ("dumbbell", "kettlebell")
            ceiling = body * (0.6 if per_implement else 2.4 if ex.equipment == "machine" else 1.5)
            if kg > ceiling:
                problems.append(f"too heavy, {kg}: {who}")
            # A trained man under 60 never gets a token weight on a multi-joint machine, cable
            # or barbell lift (the 6 kg lat pulldown).
            if (user.sex == "male" and (user.age or 30) < 60 and ex.mechanic == "compound"
                    and not ex.unilateral and ex.equipment in ("machine", "cable", "barbell")
                    and user.experience_level in (ExperienceLevel.intermediate,
                                                  ExperienceLevel.advanced)
                    and (ex.movement_pattern is None or ex.movement_pattern.value
                         not in ("core", "rotation", "isolation", "other"))
                    and kg < 20):
                problems.append(f"too light, {kg}: {who}")
    assert not problems, f"{len(problems)} implausible guesses, e.g.:\n" + "\n".join(problems[:25])


@pytest.mark.parametrize("vary,values", [
    ("experience_level", LEVELS[:1] + [ExperienceLevel.returning, ExperienceLevel.intermediate,
                                       ExperienceLevel.advanced]),
    ("body_mass_kg", [50, 70, 95, 130]),
    ("sex", ["female", None, "male"]),
    ("age", [78, 65, 50, 25]),
])
def test_stronger_people_never_get_a_lighter_guess(vary, values):
    """Weaker to stronger along one answer, the rest held: the guess never goes down."""
    base = {"sex": "male", "body_mass_kg": 75, "experience_level": ExperienceLevel.beginner, "age": 30}
    problems = []
    for ex_id in _weighted():
        rx = _rx(ex_id)
        guesses = [first_guess(rx, _user(**{**base, vary: v})) or 0 for v in values]
        if guesses != sorted(guesses):
            problems.append(f"{ex_id}: {guesses}")
    assert not problems, problems[:10]


def test_a_stamped_plan_keeps_the_guess_on_each_prescription():
    plan = _plan()
    stamp_guesses(plan, _user(sex="female", body_mass_kg=55))
    for s in plan.all_sessions():
        for p in s.prescriptions:
            assert p.guess_kg == p.first_guess_kg
