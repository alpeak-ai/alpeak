"""The structured athlete profile: a fixed schema over the governed trait store (DESIGN.md §5).

The trait store is the evidence (provenance, confidence, "manual wins"); this schema is what
the coach, the planner's inputs and the You tab read. Every field says where its value came
from (`declared` by the athlete, `measured` from their data, `inferred` from chat, a
`default`, or `unknown` = "Not known yet") and which trait key a correction is written to.

Equipment and exercises have three tiers: **preferred** ranks first, **available** is the
hard filter (what they have), **never** is a hard exclusion set only when the athlete says
so in so many words ("no barbells ever"). A preference ("I prefer dumbbells over barbells")
never becomes a never.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any

from pydantic import Field

from .common import Base

# ---------------------------------------------------------------------------- vocabulary

#: Trait keys the structured profile adds on top of the v1 catalog. All are declared-only:
#: a value the chat analyzer or the data suggestion pass proposes under these keys is never
#: used (the never-lists and the coaching style are the athlete's call, not an inference).
NEVER_EQUIPMENT_KEY = "never_equipment"
NEVER_EXERCISES_KEY = "never_exercises"
LIKED_EXERCISES_KEY = "liked_exercises"
EQUIPMENT_PRESET_KEY = "equipment_preset"
COMFORT_ZONE_KEY = "comfort_zone_exercises"
COACHING_PUSH_KEY = "coaching_push"
NOVELTY_KEY = "novelty_appetite"
EXPLANATION_KEY = "explanation_depth"
BODY_MASS_KEY = "body_mass_kg"

DECLARED_ONLY_KEYS = frozenset({
    NEVER_EQUIPMENT_KEY, NEVER_EXERCISES_KEY, LIKED_EXERCISES_KEY, EQUIPMENT_PRESET_KEY,
    COACHING_PUSH_KEY, NOVELTY_KEY, EXPLANATION_KEY,
})

#: Gym profiles the athlete picks from (You tab); each expands to catalog equipment kinds.
#: "custom" is the athlete's own list (`equipment_access`).
EQUIPMENT_PRESETS: dict[str, tuple[str, ...]] = {
    "full_gym": ("barbell", "dumbbell", "machine", "cable", "kettlebell", "body only"),
    "home_gym": ("barbell", "dumbbell", "kettlebell", "body only"),
    "dumbbells_only": ("dumbbell", "body only"),
    "bands_home": ("bands", "body only"),
    "bodyweight_only": ("body only",),
    "travel": ("dumbbell", "machine", "body only"),
}
_PRESET_WORDS: tuple[tuple[str, str], ...] = (
    (r"home", "home_gym"),
    (r"travel|hotel", "travel"),
    (r"dumb", "dumbbells_only"),
    (r"\bbands?\b", "bands_home"),
    (r"body|calisthenics|no equipment|none", "bodyweight_only"),
    (r"custom", "custom"),
    (r"full|commercial|gym", "full_gym"),
)


def equipment_preset(value: Any) -> str | None:
    """A preset name from what was stored ("Home gym", "hotel", "full_gym"), or None."""
    if not isinstance(value, str):
        return None
    text = value.strip().lower().replace("-", "_")
    if text in EQUIPMENT_PRESETS or text == "custom":
        return text
    for pattern, preset in _PRESET_WORDS:
        if re.search(pattern, text.replace("_", " ")):
            return preset
    return None


def preset_for(kinds: list[str]) -> str:
    """The preset whose kit is exactly `kinds` (body weight is always there), else custom."""
    have = set(kinds) | {"body only"}
    for name, kit in EQUIPMENT_PRESETS.items():
        if have == set(kit):
            return name
    return "custom"


class StyleLevel(str, Enum):
    """One scale for every coaching-style dial; `moderate` is the default (DESIGN.md §5)."""

    low = "low"
    moderate = "moderate"
    high = "high"


#: What each dial means, for the coach's prompt and the You tab.
COACHING_STYLE_MEANING: dict[str, dict[str, str]] = {
    "push": {
        "low": "hold back: stay well inside what they can do",
        "moderate": "one deliberate stretch at a time (one rung up), explained",
        "high": "push the edge of what they can do, inside the safety limits",
    },
    "novelty": {
        "low": "keep the exercises they know; change only when needed",
        "moderate": "1-2 new exercises per block, each with a reason",
        "high": "rotate accessories often; up to 3 new exercises per block",
    },
    "explanation": {
        "low": "one plain line of why, only when it matters",
        "moderate": "a line or two of why in plain words",
        "high": "the full reasoning; research only when they ask",
    },
}
_LEVEL_WORDS: tuple[tuple[str, StyleLevel], ...] = (
    (r"\b(low|gentle|easy|light|little|brief|short|minimal|none|0|1)\b", StyleLevel.low),
    (r"\b(high|hard|aggressive|lots?|detailed|deep|full|more|3)\b", StyleLevel.high),
    (r"\b(moderate|medium|normal|default|balanced|some|2)\b", StyleLevel.moderate),
)


def style_level(value: Any) -> StyleLevel | None:
    """A StyleLevel from a stored value ("moderate", "push me hard", 3), or None."""
    if isinstance(value, StyleLevel):
        return value
    if isinstance(value, bool):
        return None
    text = str(value).strip().lower()
    try:
        return StyleLevel(text)
    except ValueError:
        pass
    for pattern, level in _LEVEL_WORDS:
        if re.search(pattern, text):
            return level
    return None


# ------------------------------------------------------------------- never-list matching

def _singular(word: str) -> str:
    if len(word) > 4 and re.search(r"(ss|sh|ch|x)es$", word):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def exercise_phrase(text: str) -> str:
    """A never-list entry in matching form: lower case, singular words ("Bench presses" ->
    "bench press", "burpees" -> "burpee")."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return " ".join(_singular(w) for w in words)


