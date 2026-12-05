"""Plan changes and the "What you can do" check, in French (translation plan, French next steps).

The replies the app writes itself when the coach proposes extra sessions, plans around an
event or can't make a change, and the movement ladders on Profile, follow the reader's
language. Pinned:
1. the extra-session reply is in French: logged workout, the change in one line, Apply;
   in English it reads as before;
2. the event reply and the "couldn't make a change" reply are in French, with French chips;
3. the ladders' titles and steps are in French on Profile; the step a member picks is
   stored with its English name, which code matches on.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import i18n
from app.coach.orchestrator import _event_reply, _out_of_rounds_reply, _schedule_reply
from tests.test_tenancy import OWNER, two_user_client

PREVIEW = {
    "applicable": True,
    "ops": [
        {"op": "add_session", "new_date": "2026-12-03", "new_session": {"focus": "upper_body"}},
        {"op": "add_session", "new_date": "2026-12-05", "new_session": {"focus": "upper_body"}},
    ],
}
LOG = {"date": "2026-12-01", "logged": [{"exercise": "Squat"}], "unrecognised": [{"name": "Zumba"}]}


def test_the_extra_session_reply_is_in_french():
    english = _schedule_reply(PREVIEW, [LOG])
    assert english.startswith("Logged your workout from **Tuesday 1 Dec**: Squat.")
    assert "Done: two extra upper body sessions, on **Thursday 3 Dec** and " \
           "**Saturday 5 Dec**." in english
    with i18n.use("fr"):
        reply = _schedule_reply(PREVIEW, [LOG])
    assert reply.startswith("Séance du **mar. 1 déc.** enregistrée : Squat.")
    assert "Je n’ai pas pu associer Zumba" in reply
    assert "deux séances haut du corps en plus, le **jeu. 3 déc.** et **sam. 5 déc.**" in reply
    assert "C’est fait : deux séances" in reply
    assert "Appliquer" not in reply and "tap" not in reply


def test_a_change_that_cant_be_made_is_said_in_french():
    with i18n.use("fr"):
        reply = _schedule_reply({"applicable": False}, [])
        assert reply == ("Je ne peux pas faire ce changement tel quel : cela reviendrait à en "
                         "demander plus à votre corps que ce qui est prudent cette semaine.\n\n"
                         "Dites-moi quel jour vous arrange, ou s’il faut la sauter "
                         "cette semaine, et je réorganise le reste de la semaine.")
        stuck = _out_of_rounds_reply(None, [])
        assert stuck.startswith("Désolé, je n’ai pas réussi")
        assert stuck.endswith("\nQuick replies: " + i18n._("Show me the plan") + " | " + i18n._("Never mind"))
        assert "Show me the plan" not in stuck


def test_the_event_reply_is_in_french():
    out = {"described": "escalade mar. 1 déc.", "weeks": 3, "options": [
        {"label": "Déplacer le bas du corps de mardi à mercredi", "recommended": True},
        {"label": "Sauter le haut du corps de lundi", "recommended": False},
    ]}
    with i18n.use("fr"):
        reply = _event_reply(out, "")
    assert reply.startswith("C’est noté : **escalade mar. 1 déc.**. Je l’ai ajouté à chacune des 3 semaines")
    assert "J’ai réorganisé votre semaine en conséquence : déplacer le bas du corps" in reply
    assert "Si une autre solution vous arrange mieux" in reply


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield from two_user_client()


def test_the_movement_ladders_are_in_french(client):
    fr = {**OWNER, "Accept-Language": "fr"}
    ladders = client.get("/profile", headers=fr).json()["options"]["ladders"]
    pull = next(lad for lad in ladders if lad["key"] == "vertical_pull")
    assert pull["title"] == "Tractions" and pull["rung_names"][3] == "traction"
    assert all(lad["title"] and lad["title"] != lad["label"] for lad in ladders)

    r = client.post("/profile/traits", headers=fr,
                    json={"key": "declared_capabilities", "value": {"vertical_pull": {"rung": 3}}})
    assert r.status_code == 200, r.text
    assert '"rung_name": "pull-up"' in r.text.replace('":"', '": "')
    english = client.get("/profile", headers=OWNER).json()["options"]["ladders"]
    assert next(lad for lad in english if lad["key"] == "vertical_pull")["rung_names"][3] == "pull-up"
