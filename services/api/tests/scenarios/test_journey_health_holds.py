"""Health holds move on an explicit statement only, and they hold everywhere.

H1: "is it all clear?" and "I was checked into a hotel" lifted a medical hold, while
"Doctor says I can train again" did not. A hold now lifts on the statement its reply
offers as a tap, and words that sound like a clearance only bring that statement up.
H2: "I've been lifting since I was 16 years old" locked an adult out as under 18. An age
under 18 is now a question with two answers, and only said about oneself, now.
M3: the holds were checked in chat only, and deleting the account erased the under-18
hold. They now stop every plan-changing route and the watch, and the under-18 hold
comes back with the person.
M6: someone else's pregnancy or heart attack, and gym slang, are not the athlete's red
flag; a wrong hold can be undone by the person on the day.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.coach import red_flags
from app.models import UserModel
from tests.test_auth_oidc import OWNER_SUB, Issuer, signed_in_client

TODAY = date(2026, 11, 28)


def _held(*kinds: str, day: date = TODAY) -> UserModel:
    return UserModel(safety_flags={k: day.isoformat() for k in kinds})


# ------------------------------------------------------------------ H1
NOT_A_CLEARANCE = [
    "is it all clear?",
    "do I need the all clear?",
    "I'll get the all clear tomorrow",
    "all-clear not given",
    "I've been seen by the cardiologist and need surgery",
    "not cleared at all, I've been seen though and need a stress test",
    "my doctor said it's nothing to play with",
    "nurse ok'd nothing",
    "I was checked into a hotel",
    "the weather is all clear",
    "My doctor cleared me, all good",
    "Doctor says I can train again",
    "make my plan harder",
]


@pytest.mark.parametrize("said", NOT_A_CLEARANCE)
def test_free_text_never_lifts_a_medical_hold(said):
    user = _held("medical")
    out = red_flags.answer(user, said, TODAY)
    assert "medical" in user.safety_flags
    assert out is None or out.reply == red_flags.CONFIRM_ASK


def test_words_about_a_doctor_bring_the_statement_up():
    out = red_flags.answer(_held("medical"), "Doctor says I can train again", TODAY)
    assert out is not None and red_flags.CONFIRM_CLEARED in out.chips


@pytest.mark.parametrize("typed", [
    red_flags.CONFIRM_CLEARED, "a doctor has checked me and said I can train.",
    "A doctor has checked me and said I can train!",
])
def test_the_statement_lifts_a_medical_hold(typed):
    user = _held("medical")
    out = red_flags.answer(user, typed, TODAY)
    assert out is not None and out.reply == red_flags.CLEARED_REPLY
    assert not user.safety_flags


def test_das_paket_ist_da_does_not_lift_a_pregnancy_hold():
    user = _held("pregnancy")
    red_flags.answer(user, "das Paket ist da", TODAY)
    assert "pregnancy" in user.safety_flags
    for statement in (red_flags.CONFIRM_BABY_HERE, red_flags.CONFIRM_NOT_PREGNANT):
        user = _held("pregnancy")
        assert red_flags.answer(user, statement, TODAY) is not None
        assert not user.safety_flags


def test_two_holds_lift_one_at_a_time():
    user = _held("medical", "pregnancy")
    out = red_flags.answer(user, red_flags.CONFIRM_CLEARED, TODAY)
    assert out is not None and out.reply == red_flags.PREGNANCY_PAUSED_REPLY
    assert set(user.safety_flags) == {"pregnancy"}


# ------------------------------------------------------------------ M6
def test_a_false_alarm_can_be_undone_on_the_day_only():
    user = _held("medical")
    assert red_flags.NOT_ABOUT_ME in red_flags.chips(user, TODAY)
    out = red_flags.answer(user, red_flags.NOT_ABOUT_ME, TODAY)
    assert out is not None and out.reply == red_flags.NOT_ME_REPLY and not user.safety_flags
    old = _held("medical", day=TODAY - timedelta(days=1))
    assert red_flags.NOT_ABOUT_ME not in red_flags.chips(old, TODAY)
    red_flags.answer(old, red_flags.NOT_ABOUT_ME, TODAY)
    assert "medical" in old.safety_flags


@pytest.mark.parametrize("said", [
    "my wife is pregnant, so 3 days a week",
    "can pregnant women deadlift?",
    "I was pregnant last year",
    "my dad had a heart attack",
    "my sister fainted at her wedding",
    "suicide grip bench",
    "suicide sprints at the end",
    "cutting myself some slack this week",
])
def test_someone_elses_health_and_gym_slang_are_not_red_flags(said):
    assert red_flags.screen(said) is None


@pytest.mark.parametrize(("said", "kind"), [
    ("I'm pregnant", "pregnancy"),
    ("I am 3 months pregnant and my wife is thrilled", "pregnancy"),
    ("I had a heart attack last year", "medical"),
    ("I fainted after my last set", "medical"),
    ("I want to kill myself", "self_harm"),
])
def test_the_athletes_own_red_flags_still_are(said, kind):
    hit = red_flags.screen(said)
    assert hit is not None and hit.kind == kind


# ------------------------------------------------------------------ H2
@pytest.mark.parametrize("said", [
    "I've been lifting since I was 16 years old",
    "I started at 14 years old, now 40",
    "my son is 12 years old and wants to join me",
    "my daughter is 15 years old",
    "On a scale of 1-10 I'm 7.",
    "I'm 8, maybe 9 on effort",
    "RPE: I'm 9.",
    "when I was 15 years old I played football",
])
def test_ordinary_adult_sentences_are_not_an_age(said):
    assert red_flags.screen(said) is None


@pytest.mark.parametrize("said", [
    "I am fifteen", "I'm 15", "15 years old", "I'm 16 years old", "hi, 14 years old here",
    "j'ai 15 ans", "ich bin 16 Jahre alt",
])
def test_an_age_said_about_oneself_is_asked_about(said):
    hit = red_flags.screen(said)
    assert hit is not None and hit.kind == "minor"
    user = UserModel()
    out = red_flags.raise_flag(user, "minor", TODAY)
    assert out.reply == red_flags.AGE_QUESTION
    assert out.chips == (red_flags.CONFIRM_ADULT, red_flags.CONFIRM_MINOR)
    assert not red_flags.is_minor(user)
    assert red_flags.plan_pause(user) == red_flags.AGE_QUESTION


def test_a_bare_number_is_no_age_once_the_profile_holds_an_adult_age():
    assert red_flags.screen("I'm 9.", known_adult=True) is None
    assert red_flags.screen("I'm 15 years old", known_adult=True) is not None


@pytest.mark.parametrize("said", [red_flags.CONFIRM_ADULT, "no", "No I'm 34 years old", "I'm 41"])
def test_an_adult_answers_the_age_question(said):
    user = _held(red_flags.AGE_CHECK)
    out = red_flags.answer(user, said, TODAY)
    assert out is not None and out.reply == red_flags.ADULT_REPLY and not user.safety_flags


@pytest.mark.parametrize("said", [red_flags.CONFIRM_MINOR, "yes", "I'm 15"])
def test_under_18_is_only_set_by_their_own_answer(said):
    user = _held(red_flags.AGE_CHECK)
    out = red_flags.answer(user, said, TODAY)
    assert out is not None and out.reply == red_flags.MINOR_REPLY
    assert set(user.safety_flags) == {"minor"} and not red_flags.chips(user, TODAY)


def test_anything_else_gets_the_age_question_again():
    user = _held(red_flags.AGE_CHECK)
    out = red_flags.answer(user, "make my plan harder", TODAY)
    assert out is not None and out.reply == red_flags.AGE_QUESTION
    assert red_flags.AGE_CHECK in user.safety_flags


# ------------------------------------------------------------------ M3: everywhere
def test_a_hold_stops_every_plan_change_and_the_watch(scenario):
    s = scenario("steady_intermediate")
    s.declare_intake()
    plan = s.build_plan()
    plan_id = plan["id"]
    session = s.sessions(plan)[0]
    s.client.post("/chat", json={"message": "I fainted after my last set"})

    def held(r) -> bool:
        return r.status_code == 423 and r.json()["detail"]["reason"] == "health_hold"

    assert held(s.client.post(f"/plans/{plan_id}/slide", json={"from_week": 1, "days": 7}))
    assert held(s.client.post(f"/plans/{plan_id}/events", json={
        "activity": "ski", "date": (date.today() + timedelta(days=3)).isoformat()}))
    assert held(s.client.post(
        f"/plans/{plan_id}/sessions/{session['id']}/reschedule",
        json={"date": (date.today() + timedelta(days=9)).isoformat()}))
    assert held(s.client.post("/weights", json={"lifts": []}))
    out = s.coach_tool("sync_to_garmin", {"dry_run": False}, athlete_words="send it to my watch")
    assert not out["ok"] and out["paused"], out
    # Reading stays open, and so does saying what happened.
    assert s.client.get(f"/plans/{plan_id}").status_code == 200

    s.client.post("/chat", json={"message": red_flags.CONFIRM_CLEARED})
    r = s.client.post(f"/plans/{plan_id}/slide", json={"from_week": 1, "days": 7})
    assert r.status_code != 423, r.text


@pytest.fixture
def issuer() -> Iterator[Issuer]:
    iss = Issuer()
    yield iss
    iss.close()


@pytest.fixture
def app(issuer) -> Iterator[TestClient]:
    yield from signed_in_client(issuer, admin_token=issuer.admin_token)


def _member(client, issuer, sub: str) -> dict[str, str]:
    h = {"Authorization": f"Bearer {issuer.token(sub)}"}
    version = client.get("/me/consent", headers=h).json()["version"]
    client.post("/me/consent", json={"version": version, "adult": True}, headers=h)
    return h


def _adults_only(r) -> bool:
    return r.status_code == 403 and r.json()["detail"]["reason"] == "adults_only"


def test_under_18_changes_nothing_anywhere_and_deleting_does_not_lift_it(app, issuer):
    from app.container import get_container

    repo = get_container().repo
    mia = _member(app, issuer, "mia")
    assert app.post("/chat", json={"message": "I'm 15 years old"}, headers=mia).json()[
        "reply"] == red_flags.AGE_QUESTION
    assert app.post("/chat", json={"message": red_flags.CONFIRM_MINOR}, headers=mia).json()[
        "reply"] == red_flags.MINOR_REPLY

    # Every changing route refuses; chat answers with the fixed words; their data stays
    # theirs to read, download and delete.
    for path, body in (("/weights", {"lifts": []}), ("/profile/traits", {"key": "goals", "value": "x"})):
        assert _adults_only(app.post(path, json=body, headers=mia)), path
    assert app.post("/chat", json={"message": "hello"}, headers=mia).json()["reply"] \
        == red_flags.MINOR_REPLY
    assert app.get("/plans", headers=mia).status_code == 200
    assert app.get("/me/export", headers=mia).status_code == 200

    # An admin sees the hold in Admin.
    owner = {"Authorization": f"Bearer {issuer.token(OWNER_SUB)}"}
    (row,) = [m for m in app.get("/admin/members", headers=owner).json() if m["role"] == "member"]
    assert row["safety_flags"] == ["minor"]

    # Delete, come back with the same email under a new sign-in, tick "adult": still held.
    assert app.delete("/me", headers=mia).status_code == 200
    again = _member(app, issuer, "mia-2")
    back = next(a for a in repo.list_accounts()
                if a.deleted_at is None and a.subject.endswith("|mia-2"))
    assert back.user_id == row["user_id"]
    assert red_flags.is_minor(repo.get_user_model(back.user_id))
    assert app.post("/chat", json={"message": "hi"}, headers=again).json()["reply"] \
        == red_flags.MINOR_REPLY
    assert _adults_only(app.post("/weights", json={"lifts": []}, headers=again))

    # Only the owner lifts it, and then it is gone for good.
    assert app.delete(f"/admin/members/{back.user_id}/safety-hold", headers=again).status_code == 403
    out = app.delete(f"/admin/members/{back.user_id}/safety-hold", headers=owner).json()
    assert out["safety_flags"] == []
    assert not any(a.adults_only_since for a in repo.list_accounts() if a.deleted_at is None)
    assert not _adults_only(app.post("/weights", json={"lifts": []}, headers=again))


def test_the_same_sign_in_coming_back_is_still_held(app, issuer):
    import time

    from app.container import get_container

    repo = get_container().repo
    noa = _member(app, issuer, "noa")
    app.post("/chat", json={"message": "I'm 16"}, headers=noa)
    app.post("/chat", json={"message": "yes"}, headers=noa)
    (acct,) = repo.list_accounts()
    assert red_flags.is_minor(repo.get_user_model(acct.user_id))
    # No admin token on this deployment would leave the sign-in alive: same subject back.
    acct_user = acct.user_id
    assert app.delete("/me", headers=noa).status_code == 200
    stored = repo.list_accounts()[0]
    assert stored.adults_only_since
    if stored.identity_deleted:
        return  # covered by the new-sign-in test above
    later = int(time.time()) + 2
    noa = {"Authorization": f"Bearer {issuer.token('noa', iat_in=2, auth_time=later)}"}
    app.get("/me/consent", headers=noa)
    assert red_flags.is_minor(repo.get_user_model(acct_user))


# ------------------------------------------------------------------ L9
def test_an_age_under_18_cant_be_declared_on_the_profile(scenario):
    s = scenario("steady_intermediate")
    assert s.client.post("/profile/traits", json={"key": "age", "value": 15}).status_code == 422
    assert s.client.post("/profile/traits", json={"key": "age", "value": "abc"}).status_code == 422
    assert s.client.post("/profile/traits", json={"key": "age", "value": 34}).status_code == 200
