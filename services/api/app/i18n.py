"""The language people read the app in (translation plan, PR 1).

English is the source language: every sentence the server writes stays plain English in
the code, wrapped in `_()` (or `pgettext()` when one English word needs two
translations), and `locales/<lang>/messages.po` holds its translation. A sentence with no
translation yet falls back to the English one, so an unfinished catalog never shows a
blank or an id.

Which language a piece of text is written in:

* during a request: the `Accept-Language` the app sends (its language setting, from the
  first open on), read by `LocaleMiddleware`;
* outside a request (the scheduler, a sync in the background): the language saved on the
  person (`UserModel.locale`), set around that work with `use(locale)`.

Only languages in `SUPPORTED` are ever chosen; anything else reads as English.
"""

from __future__ import annotations

import ast
import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

SOURCE = "en"
# Languages the server can write in. A language listed here with an unfinished catalog
# falls back to English sentence by sentence.
SUPPORTED: tuple[str, ...] = ("en", "fr", "de", "it")

LOCALES_DIR = Path(__file__).parent / "locales"

logger = logging.getLogger(__name__)

_current: ContextVar[str] = ContextVar("locale", default=SOURCE)

# Words that agree with the reader ("fatigué" / "fatiguée"): a translation writes both,
# `{form, select, female {fatiguée} other {fatigué}}` (the web's ICU syntax, so one
# catalog style serves both). The feminine is used when the person said they are female;
# anyone else, or a person who didn't say, reads the other branch.
_form: ContextVar[str | None] = ContextVar("grammatical_form", default=None)
_FORM_SELECT = re.compile(r"\{form, select, female \{([^{}]*)\} other \{([^{}]*)\}\}")
_form_resolver: Callable[[], str | None] | None = None


def normalize(tag: str | None) -> str | None:
    """A supported language from a tag like "fr-CH" or "FR"; None when not supported."""
    if not tag:
        return None
    base = tag.strip().replace("_", "-").split("-")[0].lower()
    return base if base in SUPPORTED else None


def from_accept_language(header: str | None) -> str | None:
    """The first supported language in an Accept-Language header, by its q order."""
    if not header:
        return None
    ranked: list[tuple[float, int, str]] = []
    for i, part in enumerate(header.split(",")):
        tag, _, params = part.strip().partition(";")
        q = 1.0
        if m := re.search(r"q=([0-9.]+)", params):
            try:
                q = float(m.group(1))
            except ValueError:
                q = 0.0
        ranked.append((-q, i, tag))
    for _, _, tag in sorted(ranked):
        if lang := normalize(tag):
            return lang
    return None


def current() -> str:
    """The language text is written in right now."""
    return _current.get()


@contextmanager
def use(locale: str | None) -> Iterator[str]:
    """Write in `locale` (a person's saved language) for the duration of the block."""
    lang = normalize(locale) or SOURCE
    token = _current.set(lang)
    try:
        yield lang
    finally:
        _current.reset(token)


def set_form_resolver(resolver: Callable[[], str | None] | None) -> None:
    """How to find the current person's sex ("female", "male" or None) when a translation
    needs it; the app sets it at start-up (it reads the signed-in person's profile)."""
    global _form_resolver
    _form_resolver = resolver


@contextmanager
def as_form(form: str | None) -> Iterator[None]:
    """Write words that agree with the reader as for `form` ("female", "male", None)."""
    token = _form.set(form or "")
    try:
        yield
    finally:
        _form.reset(token)


def reader_form() -> str | None:
    """The reader's sex for words that agree with them: "female", "male" or None."""
    form = _form.get()
    if form is None and _form_resolver is not None:
        try:
            form = _form_resolver()
        except Exception as exc:  # noqa: BLE001 - a failed lookup must never break a sentence
            logger.warning("couldn't read the reader's form: %s", exc)
            form = None
    return form or None


def agree(text: str) -> str:
    """`text` with each `{form, select, …}` resolved for the current reader."""
    if "{form, select," not in text:
        return text
    female = reader_form() == "female"
    return _FORM_SELECT.sub(lambda m: m.group(1 if female else 2), text)


# ------------------------------------------------------------------------------ catalogs


def _unquote(s: str) -> str:
    return ast.literal_eval(s) if s.startswith('"') else ""


#: Which plural form (index into msgstr[n]) a count takes, per language.
PLURAL_FORM = {
    "en": lambda n: 0 if n == 1 else 1,
    "fr": lambda n: 0 if n in (0, 1) else 1,  # "0 séance", "1 séance", "2 séances"
    "de": lambda n: 0 if n == 1 else 1,  # "1 Workout", "0 Workouts", "2 Workouts"
    "it": lambda n: 0 if n == 1 else 1,  # "1 allenamento", "0 allenamenti", "2 allenamenti"
}

type Catalog = dict[tuple[str | None, str], str | list[str]]


