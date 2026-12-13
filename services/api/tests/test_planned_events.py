"""Planned events and the rescheduler (DESIGN.md §9 planned events).

Pinned contract:
- An event is saved with the day resolved in code, the sport map's muscles, and (for a
  weekly one) a copy every week of the block plus a declared `recurring_events` trait.
- The rescheduler offers at most 3 options, best first, each a diff that passes the
  validator and lands exactly as previewed; a session never stays on a day the athlete
  can't train; a week that already works around the event gets no options.
- The recommended option for a hard climb keeps lifting for the climbing muscles 48 h away.
- Moves in one diff land together (two sessions can trade days).
- The planner builds a new block around a weekly event.
- The API saves the event and returns the card; applying an option moves the sessions;
  deleting a weekly series drops the trait.

Real catalog, planner, validator and repositories; no mocks.
"""

from __future__ import annotations

import os
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.coach import adaptation, athlete_state, events, planner, rescheduler
from app.coach.orchestrator import _event_reply
from app.coach.tools import ToolContext, execute_tool
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import (
    SINGLE_USER_ID,
    DiffOp,
    DiffOpType,
    PlanDiff,
    PlanningInputs,
    SessionStatus,
    UserModel,
)

MONDAY = date(2026, 11, 30)  # the block's first day
TUESDAY, WEDNESDAY, FRIDAY, SUNDAY = (MONDAY + timedelta(days=d) for d in (1, 2, 4, 6))
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _plan(catalog, days: int, inputs: PlanningInputs | None = None):
    user = UserModel(days_per_week=days, goals=["hypertrophy"], equipment=GEAR)
    return planner.generate_plan(user, catalog, weeks=4, start=MONDAY - timedelta(days=5),
                                 inputs=inputs)


def _climb(day: date, **kw):
    return events.make_event(activity="bouldering", iso=day.isoformat(), intensity="hard",
                             minutes=90, today=MONDAY, **kw)


def _week(plan, monday: date):
    return [s for s in plan.all_sessions() if monday <= s.date <= monday + timedelta(days=6)]


def _applied(plan, option, catalog):
    result = adaptation.validate_and_apply(plan, PlanDiff(ops=option.ops), catalog)
    assert result.applied, result.new_issues
    return result.plan


def _loads(session, muscles, catalog) -> int:
    return sum(p.sets for p in session.prescriptions
               if set(catalog.get(p.exercise_id).primary_muscles or []) & set(muscles))


# ------------------------------------------------------------------ events

def test_an_event_reads_the_day_and_the_muscles_from_what_was_said():
    ev = events.make_event(activity="bouldering", day="wednesday", intensity="hard",
                           today=MONDAY)
    assert ev.date == WEDNESDAY
    assert {"lats", "biceps", "forearms"} <= set(ev.muscles)
    assert ev.minutes == events.DEFAULT_MINUTES
    away = events.make_event(activity="travel", day="friday", end_day="sunday",
                             unavailable=True, today=MONDAY)
    assert (away.date, away.end_date, away.muscles) == (FRIDAY, SUNDAY, [])
    # "next week Thursday to Sunday": the end is the Sunday after that Thursday.
    nxt = events.make_event(activity="wedding", day="next thursday", end_day="next sunday",
                            unavailable=True, today=MONDAY)
    assert (nxt.date, nxt.end_date) == (MONDAY + timedelta(days=10), MONDAY + timedelta(days=13))
    legs = events.make_event(activity="trail day", day="saturday", muscles=["legs"],
                             today=MONDAY)
    assert "quadriceps" in legs.muscles
    # Named muscles add to a known sport, never replace it.
    named = events.make_event(activity="bouldering", day="wednesday", today=MONDAY,
                              muscles=["abdominals", "shoulders"])
    assert {"lats", "biceps", "forearms", "shoulders"} <= set(named.muscles)
    with pytest.raises(events.EventError):
        events.make_event(activity="bouldering", iso="2026-11-01", today=MONDAY)


def test_a_weekly_event_is_on_every_week_of_the_block(catalog):
    plan = _plan(catalog, 3)
    copies = events.weekly_copies(plan, _climb(TUESDAY))
    assert [e.date for e in copies] == [TUESDAY + timedelta(weeks=w) for w in range(4)]
    assert len({e.series for e in copies}) == 1


# ------------------------------------------------------------------ rescheduler

