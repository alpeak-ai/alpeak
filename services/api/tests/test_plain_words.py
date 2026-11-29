"""Thib's product rule (AGENTS.md rule 8): what the athlete reads is in plain words, never
the app's internals or training-science shorthand. This guards the words the server owns:
the rule book (titles and `why` lines, shown in the Why sheets), the trace labels, and the
setup questions with their answers."""

import json
import re
from pathlib import Path

from app.coach import explain, onboarding

JARGON = re.compile(
    r"\b(kit|block|blocks|deload|rung|rungs|preset|presets|trait|traits|RIR|RPE|1RM|e1RM|"
    r"hypertrophy|mesocycle|accessory|accessories|isolation|superset|supersets|stimulus|"
    r"volume|undertrained|under-trained|work capacity|double progression|confidence|"
    r"data points?)\b",
    re.IGNORECASE,
)
RULES = Path(__file__).resolve().parents[1] / "app" / "rulebook" / "rules.json"


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)


def test_rule_book_titles_and_reasons_are_plain():
    rules = json.loads(RULES.read_text(encoding="utf-8"))["rules"]
    found = [(r["id"], s) for r in rules for s in [r["title"], *_strings(r.get("why"))]
             if JARGON.search(re.sub(r"\{\w+\}", "", s))]  # {placeholders} are filled in
    assert not found, found


def test_trace_labels_are_plain():
    assert not [v for v in explain.KIND_LABELS.values() if JARGON.search(v)]


def test_setup_questions_and_answers_are_plain():
    words = [s.text for s in onboarding.STEPS] + [onboarding.KIT_STEP.text]
    words += [c.label for s in (*onboarding.STEPS, onboarding.KIT_STEP) for c in s.choices]
    assert not [w for w in words if JARGON.search(w)]
