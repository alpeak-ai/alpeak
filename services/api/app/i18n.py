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
import re
from collections.abc import Iterator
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
SUPPORTED: tuple[str, ...] = ("en", "fr")

LOCALES_DIR = Path(__file__).parent / "locales"

_current: ContextVar[str] = ContextVar("locale", default=SOURCE)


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


# ------------------------------------------------------------------------------ catalogs


def _unquote(s: str) -> str:
    return ast.literal_eval(s) if s.startswith('"') else ""


def parse_po(text: str) -> dict[tuple[str | None, str], str]:
    """(context, English) -> translation, from a PO file's text. Untranslated and fuzzy
    entries are left out, so they fall back to English."""
    out: dict[tuple[str | None, str], str] = {}
    entry: dict[str, str] = {}
    key: str | None = None
    fuzzy = False

    def flush() -> None:
        nonlocal entry, key, fuzzy
        msgid, msgstr = entry.get("msgid"), entry.get("msgstr")
        if msgid and msgstr and not fuzzy:
            out[(entry.get("msgctxt"), msgid)] = msgstr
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
        if m := re.match(r"^(msgctxt|msgid|msgstr)\s+(\".*\")$", line):
            # A new entry starts with msgctxt or msgid; a blank line is optional.
            if m.group(1) != "msgstr" and "msgid" in entry:
                flush()
            key = m.group(1)
            entry[key] = _unquote(m.group(2))
        elif line.startswith('"') and key:
            entry[key] += _unquote(line)
    flush()
    return out


@cache
def catalog(locale: str) -> dict[tuple[str | None, str], str]:
    path = LOCALES_DIR / locale / "messages.po"
    if locale == SOURCE or not path.exists():
        return {}
    return parse_po(path.read_text(encoding="utf-8"))


def pgettext(context: str | None, message: str, /, **values: object) -> str:
    """`message` in the current language. `{name}` fields are filled from `values` after
    translating, so a translation can move them around."""
    text = catalog(current()).get((context, message), message) if current() != SOURCE else message
    return text.format(**values) if values else text


def _(message: str, /, **values: object) -> str:
    return pgettext(None, message, **values)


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
