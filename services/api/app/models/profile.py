"""AthleteProfile domain types (DESIGN.md §5).

The profile is the Model in the control loop: a living, versioned assembly of traits
that represent what the coach knows about the athlete. Traits have governance:
confidence, source, evidence, recency, and a status ladder (candidate → active → stale).

Core derived features (v1 catalog):
- e1RM per movement pattern (Epley/Brzycki mean over qualifying sets)
- session load, weekly load, monotony, strain (sRPE models)
- ACWR (EWMA(7)/EWMA(28) of session load)
- HRV/RHR readiness (lnRMSSD 7-day mean vs 28-day baseline)
- readiness today (health z-scores + self-report)
- detraining flag (days since last session vs bands)
- adherence / consistency (completed vs planned)
- volume tolerance (p90 sets/session while RPE stable)
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any

from pydantic import Field, field_validator

from .common import SINGLE_USER_ID, Base, new_id, utcnow


class TraitSource(str, Enum):
    """Where a trait came from (DESIGN.md §5)."""

    declared = "declared"  # User explicitly stated it
    inferred_activity = "inferred_activity"  # From performed sets, activities
    inferred_health = "inferred_health"  # From HRV, RHR, sleep, etc.
    inferred_chat = "inferred_chat"  # Synthesized from conversation
    inferred_llm = "inferred_llm"  # LLM proposal from connected-source data (candidate until confirmed)
    derived = "derived"  # Computed from other traits (deterministic)


class TraitStatus(str, Enum):
    """Governance status of a trait (DESIGN.md §5)."""

    candidate = "candidate"  # Observed once / low signal; shown as "I think…"
    active = "active"  # Corroborated (≥N observations / ≥T days, consistent); may drive planning
    stale = "stale"  # Not corroborated within its half-life; decays toward candidate
    superseded = "superseded"  # Replaced by a newer, better trait
    rejected = "rejected"  # User corrected it; suppressed but kept for audit


class ProfileTrait(Base):
    """A single trait in the AthleteProfile (DESIGN.md §5).

    Traits are small typed facts with governance. They are the atomic units of
    the profile: every fact the coach knows is a trait, with provenance, confidence,
    and recency.

    Trait ownership of numbers is strict: deterministic extractors own all numeric
    features. An LLM synthesis pass may propose nuance traits (preferences, phrased
    narrative) from a token-budgeted bundle of features + recent chat, but numeric-key
    proposals that disagree with the extractor are rejected, unknown keys are dropped.

    Attributes:
        id: Unique identifier for this trait
        user_id: The user this trait belongs to
        key: The trait key (e.g., "experience_level", "e1rm:hinge", "hrv_baseline_ms")
        value: The trait value (type depends on key; numeric traits are float)
        source: Where this trait came from
        confidence: 0..1 confidence score
        evidence: References to observations/sessions/messages this trait was drawn from
        first_seen: When this trait was first observed
        last_seen: When this trait was last corroborated
        half_life: Days after which this trait decays toward stale (None = no decay)
        status: Current governance status
        metadata: Additional context (e.g., units for numeric traits)
    """

    id: str = Field(default_factory=new_id)
    user_id: str = SINGLE_USER_ID
    key: str
    value: float | str | int | bool | list[str] | dict[str, Any]
    source: TraitSource
    confidence: float = Field(ge=0.0, le=1.0, default=0.0)
    evidence: list[str] = Field(default_factory=list)  # e.g., ["obs_abc123", "session_xyz"]
    first_seen: datetime = Field(default_factory=utcnow)
    last_seen: datetime = Field(default_factory=utcnow)
    half_life: int | None = None  # Days until decay; None = no automatic decay
    status: TraitStatus = TraitStatus.candidate
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("first_seen", "last_seen", mode="after")
    @classmethod
    def _coerce_aware_utc(cls, v: datetime) -> datetime:
        # date objects and naive datetimes coerce to naive midnight — normalize to
        # aware UTC so decay arithmetic (aware now - last_seen) never raises.
        return v if v.tzinfo is not None else v.replace(tzinfo=UTC)

    def is_numeric(self) -> bool:
        """Check if this trait has a numeric value."""
        return isinstance(self.value, (int, float))

    def numeric_value(self) -> float | None:
        """Return the value as a float if numeric, None otherwise."""
        if isinstance(self.value, (int, float)):
            return float(self.value)
        return None

    def is_stale(self, as_of: datetime | None = None) -> bool:
        """Check if this trait has decayed past its half-life.

        A trait is stale if:
        - Its status is already stale, OR
        - It has a half_life and hasn't been seen within that period
        """
        now = as_of if as_of is not None else utcnow()
        if self.status == TraitStatus.stale:
            return True
        if self.half_life is None:
            return False
        decay_threshold = timedelta(days=self.half_life)
        return (now - self.last_seen) > decay_threshold

    def decay_toward_stale(self, as_of: datetime | None = None) -> ProfileTrait:
        """Return a copy of this trait with decay applied toward stale status.

        If the trait is already stale or rejected, return it unchanged.
        If the trait is past its half-life, reduce confidence and mark as stale.
        """
        if self.status in (TraitStatus.stale, TraitStatus.superseded, TraitStatus.rejected):
            return self
        
        now = as_of if as_of is not None else utcnow()
        if self.half_life is None:
            return self
        
        decay_threshold = timedelta(days=self.half_life)
        time_since_seen = now - self.last_seen
        
        if time_since_seen > decay_threshold:
            # Fully decayed: mark as stale and reduce confidence
            new_confidence = max(0.0, self.confidence * 0.5)
            return self.model_copy(
                update={
                    "status": TraitStatus.stale,
                    "confidence": new_confidence,
                }
            )
        else:
            # Partially decayed: reduce confidence proportionally. Clamp the ratio to
            # [0, 1] — last_seen can sit marginally ahead of as_of (same-tick clocks),
            # which would otherwise push confidence above 1.0 and fail validation.
            decay_ratio = min(1.0, max(0.0, time_since_seen / decay_threshold))
            new_confidence = min(1.0, max(0.0, self.confidence * (1.0 - decay_ratio * 0.5)))
            return self.model_copy(
                update={
                    "confidence": new_confidence,
                }
            )

    def corroborate(self, new_evidence: str | list[str], confidence_boost: float = 0.0) -> ProfileTrait:
        """Return a copy of this trait with new evidence and potentially promoted status.

        Corroboration rules (DESIGN.md §5):
        - candidate → active once corroborated (≥N observations / ≥T days, consistent)
        - Each corroboration increases confidence (capped at 1.0)
        - Evidence list is appended to (not replaced)
        """
        now = utcnow()
        new_evidence_list = [new_evidence] if isinstance(new_evidence, str) else new_evidence
        all_evidence = list(set(self.evidence + new_evidence_list))
        
        new_confidence = min(1.0, self.confidence + confidence_boost)
        
        # Promote from candidate to active if we have enough evidence
        # Threshold: at least 2 pieces of evidence for promotion
        if self.status == TraitStatus.candidate and len(all_evidence) >= 2:
            new_status = TraitStatus.active
        else:
            new_status = self.status
        
        return self.model_copy(
            update={
                "confidence": new_confidence,
                "evidence": all_evidence,
                "last_seen": now,
                "status": new_status,
            }
        )

    def reject(self, reason: str) -> ProfileTrait:
        """Return a copy of this trait marked as rejected.

        Rejected traits are suppressed but kept for audit purposes.
        """
        return self.model_copy(
            update={
                "status": TraitStatus.rejected,
                "confidence": 0.0,
                "metadata": {**self.metadata, "rejection_reason": reason},
            }
        )

    def supersede(self, new_trait: ProfileTrait) -> ProfileTrait:
        """Return a copy of this trait marked as superseded by a newer trait."""
        return self.model_copy(
            update={
                "status": TraitStatus.superseded,
                "metadata": {**self.metadata, "superseded_by": new_trait.id},
            }
        )


# ---------------------------------------------------------------------------
# PlanningInputs: the calibration bridge from Profile to Planner (DESIGN.md §9)
# ---------------------------------------------------------------------------


class PlanningInputs(Base):
    """Calibration bridge from AthleteProfile to Planner (DESIGN.md §9).

    These are the inputs the planner needs to generate a plan. They are derived
    from the profile traits and observations.

    The planner accepts PlanningInputs when present and falls back to generic
    defaults when absent. The safety validator stays the single verdict in both cases.

    Attributes:
        days_per_week: Measured, confirmed typical training frequency
        session_minutes: Measured typical session duration
        experience_band: Weighted vote of indicators; low agreement → ask
        volume_targets: Per-muscle weekly volume targets (from measured tolerance)
        starting_loads: Movement-pattern e1RM × % target for starting loads
        avoid: Exercises to avoid (injuries + avoided + revealed preferences)
        exercise_prior: Exercises to prioritize (revealed preferences)
        ramp: Detraining band → conservative ramp multiplier
        confidence: Profile-level confidence; low → conservative + more questions
    """

    user_id: str = SINGLE_USER_ID
    # Measured values
    days_per_week: int | None = None
    session_minutes: int | None = None
    experience_band: str | None = None  # beginner | returning | intermediate | advanced
    
    # Derived from measurements
    volume_targets: dict[str, tuple[int, int]] = Field(
        default_factory=dict,
        description="Per-muscle weekly volume targets as (min_sets, max_sets)"
    )
    starting_loads: dict[str, float] = Field(
        default_factory=dict,
        description="Movement pattern → starting load as % of e1RM"
    )
    e1rm_estimates: dict[str, float] = Field(
        default_factory=dict,
        description="Movement pattern → e1RM estimate in kg"
    )
    # Where each e1RM comes from, by normalized lift name: "measured" (logged or watch
    # sets) or "declared" (the usual weight × reps the athlete gave, "I know my weights").
    e1rm_sources: dict[str, str] = Field(default_factory=dict)
    
    # Constraints
    avoid: list[str] = Field(default_factory=list)
    exercise_prior: list[str] = Field(default_factory=list)
    # Equipment kinds the athlete prefers (catalog values: "dumbbell", "machine"…): picked
    # first within a movement pattern. A ranking, not a filter: equipment access is that.
    preferred_equipment: list[str] = Field(default_factory=list)
    # The athlete's never-lists (declared only, "no barbells ever"): hard exclusions for the
    # planner, the coach's picks and every substitute. Equipment kinds / exercise phrases.
    never_equipment: list[str] = Field(default_factory=list)
    never_exercises: list[str] = Field(default_factory=list)
    # Weekday names the athlete trains on (declared or measured): the planner schedules
    # sessions on them when they fit the session count and recovery rules.
    training_days: list[str] = Field(default_factory=list)
    # Weekly events the athlete declared ("bouldering every Wednesday", "no training on
    # Sundays"): {weekday, activity, minutes, intensity, muscles, unavailable}. The planner
    # picks weekdays around them (DESIGN.md §9 planned events).
    recurring_events: list[dict[str, Any]] = Field(default_factory=list)
    # Current weekly hard sets per movement pattern (the baseline a plan progresses from)
    # and the main patterns a regular lifter leaves untrained.
    weekly_sets_by_pattern: dict[str, float] = Field(default_factory=dict)
    undertrained_patterns: list[str] = Field(default_factory=list)
    # Capability ladders (DESIGN.md §5 capability model): family -> {"rung", "source"
    # (measured | declared), "ready"}. A family missing here is unknown: the planner uses
    # the experience entry rung for it.
    capabilities: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # Coaching style push (low | moderate | high; declared, default moderate): how many
    # one-rung-up stretches a block may carry.
    coaching_push: str = "moderate"
    # Coaching style novelty (low | moderate | high; declared, default moderate): how many
    # new exercises a block may bring in by choice (DESIGN.md §10 novelty budget).
    novelty_appetite: str = "moderate"
    
    # Adaptation state
    ramp: float = 1.0  # Multiplier for conservative ramp (detraining recovery)
    confidence: float = 0.0  # 0..1 overall profile confidence
    
    # Context
    detraining_flag: bool = False
    acwr: float | None = None  # Acute:Chronic Workload Ratio
    readiness_score: float | None = None  # 0..100 readiness score
    
    def is_ready(self) -> bool:
        """Check if we have enough information to generate a plan."""
        return bool(
            self.days_per_week is not None
            and self.session_minutes is not None
            and self.experience_band is not None
        )


# ---------------------------------------------------------------------------
# Trait keys (v1 catalog from DESIGN.md §5)
# ---------------------------------------------------------------------------

# Declared traits (user explicitly states these)
DECLARED_TRAITS = {
    "age",
    "sex",
    "experience_level",
    "goal",
    "target_event",
    "preferences",
    "safety_constraints",
    "injuries",
    "lifetime_history",
}

# Inferred traits (from observations the user generated outside the plan)
INFERRED_TRAITS = {
    # Training characteristics
    "training_age",
    "typical_frequency",
    "session_length",
    "equipment_access",
    "volume_tolerance",
    "preferred_equipment",
    "avoided_exercises",
    
    # Health baselines
    "hrv_baseline_ms",
    "rhr_baseline_bpm",
    "sleep_baseline_hours",
    
    # State traits
    "e1rm",  # Per-movement-pattern, key will be e.g., "e1rm:squat"
    "acute_load",
    "chronic_load",
    "acwr",
    "readiness_today",
    "days_since_training",
    "detraining_flag",
    "adherence",
    "consistency",
    
    # Mental state (self-reported or synthesized)
    "stress_level",
    "motivation",
    "mood",
    "sleep_quality",
    "life_load",
}

# Derived traits (computed from other traits, deterministic)
DERIVED_TRAITS = {
    "volume_targets",
    "starting_loads",
    "planning_inputs",
}


# Steerable traits: the only keys the athlete is asked to confirm (DESIGN.md §5, §13).
# A confirmation question must be one the athlete can meaningfully answer to steer the
# profile — preferences and availability they control (session length, frequency, days,
# equipment, avoided exercises, goals, self-rated experience). Never queued: hard facts
# read from a connected source ("ran a half marathon in October"), data inferences
# ("body battery dips after short sleep") and training history (the activities and
# exercises the athlete already does — see `trait_category`), which is profile data the
# coach uses when planning toward a goal, not a question. The athlete can still correct
# or delete any trait from the profile screen.
CONFIRMABLE_TRAIT_KEYS: frozenset[str] = frozenset({
    # Goals
    "goal",
    "goals",
    "target_event",
    # Session duration
    "session_length",
    "session_minutes",
    "session_duration",
    # Frequency / availability
    "days_per_week",
    "typical_frequency",
    "training_frequency",
    "avg_sessions_per_week",
    "sessions_per_week",
    "primary_training_days",
    "training_days",
    "available_days",
    "preferred_training_time",
    # Equipment
    "equipment",
    "equipment_access",
    "available_equipment",
    "preferred_equipment",
    # Exercises the athlete wants to avoid (a real choice, unlike what they happen to do)
    "avoided_exercises",
    "dislikes",
    # Self-assessment
    "experience_level",
})


# ---------------------------------------------------------------------------
# Trait categories — one place that says what a trait *is* and how it is used
# ---------------------------------------------------------------------------
#
# about       who the athlete is and wants: goals, experience, age, injuries
# preferences steerable choices: schedule, session length, equipment, avoided exercises
# history     what the athlete already does: activity mix, usual exercises, races run.
#             Never asked about; the coach uses it when planning toward a goal (an
#             endurance goal builds on the sport they already practice, e.g. running
#             rather than cycling).
# strength    e1RM per movement
# training    load / volume / adherence metrics the extractors compute
# recovery    HRV, resting HR, sleep, readiness, stress
# other       anything else (free-form notes and constraints)
TRAIT_CATEGORIES = ("about", "preferences", "history", "strength", "training", "recovery", "other")

_ABOUT_KEYS = frozenset({
    "goal", "goals", "target_event", "age", "sex", "experience_level", "injuries",
    "safety_constraints", "lifetime_history",
})
_HISTORY_KEYS = frozenset({
    "activity_mix", "activities", "activity_types", "sports", "preferred_activities",
    "preferred_exercises", "usual_exercises", "top_exercises", "training_history",
    "race_history", "races", "recent_races", "events_completed",
})
_TRAINING_KEYS = frozenset({"weekly_sets_by_pattern", "undertrained_patterns"})
# Declared-only choices of the structured profile (never queued for confirmation: only the
# athlete sets them), plus the derived comfort zone, which is history.
_PREFERENCE_KEYS = frozenset({
    "never_equipment", "never_exercises", "liked_exercises", "equipment_preset",
    "coaching_push", "novelty_appetite", "explanation_depth", "recurring_events",
})
_HISTORY_EXTRA = frozenset({"comfort_zone_exercises"})
# Capability ladders (app/coach/capability.py): measured rungs and the athlete's own words.
_CAPABILITY_KEYS = frozenset({"capability_rungs", "declared_capabilities"})


def trait_category(key: str) -> str:
    """Classify a trait key into one of TRAIT_CATEGORIES (see the table above)."""
    k = key.strip().lower()
    if k.startswith(("e1rm:", "known_weight:")) or k in _CAPABILITY_KEYS:
        return "strength"
    if k in _ABOUT_KEYS:
        return "about"
    if k in CONFIRMABLE_TRAIT_KEYS or k in _PREFERENCE_KEYS:
        return "preferences"
    if k in _HISTORY_EXTRA:
        return "history"
    if k == "body_mass_kg":
        return "about"
    if k in _TRAINING_KEYS:
        return "training"
    if (
        k in _HISTORY_KEYS
        or re.search(r"activit|race|sport|workout|endurance|(^|_)run(s|ning)?(_|$)", k)
    ):
        return "history"
    if re.search(r"hrv|rhr|sleep|readiness|stress|motivation|(^|_)strain($|_)|body_battery|recovery", k):
        return "recovery"
    if re.search(r"adherence|session|sets|volume|acwr|consisten|monotony|days|detraining|load|muscle", k):
        return "training"
    return "other"


_PAREN = re.compile(r"\s*\([^)]*\)")

# Session length is about gym workouts only (the app plans workouts, not runs): a
# per-activity value such as {"running": 40, "strength": 30} keeps its strength entry.
SESSION_LENGTH_KEYS = frozenset({"session_minutes", "session_length", "session_duration"})
_STRENGTH_WORDS = re.compile(r"strength|gym|workout|weight|lift|resistance", re.IGNORECASE)

# Per-sport duration "preferences" (preferred running duration…) are not steerable:
# a run's length depends on that session's purpose. Running data feeds endurance traits.
_SPORT_DURATION_KEY = re.compile(
    r"(run|running|cycl|ride|bike|swim|cardio|walk|hike).*(duration|minutes|length|time)"
    r"|(duration|minutes|length).*(run|running|cycl|ride|bike|swim|cardio|walk|hike)"
)


def is_sport_duration_key(key: str) -> bool:
    """True for per-sport duration keys like "preferred_running_duration" (never stored)."""
    return bool(_SPORT_DURATION_KEY.search(key.strip().lower()))


def _strength_minutes(value: dict[str, Any]) -> Any:
    for k, v in value.items():
        if _STRENGTH_WORDS.search(str(k)) and isinstance(v, (int, float)) and not isinstance(v, bool):
            return v
    return value


def normalize_trait_value(key: str, value: Any) -> Any:
    """Tidy a trait value for storage and display.

    Session length keeps only the strength-workout figure of a per-activity dict.
    Connected sources leak raw workout titles into LLM proposals ("core (Abs 9 Min)",
    "strength_training"). For history lists, drop parenthesised titles, turn snake_case
    activity types into words and de-duplicate case-insensitively. Other values pass
    through unchanged.
    """
    if key.strip().lower() in SESSION_LENGTH_KEYS and isinstance(value, dict):
        return _strength_minutes(value)
    if trait_category(key) != "history" or not isinstance(value, list):
        return value
    out: list[Any] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            out.append(item)
            continue
        clean = _PAREN.sub("", item).replace("_", " ").strip(" ,;-")
        clean = " ".join(clean.split())
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            out.append(clean)
    return out


def is_confirmable_key(key: str) -> bool:
    """True when a trait key is a user-steerable preference worth a Yes/No question."""
    return key.strip().lower() in CONFIRMABLE_TRAIT_KEYS


# ---------------------------------------------------------------------------
# Concrete steerable values — a confirmation must be about something actionable
# ---------------------------------------------------------------------------
#
# A Yes/No on "Sessions per week: Multiple times per week" tells the planner nothing.
# Every inferred steerable value is reduced to its concrete, plannable form ("3", "45",
# ["Monday", "Wednesday", "Friday"], "intermediate") or dropped when it has none. Declared
# values are the athlete's own words and are never touched.

FREQUENCY_KEYS = frozenset({
    "days_per_week", "typical_frequency", "training_frequency",
    "avg_sessions_per_week", "sessions_per_week",
})
TRAINING_DAY_KEYS = frozenset({"primary_training_days", "training_days", "available_days"})

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_WEEKDAY_RE = re.compile(
    r"\b(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(?:day|nesday|sday|urday|rsday)?s?\b",
    re.IGNORECASE,
)
_WEEKDAY_PREFIX = {d[:3].lower(): d for d in WEEKDAYS}

_NUMBER_WORDS = {
    "once": 1, "one": 1, "twice": 2, "two": 2, "three": 3, "thrice": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "daily": 7, "every day": 7, "everyday": 7,
}
_NUMBER_RE = re.compile(r"(\d+(?:[.,]\d+)?)(?:\s*(?:-|–|to)\s*(\d+(?:[.,]\d+)?))?")
_HOUR_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:h|hr|hrs|hour|hours)\b", re.IGNORECASE)

_EXPERIENCE = {
    "beginner": "beginner", "novice": "beginner", "new": "beginner",
    "returning": "returning", "intermediate": "intermediate",
    "advanced": "advanced", "elite": "advanced", "expert": "advanced",
}
_TIME_OF_DAY = re.compile(
    r"\b(early morning|morning|lunch(?:time)?|midday|noon|afternoon|evening|night|"
    r"\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2})s?\b",
    re.IGNORECASE,
)

# Words that carry no actionable content: a value made only of these is vague.
_VAGUE_WORDS = frozenset({
    "multiple", "several", "various", "varied", "varies", "vary", "variable", "mixed",
    "some", "many", "few", "a", "different", "diverse", "unknown", "unclear", "unsure",
    "unspecified", "specified", "not", "none", "n/a", "na", "tbd", "regular", "regularly",
    "frequent", "frequently", "often", "occasional", "occasionally", "sometimes",
    "irregular", "inconsistent", "flexible", "depends", "depending", "usually", "typically",
    "generally", "mostly", "most", "more", "less", "than", "or", "and", "other", "misc",
    "miscellaneous", "assorted", "lots", "lot", "plenty", "numerous", "couple", "standard",
    "typical", "normal", "usual", "whatever", "anything", "any", "available", "possible",
})
_FILLER_WORDS = frozenset({
    "times", "time", "per", "a", "the", "week", "weeks", "weekly", "each", "every",
    "sessions", "session", "workouts", "workout", "days", "day", "of", "in", "on", "at",
    "equipment", "exercises", "exercise", "movements", "types", "kinds", "kind", "type",
    "things", "stuff", "items", "options", "activities", "goals", "goal", "training",
    "minutes", "mins", "min", "length", "duration", "level", "it", "is", "be", "to", "week's",
})


def _number_from(value: Any) -> float | None:
    """A single number from a value: 3, "3", "3x a week", "3-4 times", "three times"."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        picked = _strength_minutes(value)
        return None if isinstance(picked, dict) else _number_from(picked)
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    m = _NUMBER_RE.search(text)
    if m:
        lo = float(m.group(1).replace(",", "."))
        hi = float(m.group(2).replace(",", ".")) if m.group(2) else lo
        return (lo + hi) / 2
    for word, n in _NUMBER_WORDS.items():
        if re.search(rf"\b{word}\b", text):
            return float(n)
    return None


