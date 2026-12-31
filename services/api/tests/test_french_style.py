"""The French text follows the house style (docs/translation/french.md): one word per idea,
"tu", typographic apostrophes, no word that breaks when a name is slotted in.

It reads every French sentence the app shows: the server catalog, the web catalog, the
exercise names and how-tos, the French public pages, and the website's French pages when
FRENCH_LANDING_DIR points at them. A failure names the sentence and the rule, so the fix is a
one-line change in a catalog. Add a rule here whenever a French reader finds a new kind of
slip, so it can't come back.
"""

from __future__ import annotations

import json
import os
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app.i18n import LOCALES_DIR, parse_po

REPO = Path(__file__).resolve().parents[3]
WEB_PO = REPO / "apps" / "web" / "src" / "locales" / "fr" / "messages.po"
SERVER_PO = LOCALES_DIR / "fr" / "messages.po"
EXERCISES = LOCALES_DIR / "fr" / "exercises.json"
# The public website's French pages live with the website (not in this repository); its CI
# runs these checks on them by pointing FRENCH_LANDING_DIR at its fr/ folder.
LANDING_FR = Path(os.environ["FRENCH_LANDING_DIR"]) if os.environ.get("FRENCH_LANDING_DIR") else None
# French public pages outside the landing page (the refund policy).
PUBLIC_FR = REPO / "apps" / "web" / "public" / "fr"

# One word per idea. (pattern in the French, what to write instead)
GLOSSARY: list[tuple[str, str]] = [
    (r"(?<!\w)RIR(?!\w)", "effort spelled out like fitness apps: « 2–3 répétitions en réserve » (Thib, 2026-12-18)"),
    (r"semaines? plus légères?", "semaine allégée"),
    (r"(?i)(?<!\w)plans?(?!\w)", "entraînement (« ton entraînement »)"),
    (r"(?i)(?<!\w)programmes?(?!\w)(?! d[’']entraînement| alimentaire)",
     ("« ton entraînement » (Thib, 2026-12-08); « cycle » for one block of weeks; "
      "« programme » only as « programme d’entraînement »")),
    (r"(?<!\w)appli(?!\w)", "application"),
    (r"(?<!\w)apps?(?!\w)", "application (« app » reads as English)"),
    (r"avis de confidentialité", "politique de confidentialité"),
    (r"(?<!\w)Free(?!\w)", "Gratuit (the plan's French name)"),
    (r"devenir plus forte?", "gagner en force (and it isn't gendered)"),
    (r"(?<!\w)plages? (de répétitions)?", "fourchette (de répétitions)"),
    (r"(?<!\w)(une|la|cette) kettlebell", "un kettlebell (masculine, as in the exercise names)"),
    (r"(?<!\w)(de la |la |le )?graisse", "gras (« tu perds du gras, pas du muscle »)"),
    (r"(?i)perdre du gras|perte de gras", "« perdre du poids », « perte de poids » (Thib, 2026-12-08: the goal people name)"),
    (r"grands? dorsaux", "dorsaux"),
    (r"(?i)corps entier|(?<!\w)full[ -]?body(?!\w)", "« tout le corps » (Thib, 2026-12-08)"),
    (r"\w·\w", "no inclusive dots: masculine generic, or a word without gender"),
    (r"(?<!\w)physio(?!\w)", "kinésithérapeute"),
    (r"(?i)(?<!\w)charges?(?!\w)(?! aiguë| du quotidien)", "« poids » (Thib, 2026-12-06: « charge » is gym jargon)"),
    (r"(?<!\w)Désentraînement|répétition unique", "plain words: « max sur une répétition », « perte de niveau »"),
]

# English turns of phrase that read as translated (docs/translation/french.md, "The landing
# page"). (pattern, why)
CALQUES: list[tuple[str, str]] = [
    (r"(?i)taillée?s? pour (vous|toi)", "« tailored to you »: say what it adapts to"),
    (r"(?i)dans (votre|ta) poche", "« in your pocket »: « toujours à portée de main », « sur ton téléphone »"),
    (r"(?i)suit le rythme de (votre|ta) vie", "« keeps up with your life »"),
    (r"(?i)en chair et en os", "and it makes the coach a man: « un accompagnement en personne »"),
    (r"(?i)vos questions, nos réponses", "cliché: « Questions fréquentes »"),
    (r"(?i)écrite? pour être lue?", "« written to be read »"),
    (r"(?i)pas fan (de|des)", "« not a fan of »"),
    (r"(?i)de (votre|ton) côté", "« on your side »"),
]

