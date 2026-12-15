"""The German text follows the house style (docs/translation/german.md): one word per idea,
"du", no gym jargon, no word that genders the reader, German typography.

It reads every German sentence the app shows: the server catalog, the web catalog and the
exercise names and how-tos. A failure names the sentence and the rule, so the fix is a
one-line change in a catalog. Add a rule here whenever a German reader finds a new kind of
slip, so it can't come back. The French lessons came first (test_french_style.py): the same
ideas, in German.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.i18n import LOCALES_DIR, parse_po

REPO = Path(__file__).resolve().parents[3]
WEB_PO = REPO / "apps" / "web" / "src" / "locales" / "de" / "messages.po"
SERVER_PO = LOCALES_DIR / "de" / "messages.po"
EXERCISES = LOCALES_DIR / "de" / "exercises.json"

# One word per idea, taken from the wording German fitness apps show. (pattern, instead)
GLOSSARY: list[tuple[str, str]] = [
    (r"(?<!\w)(?<!akute )(?<!chronische )(?<!Akute )(?<!Chronische )(Last|Lasten|Belastung|Belastungen)(?!\w)",
     "« Gewicht » (« Last » is gym jargon; only the acute/chronic load stats say « Belastung »)"),
    (r"(?<![\w-])Pläne?(?!\w)", "« dein Training »; « Trainingsplan » when the full name is needed"),
    (r"(?i)(?<!\w)programm\w*", "« dein Training » / « Trainingsplan »"),
    (r"(?i)deload|entlastungswoche|reduktionswoche", "« leichtere Woche »"),
    (r"(?<!\w)(RIR|RPE|1RM|e1RM|Reps?|Superset|Supersatz|Supersätze|Hypertrophie|Volumen)(?!\w)",
     "plain words: « noch 2 Wiederholungen übrig », « direkt hintereinander », « Sätze pro Woche »"),
    (r"(?<!\w)Sets?(?!\w)", "« Satz », « Sätze »"),
    (r"(?i)fett verlieren|fettverlust|fettabbau", "« abnehmen » (the goal people name)"),
    (r"(?i)(?<!\w)berühr\w*", "« tippe auf », or no verb (« So geht’s »)"),
    (r"(?i)(?<!\w)klick\w*", "« tippe auf » (Alpeak is a phone app)"),
    (r"(?<!\w)(Equipment|Kit|Gear)(?!\w)", "« Ausrüstung »; « Geräte » for gym machines"),
    (r"(?i)im gym(?!\w)", "« im Fitnessstudio »"),
    (r"(?i)applikation", "« App »"),
    (r"(?<!\w)Free(?!\w)", "« Kostenlos » (the plan's German name)"),
    (r"(?i)datenschutzhinweis", "« Datenschutzerklärung »"),
    (r"(?i)(?<!\w)(anfänger\w*|einsteiger\w*|sportler\w*|athlet\w*|physiotherapeut\w*|trainer(in)?(?!\w))",
     "gender-free: « neu im Training », « in der Physiotherapie », « dein Coach »"),
    (r"(?i)(?<!\w)(loggen|geloggt|protokollier\w*)", "« eintragen »"),
    (r"(?i)full ?body", "« Ganzkörper »"),
    (r"(?<!\w)Sessions?(?!\w)", "« Workout »"),
    (r"(?i)(?<!\w)(meso)?zykl\w*", "« Phase » for one block of weeks"),
    (r"(?i)(?<!\w)beschäftigt", "« viel los », « keine Zeit »"),
    (r"(?i)erholungszeit|restzeit", "« Pause »"),
    (r"(?i)(?<!\w)warm-?ups?(?!\w)", "« Aufwärmen »"),
    ((r"(?i)(?<!\w)(fuss|füsse|gross|grosse[nmrs]?|grösse\w*|spass|heiss\w*|draussen|ausser|"
      r"ausserdem|schliesslich|massnahme\w*|gruss|grüsse)(?!\w)"),
     "« ß » (standard German: « Fuß », « groß », « Spaß »)"),
]

# English turns of phrase that read as translated. (pattern, why)
CALQUES: list[tuple[str, str]] = [
    (r"(?i)in deiner (hosen)?tasche", "« in your pocket »: say what it does"),
    (r"(?i)maßgeschneidert", "« tailored »: say what it adapts to"),
    (r"(?i)auf deiner seite", "« on your side »"),
    (r"(?i)(den|im|der) code (lesen|ansehen|anschauen|einsehen)", "open source: just say « Open Source »"),
    (r"(?i)macht (das )?sinn", "« ergibt Sinn », or say it plainly"),
]

# "du" everywhere, never "Sie": formal pronouns, and "Sie" inside a sentence (a sentence may
# start with "Sie" meaning "they").
SIEZEN = re.compile(r"(?<!\w)(Ihnen|Ihre[mnrs]?|Ihr)(?!\w)|(?<=[a-zäöüß,] )Sie(?!\w)")

# Same text in German is fine for these (names, units, words German uses as they are).
SAME_IN_GERMAN = {
    w.lower() for w in (
        "Admin", "Cardio", "Sport", "Chat", "Code", "Coach", "Workout", "Workouts", "App",
        "Feedback", "Status", "Stress", "Motivation", "Start", "Name", "Pause", "Minuten",
        "Pilates", "Yoga", "Burpees", "Dips", "Plank", "Kettlebell", "Kettlebells", "Hip Thrust",
        "Face Pull", "Push Press", "Pistol Squat", "Nordic Curl", "Bizeps", "Trizeps", "bpm",
        "min", "Version {running}", "tempo {0}", "Tempo {0}", "Training", "Sources", "Stretching",
        "Qi Gong", "Mobility", "Alpeak", "OK", "E-Mail", "Check-ins", "Coach offline", "Details",
        "Extra", "HRV", "Level", "Optional", "Server", "April", "August", "September", "November",
        "Workouts {kit}", "Alpeak: {workout}",
    )
}

FORM_SELECT = re.compile(r"\{form, select, female \{[^{}]*\} other \{([^{}]*)\}\}")
PLACEHOLDER = re.compile(r"\{(\w+)(?=[,}])")


def _sentences() -> list[tuple[str, str, str]]:
    """(where, English, German) for every German sentence the app can show."""
    out: list[tuple[str, str, str]] = []
    for where, path in (("server", SERVER_PO), ("web", WEB_PO)):
        if not path.exists():
            continue
        for (_ctx, msgid), tr in parse_po(path.read_text(encoding="utf-8")).items():
            for form in tr if isinstance(tr, list) else [tr]:
                out.append((where, msgid, form))
    if EXERCISES.exists():
        for ex_id, ex in json.loads(EXERCISES.read_text(encoding="utf-8")).items():
            for text in [ex["name"], *ex.get("steps", []), ex.get("cue", ""), ex.get("mistake", "")]:
                if text:
                    out.append((f"exercise {ex_id}", ex_id, text))
    return out


SENTENCES = _sentences()


def _report(problems: list[str]) -> None:
    if problems:
        pytest.fail(f"{len(problems)} German sentence(s) break the house style "
                    "(docs/translation/german.md):\n" + "\n".join(problems[:60]))


def test_the_glossary_is_followed() -> None:
    problems = []
    for where, en, de in SENTENCES:
        for pattern, instead in GLOSSARY:
            # Exercise steps may touch the body (« bis die Hände den Boden berühren »).
            if where.startswith("exercise") and "berühr" in pattern:
                continue
            if m := re.search(pattern, de):
                problems.append(f"[{where}] „{m.group(0)}“ -> {instead}: {de!r} (English: {en!r})")
    _report(problems)


def test_no_translated_turns_of_phrase() -> None:
    _report([f"[{w}] „{m.group(0)}“ ({why}): {de!r}"
             for w, _en, de in SENTENCES for pattern, why in CALQUES if (m := re.search(pattern, de))])


def test_the_app_says_du() -> None:
    _report([f"[{w}] Sie-Form: {de!r}" for w, _en, de in SENTENCES if SIEZEN.search(de)])


def test_german_typography() -> None:
    """Typographic apostrophe (geht’s), German quotes „so“, no space before ? ! : ;
    (that is French), no French guillemets."""
    problems = []
    for where, _en, de in SENTENCES:
        plain = FORM_SELECT.sub(r"\1", de)
        if "'" in plain:
            problems.append(f"[{where}] ' -> ’: {de!r}")
        if re.search(r"[«»]|\s[?!;]|\s:(?!\d)", plain):
            problems.append(f"[{where}] French spacing or quotes: {de!r}")
        if re.search(r'"', plain):
            problems.append(f"[{where}] \" -> „…“: {de!r}")
    _report(problems)


def test_placeholders_match_the_english() -> None:
    problems = []
    for where, en, de in SENTENCES:
        if where.startswith("exercise"):
            continue
        plain = FORM_SELECT.sub(r"\1", de)
        theirs = set(PLACEHOLDER.findall(en)) | {"n", "count"}
        ours = {n for n in PLACEHOLDER.findall(plain) if n.isascii() and n.islower() or n in theirs}
        if ours - theirs or {n for n in PLACEHOLDER.findall(en) if n.isascii()} - set(PLACEHOLDER.findall(plain)):
            problems.append(f"[{where}] {en!r} -> {de!r}")
    _report(problems)


def test_nothing_is_left_in_english() -> None:
    problems = [
        f"[{w}] {de!r}" for w, en, de in SENTENCES
        if not w.startswith("exercise") and de == en and de.lower() not in SAME_IN_GERMAN
        and re.search(r"[A-Za-z]{3,}", re.sub(r"\{[^}]*\}|\bmin\b", "", en))
    ]
    _report(problems)


def test_form_select_is_well_formed() -> None:
    """`{form, select, female {…} other {…}}` exactly, so both the server and the web read it."""
    _report([f"[{w}] {de!r}" for w, _en, de in SENTENCES
             if "form, select" in de and "form, select" in FORM_SELECT.sub("", de)])
