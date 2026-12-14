"""The swap list is a real choice: other kinds of equipment, not renamed copies.

A one-arm dumbbell row at a full gym used to offer three more dumbbell rows. The list now
takes one lift per kind of equipment before a second of any kind, keeps the best pick first
(what a vetoed new exercise goes back to), and a shorter list is always the start of a
longer one (the app shows 4 and accepts any of the first 6).
"""

from __future__ import annotations

from app.coach import novelty, planner
from app.data.exercise_db import ExerciseCatalog
from app.models import UserModel

CATALOG = ExerciseCatalog.load()
FULL_GYM = sorted({e.equipment for e in CATALOG.all() if e.equipment})


def _options(ex_id: str, user: UserModel, limit: int, focus: str = "pull"):
    ex = CATALOG.get(ex_id)
    assert ex is not None
    history = novelty.history_for([], user, CATALOG)
    return planner.alternatives_for(ex, CATALOG, user, None, history, taken=set(),
                                    focuses={focus}, limit=limit)


def test_a_dumbbell_row_offers_other_equipment():
    user = UserModel(equipment=FULL_GYM)
    picks = _options("one_arm_dumbbell_row", user, 4)
    assert len(picks) == 4
    assert len({p.equipment for p in picks}) == 4, [p.name for p in picks]
    assert {"cable", "body only"} <= {p.equipment for p in picks}


def test_dumbbells_only_still_gets_dumbbell_rows():
    user = UserModel(equipment=["dumbbell"])
    picks = _options("one_arm_dumbbell_row", user, 3)
    assert picks and all(p.equipment in ("dumbbell", "body only") for p in picks)


def test_best_pick_first_and_short_list_is_a_prefix():
    user = UserModel(equipment=FULL_GYM)
    for ex in CATALOG.all():
        if ex.movement_pattern is None:
            continue
        for focus in ("full_body", "upper_body", "lower_body"):
            six = _options(ex.id, user, 6, focus)
            four = _options(ex.id, user, 4, focus)
            assert [c.id for c in four] == [c.id for c in six[:4]], ex.id
            one = _options(ex.id, user, 1, focus)
            assert [c.id for c in one] == [c.id for c in six[:1]], ex.id


# Patterns with a wide pool at a full gym: carries, rotations and the catch-all "other" have
# too few lifts in the catalog for a promise. A lift whose catalog labels contradict each
# other (a "pull" filed under a push pattern, a chest lift filed under core) is left out:
# its swaps follow the labels, so they can't be judged here.
_FORCE = {"squat": "push", "lunge": "push", "horizontal_push": "push", "vertical_push": "push",
          "hinge": "pull", "horizontal_pull": "pull", "vertical_pull": "pull"}
_WIDE = {*_FORCE, "isolation", "core"}
_CORE = {"abdominals", "abs", "obliques", "lower back"}


_LOWER = {"quadriceps", "hamstrings", "glutes", "calves", "lower back", "abductors",
          "adductors", "abdominals"}


def _labelled_consistently(ex) -> bool:
    pattern = ex.movement_pattern.value
    if pattern in _FORCE and ex.force in ("push", "pull") and ex.force != _FORCE[pattern]:
        return False
    if pattern in ("squat", "lunge", "hinge") and not _LOWER & set(ex.primary_muscles):
        return False  # a shoulder-led get-up filed as a squat
    return pattern != "core" or bool(_CORE & set(ex.primary_muscles))


def _by_muscle(ex) -> bool:
    return ex.mechanic == "isolation" or ex.movement_pattern.value == "isolation"


#: Muscles with plenty of lifts in the catalog. Thinner ones (lower back, neck, hip
#: abduction and adduction) have only two or three lifts each.
_WELL_STOCKED = {"chest", "lats", "middle back", "shoulders", "biceps", "triceps",
                 "quadriceps", "hamstrings", "glutes", "calves", "abdominals"}


def test_a_full_gym_never_comes_up_short():
    """Leg extensions at a full gym once offered nothing. At a full gym every lift gets a
    swap for the same muscle, and a lift for a well-stocked muscle gets at least 3 (the app
    shows 4), 2 for a beginner, who has fewer lifts open to them."""
    short = []
    for level in ("beginner", "intermediate", "advanced"):
        user = UserModel(equipment=FULL_GYM, experience_level=level)
        for ex in CATALOG.all():
            if ex.movement_pattern is None or ex.movement_pattern.value not in _WIDE \
                    or ex.category in ("mobility", "warm_up", "plyometrics") \
                    or not _labelled_consistently(ex):
                continue
            picks = _options(ex.id, user, 4, "full_body")
            least = (2 if level == "beginner" else 3) \
                if set(ex.primary_muscles) <= _WELL_STOCKED else 1
            if len(picks) < least:
                short.append((level, ex.id, [p.id for p in picks]))
    assert not short, short


def test_every_swap_works_the_same_muscle():
    """2026-12-14: Single-Leg Leg Extension offered a lateral raise, a calf raise and a cable
    fly. Every lift the catalog files as "isolation" counted as the same movement, so any
    one-muscle push stood in for any other. The rule for every lift, every equipment set and
    every focus: a swap works the lift's main muscle (as a main muscle of its own for a
    one-muscle lift; at all for a compound lift, named by its movement) and never turns a
    push into a pull. A short list is fine; a wrong one never is."""
    gear = {"full gym": FULL_GYM, "dumbbells": ["dumbbell"], "body weight": ["body only"],
            "home": ["dumbbell", "kettlebell", "bands", "bench"]}
    wrong = []
    for label, equipment in gear.items():
        user = UserModel(equipment=equipment, experience_level="intermediate")
        for ex in CATALOG.all():
            if ex.movement_pattern is None or not ex.primary_muscles:
                continue
            for focus in ("full_body", "upper_body", "lower_body"):
                for p in _options(ex.id, user, 6, focus):
                    worked = set(p.primary_muscles) if _by_muscle(ex) \
                        else set(p.primary_muscles) | set(p.secondary_muscles)
                    flipped = {ex.force, p.force} == {"push", "pull"}
                    if not set(ex.primary_muscles) & worked or flipped:
                        wrong.append((label, focus, ex.id, p.id))
    assert not wrong, wrong[:20]


def test_one_muscle_lifts_swap_across_pattern_labels():
    """A one-muscle lift's swaps come from every lift for that muscle: the single-leg
    extension (filed under "isolation") gets the leg extension (filed under "squat") first,
    then compound quad lifts, never another muscle's isolation lift."""
    user = UserModel(equipment=FULL_GYM, experience_level="intermediate")
    for ex_id in ("single_leg_leg_extension", "leg_extensions"):
        picks = _options(ex_id, user, 4, "legs")
        assert len(picks) == 4, [p.name for p in picks]
        assert picks[0].mechanic == "isolation", picks[0].name
        assert all("quadriceps" in p.primary_muscles for p in picks), [p.name for p in picks]


def test_leg_extensions_get_quad_swaps():
    user = UserModel(equipment=FULL_GYM, experience_level="intermediate")
    for focus in ("full_body", "lower_body", "legs"):
        picks = _options("leg_extensions", user, 4, focus)
        assert len(picks) == 4, (focus, [p.name for p in picks])
        assert picks[0].mechanic == "isolation", picks[0].name  # the closest swap first
        assert all("quadriceps" in p.primary_muscles for p in picks), [p.name for p in picks]
        # Nothing far below their level: no sit-to-stand for someone who uses the machines.
        assert "sit_to_stand" not in {p.id for p in picks}
