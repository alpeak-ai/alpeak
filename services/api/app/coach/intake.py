"""Conversational intake (M2, Chunk 4).

The LLM *drives* the intake conversation and *proposes* structured updates; this module
*disposes* — it validates and clamps everything the model extracts before it touches the
`UserModel`, and decides (deterministically) when enough is known to propose a plan. The
model never sets training numbers (sets/reps/loads) — those come only from the Planner.

With no API key there is no chat (the gateway refuses keyless calls; POST /chat returns
503); `apply_updates` validates the model's proposed slots either way.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.coach.conversation_analyzer import MessageAnalysis
from app.coach.heard import Heard, HeardReading
from app.coach.profile_refiner import ConversationTraitMapper
from app.models import ExperienceLevel, ProfileTrait, UserModel
from app.models.body import valid_activity_level, valid_body_mass_kg, valid_height_cm
from app.models.user import AGE_BANDS, MIN_AGE

# An "injury" the model wrote that says there is none ("Nothing hurts and no injuries",
# "none"): an explicit no, not a body part to protect.
_NO_INJURY = re.compile(
    r"^\s*(none|nothing|n/?a|no\b|nothing (hurts|to note)|all good|fine|healthy)"
    r"|\bno (injur|pain|issue|problem|limitation)",
    re.IGNORECASE,
)

_EQUIPMENT_VOCAB = {"barbell", "dumbbell", "machine", "cable", "kettlebell", "body only",
                    "pull-up bar", "bench", "bands"}
# Natural phrases the model tends to return, mapped to canonical equipment tokens. "full
# gym" expands to the standard kit so the planner has the full exercise pool.
_EQUIPMENT_ALIASES: dict[str, tuple[str, ...]] = {
    "full gym": ("barbell", "dumbbell", "machine", "cable"),
    "gym": ("barbell", "dumbbell", "machine", "cable"),
    "commercial gym": ("barbell", "dumbbell", "machine", "cable"),
    "dumbbells": ("dumbbell",),
    "dumbbells only": ("dumbbell",),
    "barbells": ("barbell",),
    "machines": ("machine",),
    "cables": ("cable",),
    "kettlebells": ("kettlebell",),
    "bodyweight": ("body only",),
    "body weight": ("body only",),
    "body only": ("body only",),
    "none": ("body only",),
    "no equipment": ("body only",),
    "pull up bar": ("pull-up bar",),
    "pullup bar": ("pull-up bar",),
    "chin-up bar": ("pull-up bar",),
    "chin up bar": ("pull-up bar",),
    "doorway bar": ("pull-up bar",),
    "benches": ("bench",),
    "weight bench": ("bench",),
    "band": ("bands",),
    "resistance band": ("bands",),
    "resistance bands": ("bands",),
    "elastic bands": ("bands",),
}


# A weight in what they typed about their kit ("3kg dumbbells", "a pair of 10 lb
# dumbbells", "dumbbells up to 12.5 kg").
_KIT_WEIGHT = re.compile(r"(\d{1,3}(?:[.,]\d{1,2})?)\s*(kg|kgs|kilos?|kilograms?|lbs?|pounds?)\b",
                         re.IGNORECASE)
_KIT_FILLER = re.compile(
    r"\b(a|an|the|my|some|two|2|one|1|pair|pairs|set|sets|of|light|heavy|small|little|"
    r"adjustable|old|basic|cheap|few|couple|up|to|with|and|only|just|at|home|weights?)\b",
    re.IGNORECASE)
_LB_PER_KG = 2.20462


def _kit_kg(text: str) -> float | None:
    """The heaviest weight named in `text`, in kg (1 decimal), or None."""
    best: float | None = None
    for m in _KIT_WEIGHT.finditer(text):
        kg = float(m.group(1).replace(",", "."))
        if m.group(2).lower().startswith(("lb", "pound")):
            kg /= _LB_PER_KG
        kg = round(kg, 1)
        if 0 < kg <= 100 and (best is None or kg > best):
            best = kg
    return best


def equipment_kinds(item: str) -> tuple[str, ...]:
    """The app's equipment kinds in one thing the model or the athlete named, tolerating
    sizes, weights and plurals: "3kg dumbbells", "a pair of light dumbbells" and
    "Dumbbells" are all ("dumbbell",). Empty when it names no kind the app knows."""
    v = " ".join(item.strip().lower().replace("-", " ").split())
    if v in _EQUIPMENT_VOCAB:
        return (v,)
    if v in _EQUIPMENT_ALIASES:
        return _EQUIPMENT_ALIASES[v]
    bare = _KIT_WEIGHT.sub(" ", v)
    bare = " ".join(_KIT_FILLER.sub(" ", bare).split())
    for cand in (bare, bare.rstrip("s"), bare.replace("pullup", "pull up")):
        if cand in _EQUIPMENT_VOCAB:
            return (cand,)
        if cand in _EQUIPMENT_ALIASES:
            return _EQUIPMENT_ALIASES[cand]
    return ()


_W = r"(\d{1,3}(?:[.,]\d{1,2})?)\s*(?:-\s*)?(kg|kgs|kilos?|kilograms?|lbs?|pounds?)"
# "3kg dumbbells", "two 10 lb dumbbells", "dumbbells of 5 kg", "dumbbells up to 12.5kg",
# "dumbbells (2 and 4 kg)": a weight tied to the word, not one elsewhere ("I weigh 80 kg").
_DUMBBELL_WEIGHT = re.compile(
    _W + r"\s+(?:\w+\s+)?dumb\s?-?bells?\b"
    r"|dumb\s?-?bells?\s*(?:\(|,|:)?\s*(?:of|up to|to|at|from|around|about)?\s*"
    r"(?:\d{1,3}(?:[.,]\d{1,2})?\s*(?:and|to|-|,)\s*)?" + _W,
    re.IGNORECASE)


def dumbbell_kg(*texts: str) -> float | None:
    """The heaviest dumbbell weight said in `texts` ("3kg dumbbells", "dumbbells up to
    10 kg"), in kg; None when no weight is tied to dumbbells. A weight elsewhere in the
    message ("I weigh 80 kg") is not a dumbbell."""
    best: float | None = None
    for text in texts:
        for m in _DUMBBELL_WEIGHT.finditer(text or ""):
            kg = _kit_kg(m.group(0))
            if kg is not None and (best is None or kg > best):
                best = kg
    return best


# The model's wording of a training level: the app's level names, the setup question's
# answers ("few_years", "A few years") and the plain phrases models write for them. Live
# test 2026-11-30: "I've lifted for a few years" came back as a phrase the enum refused,
# so the app asked "Have you done any strength training before?" right after the coach
# said "with a few years under your belt".
_LEVEL_WORDS: tuple[tuple[re.Pattern[str], ExperienceLevel], ...] = tuple(
    (re.compile(p, re.IGNORECASE), level) for p, level in (
        (r"return|coming back|come back|comeback|after a (?:long )?break|lapsed|rusty",
         ExperienceLevel.returning),
        ((r"advanced|expert|elite|many years|decades?|\b(?:[5-9]|\d{2})\+? ?years|"
          r"\bmany_years\b|veteran|seasoned"), ExperienceLevel.advanced),
        ((r"intermediate|a few years|few_years|several years|couple of years|"
          r"\b[2-4]\+? ?years|experienced|some years|years of"), ExperienceLevel.intermediate),
        ((r"beginner|novice|new\b|not yet|never|none|no experience|under a year|"
          r"less than a year|few months|some\b|starting out|just start"),
         ExperienceLevel.beginner),
    )
)


def experience_level(value: str) -> ExperienceLevel | None:
    """The app's level for the model's wording of it; None when it names no level ("a bit
    of everything"), so the question is asked again with its answers."""
    from app.coach.onboarding import EXPERIENCE

    v = " ".join(value.strip().lower().replace("-", " ").split())
    try:
        return ExperienceLevel(v)
    except ValueError:
        pass
    key = v.replace(" ", "_")
    if key in EXPERIENCE:
        return EXPERIENCE[key][0]
    for pattern, level in _LEVEL_WORDS:
        if pattern.search(v):
            return level
    return None


class IntakeUpdates(BaseModel):
    """Slots the model inferred from the latest user turn. All optional — the model fills
    only what it's confident about. Everything is re-validated in `apply_updates`."""

    goals: list[str] = Field(default_factory=list)
    experience_level: str | None = None
    days_per_week: int | None = None
    session_minutes: int | None = None
    plan_weeks: int | None = None
    equipment: list[str] = Field(default_factory=list)
    injuries: list[str] = Field(default_factory=list)
    dislikes: list[str] = Field(default_factory=list)
    # Weekday names they want to train on ("Monday", "Thursday").
    training_days: list[str] = Field(default_factory=list)
    # Their age in years and the sex to plan for ("male" | "female"), only when they said it.
    age: int | None = None
    sex: str | None = None
    # Where they start from, only when they said it: day-to-day activity ("inactive" |
    # "light" | "active"), height in cm and body weight in kg (converted from what they
    # typed). Checked by the validators in app/models/body.py.
    activity_level: str | None = None
    height_cm: float | None = None
    body_mass_kg: float | None = None
    # True only when they clearly said nothing hurts / nothing to work around: with
    # `injuries`, the one way the injuries question counts as answered from typed text.
    no_injuries: bool = False
    # The heaviest dumbbells they have, in kg, only when they said it ("3kg dumbbells").
    dumbbell_max_kg: float | None = None

    # Models phrase slots loosely ("3-4", "45 min", a single string for a list, null for an
    # empty list). One such field used to fail the whole turn, so the athlete got an error
    # (coach evals onboarding_home / onboarding_from_garmin, mostly on Claude). Coerce the
    # shape here; apply_updates still validates every value.
    @field_validator("no_injuries", mode="before")
    @classmethod
    def _as_bool(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().lower() in ("true", "yes", "1")
        return bool(v)

    @field_validator("goals", "equipment", "injuries", "dislikes", "training_days",
                     mode="before")
    @classmethod
    def _as_list(cls, v: Any) -> Any:
        return _str_list(v)

    @field_validator("height_cm", "body_mass_kg", "dumbbell_max_kg", mode="before")
    @classmethod
    def _as_float(cls, v: Any) -> Any:
        if isinstance(v, bool) or v is None:
            return None
        if isinstance(v, int | float):
            return float(v)
        if isinstance(v, str):
            m = re.search(r"\d+(?:[.,]\d+)?", v)
            return float(m.group(0).replace(",", ".")) if m else None
        return None

    @field_validator("days_per_week", "session_minutes", "plan_weeks", "age", mode="before")
    @classmethod
    def _as_int(cls, v: Any) -> Any:
        if isinstance(v, bool) or v is None:
            return None
        if isinstance(v, int | float):
            return int(v)
        if isinstance(v, str):
            m = re.search(r"\d+", v)
            return int(m.group(0)) if m else None
        return None


class IntakeTurn(BaseModel):
    """The model's structured response for one intake turn: what it learned, what to say
    next, and whether it believes intake is complete enough to propose a plan."""

    # The order is the order the model writes in: a red flag first (so no reply is written
    # before it), then the reply (shown while it is written, app/coach/draft.py), then
    # what it read.
    # A health red flag the model read (app/coach/red_flags.py KINDS) and the athlete's
    # own words that say it; code checks the words are in the message (security review H2).
    health_concern: str | None = None
    health_quote: str = ""
    reply: str = ""
    updates: IntakeUpdates = Field(default_factory=IntakeUpdates)
    ready_to_propose: bool = False
    # At the recap card: the athlete approves it and wants the plan now ("looks great,
    # let's get started"). The app builds it; the model never says it did.
    build_now: bool = False
    # 2-3 short answers the user is likely to send next (chat quick-reply chips).
    quick_replies: list[str] = Field(default_factory=list)
    # What the athlete said about themselves, one item per statement (app/coach/heard.py):
    # the same reading the conversation analyzer gives a chat message, so a setup message
    # needs one model call, not two.
    heard: list[Heard] = Field(default_factory=list)

    @field_validator("heard", mode="before")
    @classmethod
    def _heard(cls, v: Any) -> Any:
        return HeardReading._items(v)

    @field_validator("health_concern", mode="before")
    @classmethod
    def _concern(cls, v: Any) -> Any:
        from app.coach.red_flags import parse_kind

        return parse_kind(v)

    @field_validator("health_quote", mode="before")
    @classmethod
    def _quote(cls, v: Any) -> Any:
        return "" if v is None else str(v)

    @field_validator("quick_replies", mode="before")
    @classmethod
    def _replies(cls, v: Any) -> Any:
        if isinstance(v, list):  # [{"label": "3 days"}] as well as ["3 days"]
            v = [x.get("label") or x.get("text") if isinstance(x, dict) else x for x in v]
        return _str_list(v)

    @field_validator("reply", mode="before")
    @classmethod
    def _reply(cls, v: Any) -> Any:
        return "" if v is None else v

    @field_validator("updates", mode="before")
    @classmethod
    def _updates(cls, v: Any) -> Any:
        return {} if v is None else v


def _str_list(v: Any) -> Any:
    if v is None:
        return []
    if isinstance(v, str):
        return [part.strip() for part in re.split(r"[,;]", v) if part.strip()]
    if isinstance(v, list):
        return [str(x) for x in v if x is not None and str(x).strip()]
    return v


def _goals_as_said(goals: list[str], message: str | None) -> list[str]:
    """The model's goals, unless the athlete's own words name a clear goal kind the model's
    wording lost ("get back in shape after my baby" read as "general fitness", "stay strong
    and independent" as "strength"): then that kind's own text, so the plan coaches the
    goal they said (goal.bands.v1)."""
    from app.coach import rest
    from app.models.goal import GOAL_TEXT, GoalKind

    if not goals or not message:
        return goals
    said = rest.goal_kind(message)
    if said == GoalKind.muscle or all(rest.goal_kind(g) == said for g in goals):
        return goals  # muscle is also the fallback: no clear word to go by
    return [GOAL_TEXT[said]]


MAX_GOALS = 5
MAX_INJURIES = 8
MAX_DISLIKES = 20


def apply_updates(user: UserModel, updates: IntakeUpdates, message: str | None = None) -> list[str]:
    """Merge validated updates into the user model (the 'dispose' step). Unknown/implausible
    values are dropped, not trusted. Returns the onboarding steps whose values it filled
    (app/coach/onboarding.py step keys). `message`: the athlete's own words, which win over
    the model's wording of their goal."""
    from app.coach.chat_traits import safe_entity_name, safe_text

    filled: list[str] = []
    # Goals, injuries and dislikes are read by the model from free text and go back into
    # every later prompt: cleaned, capped, and never text that talks to the model (third
    # audit L7).
    for goal in _goals_as_said(updates.goals, message)[:MAX_GOALS]:
        g = (safe_text(goal, 80) or "").lower()
        if g and g not in user.goals and len(user.goals) < MAX_GOALS:
            user.goals.append(g)
    if user.goals and updates.goals:
        filled.append("goal")
        from app.coach.onboarding import note_life_stage

        note_life_stage(user)

    if updates.experience_level:
        level = experience_level(updates.experience_level)
        if level is not None:
            user.experience_level = level
            filled.append("experience")

    if updates.days_per_week is not None:
        user.days_per_week = max(1, min(7, updates.days_per_week))
        filled.append("days_per_week")
    if updates.session_minutes is not None and 15 <= updates.session_minutes <= 180:
        user.session_minutes = updates.session_minutes
        filled.append("session_minutes")
    if updates.plan_weeks is not None:
        user.plan_weeks = max(2, min(16, updates.plan_weeks))
    # An exact age inside the range the athlete already picked is the model's guess from
    # that range ("30 to 44" -> 37), not a new answer: the range stays (coach eval
    # onboarding_home, 2026-11-27, the recap said "Age: 37").
    band = AGE_BANDS.get(user.age_band or "")
    guessed = band is not None and updates.age is not None and band[1] <= updates.age <= band[2]
    if updates.age is not None and MIN_AGE <= updates.age <= 100 and not guessed:
        user.age = updates.age
        user.age_band = None
        filled.append("age")
    sex = (updates.sex or "").strip().lower()
    if sex in ("male", "female"):
        user.sex = sex
        filled.append("sex")
    elif re.search(r"prefer not|rather not|unsaid|not say|private", sex):
        filled.append("sex")  # "Prefer not to say" is an answer too
    if (level := valid_activity_level(updates.activity_level)) is not None:
        user.activity_level = level
        filled.append("activity")
    height, weight = valid_height_cm(updates.height_cm), valid_body_mass_kg(updates.body_mass_kg)
    if height is not None:
        user.height_cm = height
    if weight is not None:
        user.body_mass_kg = weight
    if height is not None or weight is not None:
        filled.append("body")

    eq = set(user.equipment)
    for item in updates.equipment:
        eq.update(equipment_kinds(item))
    if eq != set(user.equipment):
        filled.append("equipment")
    user.equipment = sorted(eq)
    # How heavy their dumbbells go, when they said it ("3kg dumbbells"): their own words
    # first, the model's reading of them second.
    kg = dumbbell_kg(message or "", *updates.equipment)
    if kg is None and updates.dumbbell_max_kg is not None and 0 < updates.dumbbell_max_kg <= 100:
        kg = round(float(updates.dumbbell_max_kg), 1)
    if kg is not None and "dumbbell" in user.equipment:
        user.dumbbell_max_kg = kg

    for inj in updates.injuries[:MAX_INJURIES]:
        if _NO_INJURY.search(inj.strip().lower()):
            continue
        v = (safe_text(inj, 60) or "").lower()
        if v and v not in user.injuries and len(user.injuries) < MAX_INJURIES:
            user.injuries.append(v)
    for dis in updates.dislikes[:MAX_DISLIKES]:
        v = (safe_entity_name(dis) or "").lower()
        if v and v not in user.dislikes and len(user.dislikes) < MAX_DISLIKES:
            user.dislikes.append(v)
    return filled


def unread_steps(updates: IntakeUpdates, filled: list[str]) -> list[str]:
    """The onboarding steps the model gave a value for that the app couldn't use ("a bit
    of everything" as an experience level, a kit it doesn't know): asked again with a
    short choice, never acknowledged as if it had been kept."""
    gave = {
        "experience": bool(updates.experience_level),
        "activity": bool(updates.activity_level),
        "sex": bool(updates.sex),
        "equipment": bool(updates.equipment),
        "session_minutes": updates.session_minutes is not None,
        "days_per_week": updates.days_per_week is not None,
        "age": updates.age is not None,
        "body": updates.height_cm is not None or updates.body_mass_kg is not None,
    }
    return [k for k, v in gave.items() if v and k not in filled]


def answers_injuries(updates: IntakeUpdates) -> bool:
    """Did the typed message answer the injuries question? Only explicitly: injuries the
    model read from it, or its reading that the athlete said there is nothing to work
    around. Words in the message ("none", "nothing") never count by themselves."""
    return bool(updates.injuries) or updates.no_injuries


def says_no_injury(value: str) -> bool:
    """True for an injury value that says there is none ("no injuries", "nothing")."""
    return bool(_NO_INJURY.search(value))


def known_slots(user: UserModel) -> dict[str, bool]:
    """What the coach already knows — handed to the model each turn so it asks only for
    what's missing (and can decide when it's ready to propose)."""
    return {
        "goal": bool(user.goals),
        "experience_level": user.experience_level is not None,
        "age": user.age_group() is not None,
        "sex": user.sex is not None,
        "activity_level": user.activity_level is not None,
        "height_and_weight": user.height_cm is not None or user.body_mass_kg is not None,
        "days_per_week": user.days_per_week is not None,
        "session_minutes": user.session_minutes is not None,
        "equipment": bool(user.equipment),
        "injuries_asked": user.constraints_asked,
    }


# ---------------------------------------------------------------------------
# Natural Onboarding (Phase 6)
# ---------------------------------------------------------------------------

def apply_conversation_updates(user: UserModel, analysis: MessageAnalysis) -> list[str]:
    """Apply updates from conversation analysis to user model.
    
    This is the natural onboarding path that extracts information from
    free-form conversation instead of slot-filling.
    
    Args:
        user: The UserModel to update
        analysis: The MessageAnalysis from conversation_analyzer
    
    Returns:
        List of trait keys that were updated
    """
    updated_keys = []
    
    # Map potential traits to user model fields
    for potential in analysis.potential_traits:
        if potential.value is None:  # an unstated value is not a trait (§5)
            continue
        trait = ConversationTraitMapper.map_potential_trait(potential, user.user_id)
        if trait is None:
            continue
        updated = _apply_conversation_trait(user, trait)
        if updated:
            updated_keys.append(trait.key)
    
    # Map entities to user model fields
    for entity in analysis.entities:
        updated = _apply_conversation_entity(user, entity)
        if updated:
            updated_keys.append(f"entity:{entity.type}:{entity.value}")
    
    return updated_keys


def _apply_conversation_trait(user: UserModel, trait: ProfileTrait) -> bool:
    """Apply a single conversation-derived trait to the user model."""
    # Handle goals
    if trait.key == "primary_goal" or trait.key == "goals":
        value = trait.value
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list):
            for goal in value:
                g = goal.strip().lower()
                if g and g not in user.goals:
                    user.goals.append(g)
            return True
    
    # Handle experience level
    if trait.key == "experience_level":
        value = trait.value
        if isinstance(value, str) and (level := experience_level(value)) is not None:
            user.experience_level = level
            return True
    
    # Handle equipment
    if trait.key == "equipment_access":
        value = trait.value
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list):
            eq = set(user.equipment)
            for item in value:
                v = item.strip().lower()
                if v in _EQUIPMENT_VOCAB:
                    eq.add(v)
                elif v in _EQUIPMENT_ALIASES:
                    eq.update(_EQUIPMENT_ALIASES[v])
            user.equipment = sorted(eq)
            return True
    
    # Handle injuries/constraints
    if trait.key in ("injuries", "constraints", "injury"):
        value = trait.value
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list):
            for inj in value:
                v = inj.strip().lower()
                if v and v not in user.injuries:
                    user.injuries.append(v)
            return True
    
    # Handle preferred exercises
    if trait.key == "preferred_exercises":
        value = trait.value
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list):
            # Store preferred exercises in user metadata
            for ex in value:
                if ex not in user.preferred_exercises:
                    user.preferred_exercises.append(ex)
            return True
    
    # Handle training frequency
    if trait.key == "avg_sessions_per_week":
        value = trait.value
        if isinstance(value, (int, float)):
            user.days_per_week = int(value)
            return True
    
    return False


