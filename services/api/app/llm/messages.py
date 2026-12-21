"""Provider-neutral chat history → provider wire format.

The orchestrator's tool loop keeps one neutral history (DESIGN.md §8):

  * ``{"role": "system", "content": str}`` — working context (rolling summary, plan
    summary, retrieved knowledge); may appear anywhere, usually up front;
  * ``{"role": "user" | "assistant", "content": str}`` — dialogue turns; a user turn may
    carry ``"images": [data URL, ...]`` (a photo they sent, read by a model that sees
    pictures: app/coach/photo_log.py);
  * ``{"role": "assistant", "content": str, "tool_calls": [{"id", "name", "input"}]}`` —
    a model turn that called tools (``input`` is a dict);
  * ``{"role": "tool", "tool_call_id": str, "name": str, "content": str}`` — one tool
    result, following the assistant turn that asked for it.

Each provider wants a different shape for the last two (the bug this module fixes:
the neutral ``{"id", "name", "input"}`` tool call went to Mistral verbatim on the second
round and its SDK rejected the request). These converters are pure functions so every
provider's translation is unit-tested without calling the model.
"""

from __future__ import annotations

import json


def assistant_turn(text: str, tool_calls: list[dict]) -> dict:
    """The neutral history entry for one model turn (``LLMResult.text`` + ``.tool_calls``)."""
    return {"role": "assistant", "content": text, "tool_calls": list(tool_calls)}


def tool_result_turn(call: dict, content: str) -> dict:
    """The neutral history entry for the result of one tool call."""
    return {
        "role": "tool",
        "tool_call_id": call.get("id") or "call",
        "name": call.get("name", ""),
        "content": content,
    }


def _text(content) -> str:
    return content if isinstance(content, str) else ("" if content is None else str(content))


def data_url(url: str) -> tuple[str, str]:
    """``data:image/jpeg;base64,AAAA`` → ``("image/jpeg", "AAAA")``."""
    head, _, data = url.partition(",")
    return head.removeprefix("data:").split(";")[0] or "image/jpeg", data


def images(messages: list[dict]) -> list[str]:
    """Every picture in the history, in order (for the Google path, which sends them
    beside the transcript)."""
    return [u for m in messages for u in m.get("images") or []]


def without_images(messages: list[dict]) -> tuple[list[dict], int]:
    """The history with pictures taken out, and how many there were: what a call
    holds against the allowance is counted from the text, plus a fixed price a picture."""
    n = 0
    out = []
    for m in messages:
        if m.get("images"):
            n += len(m["images"])
            m = {k: v for k, v in m.items() if k != "images"}
        out.append(m)
    return out, n


def split_system(messages: list[dict]) -> tuple[list[str], list[dict]]:
    """Pull every ``system`` message out of the history (in order) and return
    ``(system_texts, rest)``. Neither Anthropic nor Mistral accepts a system turn in the
    middle of a conversation, so working context is hoisted to the front."""
    systems = [_text(m.get("content")) for m in messages if m.get("role") == "system"]
    rest = [m for m in messages if m.get("role") != "system"]
    return [s for s in systems if s.strip()], rest


# ---------------------------------------------------------------- Anthropic
def to_anthropic(messages: list[dict]) -> tuple[list[str], list[dict]]:
    """Neutral history → ``(system_texts, anthropic_messages)``.

    Anthropic rules: no ``system`` role in ``messages``; assistant tool calls are
    ``tool_use`` content blocks; tool results are ``tool_result`` blocks in the *next
    user* message (all results of one assistant turn together); roles alternate; no
    empty text blocks.
    """
    systems, rest = split_system(messages)
    out: list[dict] = []

    def push(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for m in rest:
        role = m.get("role")
        text = _text(m.get("content"))
        if role == "tool":
            push(
                "user",
                [{
                    "type": "tool_result",
                    "tool_use_id": m.get("tool_call_id") or "call",
                    "content": text,
                }],
            )
        elif role == "assistant":
            blocks: list[dict] = [{"type": "text", "text": text}] if text.strip() else []
            for call in m.get("tool_calls") or []:
                blocks.append({
                    "type": "tool_use",
                    "id": call.get("id") or "call",
                    "name": call.get("name", ""),
                    "input": call.get("input") or {},
                })
            push("assistant", blocks)
        else:  # user
            blocks = [
                {"type": "image", "source": {"type": "base64", "media_type": mt, "data": data}}
                for mt, data in map(data_url, m.get("images") or [])
            ]
            if text.strip():
                blocks.append({"type": "text", "text": text})
            push("user", blocks)
    return systems, out


# ------------------------------------------------------------------ Mistral
def to_mistral(messages: list[dict], system: str | None = None) -> list[dict]:
    """Neutral history → Mistral ``chat.complete`` messages (OpenAI-style).

    Mistral rules: one leading system message; assistant tool calls are
    ``{"id", "type": "function", "function": {"name", "arguments": <JSON string>}}``;
    tool results are ``role: tool`` messages carrying ``tool_call_id`` + ``name``.
    """
    systems, rest = split_system(messages)
    if system and system.strip():
        systems = [system, *systems]
    out: list[dict] = []
    if systems:
        out.append({"role": "system", "content": "\n\n".join(systems)})
    for m in rest:
        role = m.get("role")
        text = _text(m.get("content"))
        if role == "tool":
            out.append({
                "role": "tool",
                "tool_call_id": m.get("tool_call_id") or "call",
                "name": m.get("name", ""),
                "content": text,
            })
        elif role == "assistant":
            calls = m.get("tool_calls") or []
            msg: dict = {"role": "assistant", "content": text if text or not calls else None}
            if calls:
                msg["tool_calls"] = [
                    {
                        "id": c.get("id") or "call",
                        "type": "function",
                        "function": {
                            "name": c.get("name", ""),
                            "arguments": json.dumps(c.get("input") or {}),
                        },
                    }
                    for c in calls
                ]
            out.append(msg)
        elif m.get("images"):
            out.append({"role": "user", "content": [
                {"type": "text", "text": text},
                *({"type": "image_url", "image_url": {"url": u}} for u in m["images"]),
            ]})
        else:
            out.append({"role": "user", "content": text})
    return out


# ------------------------------------------------- Google (text transcript)
def to_transcript(messages: list[dict]) -> tuple[list[str], str]:
    """Neutral history → ``(system_texts, transcript)`` for the Google path, which sends a
    single text prompt and runs tools through the JSON envelope (gateway
    ``_envelope_tools``). Tool calls and results are rendered as labelled lines so the
    model sees what it already called and what came back."""
    systems, rest = split_system(messages)
    if len(rest) == 1 and rest[0].get("role") == "user":  # a plain one-shot prompt
        return systems, _text(rest[0].get("content"))
    lines: list[str] = []
    for m in rest:
        role = m.get("role")
        text = _text(m.get("content"))
        if role == "tool":
            lines.append(f"Tool result ({m.get('name', '')}): {text}")
        elif role == "assistant":
            if text.strip():
                lines.append(f"Assistant: {text}")
            for c in m.get("tool_calls") or []:
                lines.append(
                    f"Assistant called tool {c.get('name', '')} with "
                    f"{json.dumps(c.get('input') or {})}"
                )
        else:
            lines.append(f"User: {text}")
    return systems, "\n".join(lines)