def _minutes_from(value: Any) -> float | None:
    if isinstance(value, str) and not _NUMBER_RE.search(value):
        low = value.lower()
        if re.search(r"\bhalf an? hour\b", low):
            return 30.0
        if re.search(r"\ban? hour\b", low):
            return 60.0
    if isinstance(value, str):
        m = _HOUR_RE.search(value)
        if m and not re.search(r"\bmin", value, re.IGNORECASE):
            return float(m.group(1).replace(",", ".")) * 60
    return _number_from(value)


def _clean_number(n: float) -> int | float:
    n = round(n, 1)
    return int(n) if n == int(n) else n


def _weekdays_from(value: Any) -> list[str] | None:
    items = value if isinstance(value, list) else [value]
    found: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            continue
        low = item.lower()
        if re.search(r"\bweekdays?\b", low) and not re.search(r"\bweekends?\b", low):
            found.update(WEEKDAYS[:5])
        if re.search(r"\bweekends?\b", low):
            found.update(WEEKDAYS[5:])
        for m in _WEEKDAY_RE.finditer(item):
            found.add(_WEEKDAY_PREFIX[m.group(1)[:3].lower()])
    return [d for d in WEEKDAYS if d in found] or None


def is_vague_text(text: str) -> bool:
    """True when a phrase carries nothing actionable ("Multiple times per week",
    "various equipment", "unknown")."""
    words = re.findall(r"[a-z0-9/']+", text.lower())
    meaningful = [w for w in words if w not in _FILLER_WORDS]
    return all(w in _VAGUE_WORDS for w in meaningful)