def _apply_conversation_entity(user: UserModel, entity: Any) -> bool:
    """Apply a single entity from conversation analysis to the user model."""
    # Handle exercise entities
    if entity.type == "exercise":
        if entity.value not in user.preferred_exercises:
            user.preferred_exercises.append(entity.value)
        return True
    
    # Handle equipment entities
    if entity.type == "equipment":
        eq = set(user.equipment)
        v = entity.value.strip().lower()
        if v in _EQUIPMENT_VOCAB:
            eq.add(v)
        elif v in _EQUIPMENT_ALIASES:
            eq.update(_EQUIPMENT_ALIASES[v])
        user.equipment = sorted(eq)
        return True
    
    # Handle injury entities
    if entity.type == "injury":
        v = entity.value.strip().lower()
        if v and v not in user.injuries:
            user.injuries.append(v)
        return True
    
    return False


def generate_natural_followup(user: UserModel, analysis: MessageAnalysis) -> str | None:
    """Generate a natural follow-up question based on what's still missing.
    
    This replaces the rigid slot-filling approach with contextual, natural questions.
    """
    # Check what we still need
    missing = []
    
    if not user.goals:
        missing.append("goals")
    if user.experience_level is None:
        missing.append("experience")
    if user.days_per_week is None:
        missing.append("frequency")
    if not user.equipment:
        missing.append("equipment")
    if not user.constraints_asked:
        missing.append("constraints")
    
    if not missing:
        return None
    
    # Generate natural question based on context
    # If user mentioned exercises in their message, ask about equipment
    if any(e.type == "exercise" for e in analysis.entities) and "equipment" in missing:
        return "What equipment do you have access to?"
    
    # If user mentioned goals, ask about experience
    if analysis.intent in ["declare_goal", "declare"] and "experience" in missing:
        return "How would you describe your training experience?"
    
    # Default to asking about the first missing item
    if "goals" in missing:
        return "What's your main fitness goal right now?"
    if "experience" in missing:
        return "How would you describe your training experience?"
    if "frequency" in missing:
        return "How many days per week can you train?"
    if "equipment" in missing:
        return "What equipment do you have access to?"
    if "constraints" in missing:
        return "Any injuries or limitations I should know about?"
    
    return None


def is_intake_complete(user: UserModel) -> bool:
    """Check if onboarding intake is complete."""
    # Essential fields for planning
    return (
        bool(user.goals) and
        user.experience_level is not None and
        user.days_per_week is not None and
        bool(user.equipment) and
        user.constraints_asked
    )