def test_a_hard_climb_moves_pulling_work_48h_away(catalog):
    plan = _plan(catalog, 4)  # upper Mon, lower Tue, upper Thu, lower Fri
    ev = _climb(TUESDAY)
    r = rescheduler.options(plan, ev, catalog, today=MONDAY)
    assert 1 <= len(r.options) <= 3
    assert r.options[0].recommended and sum(o.recommended for o in r.options) == 1
    assert [o.score.total for o in r.options] == sorted(
        (o.score.total for o in r.options), reverse=True)
    best = r.options[0]
    assert best.score.volume_kept == 1.0 and best.score.close_sets == 0
    after = _applied(plan, best, catalog)
    for s in _week(after, MONDAY):
        if abs((s.date - TUESDAY).days) <= 1:
            assert _loads(s, ev.muscles, catalog) == 0, (s.date, s.focus)
    # Every option is different and lands as shown.
    assert len({tuple(op.model_dump_json() for op in o.ops) for o in r.options}) == len(r.options)
    for o in r.options:
        moved = {op.session_id: op.new_date for op in o.ops if op.op == DiffOpType.move_session}
        landed = {s.id: s.date for s in _applied(plan, o, catalog).all_sessions()}
        assert all(landed[sid] == day for sid, day in moved.items())


def test_no_session_stays_on_days_the_athlete_cant_train(catalog):
    plan = _plan(catalog, 4)
    away = events.make_event(activity="travel", iso=FRIDAY.isoformat(), end_day="sunday",
                             unavailable=True, today=MONDAY)
    r = rescheduler.options(plan, away, catalog, today=MONDAY)
    assert r.options
    for o in r.options:
        after = _applied(plan, o, catalog)
        assert not [s for s in _week(after, MONDAY)
                    if FRIDAY <= s.date <= SUNDAY and s.status != SessionStatus.skipped]
    assert r.options[0].score.volume_kept == 1.0  # Thursday + Friday fit earlier in the week


def test_a_week_that_already_works_around_it_needs_no_options(catalog):
    plan = _plan(catalog, 3)  # Mon, Wed, Fri
    easy = events.make_event(activity="yoga", iso=TUESDAY.isoformat(), today=MONDAY)
    r = rescheduler.options(plan, easy, catalog, today=MONDAY)
    assert r.fits and not r.options
    assert "nothing" in r.note.lower()


def test_a_sunday_climb_reaches_mondays_session(catalog):
    plan = _plan(catalog, 4)
    r = rescheduler.options(plan, _climb(SUNDAY), catalog, today=MONDAY)
    next_monday = MONDAY + timedelta(weeks=1)
    assert r.options, r.note
    touched = {op.session_id for op in r.options[0].ops}
    assert touched & {s.id for s in _week(plan, next_monday) if s.date == next_monday}


def test_past_and_done_sessions_stay_put(catalog):
    plan = _plan(catalog, 4)
    monday = _week(plan, MONDAY)[0]
    monday.status = SessionStatus.done
    r = rescheduler.options(plan, _climb(TUESDAY), catalog, today=MONDAY)
    for o in r.options:
        assert monday.id not in {op.session_id for op in o.ops}


def test_a_weekly_climb_changes_every_week_the_same_way(catalog):
    plan = _plan(catalog, 4)
    copies = events.weekly_copies(plan, _climb(TUESDAY))
    events.add_events(plan, copies)
    r = rescheduler.options(plan, copies[0], catalog, today=MONDAY)
    best = r.options[0]
    after = _applied(plan, best, catalog)
    for w in range(4):
        monday = MONDAY + timedelta(weeks=w)
        days = sorted(s.date.weekday() for s in _week(after, monday))
        assert days == sorted(s.date.weekday() for s in _week(after, MONDAY))
    assert "every week" in best.label


def test_moves_in_one_diff_land_together(catalog):
    plan = _plan(catalog, 4)
    mon, tue = _week(plan, MONDAY)[:2]
    diff = PlanDiff(ops=[
        DiffOp(op=DiffOpType.move_session, session_id=mon.id, new_date=tue.date),
        DiffOp(op=DiffOpType.move_session, session_id=tue.id, new_date=mon.date),
    ])
    after = adaptation.apply_diff(plan, diff, catalog)
    by_id = {s.id: s.date for s in after.all_sessions()}
    assert (by_id[mon.id], by_id[tue.id]) == (tue.date, mon.date)
    # A move onto a day whose session stays put is refused.
    thu = _week(plan, MONDAY)[2]
    stuck = adaptation.apply_diff(plan, PlanDiff(ops=[
        DiffOp(op=DiffOpType.move_session, session_id=mon.id, new_date=thu.date)]), catalog)
    assert {s.id: s.date for s in stuck.all_sessions()}[mon.id] == mon.date


