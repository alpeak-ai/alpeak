"""The Yes/No questions the profile asks about what the coach picked up (DESIGN.md §5, §13).

A quick question is something the athlete can answer in a second, in their own terms:
"Do your workouts usually last about 45 minutes?", "Would you rather train with
dumbbells?". Never a field name next to a raw value ("Equipment: dumbbells, barbells"),
which reads like a form, can mean several things, and hides what the coach will do with it.

Only the steerable keys that `needs_confirmation` lets through get here; every one of them
has a question. Wording rule: nothing about how the app works.
"""

from __future__ import annotations

from typing import Any

from app.i18n import N_, _, day_name, join_and
from app.models import ProfileTrait, canonical_trait, concrete_steerable_value
from app.models.profile import FREQUENCY_KEYS, SESSION_LENGTH_KEYS, TRAINING_DAY_KEYS

# Shown in the reader's language: English here, marked for the catalog, read with `_()`.
_GEAR_WORDS = {
    "dumbbell": N_("dumbbells"),
    "barbell": N_("a barbell"),
    "machine": N_("machines"),
    "cable": N_("cables"),
    "kettlebell": N_("kettlebells"),
    "body only": N_("just your body weight"),
    "pull-up bar": N_("a pull-up bar"),
    "bench": N_("a bench"),
    "bands": N_("resistance bands"),
}

_GOAL_WORDS = {
    "strength": N_("getting stronger"),
    "hypertrophy": N_("building muscle"),
    "muscle": N_("building muscle"),
    "fat_loss": N_("losing weight"),
    "fat loss": N_("losing weight"),
    "endurance": N_("endurance"),
    "general_fitness": N_("general fitness"),
    "general fitness": N_("general fitness"),
    "power": N_("power"),
}

_EXPERIENCE = {
    "beginner": N_("Are you fairly new to strength training?"),
    "intermediate": N_("Would you say you've got a solid base of training behind you?"),
    "advanced": N_("Have you been strength training for a few years?"),
    "returning": N_("Are you getting back into training after a break?"),
}


def _items(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    text = str(value or "").strip()
    return [text] if text else []


def _gear(value: Any) -> str:
    return join_and([_(_GEAR_WORDS[k]) if k in _GEAR_WORDS else k for k in _items(value)])


def _plain(value: Any) -> str:
    return join_and([i.replace("_", " ").lower() for i in _items(value)])


def _days(value: Any) -> str:
    return join_and([day_name(d) for d in _items(value)])


def _times(n: Any) -> str:
    try:
        count = float(n)
    except (TypeError, ValueError):
        return _("{n} times", n=n)
    if count == 1:
        return _("once")
    if count == 2:
        return _("twice")
    return _("{n} times", n=float(count))


def _when(slot: str) -> str:
    if slot == "morning":
        return _("in the morning")
    if slot == "early morning":
        return _("in the early morning")
    if slot == "afternoon":
        return _("in the afternoon")
    if slot == "evening":
        return _("in the evening")
    if slot.startswith("lunch") or slot in ("midday", "noon"):
        return _("around lunchtime")
    if slot == "night":
        return _("at night")
    return _("at {slot}", slot=slot)  # "at night", "at 7am"


def _usual_time_question(value: dict) -> str | None:
    """A window learned from their workouts (app/coach/training_time.py), in slot words."""
    from app.coach.training_time import slots

    by_part = slots(value)
    week, weekend = by_part.get("weekdays"), by_part.get("weekend")
    if week and weekend and week != weekend:
        return _("Do you usually train {weekdays} on weekdays, and {weekend} at weekends?",
                 weekdays=_when(week), weekend=_when(weekend))
    if week and weekend:
        return _("Do you usually train {when}?", when=_when(week))
    if week:
        return _("Do you usually train {when} on weekdays?", when=_when(week))
    if weekend:
        return _("Do you usually train {when} at weekends?", when=_when(weekend))
    return None


def question(trait: ProfileTrait) -> str | None:
    """The plain question to ask about this trait, or None when it isn't one we ask."""
    canon = canonical_trait(trait.key, trait.value)
    key = canon[0] if canon is not None else trait.key
    value = concrete_steerable_value(key, canon[1] if canon is not None else trait.value)
    if value is None or value == [] or value == "":
        return None
    if key in ("goal", "goals"):
        goals = [_(_GOAL_WORDS[g.lower()]) if g.lower() in _GOAL_WORDS else g.replace("_", " ").lower()
                 for g in _items(value)]
        return _("Is your goal {goals}?", goals=join_and(list(dict.fromkeys(goals))))
    if key == "target_event":
        return _("Are you training for {event}?", event=join_and(_items(value)))
    if key in SESSION_LENGTH_KEYS:
        return _("Do your workouts usually last about {minutes} minutes?", minutes=value)
    if key in FREQUENCY_KEYS or key in ("days_per_week", "avg_sessions_per_week"):
        return _("Do you usually train {times} a week?", times=_times(value))
    if key in TRAINING_DAY_KEYS:
        return _("Do you usually train on {days}?", days=_days(value))
    if key == "preferred_training_time":
        if isinstance(value, dict):
            return _usual_time_question(value)
        return _("Do you like to train {when}?", when=_when(str(value)))
    if key == "equipment_access":
        return _("Can you train with {gear}?", gear=_gear(value))
    if key == "preferred_equipment":
        return _("Would you rather train with {gear}?", gear=_gear(value))
    if key == "avoided_exercises":
        return _("Would you rather skip {exercises}?", exercises=_plain(value))
    if key == "experience_level":
        q = _EXPERIENCE.get(str(value))
        return _(q) if q else None
    return None


def questions(traits: list[ProfileTrait]) -> dict[str, str]:
    """key -> question, for the traits that have one."""
    return {t.key: q for t in traits if (q := question(t))}
