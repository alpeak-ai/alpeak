"""The French text follows the house style (docs/translation/french.md): one word per idea,
"vous", typographic apostrophes, no word that breaks when a name is slotted in.

It reads every French sentence the app shows: the server catalog, the web catalog and the
exercise names and how-tos. A failure names the sentence and the rule, so the fix is a
one-line change in a catalog. Add a rule here whenever a French reader finds a new kind of
slip, so it can't come back.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.i18n import LOCALES_DIR, parse_po

REPO = Path(__file__).resolve().parents[3]
WEB_PO = REPO / "apps" / "web" / "src" / "locales" / "fr" / "messages.po"
SERVER_PO = LOCALES_DIR / "fr" / "messages.po"
EXERCISES = LOCALES_DIR / "fr" / "exercises.json"

# One word per idea. (pattern in the French, what to write instead)
GLOSSARY: list[tuple[str, str]] = [
    (r"semaines? plus légères?", "semaine allégée"),
    (r"(?<!\w)appli(?!\w)", "application"),
    (r"(?<!\w)apps?(?!\w)", "application (« app » reads as English)"),
    (r"avis de confidentialité", "politique de confidentialité"),
    (r"(?<!\w)Free(?!\w)", "Gratuit (the plan's French name)"),
    (r"devenir plus forte?", "gagner en force (and it isn't gendered)"),
    (r"(?<!\w)plages? (de répétitions)?", "fourchette (de répétitions)"),
    (r"(?<!\w)(une|la|cette) kettlebell", "un kettlebell (masculine, as in the exercise names)"),
    (r"(?<!\w)(de la |la |le )?graisse", "gras (« perdre du gras », « perte de gras »)"),
    (r"grands? dorsaux", "dorsaux"),
    (r"\w·\w", "no inclusive dots: masculine generic, or a word without gender"),
    (r"(?<!\w)physio(?!\w)", "kinésithérapeute"),
    (r"(?<!\w)Désentraînement|répétition unique", "plain words: « max sur une répétition », « perte de niveau »"),
]

# "vous" everywhere: never "tu".
TUTOIEMENT = re.compile(r"(?<!\w)(tu|toi|ton|tes|te|t’)(?!\w)", re.IGNORECASE)

# A name slotted in front of a participle can't agree with it ("{exercise} rendu", but
# « la pompe » is feminine): put the name after a colon instead.
UNAGREEABLE = re.compile(r"\{(exercise|lift|old|kept|names)\} (\w+ )?(rendu|écarté|retiré|passé|ajouté)(?!\w)")

# Same text in French is fine for these (names, units, words French uses as they are).
SAME_IN_FRENCH = {
    w.lower() for w in (
        "Admin", "Cardio", "Chat", "Code", "Coach", "Message", "Minutes", "Motivation", "Stress",
        "Sources", "Machines", "machine", "Kettlebells", "kettlebell", "Burpees", "Dips",
        "Squats", "push press", "pistol squat", "goblet squat", "glute-ham raise (machine)",
        "Nordic curl", "biceps", "triceps", "obliques", "bpm", "min", "Effort", "Endurance",
        "Limitations", "Pause", "Plan", "Progression", "tempo {0}", "Version {__APP_VERSION__}",
    )
}

# The form-select a translation may add on its own ("Fatigué" / "Fatiguée").
FORM_SELECT = re.compile(r"\{form, select, female \{[^{}]*\} other \{([^{}]*)\}\}")
PLACEHOLDER = re.compile(r"\{(\w+)(?=[,}])")


def _sentences() -> list[tuple[str, str, str]]:
    """(where, English, French) for every French sentence the app can show."""
    out: list[tuple[str, str, str]] = []
    for where, path in (("server", SERVER_PO), ("web", WEB_PO)):
        for (_ctx, msgid), tr in parse_po(path.read_text(encoding="utf-8")).items():
            for form in tr if isinstance(tr, list) else [tr]:
                out.append((where, msgid, form))
    for ex_id, ex in json.loads(EXERCISES.read_text(encoding="utf-8")).items():
        for text in [ex["name"], *ex.get("steps", []), ex.get("cue", ""), ex.get("mistake", "")]:
            if text:
                out.append((f"exercise {ex_id}", ex_id, text))
    return out


SENTENCES = _sentences()


def _report(problems: list[str]) -> None:
    if problems:
        pytest.fail(f"{len(problems)} French sentence(s) break the house style "
                    "(docs/translation/french.md):\n" + "\n".join(problems[:60]))


def test_the_glossary_is_followed() -> None:
    problems = []
    for where, en, fr in SENTENCES:
        for pattern, instead in GLOSSARY:
            if m := re.search(pattern, fr):
                problems.append(f"[{where}] « {m.group(0)} » -> {instead}: {fr!r} (English: {en!r})")
    _report(problems)


def test_it_says_vous() -> None:
    _report([f"[{w}] tutoiement: {fr!r}" for w, _en, fr in SENTENCES if TUTOIEMENT.search(fr)])


def test_apostrophes_are_typographic() -> None:
    _report([f"[{w}] ' -> ’: {fr!r}" for w, _en, fr in SENTENCES if "'" in FORM_SELECT.sub("", fr)])


def test_slotted_names_never_need_to_agree() -> None:
    _report([f"[{w}] {fr!r}" for w, _en, fr in SENTENCES if UNAGREEABLE.search(fr)])


def test_placeholders_match_the_english() -> None:
    problems = []
    for where, en, fr in SENTENCES:
        if where.startswith("exercise"):
            continue
        plain = FORM_SELECT.sub(r"\1", fr)
        # Branch words of a plural ("{one {set}}") look like placeholders: only names the
        # English has count.
        # A plural's other form may add its count ("{n} séries"), which the English
        # singular leaves out.
        theirs = set(PLACEHOLDER.findall(en)) | {"n", "count"}
        ours = {n for n in PLACEHOLDER.findall(plain) if n.isascii() and n.islower() or n in theirs}
        if ours - theirs or {n for n in PLACEHOLDER.findall(en) if n.isascii()} - set(PLACEHOLDER.findall(plain)):
            problems.append(f"[{where}] {en!r} -> {fr!r}")
    _report(problems)


def test_nothing_is_left_in_english() -> None:
    problems = [
        f"[{w}] {fr!r}" for w, en, fr in SENTENCES
        if not w.startswith("exercise") and fr == en and fr.lower() not in SAME_IN_FRENCH
        and re.search(r"[A-Za-z]{3,}", re.sub(r"\{[^}]*\}|\bmin\b", "", en))
    ]
    _report(problems)


def test_form_select_is_well_formed() -> None:
    """`{form, select, female {…} other {…}}` exactly, so both the server and the web read it."""
    problems = []
    for where, _en, fr in SENTENCES:
        if "form, select" in fr and "form, select" in FORM_SELECT.sub("", fr):
            problems.append(f"[{where}] {fr!r}")
    _report(problems)


def test_words_agree_with_the_reader() -> None:
    """A translation's `{form, select, …}` follows the sex the reader gave."""
    from app import i18n

    with i18n.use("fr"):
        with i18n.as_form("female"):
            assert i18n._("Wiped out") == "À bout de forces"
            assert i18n._("a beginner") == "débutante"
        with i18n.as_form("male"):
            assert i18n._("a beginner") == "débutant"
        with i18n.as_form(None):
            assert i18n._("a beginner") == "débutant"
    assert i18n._("a beginner") == "a beginner"