def test_a_week_whose_sessions_all_move_keeps_its_place(catalog):
    # A weekly event can reshuffle every session of every week; the weeks must still
    # take their sessions back (the week's Monday is read before anything leaves).
    plan = _plan(catalog, 3)
    ops = [DiffOp(op=DiffOpType.move_session, session_id=x.id,
                  new_date=x.date + timedelta(days=1))
           for x in plan.all_sessions() if x.date >= MONDAY]
    after = adaptation.apply_diff(plan, PlanDiff(ops=ops), catalog)
    by_id = {x.id: x.date for x in after.all_sessions()}
    assert all(by_id[op.session_id] == op.new_date for op in ops)
    assert sum(len(w.sessions) for b in after.blocks for w in b.weeks) == \
        len(plan.all_sessions())


# ------------------------------------------------------------------ planner

def test_the_planner_builds_the_block_around_a_weekly_climb(catalog):
    climb = _climb(TUESDAY)
    entry = events.recurring_entry(climb)
    plan = _plan(catalog, 4, PlanningInputs(recurring_events=[entry]))
    for s in _week(plan, MONDAY):
        if abs((s.date - TUESDAY).days) <= 1:
            assert _loads(s, climb.muscles, catalog) == 0, (s.date, s.focus)
    rules = [w.rule for w in plan.blocks[0].why]
    assert "events.recurring.v1" in rules
    away = {"weekday": "saturday", "activity": "family day", "unavailable": True}
    plan = _plan(catalog, 4, PlanningInputs(recurring_events=[away],
                                            training_days=["Monday", "Tuesday", "Thursday",
                                                           "Saturday"]))
    assert all(s.date.weekday() != 5 for s in plan.all_sessions())


# ------------------------------------------------------------------ coach

def test_the_coach_sees_whats_coming_up(catalog):
    repo = InMemoryRepository()
    plan = _plan(catalog, 4)
    events.add_events(plan, [_climb(TUESDAY)])
    state = athlete_state.build(repo, catalog, UserModel(), plan, today=MONDAY)
    block = state.prompt_block()
    assert "Coming up" in block and "bouldering" in block and "2026-12-01" in block


def test_the_event_reply_comes_from_the_tool_result():
    out = {"described": "bouldering Tue 1 Dec (90 min, hard)", "weeks": 1, "options": [
        {"label": "Move Tuesday's lower body to Wednesday", "recommended": True},
        {"label": "Skip Monday's upper body", "recommended": False},
    ]}
    reply = _event_reply(out, "Great plan! See you Thursday. Fuel up well before you climb.")
    assert reply.startswith("Noted: **bouldering Tue 1 Dec")
    # The best way is saved with the reply (no Apply step); the card offers the other.
    assert "I've fitted your week around it: move Tuesday's lower body to Wednesday." in reply
    assert "If another way on the card suits you better, tap it." in reply
    assert "Apply" not in reply
    assert "See you Thursday" not in reply  # the model's dated sentence is dropped
    assert "Fuel up well" in reply


def test_a_sport_named_in_french_loads_the_same_muscles_as_in_english():
    # A planned sport comes in the athlete's own words, in either language the app speaks.
    pairs = [("climbing", "escalade"), ("running", "course à pied"), ("swimming", "natation"),
             ("cycling", "sortie vélo"), ("hiking", "randonnée"), ("rowing", "aviron")]
    for en, fr in pairs:
        a = events.make_event(activity=en, day="wednesday", today=MONDAY)
        b = events.make_event(activity=fr, day="wednesday", today=MONDAY)
        assert a.muscles and a.muscles == b.muscles, (en, fr)


def test_a_sport_nobody_listed_still_loads_the_body_unless_easy():
    # Guessing "loads nothing" would leave the workouts next to it untouched.
    odd = events.make_event(activity="kitesurf", day="wednesday", intensity="hard", today=MONDAY)
    assert {"quadriceps", "lats", "chest"} <= set(odd.muscles)
    easy = events.make_event(activity="kitesurf", day="wednesday", intensity="easy",
                             today=MONDAY)
    assert easy.muscles == []
    for calm in ("yoga", "walk with friends", "balade en forêt", "stretching"):
        assert events.make_event(activity=calm, day="wednesday", today=MONDAY).muscles == []
    # Named muscles are taken as said.
    named = events.make_event(activity="kitesurf", day="wednesday", muscles=["legs"],
                              today=MONDAY)
    assert "chest" not in named.muscles and "quadriceps" in named.muscles


