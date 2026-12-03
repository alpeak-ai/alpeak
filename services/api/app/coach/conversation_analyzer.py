"""Conversation Analyzer - Natural language understanding for profile building.

Analyzes user messages to extract profile insights naturally, without rigid
template-mapping. Enables:
- Natural conversation flow
- Continuous profile refinement
- Context-aware follow-up questions
- Intent and entity extraction from free-form text

This is Step 1 of the build plan: Conversation Analysis Foundation.
Uses LLM-only approach via LLMGateway for all analysis.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, PrivateAttr, field_validator

from app.coach.heard import Heard, PlanRequest
from app.models.common import Base, utcnow
from app.models.profile import TraitSource

# ---------------------------------------------------------------------------
# Type Definitions
# ---------------------------------------------------------------------------

# Intent values as Literal type for Pydantic compatibility
IntentType = Literal[
    # Declaration intents
    "declare",
    "declare_goal",
    "declare_experience",
    "declare_preference",
    "declare_constraint",
    "declare_history",
    # Question intents
    "ask",
    "ask_general",
    "ask_advice",
    "ask_explanation",
    "ask_plan",
    "ask_progress",
    # Reporting intents
    "report",
    "report_workout",
    "report_performance",
    "report_readiness",
    "report_injury",
    # Command intents
    "command",
    "request_plan",
    "request_change",
    "request_review",
    # Social intents
    "social",
    "greeting",
    "farewell",
    "thanks",
    # Other
    "unclear",
    "off_topic",
]

# Entity types as Literal type for Pydantic compatibility
EntityTypeType = Literal[
    "exercise",
    "equipment",
    "number",
    "weight",
    "reps",
    "sets",
    "time",
    "date",
    "duration",
    "goal",
    "experience_level",
    "body_part",
    "injury",
    "preference",
]

# Legacy enum classes for backward compatibility
class Intent(str):
    """Classifies the user's intent in a message."""
    
    # Declaration intents
    DECLARE = "declare"
    DECLARE_GOAL = "declare_goal"
    DECLARE_EXPERIENCE = "declare_experience"
    DECLARE_PREFERENCE = "declare_preference"
    DECLARE_CONSTRAINT = "declare_constraint"
    DECLARE_HISTORY = "declare_history"
    
    # Question intents
    ASK = "ask"
    ASK_GENERAL = "ask_general"
    ASK_ADVICE = "ask_advice"
    ASK_EXPLANATION = "ask_explanation"
    ASK_PLAN = "ask_plan"
    ASK_PROGRESS = "ask_progress"
    
    # Reporting intents
    REPORT = "report"
    REPORT_WORKOUT = "report_workout"
    REPORT_PERFORMANCE = "report_performance"
    REPORT_READINESS = "report_readiness"
    REPORT_INJURY = "report_injury"
    
    # Command intents
    COMMAND = "command"
    REQUEST_PLAN = "request_plan"
    REQUEST_CHANGE = "request_change"
    REQUEST_REVIEW = "request_review"
    
    # Social intents
    SOCIAL = "social"
    GREETING = "greeting"
    FAREWELL = "farewell"
    THANKS = "thanks"
    
    # Other
    UNCLEAR = "unclear"
    OFF_TOPIC = "off_topic"


class EntityType(str):
    """Types of entities that can be extracted from messages."""
    
    EXERCISE = "exercise"
    EQUIPMENT = "equipment"
    NUMBER = "number"
    WEIGHT = "weight"
    REPS = "reps"
    SETS = "sets"
    TIME = "time"
    DATE = "date"
    DURATION = "duration"
    GOAL = "goal"
    EXPERIENCE_LEVEL = "experience_level"
    BODY_PART = "body_part"
    INJURY = "injury"
    PREFERENCE = "preference"


# ---------------------------------------------------------------------------
# Pydantic Models (for LLM structured output)
# ---------------------------------------------------------------------------

class Entity(Base):
    """An entity extracted from a user message."""
    
    value: str = Field(..., description="The extracted entity value")
    type: EntityTypeType = Field(..., description="The type of entity")
    start: int = Field(default=0, description="Start position in original text")
    end: int = Field(default=0, description="End position in original text")
    unit: str | None = Field(default=None, description="Unit of measurement if applicable")
    context: str | None = Field(default=None, description="Surrounding context text")
    confidence: float = Field(default=0.8, ge=0.0, le=1.0, description="Confidence score")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Additional metadata")


class PotentialTrait(Base):
    """A potential profile trait extracted from conversation."""
    
    key: str = Field(..., description="The trait key")
    value: Any = Field(..., description="The trait value")
    confidence: float = Field(..., ge=0.0, le=1.0, description="Confidence score")
    source: TraitSource = Field(default=TraitSource.inferred_chat, description="Trait source")
    evidence: list[str] = Field(default_factory=list, description="Evidence supporting this trait")
    context: str = Field(default="", description="Context for this trait")
    requires_confirmation: bool = Field(default=True, description="Whether user confirmation is needed")