# Words the website's readers don't use: most of them don't lift, they want to get fit. The
# app keeps its own words (glossary above); the public pages say it plainly. (pattern, instead)
LANDING_JARGON: list[tuple[str, str]] = [
    (r"(?<!\w)[Ee]ssa(yez|ie)(?!\w)", "reads as an order: show it, or « Découvre »"),
    (r"(?i)séances? en chambre", "sounds sexual: « séance à l’hôtel »"),
    (r"(?i)(lire|voir|consulter) le code", "open source: just say « open source », never « the code »"),
    (r"(?i)(?<!\w)soulev(é|ée|és|er|ait|ons)(?!\w)", "« ce que tu as fait »"),
    (r"(?i)(?<!\w)rowing(?!\w)", "« tirage », or name the body part"),
    (r"(?i)(séances?|jours?|rowing|tirages?) lourds?|(?<!\w)lourds?(?!\w)(?= au| à la)", "« intense », or what it means for the reader"),
    (r"(?i)(?<!\w)goblet(?!\w)", "« squat avec haltère »"),
    (r"(?i)bulgares?|hip thrust|soulevé de terre|deadlift|développés?(?! (de|du|des|par))|élévations?",
     "an everyday exercise (pompes, fentes, gainage) or what it does"),
    (r"(?i)(?<!\w)(RIR|RPE|1RM|volume|deload|superset|split|reps?|failure|PR)(?!\w)", "plain words"),
    (r"(?i)mêmes? séries|séries (sont )?passées", "say what changes for the reader"),
]

# "tu" everywhere, never "vous" (Thib 2026-12-05: a young, fitness audience, and "vous"
# reads stiff and formal).
VOUVOIEMENT = re.compile(r"(?<!\w)(vous|votre|vos|vôtres?)(?!\w)", re.IGNORECASE)

# A name slotted in front of a participle can't agree with it ("{exercise} rendu", but
# « la pompe » is feminine): put the name after a colon instead.
UNAGREEABLE = re.compile(r"\{(exercise|lift|old|kept|names)\} (\w+ )?(rendu|écarté|retiré|passé|ajouté)(?!\w)")

# Same text in French is fine for these (names, units, words French uses as they are).
SAME_IN_FRENCH = {
    w.lower() for w in (
        "Admin", "Cardio", "Sport", "Chat", "Notifications", "Code", "Coach", "Message", "Minutes", "Motivation", "Stress", "Muscles",
        "Sources", "Machines", "machine", "Kettlebells", "kettlebell", "1 kettlebell", "2 kettlebells", "Box", "Burpees", "Dips",
        "yoga", "Pilates", "stretching", "qi gong",
        "Squats", "push press", "pistol squat", "goblet squat", "glute-ham raise (machine)",
        "Nordic curl", "biceps", "triceps", "obliques", "bpm", "min", "Effort", "Endurance",
        "Limitations", "Pause", "Plan", "Progression", "tempo {0}", "Version {running}",
        "Versions", "App Store",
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


class _PageText(HTMLParser):
    """The words a visitor reads on a page: text, plus the attributes shown or read aloud."""

    SHOWN = frozenset({"content", "aria-label", "title", "placeholder", "alt"})

    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []
        self._hidden = 0
        self._lang: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "svg"):
            self._hidden += 1
        attr = dict(attrs)
        # The EN switch is English on purpose.
        if attr.get("lang") == "en":
            return
        for name, value in attrs:
            if name in self.SHOWN and value and "width=" not in value:
                self.texts.append(value)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "svg"):
            self._hidden -= 1

    def handle_data(self, data: str) -> None:
        if not self._hidden and data.strip() and data.strip() != "EN":
            # Collapse layout whitespace only: str.split() would also eat the non-breaking spaces.
            self.texts.append(re.sub(r"[ \t\r\n]+", " ", data.strip(" \t\r\n")))