def _days_shifted(plan, by: int):
    for s in plan.all_sessions():
        s.date += timedelta(days=by)
    return plan


@pytest.mark.parametrize("sport", ["climbing", "escalade", "course à pied", "natation",
                                   "kitesurf", "football"])
def test_a_sport_between_two_workouts_never_reads_as_already_fine_when_they_share_muscles(
        catalog, sport):
    # Tue / Thu / Sat with a sport on the Wednesday between: a workout a day either side
    # that trains what the sport loads gets an option, and the card says so; "nothing
    # changes" only when no workout within 48 h shares a muscle with it, and says why.
    plan = _days_shifted(_plan(catalog, 3), 1)
    ev = events.make_event(activity=sport, iso=(WEDNESDAY + timedelta(weeks=1)).isoformat(),
                           minutes=60, intensity="moderate", today=MONDAY)
    week = _week(plan, MONDAY + timedelta(weeks=1))
    near = [s for s in week if abs((s.date - ev.date).days) <= 1]
    shares = any(_loads(s, ev.muscles, catalog) for s in near)
    r = rescheduler.options(plan, ev, catalog, today=MONDAY)
    assert r.fits is not shares, (sport, r.note)
    if r.fits:
        assert "48 h" in r.note
    else:
        best = r.options[0]
        assert best.recommended and best.ops


def test_a_moderate_sport_eases_the_workouts_beside_it_on_the_days_they_are(catalog):
    # A moderate climb between Tuesday and Thursday workouts: lighter pulling on both days
    # beats moving the week onto days the athlete doesn't train.
    plan = _days_shifted(_plan(catalog, 3), 1)
    ev = events.make_event(activity="escalade", iso=(WEDNESDAY + timedelta(weeks=1)).isoformat(),
                           minutes=60, intensity="moderate", today=MONDAY)
    best = rescheduler.options(plan, ev, catalog, today=MONDAY).options[0]
    assert best.kind == "ease"
    assert not [op for op in best.ops if op.op == DiffOpType.move_session]
    days = {s.id: s.date for s in plan.all_sessions()}
    assert {days[op.session_id] for op in best.ops} == {ev.date - timedelta(days=1),
                                                        ev.date + timedelta(days=1)}
    assert best.label == "Lighter pulling work on Tuesday and Thursday"


def test_a_sport_saved_before_its_name_was_known_is_read_again(catalog):
    # An event saved back when the sport map didn't know its name has no muscles; the
    # rescheduler reads it again instead of saying "nothing changes".
    plan = _days_shifted(_plan(catalog, 3), 1)
    ev = events.make_event(activity="escalade", iso=(WEDNESDAY + timedelta(weeks=1)).isoformat(),
                           minutes=60, intensity="moderate", today=MONDAY)
    ev.muscles = []
    plan.events.append(ev)
    r = rescheduler.options(plan, ev, catalog, today=MONDAY)
    assert not r.fits and r.options[0].kind == "ease"


def test_the_event_reply_reads_in_french_with_no_english_left():
    from app import i18n

    ev = events.make_event(activity="escalade", iso="2026-12-16", minutes=60,
                           intensity="moderate", today=MONDAY)
    with i18n.use("fr"):
        reply = _event_reply({"shown": events.shown(ev), "described": events.describe(ev),
                              "weeks": 1, "note": "Rien à changer."},
                             "C’est noté pour mercredi 16 décembre. Bonne séance !")
    assert reply.startswith("C’est noté\u00a0: **Escalade, mer. 16 déc. (60 min, modérée)**")
    for english in ("Wed", "Dec", "moderate", "loads"):
        assert english not in reply
    assert "mercredi" not in reply  # the model's dated sentence is dropped in French too
    assert "Bonne séance" in reply
    with i18n.use("fr"):
        assert events.in_sentence(ev) == "ta séance d’escalade"


# ------------------------------------------------------------------ API

BASE_ENV = {
    "DATABASE_URL": "memory://",
    "APP_TOKEN": "test-token",
    "LLM_PROVIDER": "anthropic",
    "ANTHROPIC_API_KEY": "",
    "GOOGLE_API_KEY": "",
    "MISTRAL_API_KEY": "",
}


