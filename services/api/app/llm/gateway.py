"""LLMGateway — the single choke point for all model calls.

Responsibilities:
  * route task → model (see routing.py)
  * call the real provider (anthropic | google | mistral | openai_compatible), lazily
    importing SDKs
  * meter every call (tokens + cost) via the injected `record_usage` callback

There is no offline mode for the LLM: with no API key configured every method raises
`LLMNotConfiguredError` — no stub, no canned answers, so chat simply doesn't answer
without a real model (the API returns 503 `no_llm_key`). Tests never impersonate the
model — they are either pure unit tests or real integration tests against the live
provider APIs.

Keeping every call here is what makes the model swappable and the cost observable.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeVar

from pydantic import BaseModel, Field, ValidationError

from app import alerts
from app.config import Settings
from app.llm import messages as wire
from app.llm import pricing, streaming
from app.llm.routing import ModelTier, model_for
from app.models import Feature, UsageEvent
from app.tenancy import current_user_id, has_current_user

T = TypeVar("T", bound=BaseModel)

#: (acting user, feature, the most the call can cost in USD) → the release of that hold,
#: or None. Raises AllowanceReachedError to refuse the call.
SpendGuard = Callable[[str, Feature, float], Callable[[], None] | None]


def _no_release() -> None:
    return None


def _timed(feature: Feature, provider: str, tier: ModelTier | None, started: float,
           result: LLMResult | None) -> None:
    """Report one model call to the turn's timing (app.coach.timing); a failed call
    (no result) is reported too, with the time it took to fail."""
    from app.coach import timing

    name = getattr(feature, "value", str(feature))
    if result is not None:
        timing.model_call(name, result.model, started, tokens_in=result.tokens_in,
                          tokens_out=result.tokens_out, first_ms=result.first_chunk_ms,
                          attempts=result.attempts, thinking_chars=result.thinking_chars)
    else:
        try:
            model = model_for(feature, provider, tier) if provider in (
                "anthropic", "google", "mistral", "openai_compatible") else provider
        except Exception:  # noqa: BLE001 - only a label
            model = provider
        timing.model_call(name, model, started, ok=False)

logger = logging.getLogger(__name__)


class LLMNotConfiguredError(RuntimeError):
    """Raised when a model call is attempted with no provider key (or without the
    provider SDK installed). The app has no stub LLM: configure a real key."""


class AllowanceReachedError(LLMNotConfiguredError):
    """The acting user's coaching allowance (app.coach.allowance) is used up for this kind
    of call. A kind of "no model": every caller's no-key path already handles it."""


class NoConsentError(LLMNotConfiguredError):
    """The acting person hasn't agreed to the current privacy notice (app.coach.consent),
    or took their OK back: no model reads anything of theirs. A kind of "no model", like
    the allowance: every caller's no-key path already handles it. A backstop under the
    API's consent check (app.auth) and the scheduler's (app.scheduler)."""


class LLMUnusableError(RuntimeError):
    """Raised when the model was called but its output couldn't be parsed/validated.
    Chat never falls back to a deterministic answer — no LLM answer, no chat answer."""


@dataclass
class LLMResult:
    text: str
    model: str
    feature: Feature
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens_in: int = 0
    cost_usd: float = 0.0
    tool_calls: list[dict] = field(default_factory=list)
    offline: bool = False
    truncated: bool = False  # provider hit max_tokens → `text` is a partial reply
    first_chunk_ms: int = 0  # streamed calls: when the first piece came
    attempts: int = 1  # streamed calls: copies started (a stalled one is replaced)
    thinking_chars: int = 0  # a reasoning model's thinking, before its answer