def _concrete_text(value: Any) -> Any | None:
    if isinstance(value, str):
        return None if is_vague_text(value) else value
    if isinstance(value, list):
        kept = [v for v in value if not (isinstance(v, str) and is_vague_text(v)) and v is not None]
        return kept or None
    if isinstance(value, dict):
        return value or None
    return value


# Catalog equipment kinds, and the words people use for them.
EQUIPMENT_KINDS: tuple[str, ...] = (
    "dumbbell", "machine", "cable", "barbell", "kettlebell", "body only",
    # Home kit some exercises need (app/data/exercise_db.HOME_KIT); a gym has it all.
    "pull-up bar", "bench", "bands",
)
_EQUIPMENT_WORDS: tuple[tuple[str, str], ...] = (
    (r"dumb\s?-?b?ells?|\bdbs?\b", "dumbbell"),
    (r"machines?|smith", "machine"),
    (r"cables?|pulleys?", "cable"),
    (r"barb?ells?|\bbbs?\b", "barbell"),
    (r"kettle\s?-?b?ells?|\bkbs?\b", "kettlebell"),
    (r"body\s?-?weight|body only|calisthenics", "body only"),
    (r"(pull|chin)\s?-?up bar|doorway bar", "pull-up bar"),
    (r"\bbench(es)?\b(?!\s?press)", "bench"),
    (r"(resistance |elastic |exercise )?\bbands?\b", "bands"),
)