@pytest.fixture
def client():
    os.environ.update(BASE_ENV)
    import app.auth as auth_mod
    from app.config import get_settings
    from app.container import get_container

    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None
    from app.main import create_app

    c = TestClient(create_app())
    c.headers["Authorization"] = f"Bearer {os.environ['APP_TOKEN']}"
    yield c
    for k in BASE_ENV:
        os.environ.pop(k, None)
    get_settings.cache_clear()
    get_container.cache_clear()
    auth_mod._auth_provider = None


def _api_plan(days: int = 4):
    from app.coach import plan_service
    from app.container import get_container

    c = get_container()
    user = UserModel(days_per_week=days, goals=["hypertrophy"], equipment=GEAR)
    c.repo.save_user_model(user)
    return plan_service.create_plan(c.repo, c.catalog, user, weeks=4)


def test_api_saves_the_event_and_an_option_applies(client):
    from app.container import get_container

    plan = _api_plan()
    first = plan.start_date()
    assert first is not None
    tuesday = first + timedelta(days=1)
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "bouldering", "date": tuesday.isoformat(), "minutes": 90,
        "intensity": "hard", "every_week": True,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["added"]) == 4
    card = body["preview"]
    assert card["options"] and card["options"][0]["recommended"]
    assert card["ops"] == card["options"][0]["ops"]
    assert card["expected_version"] == body["plan"]["version"]
    pick = card["options"][-1]
    applied = client.post(f"/plans/{plan.id}/adapt/apply", json={
        "ops": pick["ops"], "scope": card["scope"], "expected_version": card["expected_version"],
    })
    assert applied.status_code == 200, applied.text
    listed = client.get(f"/plans/{plan.id}/events").json()
    assert len(listed) == 4 and all(e["activity"] == "bouldering" for e in listed)
    c = get_container()
    trait = next(t for t in c.repo.list_traits(SINGLE_USER_ID) if t.key == events.RECURRING_KEY)
    assert next(iter(trait.value.values()))["weekday"] == "tuesday"
    again = client.get(f"/plans/{plan.id}/events/{listed[1]['id']}/options")
    assert again.status_code == 200
    gone = client.delete(f"/plans/{plan.id}/events/{listed[0]['id']}?series=true")
    assert gone.status_code == 200 and gone.json()["events"] == []
    trait = next(t for t in c.repo.list_traits(SINGLE_USER_ID) if t.key == events.RECURRING_KEY)
    assert trait.value == {}


def test_api_options_save_the_muscles_of_an_old_event(client):
    from app.container import get_container

    plan = _api_plan(3)
    first = plan.start_date()
    assert first is not None
    ev = events.make_event(activity="escalade", iso=(first + timedelta(days=9)).isoformat(),
                           minutes=60, intensity="moderate", today=first)
    ev.muscles = []
    c = get_container()
    stored = c.repo.get_plan(plan.id)
    assert stored is not None
    stored.events.append(ev)
    c.repo.save_plan(stored)
    r = client.get(f"/plans/{plan.id}/events/{ev.id}/options")
    assert r.status_code == 200, r.text
    saved = c.repo.get_plan(plan.id)
    assert saved is not None
    assert next(e for e in saved.events if e.id == ev.id).muscles


def test_api_refuses_a_past_day(client):
    plan = _api_plan()
    r = client.post(f"/plans/{plan.id}/events",
                    json={"activity": "bouldering", "date": "2020-01-01"})
    assert r.status_code == 422


def test_plan_event_tool_saves_and_returns_the_card(client):
    from app.container import get_container

    c = get_container()
    plan = _api_plan()
    ctx = ToolContext(repo=c.repo, catalog=c.catalog, memory=None, user_id=SINGLE_USER_ID,
                      conversation_id="main",
                      plan_provider=lambda: c.repo.get_plan(plan.id))
    first = plan.start_date()
    assert first is not None
    out = execute_tool("plan_event", {"activity": "bouldering", "date": (
        first + timedelta(days=1)).isoformat(), "intensity": "hard"}, ctx)
    assert out["ok"], out
    assert out["described"].startswith("bouldering")
    assert out["options"] and out["ops"] == out["options"][0]["ops"]
    assert len(c.repo.get_plan(plan.id).events) == 1
    gone = execute_tool("cancel_event", {"activity": "bouldering"}, ctx)
    assert gone["ok"] and c.repo.get_plan(plan.id).events == []
    missing = execute_tool("cancel_event", {"activity": "football"}, ctx)
    assert not missing["ok"]
