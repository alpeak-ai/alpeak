"""Setup before signing in (app/routers/setup.py).

Someone new answers the setup questions and sees their programme before making an
account. The two routes are public on a server with account sign-in, store nothing, and
the preview says exactly what the recap says once the same answers are sent signed in.
Keyless, real app, real repository.
"""

from __future__ import annotations

from tests.test_auth_oidc import Issuer, signed_in_client
from tests.test_setup_form import ANSWERS


def _with_client(fn):
    issuer = Issuer()
    gen = signed_in_client(issuer)
    client = next(gen)
    try:
        fn(client, issuer)
    finally:
        next(gen, None)
        issuer.close()


def test_questions_and_preview_need_no_account_and_store_nothing():
    def check(client, _issuer):
        from app.container import get_container

        qs = client.get("/setup/questions")
        assert qs.status_code == 200
        steps = [q["step"] for q in qs.json()["form"]]
        assert steps[0] == "goal" and "kit" in steps and "injuries" in steps
        assert all(not q["preselected"] for q in qs.json()["form"])

        r = client.post("/setup/preview", json={"answers": ANSWERS, "dumbbell_max_kg": 3})
        assert r.status_code == 200, r.text
        recap = r.json()["recap"]
        assert recap["plan"].startswith(tuple("0123456789"))
        assert recap["why"]
        items = {i["step"]: i["value"] for i in recap["items"]}
        assert items["equipment"] == "Bands and dumbbells up to 3 kg"
        # Nothing about anyone was kept.
        assert get_container().repo.list_traits("setup-preview") == []
        # Everything else still needs an account.
        assert client.get("/onboarding").status_code == 401

    _with_client(check)


def test_unfinished_answers_have_no_programme_yet():
    def check(client, _issuer):
        r = client.post("/setup/preview", json={"answers": {"goal": ["get_stronger"]}})
        assert r.status_code == 200 and r.json()["recap"] is None

    _with_client(check)


def test_oversized_answers_are_refused():
    def check(client, _issuer):
        big = {f"k{i}": ["x"] for i in range(50)}
        assert client.post("/setup/preview", json={"answers": big}).status_code == 422
        long = {"goal": ["x" * 500]}
        assert client.post("/setup/preview", json={"answers": long}).status_code == 422

    _with_client(check)


def test_the_preview_is_what_the_signed_in_recap_says():
    """The answers kept on the device are sent signed in as a normal `form` tap: the
    programme shown before sign-in is the one the member gets (held, so the server shows
    what it would build instead of building it)."""

    def check(client, issuer):
        member = {"Authorization": f"Bearer {issuer.token('member-new')}"}
        version = client.get("/me/consent", headers=member).json()["version"]
        assert client.post("/me/consent", json={"version": version, "adult": True},
                           headers=member).status_code == 200
        preview = client.post("/setup/preview", json={"answers": ANSWERS,
                                                      "dumbbell_max_kg": 3}).json()["recap"]
        tap = {"message": "Here are my answers", "onboarding": {
            "kind": "form", "answers": ANSWERS, "dumbbell_max_kg": 3, "hold": True}}
        r = client.post("/chat", json=tap, headers=member)
        assert r.status_code == 200, r.text
        real = r.json()["recap"]
        assert (real["plan"], real["why"]) == (preview["plan"], preview["why"])
        assert real["items"] == preview["items"]

    _with_client(check)


def test_french_preview_is_in_french():
    def check(client, _issuer):
        r = client.post("/setup/preview", json={"answers": ANSWERS},
                        headers={"Accept-Language": "fr-FR"})
        assert r.status_code == 200
        assert "semaines" in r.json()["recap"]["plan"]

    _with_client(check)
