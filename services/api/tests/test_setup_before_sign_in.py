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


def test_words_of_their_own_get_a_programme_before_and_after_sign_in():
    """"Something else" as the goal, and what to work around told only in words: the
    preview shows a programme (it used to come back empty, and the flow sent people back
    to the first screen, 2026-12-06). Signed in, the same answers give the same programme
    and wait for their words (the coach reads them next); if the coach can't read them
    (offline here), Build makes the programme they were shown, never the questions again."""

    def check(client, issuer):
        own = {**ANSWERS, "goal": ["other"], "injuries": ["explain"]}
        r = client.post("/setup/preview", json={"answers": own})
        assert r.status_code == 200, r.text
        preview = r.json()["recap"]
        assert preview is not None and r.json()["missing"] is None

        member = {"Authorization": f"Bearer {issuer.token('member-words')}"}
        version = client.get("/me/consent", headers=member).json()["version"]
        client.post("/me/consent", json={"version": version, "adult": True}, headers=member)
        tap = {"message": "Here are my answers", "onboarding": {
            "kind": "form", "answers": own, "hold": True}}
        res = client.post("/chat", json=tap, headers=member).json()
        assert not res.get("created_plan") and res.get("question") is None
        assert (res["recap"]["plan"], res["recap"]["why"]) == (preview["plan"], preview["why"])

        built = client.post("/chat", json={"message": "", "onboarding": {"kind": "build"}},
                            headers=member)
        assert built.status_code == 200, built.text
        assert built.json().get("created_plan")
        assert client.get("/onboarding", headers=member).json().get("question") is None

    _with_client(check)


def test_every_body_area_can_be_tapped():
    def check(client, _issuer):
        from app.coach.onboarding import INJURY_AREAS

        all_areas = {**ANSWERS, "injuries": list(INJURY_AREAS)}
        r = client.post("/setup/preview", json={"answers": all_areas})
        assert r.status_code == 200, r.text
        care = {i["step"]: i["value"] for i in r.json()["recap"]["items"]}["injuries"]
        assert "ankle" in care.lower() and "neck" in care.lower()

    _with_client(check)


def test_the_preview_shows_the_first_week_the_build_will_plan():
    """The plan screen shows the days and exercises of the first week: built from the same
    answers by the same code the signed-in build runs, still storing nothing."""

    def check(client, _issuer):
        from app.container import get_container
        from app.routers import setup

        setup.reset_week_limit()
        week = client.post("/setup/preview", json={"answers": ANSWERS}).json()["week"]
        assert week, "no first week"
        days = sorted(s["date"] for s in week)
        assert len(days) <= 2  # two days a week (ANSWERS)
        assert all(s["prescriptions"] for s in week)
        # Monday and Thursday, as answered.
        from datetime import date as _d
        assert {_d.fromisoformat(d).weekday() for d in days} <= {0, 3}
        assert get_container().repo.list_plans("setup-preview") == []

    _with_client(check)


def test_past_the_cap_the_preview_still_answers_without_the_week():
    def check(client, _issuer):
        from app.routers import setup

        setup.reset_week_limit()
        try:
            for _ in range(setup.WEEKS_PER_CLIENT):
                setup._weeks.setdefault("testclient", __import__("collections").deque()).append(
                    __import__("time").monotonic())
            r = client.post("/setup/preview", json={"answers": ANSWERS}).json()
            assert r["recap"] and r["week"] == []
        finally:
            setup.reset_week_limit()

    _with_client(check)


def test_twenty_minutes_is_offered_and_fits():
    """The shortest choice gives workouts of about that length, whatever the goal."""
    def check(client, _issuer):
        form = {q["step"]: [c["value"] for c in q["choices"]]
                for q in client.get("/setup/questions").json()["form"]}
        assert form["session_minutes"][0] == "20"
        for goal in ("build_muscle", "get_stronger", "lose_fat", "get_fitter"):
            for kit in ("full_gym", "none"):
                answers = {**ANSWERS, "goal": [goal], "kit": [kit], "session_minutes": ["20"]}
                week = client.post("/setup/preview", json={"answers": answers}).json()["week"]
                assert week
                for s in week:
                    assert len(s["prescriptions"]) >= 3, (goal, kit)
                    assert s["estimated_minutes"] <= 25, (goal, kit, s["estimated_minutes"])

    _with_client(check)