def equipment_kinds(value: Any) -> list[str]:
    """The catalog equipment kinds named in `value` (a phrase or a list of them), in the
    order they first appear: "Dumbbells or machines" -> ["dumbbell", "machine"]."""
    texts = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    found: list[tuple[int, int, str]] = []
    for n, text in enumerate(t for t in texts if isinstance(t, str)):
        low = text.lower()
        for pattern, kind in _EQUIPMENT_WORDS:
            m = re.search(pattern, low)
            if m:
                found.append((n, m.start(), kind))
    return list(dict.fromkeys(kind for _, _, kind in sorted(found)))


# Where "dumbbells or machines over barbells" stops naming what they prefer.
_PREFERENCE_CUT = re.compile(
    r"\s(?:over|rather than|instead of|more than|than|not|but not)\s"
    r"|\sto\s(?=(?:the\s)?(?:barbell|bar\b|dumb|machine|cable|kettle|body))"
    r"|[,;.]?\s*(?:no|avoid|avoiding|never)\s",
    re.IGNORECASE,
)


def preferred_equipment_kinds(value: Any) -> list[str]:
    """The equipment kinds a stated preference favours: only what comes before "over" /
    "rather than" / "to <equipment>" counts ("dumbbells or machines over barbells" ->
    ["dumbbell", "machine"])."""
    texts = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    kept = [_PREFERENCE_CUT.split(t, maxsplit=1)[0] for t in texts if isinstance(t, str)]
    return equipment_kinds(kept)


