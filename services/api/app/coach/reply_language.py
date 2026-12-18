"""Which language the coach writes in (translation plan, PR 5).

The prompts, tools and notes stay in English (one set to test and tune). The coach is
told, in one line, to write to the athlete in the app's language: the one the reader has
chosen (`app.i18n.current()`, from the request). If the athlete clearly writes in another
language, the coach answers in theirs: people mix languages, and an answer they can read
matters more than the setting.

Nothing changes for English: the line is empty.
"""

from __future__ import annotations

from app import i18n

#: How the model is told each language, with the house style for it.
_LANGUAGES = {
    "fr": ("French", (
        'Address the athlete as "tu", as the app does (never "vous"). Write natural, everyday French, as a '
        "French-speaking coach would say it, never a word-for-word translation of English: "
        'say "on" for the two of you, "semaine allégée" (not "semaine plus légère"), '
        '"fourchette de répétitions", "max sur une répétition", effort as when to stop ("arrête-toi quand tu pourrais en faire encore 2", not "répétitions en réserve"), '
        '"perdre du poids" (not "perdre du gras"), "tout le corps" (not "corps entier" or "full body"), "gagner en force", "un kettlebell", "l\u2019application" (not "l\u2019app"), '
        '"entraînement" for the training plan ("ton entraînement", never "plan"; "programme" only in '
        '"programme d\u2019entraînement"), "cycle" for one multi-week block ("ton prochain cycle"), '
        '"poids" for the weight lifted (not "charge").'
    )),
    "de": ("German", (
        'Address the athlete as "du" (lowercase), as the app does (never "Sie"). Write natural, '
        "spoken German, as a German-speaking coach would say it to a friend, never a "
        "word-for-word translation of English and never slogan-speak: short sentences, "
        'everyday words ("hab", "geht\u2019s" are fine). Words the app uses: "Workout" for one '
        'session, "dein Training" for the training plan ("Trainingsplan" only when the full name '
        'is needed), "Phase" for one multi-week block ("deine nächste Phase"), "Satz/Sätze", '
        '"Wiederholungen", "Gewicht" for the weight lifted (not "Last" or "Belastung"), '
        '"Pause", "Aufwärmen", "leichtere Woche" (not "Deload" or "Entlastungswoche"), '
        'effort as when to stop ("hör auf, wenn du noch 2 schaffen würdest", not "RIR" or "in Reserve"), "im Wechsel" (not "Superset"), '
        '"unterwegs" for being away, '
        '"Ganzkörper", "abnehmen" for losing weight (not "Fett verlieren"), "stärker werden", '
        '"Muskeln aufbauen", "Muskelkater", "Ausrüstung". Keep it gender-free: never call the '
        'athlete "Anfänger", "Sportler" or similar; say "neu im Training". Decimal comma '
        '(62,5 kg).'
    )),
    "it": ("Italian", (
        'Address the athlete as "tu", as the app does (never "Lei"). Write natural, spoken '
        "Italian, as an Italian coach would say it to a friend, never a word-for-word "
        "translation of English and never slogan-speak: short sentences, everyday words. "
        'Words the app uses: "allenamento" for one session, "il tuo programma" for the '
        'training plan (never "piano" or "scheda"), "fase" for one multi-week block ("la '
        'prossima fase", not "ciclo"), "serie", "ripetizioni", "peso" for the weight lifted '
        '(not "carico"), "recupero" between sets, "riscaldamento", "settimana più leggera" '
        '(not "scarico" or "deload"), effort as when to stop ("fermati quando potresti farne ancora 2", not "RIR" or "di riserva"), '
        '"una dopo l\u2019altra, senza pausa" (not "superserie"), "per tutto il corpo" (not '
        '"full body" or "total body"), "perdere peso" (not "perdere grasso"), "diventare più '
        'forte", "mettere su muscoli", "dolori muscolari", "attrezzatura", "in palestra". '
        'Accents right (è, perché, più; "È" never "E\u2019"). Decimal comma (62,5 kg).'
    )),
}


def prompt_line() -> str:
    """The instruction to add to the coach's system prompt ("" for English)."""
    lang = i18n.current()
    if lang == i18n.SOURCE or lang not in _LANGUAGES:
        return ""
    name, style = _LANGUAGES[lang]
    return (
        f"Language: the athlete reads the app in {name}. Write every reply, question and "
        f"quick reply to them in {name}, even though these instructions, the tools and the "
        "app's notes are in English. If the athlete clearly writes to you in another "
        "language, answer in theirs. Keep exercise names exactly as the tools give them. "
        "Tool arguments and JSON keep their keys, ids, enum values and exercise names as "
        f"specified; free text meant for the athlete (a reason, a rationale, a note) is in "
        f"{name}. {style}{_agreement(lang)}"
    )


def _agreement(lang: str) -> str:
    """For a language whose words agree with the reader: which form to use."""
    examples = {
        "fr": (("fatiguée, prête", "fatigué, prêt"),
               '"tu as des courbatures" rather than "tu es courbaturé"'),
        "it": (("stanca, pronta", "stanco, pronto"),
               '"hai le gambe a pezzi" rather than "sei distrutto"'),
    }
    if lang not in examples:
        return ""
    (female, male), neutral = examples[lang]
    form = i18n.reader_form()
    if form == "female":
        return f" The athlete is a woman: words about her take the feminine ({female})."
    if form == "male":
        return f" The athlete is a man: words about him take the masculine ({male})."
    return f" You don't know the athlete's sex: prefer wording without gender ({neutral})."


def add(system: str) -> str:
    """`system` with the language line, for a model call whose text the athlete reads."""
    line = prompt_line()
    return f"{system}\n\n{line}" if line else system