class LLMGateway:
    def __init__(
        self,
        settings: Settings,
        record_usage: Callable[[UsageEvent], object] | None = None,
        spend_guard: SpendGuard | None = None,
        on_failure: Callable[[str], object] | None = None,
        consented: Callable[[str], bool] | None = None,
    ) -> None:
        self.settings = settings
        self._record_usage = record_usage
        # Told the acting user's id when a provider call fails (the limiter counts it).
        self._on_failure = on_failure
        # Asked before every call with (acting user, feature, the most the call can cost);
        # raises to refuse it, else returns the release of that hold (the coaching
        # allowance, wired by the container).
        self._spend_guard = spend_guard
        # Asked before every call with the acting person's id: may a model read their data
        # (they agreed to the privacy notice)? Wired by the container.
        self._consented = consented

    # ------------------------------------------------------------------ public
    def is_offline(self, feature: Feature | None = None) -> bool:
        """True when no provider key is configured, or the acting user may not spend on
        `feature` now (None = background work) — callers use this to pick their
        deterministic path *before* calling the gateway (DESIGN.md §2.9/§8)."""
        if self.settings.llm_offline:
            return True
        try:
            self._refuse_without_consent()
        except NoConsentError:
            return True
        if self._spend_guard is None:
            return False
        try:
            release = self._spend_guard(current_user_id(), feature or Feature.summarization, 0.0)
        except AllowanceReachedError:
            return True
        if release is not None:
            release()
        return False

    def _refuse_without_consent(self) -> None:
        """Refuse a call made for someone who hasn't agreed to the privacy notice. Work
        with no acting person (no one's data: research upkeep, tools) isn't asked."""
        if self._consented is None or not has_current_user():
            return
        if not self._consented(current_user_id()):
            logger.warning("model call refused: the acting person hasn't agreed to the "
                           "privacy notice")
            raise NoConsentError("no model call before the person agrees to the privacy notice")

    def _check_configured(
        self, feature: Feature, *, messages: list[dict], system: str | None,
        max_tokens: int, tier: ModelTier | None, tools: list[dict] | None = None,
    ) -> Callable[[], None]:
        """Refuse a call with no key or past the acting user's allowance; else hold the
        most the call can cost against the allowance and return the release."""
        if self.settings.llm_offline:
            provider = self.settings.llm_provider
            raise LLMNotConfiguredError(
                f"no API key configured for LLM_PROVIDER={provider!r} — set the matching "
                "key env var (see README.md); there is no stub LLM"
            )
        self._refuse_without_consent()
        if not has_current_user():
            # Work with no user set is metered to the single user (tenancy.current_user_id).
            logger.warning("model call with no acting user (feature=%s): metered to the "
                           "single user", getattr(feature, "value", feature))
        if self._spend_guard is None:
            return _no_release
        estimate = self.max_cost_usd(
            feature, messages=messages, system=system, max_tokens=max_tokens, tier=tier,
            tools=tools,
        )
        return self._spend_guard(current_user_id(), feature, estimate) or _no_release

    def max_cost_usd(
        self, feature: Feature, *, messages: list[dict], system: str | None,
        max_tokens: int, tier: ModelTier | None = None, tools: list[dict] | None = None,
    ) -> float:
        """The most one call can cost: its prompt (about 4 characters a token, plus a
        margin) and a full `max_tokens` reply, at the routed model's list price. Raises
        `UnpricedModelError` for a model with no price."""
        model = model_for(feature, self.settings.llm_provider, tier)
        return pricing.cost_usd(model, prompt_tokens(system, messages, tools), max_tokens)

    def _meter_failed(
        self, exc: Exception, feature: Feature, *, messages: list[dict], system: str | None,
        max_tokens: int, tier: ModelTier | None, tools: list[dict] | None = None,
    ) -> None:
        """A provider call that failed still counts: before, a call that
        timed out cost the member nothing, so a turn built to time out could be repeated
        for free while the provider billed for it. A timeout is counted as the prompt
        plus a full reply for each try; any other failure as the prompt alone.
        It also tells app.alerts, which mails the operator when the account is refused
        (out of credit, bad key) or calls fail in a burst."""
        alerts.note_model_failure(exc, self.settings.llm_provider)
        if self._on_failure is not None:
            self._on_failure(current_user_id())
        if self._record_usage is None:
            return
        try:
            provider = self.settings.llm_provider
            model = model_for(feature, provider, tier)
            timed_out = is_timeout(exc)
            # A silent Mistral request gets up to two more copies beside it
            # (streaming.race), each of which may have read the prompt.
            tries = 3 if timed_out and provider in ("mistral", "openai_compatible") else 1
            tokens_in = prompt_tokens(system, messages, tools) * tries
            tokens_out = max_tokens * tries if timed_out else 0
            self._record_usage(UsageEvent(
                user_id=current_user_id(), feature=feature, model=model,
                tokens_in=tokens_in, tokens_out=tokens_out,
                cost_usd=pricing.cost_usd(model, tokens_in, tokens_out),
            ))
        except Exception:
            logger.warning("could not meter a failed model call", exc_info=True)

    def complete(
        self,
        *,
        messages: list[dict],
        feature: Feature = Feature.chat,
        system: str | None = None,
        max_tokens: int = 2048,
        tier: ModelTier | None = None,
    ) -> LLMResult:
        release = self._check_configured(
            feature, messages=messages, system=system, max_tokens=max_tokens, tier=tier,
        )
        provider = self.settings.llm_provider
        started = time.perf_counter()
        result = None
        try:
            if provider == "anthropic":
                result = self._anthropic(messages, feature, system, max_tokens, tier)
            elif provider == "google":
                result = self._google(messages, feature, system, max_tokens, tier)
            elif provider == "mistral":
                result = self._mistral(messages, feature, system, max_tokens, tier)
            elif provider == "openai_compatible":
                result = self._openai_compatible(messages, system, None, feature, max_tokens,
                                                 tier)
            else:
                raise LLMNotConfiguredError(f"unsupported LLM_PROVIDER {provider!r}")
            self._meter(result)
        except ImportError as exc:
            raise LLMNotConfiguredError(
                f"provider SDK for {provider!r} is not installed — run "
                f"`uv sync --extra llm` ({exc})"
            ) from exc
        except LLMNotConfiguredError:
            raise
        except Exception as exc:
            self._meter_failed(exc, feature, messages=messages, system=system,
                               max_tokens=max_tokens, tier=tier)
            raise
        finally:
            release()
            _timed(feature, provider, tier, started, result)
        return result

    def complete_json(
        self,
        *,
        schema: type[T],
        messages: list[dict],
        feature: Feature = Feature.intake,
        system: str | None = None,
        max_tokens: int = 2048,
        tier: ModelTier | None = None,
        retry_unusable: bool = True,
    ) -> tuple[T | None, LLMResult]:
        """Structured output: ask the model for JSON matching `schema`, parse + validate it.

        Returns `(instance, result)` on success, or `(None, result)` when the model's
        reply can't be parsed/validated into the schema. Raises `LLMNotConfiguredError`
        when no provider key is configured — there is no offline mode for the LLM.
        This is how 'the LLM proposes' stays safe: the typed schema + validation is the gate.
        """
        instructions = (
            "Respond with a SINGLE JSON object and nothing else — no prose, no markdown "
            "fences. It must match this JSON schema:\n"
            f"{json.dumps(schema.model_json_schema())}\n"
            # The history shows earlier assistant turns as the plain text the user saw,
            # and models (Claude especially) copy that shape: in the coach evals the second
            # onboarding turn came back as prose and crashed intake (2026-11-26).
            "Earlier assistant turns in the conversation are shown as plain text; your "
            "reply must still be only the JSON object."
        )
        full_system = f"{system}\n\n{instructions}" if system else instructions
        result = self.complete(
            messages=messages,
            feature=feature,
            system=full_system,
            max_tokens=max_tokens,
            tier=tier,
        )
        instance, problem = _validated(schema, result.text)
        if instance is not None or not retry_unusable:
            if instance is None:
                logger.warning(
                    "structured reply unusable (model=%s feature=%s, %s), no retry",
                    result.model, getattr(feature, "value", feature), problem,
                )
            return instance, result
        # One corrective retry: show the model its reply and what was wrong with it. Both
        # calls are metered by `complete`; the returned result carries their sum.
        # The reply's length, not its text: it can echo what the athlete wrote.
        logger.warning(
            "structured reply unusable (model=%s feature=%s, %s), retrying once; reply "
            "is %d chars", result.model, getattr(feature, "value", feature), problem,
            len(result.text),
        )
        fix = (f"That reply was not usable ({problem}). Send your answer again as ONLY the "
               "JSON object matching the schema, with nothing before or after it.")
        if result.text.strip():
            retry_messages = [*messages, {"role": "assistant", "content": result.text},
                              {"role": "user", "content": fix}]
            retry_system = full_system
        else:  # nothing to show back (an empty assistant turn is rejected by providers)
            retry_messages, retry_system = messages, f"{full_system}\n\n{fix}"
        retry = self.complete(
            messages=retry_messages,
            feature=feature,
            system=retry_system,
            max_tokens=max_tokens,
            tier=tier,
        )
        combined = LLMResult(
            text=retry.text, model=retry.model, feature=retry.feature,
            tokens_in=result.tokens_in + retry.tokens_in,
            tokens_out=result.tokens_out + retry.tokens_out,
            cached_tokens_in=result.cached_tokens_in + retry.cached_tokens_in,
            cost_usd=result.cost_usd + retry.cost_usd,
            offline=retry.offline, truncated=retry.truncated,
        )
        instance, problem = _validated(schema, retry.text)
        if instance is None:
            logger.warning(
                "structured reply still unusable after retry (model=%s feature=%s, %s); "
                "reply is %d chars", retry.model, getattr(feature, "value", feature), problem,
                len(retry.text),
            )
        return instance, combined

    def complete_with_tools(
        self,
        *,
        messages: list[dict],
        system: str | None = None,
        tools: list[dict] | None = None,
        feature: Feature = Feature.chat,
        max_tokens: int = 2048,
        tier: ModelTier | None = None,
    ) -> LLMResult:
        """One model turn that may return tool calls (DESIGN.md §8 tool-driven chat).

        `tools` is a list of provider-neutral dicts ``{"name", "description",
        "input_schema"}`` (see app.coach.tools). The tool *loop* (execute server-side →
        feed results back → call again) lives in the orchestrator; this method is a
        single metered model call. The returned `LLMResult.tool_calls` is a list of
        ``{"id", "name", "input"}`` dicts.
        """
        tools = tools or []
        provider = self.settings.llm_provider
        if provider not in ("anthropic", "mistral", "openai_compatible"):
            # google (and any provider without a native tool path here): structured JSON
            # envelope fallback — still tool-driven, still validated server-side. It goes
            # through complete_json → complete, which holds and meters each call itself.
            self._check_configured(
                feature, messages=messages, system=system, max_tokens=0, tier=tier,
            )()
            return self._envelope_tools(messages, system, tools, feature, max_tokens, tier)
        release = self._check_configured(
            feature, messages=messages, system=system, max_tokens=max_tokens, tier=tier,
            tools=tools,
        )
        started = time.perf_counter()
        result = None
        try:
            if provider == "anthropic":
                result = self._anthropic_tools(messages, system, tools, feature, max_tokens, tier)
            elif provider == "openai_compatible":
                result = self._openai_compatible(messages, system, _function_specs(tools),
                                                 feature, max_tokens, tier)
            else:
                result = self._mistral_tools(messages, system, tools, feature, max_tokens, tier)
            self._meter(result)
        except ImportError as exc:
            raise LLMNotConfiguredError(
                f"provider SDK for {provider!r} is not installed — run "
                f"`uv sync --extra llm` ({exc})"
            ) from exc
        except Exception as exc:
            self._meter_failed(exc, feature, messages=messages, system=system,
                               max_tokens=max_tokens, tier=tier, tools=tools)
            raise
        finally:
            release()
            _timed(feature, provider, tier, started, result)
        return result

    # ---------------------------------------------------------------- providers
    def _anthropic(self, messages, feature, system, max_tokens, tier) -> LLMResult:
        from anthropic import Anthropic  # lazy

        model = model_for(feature, "anthropic", tier)
        client = Anthropic(
            api_key=self.settings.anthropic_api_key,
            timeout=self.settings.llm_timeout_seconds,
            max_retries=1,
        )
        extra_system, msgs = wire.to_anthropic(messages)
        resp = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system="\n\n".join(s for s in [system or "", *extra_system] if s),
            messages=msgs,
        )
        text = "".join(b.text for b in resp.content if b.type == "text")
        u = resp.usage
        tin = getattr(u, "input_tokens", 0) or 0
        tout = getattr(u, "output_tokens", 0) or 0
        cached = getattr(u, "cache_read_input_tokens", 0) or 0
        truncated = getattr(resp, "stop_reason", None) == "max_tokens"
        if truncated:
            # Claude stopped because it ran into the output cap, so `text` is a sentence cut
            # off mid-flow. Surface it rather than silently returning a partial reply (this
            # was the chat-truncation bug): the dashboard sees `truncated`, and we log it so
            # it's diagnosable. Bumping max_tokens at the call site is the real remedy.
            logger.warning(
                "LLM reply truncated: model=%s feature=%s hit max_tokens=%d (output=%d tokens)",
                model, getattr(feature, "value", feature), max_tokens, tout,
            )
        return LLMResult(
            text=text,
            model=model,
            feature=feature,
            tokens_in=tin,
            tokens_out=tout,
            cached_tokens_in=cached,
            cost_usd=pricing.cost_usd(model, tin, tout, cached),
            truncated=truncated,
        )

    def _mistral_client(self):
        """A Mistral client bounded like the Anthropic one: each request times out after
        `llm_timeout_seconds` (without a bound a slow provider held API worker threads for
        the SDK default). No SDK retries: a stalled or failed request is replaced by
        `streaming.race` as soon as it shows (no first chunk after
        `llm_hedge_after_seconds`), instead of after a whole timeout."""
        from mistralai.client import Mistral  # lazy

        return Mistral(api_key=self.settings.mistral_api_key,
                       server_url=self.settings.mistral_server_url or None,
                       timeout_ms=int(self.settings.llm_timeout_seconds * 1000))

    def _mistral(self, messages, feature, system, max_tokens, tier) -> LLMResult:
        model = model_for(feature, "mistral", tier)
        return self._mistral_streamed(model, wire.to_mistral(messages, system), feature,
                                      max_tokens)

    def _mistral_streamed(self, model: str, msgs: list, feature: Feature, max_tokens: int,
                          tools: list[dict] | None = None) -> LLMResult:
        """One Mistral call, streamed and raced (app/llm/streaming.py): a copy that says
        nothing for `llm_hedge_after_seconds` gets a second one beside it, and the first
        to speak is used. Thinking (Large) counts as speaking but isn't kept."""
        client = self._mistral_client()
        thinking = [0]
        kwargs: dict = {"model": model, "max_tokens": max_tokens, "messages": msgs,
                        **_mistral_reasoning(model, feature)}
        if tools:
            kwargs["tools"] = tools

        def attempt():
            events = client.chat.stream(**kwargs)
            return _mistral_chunks(events, thinking)

        out = streaming.race(
            attempt, hedge_after=self.settings.llm_hedge_after_seconds,
            stall_after=self.settings.llm_timeout_seconds,
            on_text=streaming.current_draft(),
        )
        tool_calls = _parsed_tool_calls(out.tool_calls)
        tin, tout = out.tokens_in, out.tokens_out
        # A dropped copy may have been billed for reading the prompt: counted, not hidden.
        billed_in = tin * (1 + out.dropped)
        cached = min(out.cached_tokens_in, tin)
        return LLMResult(
            text=out.text,
            model=model,
            feature=feature,
            tokens_in=billed_in,
            tokens_out=tout,
            cached_tokens_in=cached,
            cost_usd=pricing.cost_usd(model, billed_in, tout, cached),
            tool_calls=tool_calls,
            truncated=out.finish_reason.lower() == "length",
            first_chunk_ms=out.first_chunk_ms,
            attempts=out.attempts,
            thinking_chars=thinking[0],
        )

    def _google(self, messages, feature, system, max_tokens, tier) -> LLMResult:
        from google import genai  # lazy; best-effort — exercise before relying on it

        model = model_for(feature, "google", tier)
        client = genai.Client(api_key=self.settings.google_api_key)
        extra_system, prompt = wire.to_transcript(messages)
        preamble = "\n\n".join(s for s in [system or "", *extra_system] if s)
        text = (preamble + "\n\n" if preamble else "") + prompt
        contents: list = [text]
        for url in wire.images(messages):
            mime, data = wire.data_url(url)
            from google.genai import types  # lazy, as above

            contents.append(types.Part.from_bytes(data=base64.b64decode(data),
                                                        mime_type=mime))
        resp = client.models.generate_content(
            model=model, contents=contents if len(contents) > 1 else text
        )
        um = getattr(resp, "usage_metadata", None)
        tin = getattr(um, "prompt_token_count", 0) or 0
        tout = getattr(um, "candidates_token_count", 0) or 0
        return LLMResult(
            text=getattr(resp, "text", "") or "",
            model=model,
            feature=feature,
            tokens_in=tin,
            tokens_out=tout,
            cost_usd=pricing.cost_usd(model, tin, tout),
        )

    # ------------------------------------------------------- tool-calling turns
    def _anthropic_tools(self, messages, system, tools, feature, max_tokens, tier) -> LLMResult:
        from anthropic import Anthropic  # lazy

        model = model_for(feature, "anthropic", tier)
        client = Anthropic(
            api_key=self.settings.anthropic_api_key,
            timeout=self.settings.llm_timeout_seconds,
            max_retries=1,
        )
        # Stable prefix → prompt cache: mark the (long) system block cacheable so repeat
        # turns bill the cached read price (DESIGN.md §8 context discipline).
        sys_blocks: list[dict] = [{"type": "text", "text": system}] if system else []
        if system and len(system) >= 1024:
            sys_blocks[0]["cache_control"] = {"type": "ephemeral"}
        # Working context (rolling summary, plan summary, knowledge) rides in system
        # messages in the neutral history; it goes *after* the cached block so the stable
        # prefix still hits the cache. Tool calls/results become tool_use/tool_result.
        extra_system, msgs = wire.to_anthropic(messages)
        sys_blocks += [{"type": "text", "text": t} for t in extra_system]
        resp = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=sys_blocks,
            messages=msgs,
            tools=[
                {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "input_schema": t.get("input_schema") or {"type": "object", "properties": {}},
                }
                for t in tools
            ],
        )
        text_parts: list[str] = []
        tool_calls: list[dict] = []
        for block in resp.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                tool_calls.append(
                    {"id": block.id, "name": block.name, "input": block.input or {}}
                )
        u = resp.usage
        tin = getattr(u, "input_tokens", 0) or 0
        tout = getattr(u, "output_tokens", 0) or 0
        cached = getattr(u, "cache_read_input_tokens", 0) or 0
        truncated = getattr(resp, "stop_reason", None) == "max_tokens"
        if truncated:
            logger.warning(
                "LLM tool turn truncated: model=%s feature=%s max_tokens=%d",
                model, getattr(feature, "value", feature), max_tokens,
            )
        return LLMResult(
            text="".join(text_parts),
            model=model,
            feature=feature,
            tokens_in=tin,
            tokens_out=tout,
            cached_tokens_in=cached,
            cost_usd=pricing.cost_usd(model, tin, tout, cached),
            tool_calls=tool_calls,
            truncated=truncated,
        )

    def _mistral_tools(self, messages, system, tools, feature, max_tokens, tier) -> LLMResult:
        model = model_for(feature, "mistral", tier)
        return self._mistral_streamed(model, wire.to_mistral(messages, system), feature,
                                      max_tokens, tools=_function_specs(tools))

    # ------------------------------------------------- any OpenAI-compatible service
    def _openai_compatible(self, messages, system, tools, feature, max_tokens,
                           tier) -> LLMResult:
        """One call to an OpenAI-compatible Chat Completions service
        (LLM_PROVIDER=openai_compatible), streamed and raced like Mistral. The history is
        the same OpenAI-style shape Mistral takes, with every system part in one leading
        message, so a provider's automatic prefix cache hits the long stable prompt; cached
        reads are metered at their own price."""
        import httpx  # a core dependency; imported here like the provider SDKs

        model = model_for(feature, "openai_compatible", tier)
        s = self.settings
        url = s.openai_compatible_base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if s.openai_compatible_api_key:
            headers["Authorization"] = f"Bearer {s.openai_compatible_api_key}"
        body: dict = {"model": model, "max_tokens": max_tokens, "stream": True,
                      "stream_options": {"include_usage": True},
                      "messages": wire.to_mistral(messages, system)}
        if tools:
            body["tools"] = tools
        # Mistral's own API speaks this protocol too: Large keeps its low reasoning there.
        body.update(_mistral_reasoning(model, feature))
        body = {**_extra_body(s.openai_compatible_extra_body), **body}
        thinking = [0]
        client = httpx.Client(timeout=httpx.Timeout(s.llm_timeout_seconds))

        def attempt():
            return _openai_chunks(client, url, headers, body, thinking)

        try:
            out = streaming.race(
                attempt, hedge_after=s.llm_hedge_after_seconds,
                stall_after=s.llm_timeout_seconds, on_text=streaming.current_draft(),
            )
        finally:
            client.close()
        tool_calls = _parsed_tool_calls(out.tool_calls)
        billed_in = out.tokens_in * (1 + out.dropped)
        cached = min(out.cached_tokens_in, out.tokens_in)
        return LLMResult(
            text=out.text,
            model=model,
            feature=feature,
            tokens_in=billed_in,
            tokens_out=out.tokens_out,
            cached_tokens_in=cached,
            cost_usd=pricing.cost_usd(model, billed_in, out.tokens_out, cached),
            tool_calls=tool_calls,
            truncated=out.finish_reason.lower() == "length",
            first_chunk_ms=out.first_chunk_ms,
            attempts=out.attempts,
            thinking_chars=thinking[0],
        )

    def _envelope_tools(self, messages, system, tools, feature, max_tokens, tier) -> LLMResult:
        """Structured-output fallback for providers without a native tool path wired here:
        the model returns one JSON envelope {reply, tool, input}; the orchestrator runs the
        loop, so semantics are identical to native tool calls."""
        names = [t["name"] for t in tools]

        class _Envelope(BaseModel):
            reply: str = ""
            tool: str | None = None
            input: dict = Field(default_factory=dict)

        system = (system or "") + (
            "\n\nYou may call ONE tool per turn. If you call a tool, respond with a SINGLE JSON "
            f"object {{\"reply\": \"short text to the user\", \"tool\": <one of {names}>, "
            "\"input\": <the tool's input JSON>}} and nothing else. If no tool is needed, "
            "respond with {\"reply\": <your reply>, \"tool\": null}."
        )
        parsed, res = self.complete_json(
            schema=_Envelope,
            messages=messages,
            feature=feature,
            system=system,
            max_tokens=max_tokens,
            tier=tier,
        )
        if parsed is None:
            return res
        tool_calls = []
        if parsed.tool and parsed.tool in names:
            tool_calls.append({"id": "call_0", "name": parsed.tool, "input": parsed.input})
        res.text = parsed.reply
        res.tool_calls = tool_calls
        return res

    # ------------------------------------------------------------------ metering
    def _meter(self, r: LLMResult) -> None:
        if self._record_usage is None:
            return
        self._record_usage(
            UsageEvent(
                user_id=current_user_id(),
                feature=r.feature,
                model=r.model,
                tokens_in=r.tokens_in,
                tokens_out=r.tokens_out,
                cached_tokens_in=r.cached_tokens_in,
                cost_usd=r.cost_usd,
            )
        )


