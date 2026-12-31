"""The Italian text follows the house style (docs/translation/italian.md): one word per idea,
"tu", no gym jargon, Italian accents and typography.

It reads every Italian sentence the app shows: the server catalog, the web catalog and the
exercise names and how-tos. A failure names the sentence and the rule, so the fix is a
one-line change in a catalog. Add a rule here whenever an Italian reader finds a new kind of
slip, so it can't come back. The French and German lessons came first
(test_french_style.py, test_german_style.py): the same ideas, in Italian.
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
WEB_PO = REPO / "apps" / "web" / "src" / "locales" / "it" / "messages.po"
SERVER_PO = LOCALES_DIR / "it" / "messages.po"
EXERCISES = LOCALES_DIR / "it" / "exercises.json"
# The public website's Italian pages live with the website (not in this repository); its CI
# runs these checks on them by pointing ITALIAN_LANDING_DIR at its it/ folder.
LANDING_IT = Path(os.environ["ITALIAN_LANDING_DIR"]) if os.environ.get("ITALIAN_LANDING_DIR") else None
# Italian public pages outside the website (the refund policy).
PUBLIC_IT = REPO / "apps" / "web" / "public" / "it"

# One word per idea, taken from the wording Italian fitness apps show. (pattern, instead,
# also in exercise how-tos)
GLOSSARY: list[tuple[str, str, bool]] = [
    (r"(?i)(?<!\w)carich?[io](?!\w)(?! (?:acuto|cronico|quotidiano))",
     "« peso » (« carico » is gym jargon)", True),
    (r"(?i)(?<!\w)pian[oi](?!\w)", "« il tuo programma » (the training plan)", False),
    (r"(?i)(?<!\w)sched[ae](?!\w)", "« il tuo programma »", False),
    (r"(?i)deload|(?<!\w)scarico(?!\w)", "« settimana più leggera »", True),
    (r"(?<!\w)(RIR|RPE|1RM|e1RM|[Rr]eps?|[Ss]uperset|[Ss]uperseri[ei]|[Ii]pertrofia|[Vv]olume)(?!\w)",
     "plain words: « 2–3 ripetizioni in riserva », « una dopo l’altra, senza pausa », « serie a settimana »", True),
    (r"(?<!\w)(?<!\A)[Ss]ets?(?!\w)|\A[Ss]ets?(?=\W)", "« serie »", True),  # "set" alone = Sept.
    (r"(?i)perdere (il )?grasso|perdita di grasso|dimagrimento", "« perdere peso » (the goal people name)", True),
    (r"(?i)(?<!\w)clicc\w*", "« tocca », or no verb (Alpeak is a phone app)", True),
    (r"(?<!\w)(Equipment|equipment|Kit|kit|Gear)(?!\w)", "« attrezzatura »", True),
    (r"(?i)in gym(?!\w)", "« in palestra »", True),
    (r"(?<!\w)Free(?!\w)", "« Gratis » (the plan's Italian name)", True),
    (r"(?i)privacy policy", "« informativa sulla privacy »", True),
    (r"(?i)full ?body|total ?body|corpo intero", "« tutto il corpo »", True),
    (r"(?i)(?<!\w)workouts?(?!\w)", "« allenamento »", True),
    (r"(?i)(?<!\w)(session[ei]|sedut[ae])(?!\w)", "« allenamento »", False),
    (r"(?i)(?<!\w)(meso)?cicl[oi](?!\w)|(?<!\w)blocc[oh]i?(?!\w)", "« fase » for one block of weeks", False),
    # "Busy" is « molti impegni », « settimana impegnativa », « periodo intenso »: « pieno di
    # impegni » agrees with the reader, and a « settimana piena » is a calque. A machine
    # someone is using is « occupato », as in any Italian gym.
    (r"(?i)pien[oaie] di impegni|settimana piena|periodo pieno", "« molti impegni », « settimana impegnativa »", False),
    (r"(?i)(?<!\w)warm-?ups?(?!\w)", "« riscaldamento »", True),
    (r"(?i)(?<!\w)logga\w*", "« segnare », « registrare »", True),
    # A "personal trainer" is a person in a gym, not the app's coach (the website's FAQ).
    (r"(?i)(?<!\w)(?<!personal )(trainer|allenator[ei]|allenatric[ei])(?!\w)", "« il tuo coach »", True),
]

# English turns of phrase that read as translated, and Italian spelling slips. (pattern, why)
CALQUES: list[tuple[str, str]] = [
    (r"(?i)in tasca", "« in your pocket »: say what it does"),
    (r"(?i)fa senso", "« ha senso », or say it plainly"),
    (r"(?i)realizzat?\w* che", "« realize » is « rendersi conto »"),
    (r"(?i)(leggere|vedere|guardare) il codice", "open source: just say « Open source »"),
    (r"(?<!\w)E['’](?=\s)", "« È » (capital E with its accent)"),
    (r"(?i)(?<!\w)(perch|poich|affinch|bench|finch|nonch|giacch)è", "« -ché » (acute accent: perché)"),
    (r"(?i)(?<!\w)(nè|sè)(?!\w)", "« né », « sé »"),
    (r"(?i)(?<!\w)pò(?!\w)", "« po’ »"),
    (r"(?i)qual['’]è", "« qual è » (no apostrophe)"),
    # Found by the native review of 2026-12-15.
    (r"(?i)in serbo|te ne restano|di riserva", "effort like fitness apps: « 2–3 ripetizioni in riserva »"),
    (r"(?i)ogni poche", "« every few » is « ogni due o tre », « a distanza di qualche »"),
    (r"(?i)costru\w+ [^.]{0,40}attorno|attorno (?:a te|a \{|al tuo|alla tua|ai tuoi|alle tue)",
     "« build around » is « in base a », « prima e dopo », « nei giorni di »"),
    (r"(?i)è dentro", "« is in » is « importato », « ha accesso »"),
    (r"(?i)cronologia", "a training history is « storico »"),
    (r"Health Connect", "on Italian Android the app is « Connessione Salute »"),
    (r"(?i)capodanno", "an offer that runs for weeks is « di inizio anno »"),
    (r"(?i)notte corta", "« hai dormito poco »"),
    (r"(?i)si mette in mezzo|la vita (a volte )?è piena", "say « un imprevisto », « mille impegni »"),
    (r"(?i)da dove eri(?!\w)", "« da dove avevi lasciato »"),
    (r"(?i)\ATirata\Z|spinta,? (e )?tirata|tirata e gambe", "the pull day is « Trazione »"),
]

# "tu" everywhere, never "Lei": the courtesy forms are capitalised inside a sentence.
LEI = re.compile(r"(?<=[a-zàèéìòù,] )(Lei|Suo|Sua|Suoi|Sue|La ringraziamo)(?!\w)")

# Same text in Italian is fine for these (names, units, words Italian uses as they are).
SAME_IN_ITALIAN = {
    w.lower() for w in (
        "Admin", "Cardio", "Sport", "Chat", "Coach", "App", "Feedback", "Stress", "Email",
        "Pilates", "Yoga", "Burpee", "Plank", "Kettlebell", "1 kettlebell", "Box", "Squat", "Hip thrust", "Face pull",
        "Push press", "Pistol squat", "Nordic curl", "bpm", "min", "Version {running}",
        "tempo {0}", "Tempo {0}", "Stretching", "Qi Gong", "Alpeak", "OK", "Open source",
        "Trekking", "Boulder", "Mountain bike", "Padel", "Tennis", "Golf", "Hyrox", "CrossFit",
        "Account", "Coach offline", "Extra", "goblet squat", "Google Calendar", "HRV", "Server",
        "kg per kettlebell", "{n} kg per kettlebell",
        "Alpeak: {workout}", "overhead squat", "tai chi",
    )
}

FORM_SELECT = re.compile(r"\{form, select, female \{[^{}]*\} other \{([^{}]*)\}\}")
PLACEHOLDER = re.compile(r"\{(\w+)(?=[,}])")


def _sentences() -> list[tuple[str, str, str]]:
    """(where, English, Italian) for every Italian sentence the app can show."""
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


class _PageText(HTMLParser):
    """The words a visitor reads on a page (no scripts or styles)."""

    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._hidden += 1
        for name, value in attrs:
            if name in ("content", "aria-label", "title", "placeholder") and value and tag != "link":
                self.texts.append(value)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._hidden -= 1

    def handle_data(self, data: str) -> None:
        if not self._hidden and data.strip():
            self.texts.append(re.sub(r"[ \t\r\n]+", " ", data.strip(" \t\r\n")))


def _page_sentences() -> list[tuple[str, str, str]]:
    """(where, '', Italian) for the Italian public pages (and the website's, when given)."""
    out: list[tuple[str, str, str]] = []
    landing = sorted(LANDING_IT.glob("*.html")) if LANDING_IT else []
    for page in [*landing, *sorted(PUBLIC_IT.glob("*.html"))]:
        parser = _PageText()
        parser.feed(page.read_text(encoding="utf-8"))
        out += [(f"page it/{page.name}", "", t) for t in parser.texts
                if not re.fullmatch(r"[\W\d]*|width=.*|light dark|#\w+", t)]
    if LANDING_IT is not None:
        # it/text.js quotes every string in '…' (Italian apostrophes are ’, so none inside).
        code = "\n".join(l for l in (LANDING_IT / "text.js").read_text(encoding="utf-8").splitlines()
                         if not l.lstrip().startswith("//"))
        out += [("page it/text.js", "", t) for t in re.findall(r"'([^'\n]*[^\W\d_][^'\n]*)'", code)]
    return out


SENTENCES = _sentences() + _page_sentences()


def _report(problems: list[str]) -> None:
    if problems:
        pytest.fail(f"{len(problems)} Italian sentence(s) break the house style "
                    "(docs/translation/italian.md):\n" + "\n".join(problems[:60]))


def test_the_glossary_is_followed() -> None:
    problems = []
    for where, en, it in SENTENCES:
        for pattern, instead, in_how_tos in GLOSSARY:
            # How-tos may say "scendi piano" (slowly) or "blocca i gomiti" (lock).
            if where.startswith("exercise") and not in_how_tos:
                continue
            # Placeholder names ({reps}, {sets}) are code, not words.
            if m := re.search(pattern, re.sub(r"\{\w+", "{", it)):
                problems.append(f"[{where}] “{m.group(0)}” -> {instead}: {it!r} (English: {en!r})")
    _report(problems)


def test_no_translated_turns_of_phrase_or_misspelt_accents() -> None:
    _report([f"[{w}] “{m.group(0)}” ({why}): {it!r}"
             for w, _en, it in SENTENCES for pattern, why in CALQUES if (m := re.search(pattern, it))])


def test_the_app_says_tu() -> None:
    _report([f"[{w}] Lei form: {it!r}" for w, _en, it in SENTENCES if LEI.search(it)])


def test_italian_typography() -> None:
    """Typographic apostrophe (com’era), quotes “so”, no space before ? ! : ; (that is
    French), no French guillemets."""
    problems = []
    for where, _en, it in SENTENCES:
        plain = FORM_SELECT.sub(r"\1", it)
        if "'" in plain:
            problems.append(f"[{where}] ' -> ’: {it!r}")
        if re.search(r"[«»„]|\s[?!;]|\s:(?!\d)", plain):
            problems.append(f"[{where}] French or German spacing or quotes: {it!r}")
        if '"' in plain:
            problems.append(f"[{where}] \" -> “…”: {it!r}")
    _report(problems)


def test_placeholders_match_the_english() -> None:
    problems = []
    for where, en, it in SENTENCES:
        if where.startswith(("exercise", "page")):
            continue
        plain = FORM_SELECT.sub(r"\1", it)
        theirs = set(PLACEHOLDER.findall(en)) | {"n", "count"}
        ours = {n for n in PLACEHOLDER.findall(plain) if n.isascii() and n.islower() or n in theirs}
        if ours - theirs or {n for n in PLACEHOLDER.findall(en) if n.isascii()} - set(PLACEHOLDER.findall(plain)):
            problems.append(f"[{where}] {en!r} -> {it!r}")
    _report(problems)


def test_nothing_is_left_in_english() -> None:
    problems = [
        f"[{w}] {it!r}" for w, en, it in SENTENCES
        if not w.startswith("exercise") and it == en and it.lower() not in SAME_IN_ITALIAN
        and re.search(r"[A-Za-z]{3,}", re.sub(r"\{[^}]*\}|\bmin\b", "", en))
    ]
    _report(problems)


def test_the_italian_pages_are_read() -> None:
    """The Italian pages are read at all (a moved folder would make every check pass)."""
    pages = [it for w, _en, it in SENTENCES if w.startswith("page")]
    assert any("Rimborsi" in it for it in pages)
    if LANDING_IT is not None:  # the website's pages, when its CI points here
        assert len(pages) > 150
        assert any("Mettiti in lista" in it for it in pages)


def test_form_select_is_well_formed() -> None:
    """`{form, select, female {…} other {…}}` exactly, so both the server and the web read it."""
    _report([f"[{w}] {it!r}" for w, _en, it in SENTENCES
             if "form, select" in it and "form, select" in FORM_SELECT.sub("", it)])


@pytest.mark.parametrize(("sentence", "broken"), [
    ("Aumenta il carico di 2,5 kg", True), ("Il tuo piano è pronto", True),
    ("Allenamento full body", True), ("E' ora di allenarti", True), ("Perchè no?", True),
    ("Aumenta il peso di 2,5 kg", False), ("Il tuo programma è pronto", False),
    ("Allenamento per tutto il corpo", False), ("È ora di allenarti", False),
])
def test_the_rules_catch_the_slips(sentence, broken):
    """The checks themselves work, while the catalogs are still empty."""
    hits = [p for p, _i, _h in GLOSSARY if re.search(p, sentence)]
    hits += [p for p, _w in CALQUES if re.search(p, sentence)]
    assert bool(hits) is broken
