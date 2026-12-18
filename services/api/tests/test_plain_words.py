"""Product rule (AGENTS.md rule 9): what the athlete reads is in plain words, never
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


#: Approval and reassurance lines ("nothing moves without your OK", "you're in control"):
#: they read as patronizing, and as an app unsure it works. The app does what it is asked
#: and says what it did; a change has Undo (AGENTS.md rule 9).
REASSURANCE = re.compile(
    r"\b(your OK|you're in control|you stay in control|in charge|only when you approve|"
    r"until you (approve|apply|confirm)|nothing (moves|changes) (until|without)|"
    r"tap Apply|don't worry)\b",
    re.IGNORECASE,
)
CATALOGS = [
    Path(__file__).resolve().parents[1] / "app" / "locales" / "fr" / "messages.po",
    Path(__file__).resolve().parents[3] / "apps" / "web" / "src" / "locales" / "en" / "messages.po",
]


def test_no_approval_or_reassurance_lines_anywhere_the_athlete_reads():
    found = []
    for po in CATALOGS:
        text = po.read_text(encoding="utf-8")
        found += [m for m in re.findall(r'^msgid "(.*)"$', text, re.MULTILINE)
                  if REASSURANCE.search(m)]
    assert not found, found


#: Effort jargon, per language: the abbreviations ("RIR", "RPE") and gym slang ("reps in
#: the tank", "to failure"). Effort is said the way mainstream fitness apps spell it out:
#: "2–3 reps in reserve", « 2–3 répétitions en réserve » (Thib, 2026-12-18: use the
#: terminology common fitness apps use). Checked over every sentence the athlete can read,
#: in every language: screens, coach texts, emails, rule-book Why lines.
EFFORT_JARGON = {
    "en": re.compile(r"\b(RIR|RPE|reps? (left )?in the tank|in the tank|"
                     r"(short of|close to|to) failure)\b", re.IGNORECASE),
    "fr": re.compile(r"(?<!\w)(RIR|RPE|de l[’']échec|jusqu[’']à l[’']échec)(?!\w)",
                     re.IGNORECASE),
    "de": re.compile(r"(?<!\w)(RIR|RPE|Muskelversagen)(?!\w)"),
    "it": re.compile(r"(?<!\w)(RIR|RPE|di riserva|cedimento)(?!\w)", re.IGNORECASE),
}
_ROOT = Path(__file__).resolve().parents[3]
_CATALOGS = {
    lang: [_ROOT / "services" / "api" / "app" / "locales" / lang / "messages.po",
           _ROOT / "apps" / "web" / "src" / "locales" / lang / "messages.po"]
    for lang in ("fr", "de", "it")
}


def _entries(po: Path):
    """(msgid, msgstr) of a catalog, comments and context left out."""
    text = po.read_text(encoding="utf-8")
    for m in re.finditer(r'^msgid "(.*)"\nmsgstr "(.*)"$', text, re.MULTILINE):
        yield _unslotted(m.group(1)), _unslotted(m.group(2))


def _unslotted(s: str) -> str:
    """The sentence without its {placeholders}: their names ({rpe}) are never shown."""
    return re.sub(r"\{[^{}]*\}", "", s)


def test_no_effort_jargon_in_any_language():
    found = []
    # English: the source strings, as the French catalogs list every one of them.
    for po in _CATALOGS["fr"]:
        found += [("en", i) for i, _ in _entries(po) if EFFORT_JARGON["en"].search(i)]
    for lang, pos in _CATALOGS.items():
        for po in pos:
            found += [(lang, s) for _, s in _entries(po) if EFFORT_JARGON[lang].search(s)]
    rules = json.loads(RULES.read_text(encoding="utf-8"))["rules"]
    found += [("en", s) for r in rules for s in [r["title"], *_strings(r.get("why"))]
              if EFFORT_JARGON["en"].search(_unslotted(s))]
    assert not found, found