def never_match(exercise_name: str, never: list[str] | tuple[str, ...]) -> str | None:
    """The never-list entry that rules this exercise out, or None. An entry matches an
    exercise whose name contains it ("squat" rules out every squat; "burpee" rules out
    "Burpee"): the athlete said never to that movement, whatever the variation."""
    name = f" {exercise_phrase(exercise_name)} "
    for entry in never:
        phrase = exercise_phrase(entry)
        if phrase and f" {phrase} " in name:
            return entry
    return None


# ------------------------------------------------------------------------------- schema

class FieldSource(str, Enum):
    declared = "declared"   # the athlete said it (intake, chat in so many words, You tab)
    measured = "measured"   # computed from their Garmin / logged data
    inferred = "inferred"   # proposed from chat, not confirmed
    default = "default"     # nobody said: the app's default (coaching style)
    unknown = "unknown"     # "Not known yet"


class ProfileField(Base):
    """One field of the structured profile."""

    value: Any = None
    source: FieldSource = FieldSource.unknown
    #: The trait key a correction is written to (POST /profile/traits with this key).
    trait_key: str | None = None
    confidence: float | None = None

    @property
    def known(self) -> bool:
        return self.source != FieldSource.unknown


def _field(key: str | None = None) -> Any:
    return Field(default_factory=lambda: ProfileField(trait_key=key))


class Goals(Base):
    primary: ProfileField = _field("goal")
    secondary: ProfileField = _field("goals")
    target_event: ProfileField = _field("target_event")


class Schedule(Base):
    days_per_week: ProfileField = _field("days_per_week")
    training_days: ProfileField = _field("primary_training_days")
    session_minutes: ProfileField = _field("session_minutes")
    #: When they usually train: a slot word they said ("evening"), or the window learned
    #: from when their workouts started, {"weekdays": "18:00-19:30", "weekend": ...}
    #: (app/coach/training_time.py).
    training_time: ProfileField = _field("preferred_training_time")
    #: Weekly commitments the plan builds around ("bouldering every Wednesday"): the
    #: declared `recurring_events` trait (one-off events live on the plan, §9).
    planned_events: ProfileField = _field("recurring_events")


class Equipment(Base):
    preset: ProfileField = _field(EQUIPMENT_PRESET_KEY)
    available: ProfileField = _field("equipment_access")
    preferred: ProfileField = _field("preferred_equipment")
    never: ProfileField = _field(NEVER_EQUIPMENT_KEY)


