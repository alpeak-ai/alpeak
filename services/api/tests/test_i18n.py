"""The language people read the app in (app.i18n, translation plan PR 1).

Pinned:
1. a tag like "fr-CH" picks French; an unsupported one reads as English;
2. Accept-Language is read in its q order, the first supported language wins;
3. a sentence is written in the current language, with `{fields}` filled after
   translating, and falls back to English when it has no translation (or a fuzzy one);
4. `use()` sets the language for background work and puts the old one back;
5. the saved language: GET/PUT /me/settings, refused for a language we don't offer;
6. a request's server-written text follows its Accept-Language.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import i18n
from tests.test_tenancy import OWNER, two_user_client


def test_tags_pick_a_supported_language():
    assert i18n.normalize("fr-CH") == "fr"
    assert i18n.normalize("FR_fr") == "fr"
    assert i18n.normalize("en") == "en"
    assert i18n.normalize("de-CH") is None
    assert i18n.normalize("") is None


def test_accept_language_by_quality():
    assert i18n.from_accept_language("de-CH, fr;q=0.8, en;q=0.9") == "en"
    assert i18n.from_accept_language("fr-CH,fr;q=0.9,en;q=0.8") == "fr"
    assert i18n.from_accept_language("de, it") is None
    assert i18n.from_accept_language(None) is None


PO = '''
msgid ""
msgstr ""
"Language: fr\\n"

msgid "Week of {day}"
msgstr "Semaine du {day}"

msgctxt "button"
msgid "Done"
msgstr "Terminé"

#, fuzzy
msgid "Not checked yet"
msgstr "Pas encore vérifié"

msgid "A long "
"sentence"
msgstr "Une longue "
"phrase"

msgid "Untranslated"
msgstr ""
'''


def test_po_entries_contexts_and_fallbacks(monkeypatch):
    cat = i18n.parse_po(PO)
    assert cat[(None, "Week of {day}")] == "Semaine du {day}"
    assert cat[("button", "Done")] == "Terminé"
    assert cat[(None, "A long sentence")] == "Une longue phrase"
    assert (None, "Not checked yet") not in cat  # fuzzy: English until reviewed
    assert (None, "Untranslated") not in cat
    assert (None, "") not in cat  # the header

    monkeypatch.setattr(i18n, "catalog", lambda locale: cat if locale == "fr" else {})
    with i18n.use("fr"):
        assert i18n._("Week of {day}", day="7 déc.") == "Semaine du 7 déc."
        assert i18n.pgettext("button", "Done") == "Terminé"
        assert i18n._("Done") == "Done"  # no translation without its context
        assert i18n._("Untranslated") == "Untranslated"
    assert i18n._("Week of {day}", day="7 Dec") == "Week of 7 Dec"


def test_use_restores_the_language():
    assert i18n.current() == "en"
    with i18n.use("fr-CH") as lang:
        assert lang == "fr" and i18n.current() == "fr"
        with i18n.use("xx"):
            assert i18n.current() == "en"
        assert i18n.current() == "fr"
    assert i18n.current() == "en"


def test_the_shipped_catalogs_parse():
    for lang in i18n.SUPPORTED:
        assert isinstance(i18n.catalog(lang), dict)
    assert i18n.catalog("fr"), "the French catalog has entries"


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield from two_user_client()


def test_the_saved_language(client):
    assert client.get("/me/settings", headers=OWNER).json() == {"locale": None, "supported": ["en", "fr"]}
    r = client.put("/me/settings", json={"locale": "fr-CH"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["locale"] == "fr"
    assert client.get("/me/settings", headers=OWNER).json()["locale"] == "fr"
    # Another person's setting is their own.
    from app.container import get_container
    from tests.test_tenancy import BOB

    assert get_container().repo.get_user_model(BOB).locale is None
    assert client.put("/me/settings", json={"locale": None}, headers=OWNER).json()["locale"] is None


def test_server_text_follows_the_request_language(client):
    r = client.put("/me/settings", json={"locale": "xx"}, headers=OWNER)
    assert r.status_code == 422 and r.json()["detail"] == "That language isn't available yet."
    r = client.put("/me/settings", json={"locale": "xx"}, headers={**OWNER, "Accept-Language": "fr-CH,fr;q=0.9"})
    assert r.status_code == 422 and r.json()["detail"] == "Cette langue n’est pas encore disponible."

