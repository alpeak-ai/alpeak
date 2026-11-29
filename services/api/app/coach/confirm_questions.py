"""The Yes/No questions the profile asks about what the coach picked up (DESIGN.md §5, §13).

A quick question is something the athlete can answer in a second, in their own terms:
"Do your workouts usually last about 45 minutes?", "Would you rather train with
dumbbells?". Never a field name next to a raw value ("Equipment: dumbbells, barbells"),
which reads like a form, can mean several things, and hides what the coach will do with it.

Only the steerable keys that `needs_confirmation` lets through get here; every one of them
has a question. Wording rule (Thib, 2026-11-27): nothing about how the app works.
"""

from __future__ import annotations

from typing import Any

from app.models import ProfileTrait, canonical_trait, concrete_steerable_value
from app.models.profile import FREQUENCY_KEYS, SESSION_LENGTH_KEYS, TRAINING_DAY_KEYS

_GEAR_WORDS = {
    "dumbbell": "dumbbells",
    "barbell": "a barbell",
    "machine": "machines",
    "cable": "cables",
    "kettlebell": "kettlebells",
    "body only": "just your body weight",
    "pull-up bar": "a pull-up bar",
    "bench": "a bench",
    "bands": "resistance bands",
}

_GOAL_WORDS = {
    "strength": "getting stronger",
    "hypertrophy": "building muscle",
    "muscle": "building muscle",
    "fat_loss": "losing fat",
    "fat loss": "losing fat",
    "endurance": "endurance",
    "general_fitness": "general fitness",
    "general fitness": "general fitness",
    "power": "power",
}

_EXPERIENCE = {
    "beginner": "Are you fairly new to strength training?",
    "intermediate": "Would you say you've got a solid base of training behind you?",
    "advanced": "Would you call yourself an experienced lifter?",
    "returning": "Are you getting back into training after a break?",
}


def _and(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _items(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    text = str(value or "").strip()
    return [text] if text else []


def _gear(value: Any) -> str:
    return _and([_GEAR_WORDS.get(k, k) for k in _items(value)])


def _plain(value: Any) -> str:
    return _and([i.replace("_", " ").lower() for i in _items(value)])


def _times(n: Any) -> str:
    try:
        count = float(n)
    except (TypeError, ValueError):
        return f"{n} times"
    if count == 1:
        return "once"
    if count == 2:
        return "twice"
    return f"{count:g} times"


def _when(slot: str) -> str:
    if slot in ("morning", "early morning", "afternoon", "evening"):
        return f"in the {slot}"
    if slot.startswith("lunch") or slot in ("midday", "noon"):
        return "around lunchtime"
    return f"at {slot}"  # "at night", "at 7am"


def question(trait: ProfileTrait) -> str | None:
    """The plain question to ask about this trait, or None when it isn't one we ask."""
    canon = canonical_trait(trait.key, trait.value)
    key = canon[0] if canon is not None else trait.key
    value = concrete_steerable_value(key, canon[1] if canon is not None else trait.value)
    if value is None or value == [] or value == "":
        return None
    if key in ("goal", "goals"):
        goals = [_GOAL_WORDS.get(g.lower(), g.replace("_", " ").lower()) for g in _items(value)]
        return f"Is your goal {_and(list(dict.fromkeys(goals)))}?"
    if key == "target_event":
        return f"Are you training for {_and(_items(value))}?"
    if key in SESSION_LENGTH_KEYS:
        return f"Do your workouts usually last about {value} minutes?"
    if key in FREQUENCY_KEYS or key in ("days_per_week", "avg_sessions_per_week"):
        return f"Do you usually train {_times(value)} a week?"
    if key in TRAINING_DAY_KEYS:
        return f"Do you usually train on {_and(_items(value))}?"
    if key == "preferred_training_time":
        return f"Do you like to train {_when(str(value))}?"
    if key == "equipment_access":
        return f"Can you train with {_gear(value)}?"
    if key == "preferred_equipment":
        return f"Would you rather train with {_gear(value)}?"
    if key == "avoided_exercises":
        return f"Would you rather skip {_plain(value)}?"
    if key == "experience_level":
        return _EXPERIENCE.get(str(value))
    return None


def questions(traits: list[ProfileTrait]) -> dict[str, str]:
    """key -> question, for the traits that have one."""
    return {t.key: q for t in traits if (q := question(t))}