def concrete_steerable_value(key: str, value: Any) -> Any | None:
    """The concrete, plannable form of a steerable trait value, or None when it is vague.

    Frequency → sessions per week as a number (1-14); session length → minutes (10-240);
    training days → weekday names in week order; experience → a known level; time of day
    → a named slot or clock time; goals/equipment/exercises → the value minus filler
    phrases like "various" or "multiple". Non-steerable keys pass through unchanged.
    """
    k = key.strip().lower()
    if value is None or not is_confirmable_key(k):
        return value
    if k in FREQUENCY_KEYS:
        n = _number_from(value)
        return _clean_number(n) if n is not None and 0 < n <= 14 else None
    if k in SESSION_LENGTH_KEYS:
        n = _minutes_from(value)
        return round(n) if n is not None and 10 <= n <= 240 else None
    if k in TRAINING_DAY_KEYS:
        return _weekdays_from(value)
    if k == "experience_level":
        text = str(getattr(value, "value", value)).lower()
        for word, level in _EXPERIENCE.items():
            if re.search(rf"\b{word}\b", text):
                return level
        return None
    if k == "preferred_equipment":
        return preferred_equipment_kinds(value) or None
    if k == "preferred_training_time":
        if isinstance(value, dict):  # a window learned from workouts (training_time.py)
            from app.coach.training_time import clean

            return clean(value)
        if not isinstance(value, str):
            return None
        m = _TIME_OF_DAY.search(value)
        return m.group(1).lower() if m else None
    return _concrete_text(value)


