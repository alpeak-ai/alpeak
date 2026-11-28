"""LLM synthesis engine (DESIGN.md §16 step 7).

The synthesizer generates insights from athlete observations using the LLM
and knowledge packs. It implements bounded periodic synthesis with curation
Gate integration.

Key principles:
- Bounded: Limited in scope and frequency
- Periodic: Runs on a schedule (not continuous)
- Grounded: All insights must be grounded in knowledge packs
- Cited: All insights must have explicit citations
- Deterministic: Pure functions have no I/O, no randomness
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.config import Settings
from app.llm.gateway import LLMGateway, LLMResult
from app.models.knowledge import (
    EntryScope,
    InsightType,
    SynthesisInsight,
    SynthesisResult,
    SynthesisStatus,
)
from app.models.observation import Observation
from app.models.usage import Feature

from .models import SynthesisConfig
from .retriever import KnowledgeRetriever

if TYPE_CHECKING:
    from .repository import KnowledgePackRepository

logger = logging.getLogger(__name__)


@dataclass
class SynthesisContext:
    """Context for a synthesis run."""

    athlete_id: str
    observations: list[Observation]
    knowledge_context: str
    as_of: datetime
    config: SynthesisConfig


class Synthesizer:
    """LLM-driven synthesis engine for generating insights from observations.

    The synthesizer:
    1. Retrieves relevant knowledge based on observations
    2. Builds a prompt with observations and knowledge context
    3. Calls the LLM to generate insights
    4. Validates and structures the insights
    5. Adds citations and evidence links

    Deterministic constraints:
    - LLM calls are injected via gateway (metered)
    - Clock is injected via as_of parameter
    - Repository access is injected via retriever
    - No randomness in pure functions
    """

    def __init__(
        self,
        llm_gateway: LLMGateway,
        retriever: KnowledgeRetriever,
        settings: Settings,
        config: SynthesisConfig | None = None,
    ) -> None:
        """Initialize the synthesizer.

        Args:
            llm_gateway: LLM gateway for making model calls
            retriever: Knowledge retriever for fetching relevant knowledge
            settings: Application settings
            config: Optional synthesis configuration
        """
        self.llm_gateway = llm_gateway
        self.retriever = retriever
        self.settings = settings
        self.config = config or SynthesisConfig()

    def synthesize(
        self,
        athlete_id: str,
        observations: list[Observation],
        as_of: datetime | None = None,
    ) -> SynthesisResult:
        """Run synthesis on observations.

        Args:
            athlete_id: The athlete to synthesize insights for
            observations: List of observations to analyze
            as_of: The timestamp for the synthesis (defaults to now)

        Returns:
            SynthesisResult with generated insights
        """
        context, prompt = self.prepare(athlete_id, observations, as_of)
        result = self._call_llm(prompt, context)
        return self.finish(context, result)

    def prepare(
        self,
        athlete_id: str,
        observations: list[Observation],
        as_of: datetime | None = None,
    ) -> tuple[SynthesisContext, list[dict[str, Any]]]:
        """Everything before the model call: bound the observations, retrieve knowledge,
        build the prompt. Deterministic, so the keyless suite runs it for real."""
        if as_of is None:
            as_of = datetime.now()

        observations = observations[-self.config.max_observations :]
        knowledge_context = self._get_knowledge_context(observations)
        context = SynthesisContext(
            athlete_id=athlete_id,
            observations=observations,
            knowledge_context=knowledge_context,
            as_of=as_of,
            config=self.config,
        )
        return context, self._build_prompt(context)

    def finish(self, context: SynthesisContext, result: LLMResult) -> SynthesisResult:
        """Everything after the model call: parse, validate and enrich the reply. Pure, so
        the keyless suite feeds it recorded real model replies (tests/fixtures/llm)."""
        insights = self._parse_insights(result)
        insights = self._enrich_insights(insights, context, result)
        return SynthesisResult(
            synthesis_id=f"synthesis:{context.athlete_id}:{context.as_of.isoformat()}",
            athlete_id=context.athlete_id,
            timestamp=context.as_of,
            observations=[obs.external_id for obs in context.observations],
            insights=insights,
            status=SynthesisStatus.completed,
            model=result.model,
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            cost_usd=result.cost_usd,
            metadata={
                "observation_count": len(context.observations),
                "knowledge_packs_used": self._extract_pack_ids(context.knowledge_context),
            },
        )

    def should_run(self, last_run: datetime | None) -> bool:
        """Check if synthesis should run based on cadence.

        Args:
            last_run: When synthesis was last run (None if never)

        Returns:
            True if synthesis should run
        """
        if last_run is None:
            return True

        return (datetime.now() - last_run) >= timedelta(days=self.config.cadence_days)

    def _get_knowledge_context(
        self,
        observations: list[Observation],
    ) -> str:
        """Get relevant knowledge context for the observations.

        Args:
            observations: List of observations to analyze

        Returns:
            Formatted knowledge context string
        """
        # Extract keywords from observations
        keywords = self._extract_keywords(observations)

        if not keywords:
            # Fall back to general knowledge
            return self.retriever.get_context(
                "strength training periodization volume recovery",
                max_tokens=self.config.max_context_tokens,
            )

        # Get context for each keyword and combine
        # Split the budget across the keywords actually queried (at most 5).
        queried = keywords[:5]
        per_keyword = max(1, self.config.max_context_tokens // len(queried))
        contexts = []
        for keyword in queried:
            context = self.retriever.get_context(keyword, max_tokens=per_keyword)
            if context and context != "No relevant knowledge found.":
                contexts.append(context)

        if not contexts:
            return "No specific knowledge context found. Use general strength training principles."

        return "\n\n".join(contexts)

    def _extract_keywords(self, observations: list[Observation]) -> list[str]:
        """Extract relevant keywords from observations."""
        keywords = set()

        for obs in observations:
            # Add observation kind
            keywords.add(obs.kind.value)

            # Extract from payload
            payload = obs.payload

            # For activity observations
            if obs.kind.value == "activity":
                if "exercise_name" in payload:
                    keywords.add(payload["exercise_name"])
                if "movement_pattern" in payload:
                    keywords.add(payload["movement_pattern"])
                if "category" in payload:
                    keywords.add(payload["category"])

            # For health observations
            elif obs.kind.value == "health":
                if "metric" in payload:
                    keywords.add(payload["metric"])
                    keywords.add(f"{payload['metric']}_recovery")

            # For readiness observations
            elif obs.kind.value == "readiness":
                if "readiness_score" in payload:
                    keywords.add("readiness")
                    keywords.add("fatigue")
                if "pain" in payload:
                    keywords.add("pain")
                    keywords.add("injury")

        # Add common synthesis keywords
        keywords.update(
            [
                "periodization",
                "volume",
                "intensity",
                "progression",
                "recovery",
                "adaptation",
                "pattern",
                "trend",
            ]
        )

        return sorted(keywords)

    def _extract_pack_ids(self, context: str) -> list[str]:
        """Extract pack IDs from knowledge context."""
        import re

        return re.findall(r"\[Source: ([^\]]+)\]", context)

    def _build_prompt(self, context: SynthesisContext) -> list[dict[str, Any]]:
        """Build the LLM prompt for synthesis.

        Args:
            context: Synthesis context

        Returns:
            List of message dicts for the LLM
        """
        # Format observations
        obs_text = self._format_observations(context.observations)

        # Build system prompt
        system_prompt = self._get_system_prompt()

        # Build user prompt
        user_prompt = f"""OBSERVATIONS:
{obs_text}