def estimate_tokens(text: str) -> int:
    """~4 chars/token rule of thumb. Used for offline visibility and for bounding the
    chat working set (DESIGN.md §8 context discipline)."""
    return max(1, len(text) // 4)


#: What a picture is held at: the most a 1540 px image costs on Mistral (about 3,025
#: tokens, docs.mistral.ai vision page); Claude and Gemini charge less for one that size.
IMAGE_TOKENS = 3100


def prompt_tokens(system: str | None, messages: list[dict], tools: list[dict] | None) -> int:
    """What a call's prompt is held at before its real count is known."""
    text_only, pictures = wire.without_images(messages)
    prompt = (system or "") + json.dumps(text_only, default=str)
    if tools:
        prompt += json.dumps(tools, default=str)
    return reserve_tokens(prompt) + pictures * IMAGE_TOKENS


def reserve_tokens(text: str) -> int:
    """How many tokens to hold or charge for a prompt whose real count isn't known: 3
    bytes a token plus a margin. Other scripts, JSON and numbers run well under 4
    characters a token, so the 4-character rule held too little."""
    return int(len(text.encode("utf-8", "ignore")) / 3 * 1.1) + 16


def is_timeout(exc: BaseException) -> bool:
    """The provider didn't answer in time (any SDK's timeout error)."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, TimeoutError) or "timeout" in type(cur).__name__.lower():
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _validated[M: BaseModel](schema: type[M], text: str) -> tuple[M | None, str]:
    """`text` parsed and validated into `schema`, or (None, a short reason)."""
    if not text.strip():
        return None, "empty reply"
    parsed = _parse_json(text)
    if parsed is None:
        return None, "no JSON object found"
    try:
        return schema.model_validate(parsed), ""
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first.get("loc", ())) or "root"
        return None, f"schema mismatch at {where}: {first.get('msg', 'invalid')}"


def _parse_json(text: str) -> dict | None:
    """Best-effort extraction of a JSON object from a model reply. Handles a clean object,
    a ```json fenced block, or an object embedded in surrounding prose."""
    text = text.strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fenced.group(1) if fenced else text
    try:
        obj = json.loads(candidate)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    # Fall back to the first balanced {...} span.
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(candidate[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def _mistral_chunks(events, thinking: list[int]):
    """Mistral stream events as provider-neutral chunks (app/llm/streaming.py). Thinking
    blocks become empty chunks (they show the call is alive) and are counted in
    `thinking[0]` (characters)."""
    try:
        for ev in events:
            data = getattr(ev, "data", None)
            if data is None:
                continue
            chunk = streaming.Chunk()
            if u := getattr(data, "usage", None):
                chunk.tokens_in = u.prompt_tokens or 0
                chunk.tokens_out = u.completion_tokens or 0
                details = getattr(u, "prompt_tokens_details", None)
                if isinstance(details, dict):
                    details = details.get("cached_tokens")
                else:
                    details = getattr(details, "cached_tokens", None)
                chunk.cached_tokens_in = int(details or 0)
            for choice in data.choices or []:
                delta = choice.delta
                content = getattr(delta, "content", None)
                if isinstance(content, str):
                    chunk.text += content
                elif isinstance(content, list):
                    for block in content:
                        kind = getattr(block, "type", "")
                        if kind == "text":
                            chunk.text += getattr(block, "text", "") or ""
                        elif kind == "thinking":
                            chunk.thinking = True
                            for part in getattr(block, "thinking", None) or []:
                                thinking[0] += len(getattr(part, "text", "") or "")
                for tc in getattr(delta, "tool_calls", None) or []:
                    args = tc.function.arguments
                    chunk.tool_calls.append(streaming.ToolCallDelta(
                        index=tc.index if tc.index is not None else 0,
                        id=tc.id if isinstance(tc.id, str) and tc.id != "null" else "",
                        name=tc.function.name or "",
                        arguments=args if isinstance(args, str) else json.dumps(args or {}),
                    ))
                if choice.finish_reason:
                    chunk.finish_reason = str(getattr(choice.finish_reason, "value",
                                                      choice.finish_reason))
            yield chunk
    finally:
        close = getattr(events, "close", None)
        if callable(close):
            close()


def _function_specs(tools: list[dict]) -> list[dict]:
    """Neutral tool definitions as OpenAI-style function specs (Mistral, OpenAI-compatible)."""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
            },
        }
        for t in tools
    ]


def _extra_body(spec: str) -> dict:
    """OPENAI_COMPATIBLE_EXTRA_BODY as a dict ({} when empty). The request's own fields
    (model, messages, tools, stream...) always win over it."""
    if not spec.strip():
        return {}
    try:
        extra = json.loads(spec)
    except json.JSONDecodeError as exc:
        raise LLMNotConfiguredError(f"OPENAI_COMPATIBLE_EXTRA_BODY is not valid JSON: {exc}") from exc
    if not isinstance(extra, dict):
        raise LLMNotConfiguredError("OPENAI_COMPATIBLE_EXTRA_BODY must be a JSON object")
    return extra


def _parsed_tool_calls(calls: list[dict]) -> list[dict]:
    """Streamed tool calls ({"id", "name", "arguments": JSON text}) as the neutral
    {"id", "name", "input"}; arguments that aren't a JSON object become {}."""
    out: list[dict] = []
    for i, tc in enumerate(calls):
        try:
            inp = json.loads(tc["arguments"]) if tc["arguments"] else {}
        except json.JSONDecodeError:
            inp = {}
        out.append({"id": tc["id"] or f"call_{i}", "name": tc["name"],
                    "input": inp if isinstance(inp, dict) else {}})
    return out


def _openai_chunks(client, url: str, headers: dict, body: dict, thinking: list[int]):
    """An OpenAI-compatible streamed reply (server-sent events) as provider-neutral chunks.
    A reasoning model's `reasoning_content` becomes empty thinking chunks, counted in
    `thinking[0]`. Cached prompt tokens are read from `prompt_tokens_details.cached_tokens`
    (OpenAI's field) or `prompt_cache_hit_tokens` (DeepSeek's)."""
    with client.stream("POST", url, headers=headers, json=body) as resp:
        if resp.status_code >= 400:
            resp.read()
            raise RuntimeError(f"HTTP {resp.status_code} from the model service: "
                               f"{resp.text[:300]}")
        for line in resp.iter_lines():
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                data = json.loads(payload)
            except json.JSONDecodeError:
                continue
            yield _openai_chunk(data, thinking)


def _openai_chunk(data: dict, thinking: list[int]) -> streaming.Chunk:
    chunk = streaming.Chunk()
    if u := data.get("usage"):
        chunk.tokens_in = int(u.get("prompt_tokens") or 0)
        chunk.tokens_out = int(u.get("completion_tokens") or 0)
        details = u.get("prompt_tokens_details") or {}
        chunk.cached_tokens_in = int(details.get("cached_tokens")
                                     or u.get("prompt_cache_hit_tokens") or 0)
    for choice in data.get("choices") or []:
        delta = choice.get("delta") or {}
        content = delta.get("content")
        if isinstance(content, str):
            chunk.text += content
        elif isinstance(content, list):
            # Mistral's API in this protocol streams a reasoning model's reply (Large) as
            # typed blocks, as its own SDK does: text kept, thinking counted (live run,
            # 2026-12-03: Large's JSON was dropped, so every structured reply failed).
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    chunk.text += block.get("text") or ""
                elif block.get("type") == "thinking":
                    chunk.thinking = True
                    for part in block.get("thinking") or []:
                        if isinstance(part, dict):
                            thinking[0] += len(part.get("text") or "")
        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
        if isinstance(reasoning, str) and reasoning:
            chunk.thinking = True
            thinking[0] += len(reasoning)
        for tc in delta.get("tool_calls") or []:
            fn = tc.get("function") or {}
            args = fn.get("arguments")
            chunk.tool_calls.append(streaming.ToolCallDelta(
                index=int(tc.get("index") or 0),
                id=tc.get("id") or "",
                name=fn.get("name") or "",
                arguments=args if isinstance(args, str) else json.dumps(args or {}),
            ))
        if choice.get("finish_reason"):
            chunk.finish_reason = str(choice["finish_reason"])
    return chunk


def _mistral_reasoning(model: str, feature: Feature | None = None) -> dict:
    """Least reasoning for Mistral Large: it is a hybrid reasoning model, and at its
    default effort it spent its whole token budget thinking (evidence engine live run,
    2026-11-27). Large accepts only low/medium/high ("none" is a 400, live eval run
    2026-11-27). Coaching replies and extraction need little; Small stays as it was. The
    week writer too: more reasoning was worse and dearer than retries (live runs
    2026-12-15). `feature` is kept for the signature."""
    del feature
    return {"reasoning_effort": "low"} if model.startswith("mistral-large") else {}