def _landing_sentences() -> list[tuple[str, str, str]]:
    """(where, '', French) for the French public pages (and the website's, when given)."""
    out: list[tuple[str, str, str]] = []
    landing = sorted(LANDING_FR.glob("*.html")) if LANDING_FR else []
    for page in [*landing, *sorted(PUBLIC_FR.glob("*.html"))]:
        parser = _PageText()
        parser.feed(page.read_text(encoding="utf-8"))
        out += [(f"landing fr/{page.name}", "", t) for t in parser.texts]
    if LANDING_FR is None:
        return out
    # fr/text.js quotes every string in '…' (French apostrophes are ’, so none inside).
    script = LANDING_FR / "text.js"
    code = "\n".join(
        l
        for l in script.read_text(encoding="utf-8").splitlines()
        if not l.lstrip().startswith("//")
    )
    out += [("landing fr/text.js", "", t) for t in re.findall(r"'([^'\n]*[^\W\d_][^'\n]*)'", code)]
    return out


SENTENCES = _sentences() + _landing_sentences()


def _report(problems: list[str]) -> None:
    if problems:
        pytest.fail(f"{len(problems)} French sentence(s) break the house style "
                    "(docs/translation/french.md):\n" + "\n".join(problems[:60]))


# « Touche » for "tap" (Thib, 2026-12-08: never). Exercise steps keep « toucher » for a body
# touching something (« jusqu’à toucher le sol »); every other sentence is about the screen.
TAP = r"(?i)(?<!\w)touche[rz]?(?:-la|-le|-les)?(?!\w)(?! loin)"


def test_tap_is_never_touche() -> None:
    problems = [f"[{where}] « {m.group(0)} » -> « appuie », « choisis », « ouvre »: {fr!r} "
                f"(English: {en!r})"
                for where, en, fr in SENTENCES
                if not where.startswith("exercise") and (m := re.search(TAP, fr))]
    _report(problems)


def test_the_glossary_is_followed() -> None:
    problems = []
    for where, en, fr in SENTENCES:
        for pattern, instead in GLOSSARY:
            if m := re.search(pattern, fr):
                problems.append(f"[{where}] « {m.group(0)} » -> {instead}: {fr!r} (English: {en!r})")
    _report(problems)


def test_no_translated_turns_of_phrase() -> None:
    problems = []
    for where, _en, fr in SENTENCES:
        for pattern, why in CALQUES:
            if m := re.search(pattern, fr):
                problems.append(f"[{where}] « {m.group(0)} » ({why}): {fr!r}")
    _report(problems)


def test_the_landing_page_has_no_gym_jargon() -> None:
    problems = []
    for where, _en, fr in SENTENCES:
        if not where.startswith("landing"):
            continue
        for pattern, instead in LANDING_JARGON:
            if m := re.search(pattern, fr):
                problems.append(f"[{where}] « {m.group(0)} » -> {instead}: {fr!r}")
    _report(problems)


def test_the_app_says_tu() -> None:
    _report([f"[{w}] vouvoiement: {fr!r}" for w, _en, fr in SENTENCES
             if not w.startswith("landing") and VOUVOIEMENT.search(fr)])


def test_the_landing_page_says_tu() -> None:
    _report([f"[{w}] vouvoiement: {fr!r}" for w, _en, fr in SENTENCES
             if w.startswith("landing") and VOUVOIEMENT.search(fr)])


def test_apostrophes_are_typographic() -> None:
    _report([f"[{w}] ' -> ’: {fr!r}" for w, _en, fr in SENTENCES if "'" in FORM_SELECT.sub("", fr)])


def test_slotted_names_never_need_to_agree() -> None:
    _report([f"[{w}] {fr!r}" for w, _en, fr in SENTENCES if UNAGREEABLE.search(fr)])


def test_placeholders_match_the_english() -> None:
    problems = []
    for where, en, fr in SENTENCES:
        if where.startswith(("exercise", "landing")):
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


def test_french_keeps_its_spacing() -> None:
    """A non-breaking space before : ; ? ! and inside « », so a line never starts with one
    (seen in the app: « aujourd’hui » then « ? » alone on the next line). Everywhere: the
    landing page, the app's screens, the coach's and the emails' text, the how-tos."""
    problems = [
        f"[{w}] {fr!r}"
        for w, _en, fr in SENTENCES
        if re.search(r"(^|[^\u00a0])[;?!»]|[^\u00a0\d/]:(?!//)|«(?!\u00a0)", fr)
    ]
    _report(problems)


def test_the_french_pages_are_read() -> None:
    """The French pages are read at all (a moved folder would make every check pass)."""
    pages = [fr for w, _en, fr in SENTENCES if w.startswith("landing")]
    assert any("Remboursements" in fr for fr in pages)
    if LANDING_FR is not None:  # the website's pages, when its CI points here
        assert len(pages) > 150
        assert any("liste d’attente" in fr for fr in pages)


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