def is_named_gear_only(trait: ProfileTrait) -> bool:
    """An "equipment you have" row stored only because the athlete named some gear in
    chat ("I prefer dumbbells over barbells" -> "Equipment: dumbbells, barbells"). Naming
    gear says nothing about having it, so these rows are never asked about or planned
    from, and the profile rebuild deletes them. No longer written (app/coach/
    profile_refiner.map_entities_to_traits); this cleans rows stored before."""
    return (
        trait.key == "equipment_access"
        and trait.source == TraitSource.inferred_chat
        and trait.metadata.get("entity_type") == "equipment"
        and not trait.metadata.get("confirmed_by_user")
    )


def is_inferred_unconfirmed(trait: ProfileTrait) -> bool:
    """An inference the athlete has not stood behind (not declared, not confirmed)."""
    return trait.source != TraitSource.declared and not trait.metadata.get("confirmed_by_user")


def needs_confirmation(trait: ProfileTrait) -> bool:
    """Whether the profile screen should ask the athlete to confirm this trait.

    Only unconfirmed candidate traits with a steerable key and a concrete value qualify;
    everything else (hard facts, health/data inferences, numbers the extractors own,
    vague phrasing) is kept silently.
    """
    return (
        (
            trait.status == TraitStatus.candidate
            # Deterministic extractors keep steerable inferences active (they may be
            # well-corroborated) but still owe the athlete a "sound right?" (§2.4).
            or (trait.status == TraitStatus.active and trait.metadata.get("requires_confirmation"))
        )
        and trait.source != TraitSource.declared
        and not trait.metadata.get("confirmed_by_user")
        and not is_named_gear_only(trait)
        and is_confirmable_key(trait.key)
        # Never ask about a vague value ("Multiple times per week"): nothing to steer.
        and concrete_steerable_value(trait.key, trait.value) is not None
    )


