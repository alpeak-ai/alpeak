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