def parse_po(text: str) -> Catalog:
    """(context, English) -> translation, from a PO file's text. A plural entry's
    translation is the list of its forms. Untranslated and fuzzy entries are left out, so
    they fall back to English."""
    out: Catalog = {}
    entry: dict[str, str] = {}
    key: str | None = None
    fuzzy = False

    def flush() -> None:
        nonlocal entry, key, fuzzy
        msgid = entry.get("msgid")
        forms = [entry[k] for k in sorted(k for k in entry if k.startswith("msgstr["))]
        if msgid and not fuzzy:
            if forms and all(forms):
                out[(entry.get("msgctxt"), msgid)] = forms
            elif entry.get("msgstr"):
                out[(entry.get("msgctxt"), msgid)] = entry["msgstr"]
        entry, key, fuzzy = {}, None, False

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        if line.startswith("#"):
            if line.startswith("#,") and "fuzzy" in line:
                fuzzy = True
            continue
        if m := re.match(r"^(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?)\s+(\".*\")$", line):
            # A new entry starts with msgctxt or msgid; a blank line is optional.
            if m.group(1) in ("msgctxt", "msgid") and "msgid" in entry:
                flush()
            key = m.group(1)
            entry[key] = _unquote(m.group(2))
        elif line.startswith('"') and key:
            entry[key] += _unquote(line)
    flush()
    return out


@cache
def catalog(locale: str) -> Catalog:
    path = LOCALES_DIR / locale / "messages.po"
    if locale == SOURCE or not path.exists():
        return {}
    return parse_po(path.read_text(encoding="utf-8"))


@cache
def _sources(locale: str) -> dict[str, str]:
    """Each plain translation in `locale` back to its English (no fields, no forms)."""
    return {text: msgid for (ctx, msgid), text in catalog(locale).items()
            if ctx is None and isinstance(text, str) and "{" not in text}


def now_in_current(text: str) -> str:
    """A short line stored in the language of its day (a suggested reply under an old
    message), in the language read now: "En forme" for someone who has since switched to
    English, "Feeling good" for one now in French. A line the catalogs don't know (a
    model's own words) stays as it is."""
    source = text
    for lang in SUPPORTED:
        if lang != SOURCE and text in _sources(lang):
            source = _sources(lang)[text]
            break
    return _(source)


#: The decimal mark per language, where it isn't a point (52,5 kg in French).
_DECIMAL_COMMA = frozenset({"fr", "de", "it"})


def number(value: float, /) -> str:
    """A number as the reader writes it, shortest form: 52.5 in English, 52,5 in French,
    16.0 as 16."""
    text = f"{value:g}" if isinstance(value, float) else str(value)
    return text.replace(".", ",") if current() in _DECIMAL_COMMA else text


def _fields(values: dict[str, object]) -> dict[str, object]:
    """Fields as they read in a sentence: a decimal number in the reader's own way."""
    return {k: number(v) if isinstance(v, float) else v for k, v in values.items()}


def pgettext(context: str | None, message: str, /, **values: object) -> str:
    """`message` in the current language. `{name}` fields are filled from `values` after
    translating, so a translation can move them around; pass numbers as numbers (a float
    is written the reader's way, `number`)."""
    found = catalog(current()).get((context, message)) if current() != SOURCE else None
    text = agree(found) if isinstance(found, str) else message
    return text.format(**_fields(values)) if values else text


def _(message: str, /, **values: object) -> str:
    return pgettext(None, message, **values)


def ngettext(singular: str, plural: str, n: int, /, **values: object) -> str:
    """The form for `n` ("1 workout" / "3 workouts"), in the current language. `{n}` and
    the other `{name}` fields are filled after translating."""
    lang = current()
    found = catalog(lang).get((None, singular)) if lang != SOURCE else None
    if isinstance(found, list):
        text = agree(found[min(PLURAL_FORM.get(lang, PLURAL_FORM["en"])(n), len(found) - 1)])
    else:
        text = singular if n == 1 else plural
    return text.format(**{"n": n, **_fields(values)})


def join_and(items: list[str]) -> str:
    """"a, b and c" in the current language."""
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return pgettext("list", "{items} and {last}", items=", ".join(items[:-1]), last=items[-1])


_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def day_name(day: object, /) -> str:
    """A weekday ("Monday", "monday", 0 or a date) in the current language; anything else
    is returned as is."""
    if hasattr(day, "weekday"):
        day = _WEEKDAYS[day.weekday()]  # type: ignore[union-attr]
    elif isinstance(day, int) and 0 <= day < 7:
        day = _WEEKDAYS[day]
    name = str(day).strip().capitalize()
    if name not in _WEEKDAYS:
        return str(day)
    # Spelled out so the catalog lists all seven.
    return {
        "Monday": pgettext("weekday", "Monday"), "Tuesday": pgettext("weekday", "Tuesday"),
        "Wednesday": pgettext("weekday", "Wednesday"), "Thursday": pgettext("weekday", "Thursday"),
        "Friday": pgettext("weekday", "Friday"), "Saturday": pgettext("weekday", "Saturday"),
        "Sunday": pgettext("weekday", "Sunday"),
    }[name]


def N_(message: str, /) -> str:
    """Marks an English sentence kept in a constant, to translate where it is shown with
    `_(constant)`. Returns it unchanged."""
    return message


# ---------------------------------------------------------------------------- middleware


class LocaleMiddleware:
    """Each request writes in the language its Accept-Language asks for (the app always
    sends its own language setting)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        header = next((v.decode("latin-1") for k, v in scope.get("headers", [])
                       if k == b"accept-language"), None)
        with use(from_accept_language(header)):
            await self.app(scope, receive, send)
