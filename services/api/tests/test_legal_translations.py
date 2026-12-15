"""The translated terms and privacy policy follow the English ones (which prevail).

Each translation (apps/web/public/<lang>/terms.html, privacypolicy.html) carries the same
version as its English page, says the English one prevails, and keeps the numbers people
rely on: 30-day trial, 14-day refunds, 18 and over, 90 days of chat, six months of backups.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PUBLIC = Path(__file__).resolve().parents[3] / "apps" / "web" / "public"
LANGS = sorted(p.name for p in PUBLIC.iterdir() if p.is_dir() and (p / "terms.html").exists())
PREVAILS = {"fr": "la version anglaise fait foi", "it": "vale la versione inglese",
            "de": "englische Fassung"}
FACTS = {"terms.html": ["30", "14", "18"], "privacypolicy.html": ["30", "90"]}


def _version(page: str) -> str:
    m = re.search(r"Versi(?:on|one) (\d{4}-\d{2}-\d{2}\.\d+)\.", page)
    assert m, "no version line"
    return m.group(1)


def test_there_are_translations():
    assert {"fr", "it"} <= set(LANGS)


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("name", ["terms.html", "privacypolicy.html"])
def test_a_translation_follows_the_english(lang, name):
    english = (PUBLIC / name).read_text(encoding="utf-8")
    page = (PUBLIC / lang / name).read_text(encoding="utf-8")
    assert f'<html lang="{lang}">' in page
    assert _version(page) == _version(english), f"{lang}/{name}: update it with the English"
    assert PREVAILS[lang] in page
    assert 'href="../' + name + '"' in page  # a link to the English, which prevails
    for n in FACTS[name]:
        assert re.search(rf"(?<!\d){n}(?!\d)", page), f"{lang}/{name}: {n} is missing"
    assert "info@alpeak.ai" in page