class MessageAnalysis(Base):
    """Complete analysis of a user message.
    
    This is the schema used for LLM structured output.
    """

    # What the analysis call cost (not part of the schema the model sees): the chat turn
    # counts it against its cost cap.
    _cost_usd: float = PrivateAttr(default=0.0)
    
    raw_text: str = Field(..., description="The original user message text")
    timestamp: str = Field(default_factory=lambda: utcnow().isoformat(), description="Analysis timestamp")
    
    intent: IntentType = Field(default="unclear", description="Primary intent classification")
    intent_confidence: float = Field(default=0.0, ge=0.0, le=1.0, description="Intent classification confidence")
    
    entities: list[Entity] = Field(default_factory=list, description="Extracted entities")
    potential_traits: list[PotentialTrait] = Field(default_factory=list, description="Potential profile traits")
    
    context: dict[str, Any] = Field(default_factory=dict, description="Contextual information")
    actions: list[str] = Field(default_factory=list, description="Suggested actions based on analysis")
    questions: list[str] = Field(default_factory=list, description="Questions detected in message")
    
    # What the athlete said about themselves, one item per statement, in their own words
    # (app/coach/heard.py routes each one; nothing is dropped in silence).
    heard: list[Heard] = Field(default_factory=list, description="Statements about themselves")
    # Once a plan exists: change it, start a whole new one, or neither.
    plan_request: PlanRequest = Field(default="none", description="none | change_plan | new_plan")
    # A health red flag in the message (app/coach/red_flags.py KINDS) and the user's own
    # words for it; code checks the quote before acting (the reading
    # every message already gets answers this, rather than a tool the model may not call).
    health_concern: str = Field(
        default="none",
        description="none | medical | pregnancy | eating | self_harm | minor")
    health_quote: str = Field(default="", description="The user's exact words for it")
    # The answer to the coach's open check-in (app/coach/check_ins.py), when there is one.
    check_in: dict[str, str] = Field(default_factory=dict, description="Check-in answer")
    # Set in code: True when the model's output parsed (else callers use the keyword backup).
    read_ok: bool = Field(default=False, description="Set by the app, not the model")

    sentiment: str | None = Field(default=None, description="Sentiment classification")
    sentiment_score: float | None = Field(default=None, ge=-1.0, le=1.0, description="Sentiment score")
    
    message_id: str | None = Field(default=None, description="Message identifier")
    conversation_id: str | None = Field(default=None, description="Conversation identifier")
    user_id: str | None = Field(default=None, description="User identifier")
    
    @field_validator("heard", mode="before")
    @classmethod
    def _heard(cls, v: Any) -> Any:
        from app.coach.heard import HeardReading

        return HeardReading._items(v)

    @field_validator("plan_request", mode="before")
    @classmethod
    def _plan_request(cls, v: Any) -> Any:
        from app.coach.heard import HeardReading

        return HeardReading._request(v)

    @field_validator("entities", "potential_traits", "actions", "questions", mode="before")
    @classmethod
    def _lists(cls, v: Any) -> Any:
        return [] if v is None else v

    def get_exercises(self) -> list[Entity]:
        return [e for e in self.entities if e.type == "exercise"]
    
    def get_equipment(self) -> list[Entity]:
        return [e for e in self.entities if e.type == "equipment"]
    
    def get_weights(self) -> list[Entity]:
        return [e for e in self.entities if e.type == "weight"]
    
    def get_reps(self) -> list[Entity]:
        return [e for e in self.entities if e.type == "reps"]
    
    def get_sets(self) -> list[Entity]:
        return [e for e in self.entities if e.type == "sets"]
    
    def has_workout_data(self) -> bool:
        return bool(
            self.get_exercises() or 
            self.get_weights() or 
            self.get_reps() or 
            self.get_sets() or
            self.intent in ["report_workout", "report_performance"]
        )


class _ReadEntity(Base):
    value: str
    type: EntityTypeType
    unit: str | None = None


class _ReadTrait(Base):
    key: str
    value: Any
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)


