"""The language people read the app in (app.i18n, translation plan PR 1).

Pinned:
1. a tag like "fr-CH" picks French; an unsupported one reads as English;
2. Accept-Language is read in its q order, the first supported language wins;
3. a sentence is written in the current language, with `{fields}` filled after
   translating, and falls back to English when it has no translation (or a fuzzy one);
4. `use()` sets the language for background work and puts the old one back;
5. the saved language: GET/PUT /me/settings, refused for a language we don't offer;
6. a request's server-written text follows its Accept-Language;
7. plurals follow each language's rule (French: 0 and 1 are singular), lists and weekdays
   are written in the language;
8. the catalogs list every sentence in the code (`python -m app.i18n_catalog --check`),
   and no sentence is an f-string;
9. a sync job writes its stages and outcome in the language of whoever started it, also
   when it runs after the response; the scheduled pull uses the person's saved language;
10. the coach's "what I'm doing" line is read in the reader's language.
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
    assert i18n.normalize("de-CH") == "de"
    assert i18n.normalize("it-CH") == "it"
    assert i18n.normalize("es-ES") is None
    assert i18n.normalize("") is None


def test_accept_language_by_quality():
    assert i18n.from_accept_language("es-ES, fr;q=0.8, en;q=0.9") == "en"
    assert i18n.from_accept_language("fr-CH,fr;q=0.9,en;q=0.8") == "fr"
    assert i18n.from_accept_language("es, pt") is None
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
    assert client.get("/me/settings", headers=OWNER).json() == {"locale": None, "supported": ["en", "fr", "de", "it"],
                                                                  "coach_emails": True, "sends_email": False,
                                                                  "push_week": True, "push_questions": True, "push_news": True,
                                                                  "sends_push": False, "email": None}
    r = client.put("/me/settings", json={"locale": "fr-CH"}, headers=OWNER)
    assert r.status_code == 200 and r.json()["locale"] == "fr"
    assert client.get("/me/settings", headers=OWNER).json()["locale"] == "fr"
    # Another person's setting is their own.
    from app.container import get_container
    from tests.test_tenancy import BOB

    assert get_container().repo.get_user_model(BOB).locale is None
    assert client.put("/me/settings", json={"locale": None}, headers=OWNER).json()["locale"] is None


def test_settings_show_the_email_they_signed_in_with(client):
    """Settings names the account they are signed in as: their own email, never another's."""
    from app.container import get_container
    from app.models.account import Account
    from tests.test_tenancy import AS_BOB, BOB, SINGLE_USER_ID

    repo = get_container().repo
    repo.save_account(Account(subject="iss|owner", user_id=SINGLE_USER_ID, email="owner@example.test"))
    repo.save_account(Account(subject="iss|bob", user_id=BOB, email="bob@example.test"))
    assert client.get("/me/settings", headers=OWNER).json()["email"] == "owner@example.test"
    assert client.get("/me/settings", headers=AS_BOB).json()["email"] == "bob@example.test"


def test_server_text_follows_the_request_language(client):
    r = client.put("/me/settings", json={"locale": "xx"}, headers=OWNER)
    assert r.status_code == 422 and r.json()["detail"] == "That language isn't available yet."
    r = client.put("/me/settings", json={"locale": "xx"}, headers={**OWNER, "Accept-Language": "fr-CH,fr;q=0.9"})
    assert r.status_code == 422 and r.json()["detail"] == "Cette langue n’est pas encore disponible."



def test_plurals_lists_and_weekdays():
    one, other = "{n} workout matched", "{n} workouts matched"
    assert [i18n.ngettext(one, other, n) for n in (0, 1, 2)] == [
        "0 workouts matched", "1 workout matched", "2 workouts matched"]
    assert i18n.join_and(["Monday", "Thursday", "Friday"]) == "Monday, Thursday and Friday"
    assert i18n.day_name("monday") == "Monday" and i18n.day_name("someday") == "someday"
    with i18n.use("fr"):
        assert [i18n.ngettext(one, other, n) for n in (0, 1, 2)] == [
            "0 séance associée", "1 séance associée", "2 séances associées"]
        days = [i18n.day_name(d) for d in ("Monday", "thursday", 4)]
        assert i18n.join_and(days) == "lundi, jeudi et vendredi"
        assert i18n.join_and(["un banc"]) == "un banc"


def test_catalogs_match_the_code():
    from app import i18n_catalog

    assert i18n_catalog.main(["--check"]) == 0, "run `uv run python -m app.i18n_catalog`"
    assert len(i18n_catalog.messages()) > 100


def test_a_sentence_must_be_a_literal(tmp_path, monkeypatch):
    from app import i18n_catalog

    (tmp_path / "bad.py").write_text('from app.i18n import _\nx = 3\n_(f"{x} sets")\n')
    monkeypatch.setattr(i18n_catalog, "APP_DIR", tmp_path)
    with pytest.raises(i18n_catalog.NotALiteral):
        i18n_catalog.messages()


def test_a_sync_job_is_written_in_its_starters_language(client):
    from app.container import get_container

    fr = {**OWNER, "Accept-Language": "fr"}
    r = client.post("/sync/jobs", headers=fr)
    assert r.status_code == 409 and r.json()["detail"].startswith("Rien n’est encore connecté.")
    # Created during a French request, run later (no request): still French.
    with i18n.use("fr"):
        job = get_container().sync_jobs.start("sync", "someone")
    assert [s.label for s in job.stages][:2] == ["Récupérer les activités", "Récupérer le sommeil et la récupération"]
    from app.coach.sync_runner import run_sync

    run_sync(get_container(), job, user_id="someone")
    assert job.state == "failed" and job.error.startswith("Rien n’est encore connecté.")


def test_the_coachs_progress_line_follows_the_reader(client):
    from app.coach import turn_status

    turn_status.set_tool("owner-line", "get_plan")
    assert turn_status.current("owner-line") == "Reading your plan"
    with i18n.use("fr"):
        assert turn_status.current("owner-line") == "Lecture de ton entraînement"
    turn_status.clear("owner-line")


def test_a_date_reads_the_way_each_language_writes_it() -> None:
    """The first of the month is "1er" in French, "1°" in Italian; German days take a
    full stop ("1. Februar")."""
    from datetime import date

    from app.coach.allowance import day_month

    first, eighth = date(2027, 2, 1), date(2027, 2, 8)
    with i18n.use("en"):
        assert day_month(first) == "1 February"
    with i18n.use("fr"):
        assert day_month(first).startswith("1er ") and day_month(eighth).startswith("8 ")
    with i18n.use("it"):
        assert day_month(first) == "1° febbraio" and day_month(eighth) == "8 febbraio"
    with i18n.use("de"):
        assert day_month(first) == "1. Februar" and day_month(eighth) == "8. Februar"


def test_a_decimal_number_reads_the_way_each_language_writes_it() -> None:
    """Weights in server text take the reader's decimal mark ("Essaie 52,5 kg" in French,
    seen next to the app's own "32,5 kg"), in sentences and in rule-book lines, while the
    saved English text keeps its point."""
    from app import rulebook
    from app.i18n_content import why_text

    with i18n.use("en"):
        assert i18n._("Try {kg} kg", kg=52.5) == "Try 52.5 kg"
        assert i18n.number(16.0) == "16"
    for lang in ("fr", "de", "it"):
        with i18n.use(lang):
            assert "52,5" in i18n._("Try {kg} kg", kg=52.5)
    rule = rulebook.get().rule("forecast.band.v1")
    with i18n.use("fr"):
        w = rule.trace(half_width=7.5)
        assert "7.5" in w.text and "7,5" in why_text(w)