class Exercises(Base):
    liked: ProfileField = _field(LIKED_EXERCISES_KEY)
    #: Kept out of automatic picks; the coach uses them only when the athlete asks.
    disliked: ProfileField = _field("avoided_exercises")
    #: Hard exclusion everywhere, even when the coach is asked for it.
    never: ProfileField = _field(NEVER_EXERCISES_KEY)
    #: The exercises done repeatedly in the last 6 months (derived, never asked).
    comfort_zone: ProfileField = _field(COMFORT_ZONE_KEY)


class Capabilities(Base):
    experience_level: ProfileField = _field("experience_level")
    #: Movement pattern -> e1RM kg (loaded lifts only).
    strength: ProfileField = _field(None)
    #: Capability ladders (app/coach/capability.py): family -> {rung, rung_name, of,
    #: exercise, best_reps / best_e1rm_kg, trend, source measured|declared}. A correction
    #: goes to the declared key ("I can do 10 pull-ups").
    rungs: ProfileField = _field("declared_capabilities")
    #: Families with no history and no word from the athlete: the coach asks once before
    #: picking a skill from one (the planner uses the experience entry rung meanwhile).
    unknown_families: ProfileField = _field(None)


class BodyHealth(Base):
    age: ProfileField = _field("age")
    sex: ProfileField = _field("sex")
    body_mass_kg: ProfileField = _field(BODY_MASS_KEY)
    injuries: ProfileField = _field("injuries")
    #: Region -> ISO date said (short-lived).
    soreness: ProfileField = _field(None)
    limitations: ProfileField = _field("safety_constraints")


class Recovery(Base):
    hrv_baseline_ms: ProfileField = _field(None)
    rhr_baseline_bpm: ProfileField = _field(None)
    sleep_baseline_hours: ProfileField = _field(None)
    readiness: ProfileField = _field(None)
    life_load: ProfileField = _field("life_load")


class TrainingHistory(Base):
    sessions_per_week: ProfileField = _field("avg_sessions_per_week")
    weekly_sets_by_pattern: ProfileField = _field(None)
    undertrained_patterns: ProfileField = _field(None)
    consistency: ProfileField = _field(None)
    activity_mix: ProfileField = _field("activity_mix")
    endurance: ProfileField = _field(None)
    races: ProfileField = _field("race_history")
    lifetime: ProfileField = _field("lifetime_history")


class CoachingStyle(Base):
    push: ProfileField = _field(COACHING_PUSH_KEY)
    novelty: ProfileField = _field(NOVELTY_KEY)
    explanation: ProfileField = _field(EXPLANATION_KEY)


STRUCTURED_CATEGORIES: tuple[str, ...] = (
    "goals", "schedule", "equipment", "exercises", "capabilities", "body", "recovery",
    "history", "coaching_style",
)


class StructuredProfile(Base):
    """The fixed categories the coach and the You tab read (DESIGN.md §5)."""

    goals: Goals = Field(default_factory=Goals)
    schedule: Schedule = Field(default_factory=Schedule)
    equipment: Equipment = Field(default_factory=Equipment)
    exercises: Exercises = Field(default_factory=Exercises)
    capabilities: Capabilities = Field(default_factory=Capabilities)
    body: BodyHealth = Field(default_factory=BodyHealth)
    recovery: Recovery = Field(default_factory=Recovery)
    history: TrainingHistory = Field(default_factory=TrainingHistory)
    coaching_style: CoachingStyle = Field(default_factory=CoachingStyle)
    #: Dotted paths of the steerable fields nobody has answered yet ("equipment.available"),
    #: shown as "Not known yet" with a one-tap answer.
    unknown: list[str] = Field(default_factory=list)

    def fields(self) -> list[tuple[str, ProfileField]]:
        """Every (dotted path, field), in schema order."""
        out: list[tuple[str, ProfileField]] = []
        for cat in STRUCTURED_CATEGORIES:
            group = getattr(self, cat)
            for name in type(group).model_fields:
                out.append((f"{cat}.{name}", getattr(group, name)))
        return out


#: Fields worth a one-tap answer when unknown: what the athlete steers. Measured-only fields
#: (recovery baselines, history) fill themselves from data and are never asked.
ASKABLE_FIELDS: tuple[str, ...] = (
    "goals.primary", "schedule.days_per_week", "schedule.training_days",
    "schedule.session_minutes", "equipment.available", "capabilities.experience_level",
    "body.age", "body.sex", "body.body_mass_kg",
)
