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
    "fr": ("French", 'Address the athlete as "vous", as the app does.'),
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
        f"{name}. {style}"
    )


def add(system: str) -> str:
    """`system` with the language line, for a model call whose text the athlete reads."""
    line = prompt_line()
    return f"{system}\n\n{line}" if line else system