KNOWLEDGE CONTEXT:
{context.knowledge_context}

INSTRUCTIONS:
Analyze the observations above using the provided knowledge context.
Generate insights that are grounded in the knowledge context.
Each insight must include:
- A type (pattern, trend, anomaly, recommendation, prediction, explanation)
- A title
- Content with specific details
- A confidence score (0.0-1.0)
- Citations to specific knowledge entries
- Evidence references to observation IDs

Respond with a JSON object containing an "insights" array.
Each insight should be an object with the following fields:
- insight_type (string): One of "pattern", "trend", "anomaly", "recommendation", "prediction", "explanation"
- title (string): A concise title
- content (string): The insight content
- confidence (number): 0.0 to 1.0
- citations (array of strings): Knowledge entry IDs
- evidence (array of strings): Observation IDs
- scope (string, optional): The scope of the insight
- scope_value (string, optional): Specific value for the scope

Focus on actionable insights that can inform training decisions.
Be specific and cite your sources.

Respond ONLY with the JSON object, no other text."""

        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

    def _get_system_prompt(self) -> str:
        """Get the system prompt for synthesis."""
        return """You are an expert strength training coach and data analyst.
Your task is to analyze athlete training data and generate actionable insights
grounded in evidence-based strength training principles.

Guidelines:
1. Only make claims that are directly supported by the knowledge context
2. Every insight must have explicit citations
3. Every insight must reference the specific observations that support it
4. Use appropriate confidence scores (higher for well-supported insights)
5. Be specific and actionable
6. Prioritize insights that can inform training decisions
7. Consider both short-term patterns and long-term trends
8. Flag potential issues (overtraining, poor recovery, plateaus)
9. Suggest adjustments when appropriate
10. Always ground recommendations in the knowledge context"""

    def _format_observations(self, observations: list[Observation]) -> str:
        """Format observations for the prompt."""
        if not observations:
            return "No observations available."

        lines = []
        for i, obs in enumerate(observations, 1):
            lines.append(f"Observation {i} (ID: {obs.external_id}):")
            lines.append(f"  Kind: {obs.kind.value}")
            lines.append(f"  Timestamp: {obs.timestamp.isoformat()}")
            lines.append(f"  Day: {obs.day.isoformat()}")
            lines.append(f"  Source: {obs.source}")
            lines.append(f"  Payload: {json.dumps(obs.payload, indent=2)}")
            lines.append("")

        return "\n".join(lines)

    def _call_llm(
        self,
        prompt: list[dict[str, Any]],
        context: SynthesisContext,
    ) -> LLMResult:
        """Call the LLM to generate insights.

        Args:
            prompt: List of message dicts
            context: Synthesis context

        Returns:
            LLMResult from the gateway
        """
        return self.llm_gateway.complete(
            messages=prompt,
            feature=Feature.synthesis,
            system=None,  # System prompt is included in the messages
            max_tokens=4096,
        )

    def _parse_insights(self, result: LLMResult) -> list[SynthesisInsight]:
        """Parse insights from the model's reply.

        Tolerates the shapes real models send (pinned by recorded replies in
        tests/fixtures/llm/synthesis): fenced or prose-wrapped JSON, a bare array instead
        of {"insights": [...]}, and explicit nulls for optional fields. An insight that
        still cannot be validated is dropped, never stored half-formed.
        """
        if result.offline:
            logger.warning("Synthesis running in offline mode, no insights generated")
            return []

        data = _loads_json_reply(result.text)
        if isinstance(data, dict):
            items = data.get("insights")
        else:
            items = data
        if not isinstance(items, list):
            # The reply's length, not its text: it is built from the athlete's data.
            logger.warning("Synthesis reply has no insights list (%d chars)", len(result.text))
            return []

        insights: list[SynthesisInsight] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            insight = _insight_from_reply(raw, f"insight:{len(insights) + 1}")
            if insight is not None:
                insights.append(insight)
        return insights

    def _enrich_insights(
        self,
        insights: list[SynthesisInsight],
        context: SynthesisContext,
        result: LLMResult,
    ) -> list[SynthesisInsight]:
        """Enrich insights with additional metadata.

        Args:
            insights: List of parsed insights
            context: Synthesis context
            result: LLMResult from the gateway

        Returns:
            List of enriched insights
        """
        enriched = []
        for i, insight in enumerate(insights):
            # Ensure confidence is within bounds
            confidence = max(0.0, min(1.0, insight.confidence))

            # Filter out very low confidence insights
            if confidence < self.config.min_confidence:
                continue

            # Limit to max insights
            if i >= self.config.max_insights:
                break

            # Create enriched insight
            enriched_insight = SynthesisInsight(
                id=insight.id or f"insight:{i}",
                insight_type=insight.insight_type,
                title=insight.title,
                content=insight.content,
                confidence=confidence,
                citations=insight.citations,
                evidence=insight.evidence,
                scope=insight.scope,
                scope_value=insight.scope_value,
                metadata={
                    **insight.metadata,
                    "synthesis_timestamp": context.as_of.isoformat(),
                    "athlete_id": context.athlete_id,
                    "model": result.model,
                },
            )
            enriched.append(enriched_insight)

        return enriched

    def synthesize_for_profile(
        self,
        athlete_id: str,
        profile_data: dict[str, Any],
        observations: list[Observation],
        as_of: datetime | None = None,
    ) -> SynthesisResult:
        """Synthesize insights specifically for profile updates.

        This method focuses on generating insights that can be used to update
        the athlete's profile traits.

        Args:
            athlete_id: The athlete to synthesize for
            profile_data: Current profile data
            observations: Recent observations
            as_of: Timestamp for the synthesis

        Returns:
            SynthesisResult with profile-focused insights
        """
        # Add profile context to observations
        profile_obs = Observation(
            user_id=athlete_id,
            kind=Observation.kind.value,  # type: ignore
            source="profile",
            external_id=f"profile:{athlete_id}:{as_of.isoformat() if as_of else ''}",
            timestamp=as_of or datetime.now(),
            day=(as_of or datetime.now()).date(),
            payload=profile_data,
            created_at=datetime.now(),
        )

        return self.synthesize(
            athlete_id=athlete_id,
            observations=[profile_obs] + observations,
            as_of=as_of,
        )

    def get_periodic_synthesis_config(self) -> SynthesisConfig:
        """Get the configuration for periodic synthesis."""
        return self.config


class DeterministicSynthesizer:
    """Deterministic fallback synthesizer for offline mode.

    This synthesizer generates insights using deterministic rules rather than
    an LLM. It's used when the LLM is not available (offline mode).
    """

    def __init__(
        self,
        retriever: KnowledgeRetriever,
        config: SynthesisConfig | None = None,
    ) -> None:
        self.retriever = retriever
        self.config = config or SynthesisConfig()

    def synthesize(
        self,
        athlete_id: str,
        observations: list[Observation],
        as_of: datetime | None = None,
    ) -> SynthesisResult:
        """Generate insights using deterministic rules."""
        if as_of is None:
            as_of = datetime.now()

        insights = self._generate_deterministic_insights(observations)

        return SynthesisResult(
            synthesis_id=f"synthesis:deterministic:{athlete_id}:{as_of.isoformat()}",
            athlete_id=athlete_id,
            timestamp=as_of,
            observations=[obs.external_id for obs in observations],
            insights=insights,
            status=SynthesisStatus.completed,
            model="deterministic",
            tokens_in=0,
            tokens_out=0,
            cost_usd=0.0,
            metadata={"mode": "offline"},
        )

    def _generate_deterministic_insights(
        self,
        observations: list[Observation],
    ) -> list[SynthesisInsight]:
        """Generate insights using deterministic rules."""
        insights = []

        # Count observations by kind
        kind_counts: dict[str, int] = {}
        for obs in observations:
            kind = obs.kind.value
            kind_counts[kind] = kind_counts.get(kind, 0) + 1

        # Check for activity patterns
        if kind_counts.get("activity", 0) > 5:
            insights.append(
                SynthesisInsight(
                    id="insight:activity_pattern",
                    insight_type=InsightType.pattern,
                    title="Consistent Training Activity",
                    content="Athlete has been consistently logging training activities. This pattern suggests good adherence to the training plan.",
                    confidence=0.9,
                    citations=["periodization-definition"],
                    evidence=[obs.external_id for obs in observations if obs.kind.value == "activity"][:5],
                    scope="general",
                    metadata={"source": "deterministic"},
                )
            )

        # Check for health metrics
        if kind_counts.get("health", 0) > 3:
            insights.append(
                SynthesisInsight(
                    id="insight:health_monitoring",
                    insight_type=InsightType.pattern,
                    title="Regular Health Monitoring",
                    content="Athlete is regularly monitoring health metrics. This enables better recovery tracking and early detection of potential issues.",
                    confidence=0.85,
                    citations=["recovery-definition"],
                    evidence=[obs.external_id for obs in observations if obs.kind.value == "health"][:5],
                    scope="general",
                    metadata={"source": "deterministic"},
                )
            )

        # Check for readiness
        if kind_counts.get("readiness", 0) > 2:
            insights.append(
                SynthesisInsight(
                    id="insight:readiness_tracking",
                    insight_type=InsightType.pattern,
                    title="Readiness Tracking Active",
                    content="Athlete is tracking readiness metrics. This helps in adjusting training load based on daily recovery status.",
                    confidence=0.8,
                    citations=["recovery-monitoring"],
                    evidence=[obs.external_id for obs in observations if obs.kind.value == "readiness"][:5],
                    scope="general",
                    metadata={"source": "deterministic"},
                )
            )

        # If we have volume data, check for progression
        activity_obs = [obs for obs in observations if obs.kind.value == "activity"]
        if len(activity_obs) >= 3:
            # Simple check: are sets increasing?
            volumes = []
            for obs in activity_obs:
                payload = obs.payload
                if "sets" in payload:
                    volumes.append(payload["sets"])

            if len(volumes) >= 3 and volumes[-1] > volumes[0]:
                insights.append(
                    SynthesisInsight(
                        id="insight:volume_progression",
                        insight_type=InsightType.trend,
                        title="Training Volume Increasing",
                        content="Training volume has been increasing over the observed period. This progressive overload is essential for continued adaptation.",
                        confidence=0.85,
                        citations=["volume-progression"],
                        evidence=[obs.external_id for obs in activity_obs[:3]],
                        scope="general",
                        metadata={"source": "deterministic"},
                    )
                )

        return insights[: self.config.max_insights]

    def should_run(self, last_run: datetime | None) -> bool:
        """Check if synthesis should run."""
        if last_run is None:
            return True
        return (datetime.now() - last_run) >= timedelta(days=self.config.cadence_days)


def _loads_json_reply(text: str) -> Any:
    """The JSON value in a model reply: bare, ```-fenced, or wrapped in prose."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    try:
        return json.loads(text)
    except ValueError:
        pass
    starts = [k for k in (text.find("{"), text.find("[")) if k >= 0]
    if not starts:
        return None
    start = min(starts)
    end = max(text.rfind("}"), text.rfind("]"))
    try:
        return json.loads(text[start : end + 1])
    except ValueError:
        return None


def _insight_from_reply(raw: dict[str, Any], insight_id: str) -> SynthesisInsight | None:
    """One insight from the model's JSON; explicit nulls mean "use the default"."""
    title = raw.get("title")
    content = raw.get("content")
    if not isinstance(content, str) or not content.strip():
        return None  # an insight with nothing to say is not an insight
    try:
        insight_type = InsightType(raw.get("insight_type") or "pattern")
    except ValueError:
        insight_type = InsightType.pattern
    confidence = raw.get("confidence")
    if not isinstance(confidence, int | float) or isinstance(confidence, bool):
        confidence = 0.8
    elif confidence > 1:  # "85" — models sometimes answer in percent
        confidence = confidence / 100
    try:
        scope = EntryScope(raw.get("scope") or "general")
    except ValueError:
        scope = EntryScope.general
    try:
        return SynthesisInsight(
            id=insight_id,
            insight_type=insight_type,
            title=title if isinstance(title, str) and title.strip() else "Untitled Insight",
            content=content,
            confidence=max(0.0, min(1.0, float(confidence))),
            citations=[str(c) for c in raw.get("citations") or []],
            evidence=[str(e) for e in raw.get("evidence") or []],
            scope=scope,
            scope_value=raw.get("scope_value"),
            metadata=raw.get("metadata") or {},
        )
    except ValueError as exc:  # pydantic ValidationError is a ValueError
        logger.warning("Dropping an insight the model sent malformed: %s", exc)
        return None


# Factory function
def create_synthesizer(
    llm_gateway: LLMGateway,
    repository: KnowledgePackRepository,
    settings: Settings,
    config: SynthesisConfig | None = None,
    use_offline: bool = False,
) -> Synthesizer | DeterministicSynthesizer:
    """Factory function for creating synthesizers.

    Args:
        llm_gateway: LLM gateway
        repository: Knowledge pack repository
        settings: Application settings
        config: Optional synthesis configuration
        use_offline: If True, use deterministic synthesizer

    Returns:
        A synthesizer instance
    """
    retriever = KnowledgeRetriever(repository)

    if use_offline or settings.llm_offline:
        return DeterministicSynthesizer(retriever, config=config)

    return Synthesizer(llm_gateway, retriever, settings, config=config)
