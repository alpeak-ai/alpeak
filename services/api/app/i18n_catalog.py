"""Keeps the translation catalogs (app/locales/<lang>/messages.po) in step with the code.

    uv run python -m app.i18n_catalog          # add new sentences, drop removed ones
    uv run python -m app.i18n_catalog --check  # fail when a catalog is out of date (CI)

The rule book's `why` texts (rules.json) are listed too, with the context "rulebook".

Every sentence passed to `_()`, `N_()`, `pgettext()` or `ngettext()` in app/ must be a
plain string literal (no f-string, no +): that is what lets this read them, and what a
translator sees. `_(CONSTANT)` translates a sentence marked with `N_()` where the constant
is defined. Existing translations are kept; a sentence no longer in the code
is dropped.
"""

from __future__ import annotations

import ast
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from app.i18n import LOCALES_DIR, SOURCE, SUPPORTED, parse_po

APP_DIR = Path(__file__).parent
RULES = Path(__file__).parent / "rulebook" / "rules.json"
MARKERS = {"_": 1, "N_": 1, "pgettext": 2, "ngettext": 2}


@dataclass
class Message:
    context: str | None
    msgid: str
    plural: str | None = None
    where: list[str] = field(default_factory=list)


class NotALiteral(ValueError):
    pass


def _literal(node: ast.expr, where: str) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    raise NotALiteral(f"{where}: the sentence must be a plain string literal")


def _marker(node: ast.AST) -> str | None:
    """"_" for `_(...)` or `i18n._(...)`; None for any other call."""
    if not isinstance(node, ast.Call):
        return None
    f = node.func
    if isinstance(f, ast.Name) and f.id in MARKERS:
        return f.id
    if (isinstance(f, ast.Attribute) and f.attr in MARKERS
            and isinstance(f.value, ast.Name) and f.value.id == "i18n"):
        return f.attr
    return None


def messages() -> list[Message]:
    """Every translatable sentence in app/, in the order they first appear."""
    found: dict[tuple[str | None, str], Message] = {}
    for path in sorted(APP_DIR.rglob("*.py")):
        rel = path.relative_to(APP_DIR.parent).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            name = _marker(node)
            if name is None or not isinstance(node, ast.Call):
                continue
            where = f"{rel}:{node.lineno}"
            args = node.args
            if len(args) < MARKERS[name]:
                continue
            first = args[MARKERS[name] - 1] if name == "pgettext" else args[0]
            if isinstance(first, ast.JoinedStr | ast.BinOp):
                raise NotALiteral(f"{where}: no f-string or + in a sentence; pass values as {{name}} fields")
            if not isinstance(first, ast.Constant):
                continue  # `_(CONSTANT)`: a sentence marked with N_() where it is defined
            context, plural = None, None
            if name == "pgettext":
                context = _literal(args[0], where)
                msgid = _literal(args[1], where)
            elif name == "ngettext":
                msgid, plural = _literal(args[0], where), _literal(args[1], where)
            else:
                msgid = _literal(args[0], where)
            m = found.setdefault((context, msgid), Message(context, msgid, plural))
            if rel not in m.where:  # files only: a line number would change on every edit
                m.where.append(rel)
    # The rule book's plain texts (the decision trace, `app.i18n_content.why_text`).
    rules = json.loads(RULES.read_text(encoding="utf-8"))["rules"]
    for r in rules:
        why = r.get("why")
        for template in ([why] if isinstance(why, str) else list((why or {}).values())):
            m = found.setdefault(("rulebook", template), Message("rulebook", template))
            if "app/rulebook/rules.json" not in m.where:
                m.where.append("app/rulebook/rules.json")
    return list(found.values())


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


HEADER = """# {name} translation of the sentences the API writes (app.i18n).
# English is the source: msgid is the English sentence exactly as in the code.
# Kept in step with the code by `python -m app.i18n_catalog`; only msgstr is edited by hand.
msgid ""
msgstr ""
"Language: {lang}\\n"
"Content-Type: text/plain; charset=UTF-8\\n"
"""

NAMES = {"fr": "French", "de": "German", "it": "Italian"}


def render(lang: str, msgs: list[Message], existing: str) -> str:
    known = parse_po(existing)
    out = [HEADER.format(name=NAMES.get(lang, lang), lang=lang)]
    for m in msgs:
        lines = [f"#: {w}" for w in m.where[:3]]
        if m.context is not None:
            lines.append(f"msgctxt {_quote(m.context)}")
        lines.append(f"msgid {_quote(m.msgid)}")
        have = known.get((m.context, m.msgid))
        if m.plural is not None:
            forms = have if isinstance(have, list) else ["", ""]
            lines.append(f"msgid_plural {_quote(m.plural)}")
            lines += [f"msgstr[{i}] {_quote(f)}" for i, f in enumerate(forms)]
        else:
            lines.append(f"msgstr {_quote(have if isinstance(have, str) else '')}")
        out.append("\n".join(lines) + "\n")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    check = "--check" in argv
    msgs = messages()
    stale = []
    for lang in SUPPORTED:
        if lang == SOURCE:
            continue
        path = LOCALES_DIR / lang / "messages.po"
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        text = render(lang, msgs, existing)
        if text != existing:
            stale.append(path)
            if not check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
    if check and stale:
        names = ", ".join(str(p.relative_to(APP_DIR.parent)) for p in stale)
        print(f"Out of date: {names}. Run `uv run python -m app.i18n_catalog`.")
        return 1
    print(f"{len(msgs)} sentences; {'updated ' + str(len(stale)) + ' catalog(s)' if stale else 'catalogs up to date'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
