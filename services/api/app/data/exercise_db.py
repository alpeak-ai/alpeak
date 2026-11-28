"""Loads the exercise catalog (see packages/exercise-db) and offers the lookups the
Planner needs: by id, by movement pattern, and filtered by available equipment."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from app.models import Exercise, MovementPattern

# body-weight is assumed always available regardless of the user's equipment list.
_ALWAYS_AVAILABLE = {"body only", None}

#: Kit beyond the equipment kinds that an athlete can say they have at home (You tab,
#: Equipment). A gym (machines or cables) has every kit an exercise `needs`.
HOME_KIT: tuple[str, ...] = ("pull-up bar", "bench", "bands")
_GYM_KINDS = {"machine", "cable"}
#: Kit that comes with a barbell set-up at home.
_WITH_BARBELL = {"bench", "weight plate"}


def kit_for(equipment: list[str] | set[str] | None) -> set[str] | None:
    """The extra kit (`Exercise.needs`) an athlete with `equipment` has; None = any (no
    equipment given, or a gym). Body weight alone has none: no sled, no bar, no ball."""
    if not equipment:
        return None
    have = set(equipment)
    if have & _GYM_KINDS:
        return None
    kit = have & set(HOME_KIT)
    if "barbell" in have:
        kit |= _WITH_BARBELL
    return kit


def fits(ex: Exercise, equipment: list[str] | set[str] | None) -> bool:
    """`ex` can be done with `equipment`: its equipment kind and every kit it needs."""
    if not equipment:
        return True
    if ex.equipment not in set(equipment) | _ALWAYS_AVAILABLE:
        return False
    kit = kit_for(equipment)
    return kit is None or all(n in kit for n in ex.needs)


def _find_seed() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "packages" / "exercise-db" / "seed_exercises.json"
        if cand.exists():
            return cand
    raise FileNotFoundError("packages/exercise-db/seed_exercises.json not found")


class ExerciseCatalog:
    def __init__(self, exercises: list[Exercise]) -> None:
        self._exercises = exercises
        self._by_id = {e.id: e for e in exercises}

    @classmethod
    def load(cls, path: Path | None = None) -> ExerciseCatalog:
        path = path or _find_seed()
        raw = json.loads(path.read_text())
        return cls([Exercise.model_validate(r) for r in raw])

    def all(self) -> list[Exercise]:
        return list(self._exercises)

    def get(self, exercise_id: str) -> Exercise | None:
        return self._by_id.get(exercise_id)

    def available(self, equipment: list[str] | None) -> list[Exercise]:
        if not equipment:
            return self.all()
        return [e for e in self._exercises if fits(e, equipment)]

    def by_pattern(
        self, pattern: MovementPattern, equipment: list[str] | None = None
    ) -> list[Exercise]:
        pool = self.available(equipment)
        return [e for e in pool if e.movement_pattern == pattern]


@lru_cache(maxsize=1)
def get_catalog() -> ExerciseCatalog:
    return ExerciseCatalog.load()
