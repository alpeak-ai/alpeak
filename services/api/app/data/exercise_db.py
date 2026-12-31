"""Loads the exercise catalog (see packages/exercise-db) and offers the lookups the
Planner needs: by id, by movement pattern, and filtered by available equipment."""

from __future__ import annotations

import json
import re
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
        self._everything = exercises
        # What a workout can be built from: the routine's own moves are only found by id.
        self._exercises = [e for e in exercises if not e.routine_only]
        self._by_id = {e.id: e for e in exercises}
        # The catalog never changes once loaded, and building one plan asks for the
        # same few equipment/pattern pools thousands of times: filter each once.
        self._pools: dict[tuple[MovementPattern | None, frozenset[str]], tuple[Exercise, ...]] = {}

    @classmethod
    def load(cls, path: Path | None = None) -> ExerciseCatalog:
        path = path or _find_seed()
        raw = json.loads(path.read_text())
        return cls([Exercise.model_validate(r) for r in raw])

    def all(self) -> list[Exercise]:
        return list(self._exercises)

    def everything(self) -> list[Exercise]:
        """Every exercise, the daily mobility routine's own moves included."""
        return list(self._everything)

    def get(self, exercise_id: str) -> Exercise | None:
        return self._by_id.get(exercise_id)

    def _pool(
        self, pattern: MovementPattern | None, equipment: list[str] | None
    ) -> tuple[Exercise, ...]:
        key = (pattern, frozenset(equipment or ()))
        pool = self._pools.get(key)
        if pool is None:
            pool = tuple(
                e for e in self._exercises
                if (pattern is None or e.movement_pattern == pattern) and fits(e, equipment)
            )
            self._pools[key] = pool
        return pool

    def available(self, equipment: list[str] | None) -> list[Exercise]:
        return list(self._pool(None, equipment))

    def by_pattern(
        self, pattern: MovementPattern, equipment: list[str] | None = None
    ) -> list[Exercise]:
        return list(self._pool(pattern, equipment))


@lru_cache(maxsize=1)
def get_catalog() -> ExerciseCatalog:
    return ExerciseCatalog.load()


def _key(name: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", name.lower()))


@lru_cache(maxsize=1)
def _names_by_other_name() -> dict[str, str]:
    return {_key(other): e.name for e in get_catalog().everything() for other in e.also_called}


def current_name(name: str) -> str:
    """The catalog's name for an exercise saved under another one: what the app called it
    before a rename ("Leverage Shoulder Press", or its key "leverage_shoulder_press"). Any
    other name comes back as it is."""
    return _names_by_other_name().get(_key(name), name)