# ---------------------------------------------------------------------------
# Canonical trait keys — one fact, one key
# ---------------------------------------------------------------------------
#
# The extractors, the data suggestion pass and the chat analyzer all write traits. Left to
# itself the LLM invents keys ("preferred_workout_days", "training_history",
# "lat_pulldown_frequency"), so one fact ends up under several keys that disagree (two
# "preferred days" with different weekdays) and raw per-exercise counts crowd the profile.
# Every key is mapped to its canonical form before it is stored, and stored rows are
# canonicalized on each profile rebuild (app/coach/profile.py).

TRAIT_KEY_ALIASES: dict[str, str] = {
    # Weekdays: one schedule trait, whatever the source called it
    **{k: "primary_training_days" for k in (
        "training_days", "available_days", "preferred_days", "preferred_training_days",
        "preferred_workout_days", "workout_days", "usual_training_days", "typical_training_days",
        "training_weekdays", "workout_weekdays", "gym_days", "lifting_days", "schedule_days",
    )},
    # Frequency
    **{k: "avg_sessions_per_week" for k in (
        "typical_frequency", "training_frequency", "sessions_per_week", "workout_frequency",
        "weekly_frequency", "workouts_per_week", "weekly_sessions", "gym_frequency",
    )},
    # Session length (gym workouts only)
    **{k: "session_minutes" for k in (
        "session_length", "session_duration", "workout_duration", "workout_length",
        "workout_minutes", "typical_session_minutes",
    )},
    # Equipment
    **{k: "equipment_access" for k in ("equipment", "available_equipment", "gym_equipment")},
    # Equipment the athlete likes to train with (a ranking, not what they have)
    **{k: "preferred_equipment" for k in (
        "equipment_preference", "equipment_preferences", "favorite_equipment",
        "favourite_equipment", "preferred_equipment_types",
    )},
    # The three exercise tiers and the never-list for equipment (app/models/structured_profile)
    **{k: "avoided_exercises" for k in (
        "dislikes", "disliked_exercises", "exercises_to_avoid", "exercise_dislikes",
    )},
    **{k: "never_exercises" for k in (
        "excluded_exercises", "banned_exercises", "exercise_never", "exercises_never",
        "never_list", "exercise_exclusions",
    )},
    **{k: "never_equipment" for k in (
        "excluded_equipment", "banned_equipment", "equipment_never", "equipment_exclusions",
    )},
    **{k: "liked_exercises" for k in ("exercise_likes", "favourite_lifts", "favorite_lifts")},
    **{k: "equipment_preset" for k in ("gym_profile", "gym_type", "training_location")},
    # Coaching style dials
    **{k: "coaching_push" for k in ("push_level", "coaching_intensity", "how_hard_to_push")},
    **{k: "novelty_appetite" for k in ("novelty", "exercise_novelty", "variety_appetite")},
    **{k: "explanation_depth" for k in ("explanations", "explanation_level", "detail_level")},
    **{k: "body_mass_kg" for k in ("body_mass", "body_weight", "bodyweight_kg")},
    # Lifts the athlete knows
    **{k: "preferred_exercises" for k in (
        "usual_exercises", "top_exercises", "favorite_exercises", "favourite_exercises",
        "common_exercises", "frequent_exercises", "main_lifts",
    )},
    # Kinds of training
    **{k: "activity_mix" for k in (
        "activities", "activity_types", "sports", "preferred_activities", "usual_activities",
        "training_types", "training_modalities",
    )},
    # Races
    **{k: "race_history" for k in ("races", "recent_races", "events_completed", "recent_race")},
    # Endurance (the EnduranceExtractor's keys)
    "runs_per_week": "running_sessions_per_week",
    "weekly_runs": "running_sessions_per_week",
    "longest_run_minutes": "longest_recent_run_minutes",
    "longest_run": "longest_recent_run_minutes",
}