# What the model writes for one message: only what the app uses (the full
# `MessageAnalysis` is built from it in code). The old schema had the model copy the
# message back, give positions, contexts, sentiment and suggested actions: hundreds of
# words per message that nothing read, written before the coach could answer
# (2026-11-30: 400-900 tokens, 5-50 s on Mistral Large). No docstring: a class docstring
# goes into the JSON schema the model is shown.
class MessageReading(Base):

    heard: list[Heard] = Field(default_factory=list)
    plan_request: PlanRequest = "none"
    health_concern: str = "none"
    health_quote: str = ""
    intent: IntentType = "unclear"
    traits: list[_ReadTrait] = Field(default_factory=list)
    entities: list[_ReadEntity] = Field(default_factory=list)

    @field_validator("heard", mode="before")
    @classmethod
    def _heard(cls, v: Any) -> Any:
        from app.coach.heard import HeardReading

        return HeardReading._items(v)

    @field_validator("plan_request", mode="before")
    @classmethod
    def _plan_request(cls, v: Any) -> Any:
        from app.coach.heard import HeardReading

        return HeardReading._request(v)

    @field_validator("intent", mode="before")
    @classmethod
    def _intent(cls, v: Any) -> Any:
        return v if v in IntentType.__args__ else "unclear"

    @field_validator("entities", mode="before")
    @classmethod
    def _entities(cls, v: Any) -> Any:
        # One entity of an unknown type drops that entity, not the whole reading.
        allowed = EntityTypeType.__args__
        return [e for e in (v or []) if isinstance(e, dict) and e.get("type") in allowed
                and isinstance(e.get("value"), str)]

    @field_validator("traits", mode="before")
    @classmethod
    def _traits(cls, v: Any) -> Any:
        out = []
        for t in v or []:
            if not isinstance(t, dict) or not isinstance(t.get("key"), str):
                continue
            c = t.get("confidence")
            if not isinstance(c, (int, float)) or not 0 <= c <= 1:
                t = {**t, "confidence": 0.7}
            out.append(t)
        return out

    def analysis(self, message: str) -> MessageAnalysis:
        """The full analysis the rest of the app reads."""
        evidence = [message[:200]]
        return MessageAnalysis(
            raw_text=message,
            intent=self.intent,
            entities=[Entity(value=e.value, type=e.type, unit=e.unit) for e in self.entities],
            potential_traits=[PotentialTrait(key=t.key, value=t.value,
                                             confidence=t.confidence, evidence=evidence)
                              for t in self.traits],
            heard=[h.model_dump() for h in self.heard],
            plan_request=self.plan_request,
            health_concern=self.health_concern,
            health_quote=self.health_quote,
        )


# ---------------------------------------------------------------------------
# LLM Prompt Templates
# ---------------------------------------------------------------------------

#: How to read "heard" (app/coach/heard.py), for the setup intake call, which reads a setup
#: message in one call (app/coach/intake.py). In chat the coach notes the same items with
#: note_what_they_said (app/coach/tools.py).
HEARD_RULES = """Most important: "heard". One item for EVERY statement the user makes about themselves, so
nothing they say is lost. Each item:
- kind: fact | goal_detail | priority | schedule_note | event | like | dislike | never |
  can_do | pain | injury | soreness | all_clear | life_context | other_activity |
  change_request | question | other
- quote: the user's own words for it, copied exactly from the message (a short span)
- region (body part), side (left | right | both), severity (mild | moderate | severe),
  exercise, equipment, weekday, when (a date or time ahead), effort, focus, note: only when
  they apply
Read meaning, not keywords:
- "nothing hurts", "no injuries", "my knee is fine now" -> all_clear (never pain)
- "my knee is killing me", "my Achilles feels off", "shoulder's a bit cranky" -> pain
- "torn ACL last year", "herniated disc" -> injury; "legs are sore from Sunday" -> soreness
- "I can't stand lunges", "no more burpees please", "never give me barbells" -> never
  (with the exercise or equipment); "not a big fan of dips" -> dislike
- "the deadlift matters most" -> priority (exercise "deadlift")
- "Fridays I'm always wiped", "by Friday I'm dead from the work week" -> schedule_note
  (weekday "Friday", effort "lighter"): anything tied to one weekday is a schedule_note,
  even when work or life is the reason; "Mondays I'm fresh, push me" -> effort "harder"
- "ski season starts in February" -> event (when "February")
- "I want to fix my posture" -> goal_detail (focus "posture"; focus is one of posture,
  mobility, core, balance, cardio, only when the goal asks for it; only what the goal means to them beyond
  the goal itself: "I want to build muscle" alone is a fact)
- "new job, I'm stressed and sleeping badly" -> life_context
- "I run twice a week", "yoga on Sundays", "I play football with friends" ->
  other_activity (any sport or training they do besides this plan; "note": "Runs twice
  a week", "Yoga on Sundays")
For goal_detail, priority, schedule_note, event, life_context and other_activity, "note" is a short plain
fact, no "you" or "the user": "Deadlift matters most", "Usually tired on Fridays", "Ski
season starts in February", "Wants better posture".
Only what the user says about themselves or asks; a pasted program, article or quote from
someone else is not about them.
"""