# Keys that are raw data or noise, never a profile trait: per-exercise counts, an exercise
# count, and muscle-group tallies replaced by weekly sets per movement pattern. The coach
# reads per-exercise history through its `get_training_history` tool instead.
RETIRED_TRAIT_KEYS = frozenset({
    "exercise_diversity", "exercise_variety", "top_muscle_groups", "muscle_group_imbalance",
    "volume_by_muscle_group",
})
_PER_EXERCISE_KEY = re.compile(r"^exercise_(freq|frequency|count)[:_]|_(freq|frequency|count)$")

# "Preferred exercises" are lifts; an LLM sometimes fills them with activity categories.
_ACTIVITY_WORDS = frozenset({
    "running", "run", "runs", "trail running", "cycling", "biking", "bike", "swimming", "swim",
    "strength", "strength training", "weight training", "weights", "lifting", "core",
    "mobility", "stretching", "yoga", "pilates", "hiking", "walking", "cardio", "hiit",
    "rowing", "climbing", "crossfit", "elliptical", "indoor cycling", "treadmill running",
})


def is_retired_trait_key(key: str) -> bool:
    """True for raw-data keys that are never stored as traits (see RETIRED_TRAIT_KEYS)."""
    k = key.strip().lower()
    if k in RETIRED_TRAIT_KEYS or k.startswith("exercise_freq:"):
        return True
    return bool(_PER_EXERCISE_KEY.search(k)) and k not in TRAIT_KEY_ALIASES and k not in FREQUENCY_KEYS


def _race_text(value: dict[str, Any]) -> str | None:
    races = [str(v) for k, v in value.items() if "race" in str(k).lower() and v]
    return "; ".join(races) or None


def canonical_trait(key: str, value: Any) -> tuple[str, Any] | None:
    """The canonical (key, value) for a trait, or None when it is never stored.

    Aliases map to one key (`preferred_workout_days` → `primary_training_days`), raw
    per-exercise keys are dropped, a `training_history` blob keeps only what it says about
    races (its run numbers belong to the endurance extractor) or becomes the athlete's own
    `lifetime_history` text, and activity categories proposed as `preferred_exercises`
    become `activity_mix`."""
    k = key.strip()
    low = k.lower()
    if low == "training_history":
        if isinstance(value, dict):
            race = _race_text(value)
            return ("race_history", race) if race else None
        if isinstance(value, str) and value.strip():
            return "lifetime_history", value
        return None
    k = TRAIT_KEY_ALIASES.get(low, k)
    if is_retired_trait_key(k):
        return None
    if k == "preferred_exercises" and isinstance(value, list):
        activities = [v for v in value if isinstance(v, str) and _activity_word(v)]
        if activities and len(activities) == len(value):
            return "activity_mix", value
        if activities:
            value = [v for v in value if v not in activities]
    return k, value


def _activity_word(text: str) -> bool:
    clean = " ".join(_PAREN.sub("", text).replace("_", " ").lower().split())
    return clean in _ACTIVITY_WORDS


# Half-life defaults for different trait categories (days)
TRAIT_HALF_LIVES: dict[str, int] = {
    # Declared traits: no automatic decay (user stated them explicitly)
    "age": 0,
    "sex": 0,
    "experience_level": 0,
    "goal": 30,  # Goals may change monthly
    "injuries": 90,  # Injuries may take months to heal
    "safety_constraints": 0,  # Never decay safety constraints
    
    # Health baselines: update weekly
    "hrv_baseline_ms": 7,
    "rhr_baseline_bpm": 7,
    "sleep_baseline_hours": 7,
    
    # Training state: update weekly
    "e1rm": 7,
    "acute_load": 7,
    "chronic_load": 28,
    "acwr": 7,
    "readiness_today": 1,  # Daily
    "days_since_training": 1,
    "detraining_flag": 7,
    
    # Volume and tolerance: update every 2-4 weeks
    "volume_tolerance": 14,
    "adherence": 14,
    "consistency": 28,
    
    # Mental state: daily
    "stress_level": 1,
    "motivation": 7,
    "mood": 1,
    "sleep_quality": 1,
    "life_load": 7,
}
