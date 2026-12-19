"""A trip said in chat becomes the right days, said again it updates the same trip, and
equipment the athlete didn't name is asked for, never assumed. The reply never says two
opposite things (a change saved and "nothing changed")."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import clock
from app.coach import ad_hoc, events
from app.coach.orchestrator import _HOLD_CHIPS, _event_reply
from app.coach.tools import ToolContext, execute_tool
from app.models import SINGLE_USER_ID
from tests.test_planned_events import _api_plan, catalog, client  # noqa: F401  (fixtures)

SAT = date(2026, 12, 19)


@pytest.mark.parametrize(("said", "end"), [
    ("the week after that", date(2026, 12, 27)),
    ("until 27/12", date(2026, 12, 27)),
    ("27 Dec", date(2026, 12, 27)),
    ("December 27th", date(2026, 12, 27)),
    ("27 décembre", date(2026, 12, 27)),
    ("la semaine d'après", date(2026, 12, 27)),
    ("for a week", date(2026, 12, 25)),
    ("the next couple weeks", date(2027, 1, 1)),
    ("10 days", date(2026, 12, 28)),
    ("sunday", date(2026, 12, 20)),
])
def test_the_end_of_a_stretch_reads_as_people_say_it(said, end):
    assert events._end_day(said, SAT) == end


def test_a_calendar_date_is_the_next_one_from_today():
    today = date(2026, 12, 13)
    assert ad_hoc.resolve_day("19/12", today) == SAT
    assert ad_hoc.resolve_day("3/1", today) == date(2027, 1, 3)  # day first, next year
    assert ad_hoc.resolve_day("sat 19 dec", today) == SAT


def _ctx(c, plan, words: str) -> ToolContext:
    return ToolContext(repo=c.repo, catalog=c.catalog, memory=None, user_id=SINGLE_USER_ID,
                       conversation_id="main", plan_provider=lambda: c.repo.get_plan(plan.id),
                       athlete_words=words, message=words)


def _trip_days(plan):
    """A Saturday with workouts the week after it."""
    open_days = sorted(s.date for s in plan.all_sessions() if s.date > clock.today())
    start = open_days[0]
    while start.weekday() != 5:
        start += timedelta(days=1)
    return start


def test_a_trip_said_again_updates_it_and_limited_equipment_is_asked_for(client):  # noqa: F811
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    sat = _trip_days(plan)
    words = "I'm flying on Saturday morning and will have very limited equipment"
    first = execute_tool("plan_event", {"activity": "travel", "date": sat.isoformat(),
                                        "end_day": "sunday", "away_equipment": "nothing"},
                         _ctx(c, plan, words))
    assert first["ok"], first
    # "Very limited" names no equipment: asked, with body-weight workouts meanwhile.
    assert first["kit_unknown"] is True
    _HOLD_CHIPS.set(())
    reply = _event_reply(first, "One thing I need: how long are you away?")
    assert reply.rstrip().endswith("What will you have there?")
    assert "how long" not in reply
    assert "No equipment" in _HOLD_CHIPS.get() and "Dumbbells" in _HOLD_CHIPS.get()

    # The best way is saved with that reply (as the chat does).
    from app.coach import plan_service
    from app.models import PlanDiff
    saved = plan_service.apply_diff_versioned(
        c.repo, c.catalog, plan.id, PlanDiff.model_validate({"ops": first["ops"]}),
        expected_version=first["expected_version"])
    assert saved.applied

    end = sat + timedelta(days=8)
    again = execute_tool("plan_event", {"activity": "away", "date": sat.isoformat(),
                                        "end_day": end.strftime("%d/%m"),
                                        "away_equipment": "dumbbells"},
                         _ctx(c, plan, f"{words} Until {end.strftime('%d/%m')}. Dumbbells"))
    assert again["ok"], again
    assert again["updated"] is True and again["kit_unknown"] is False
    saved = c.repo.get_plan(plan.id)
    trips = [e for e in saved.events if e.equipment is not None]
    assert len(trips) == 1, trips  # one trip, not two
    assert (trips[0].date, trips[0].end_date) == (sat, end)
    assert trips[0].activity == "travel"  # the first, more telling name stays
    assert trips[0].equipment == ["dumbbell"]
    inside = [s for s in saved.all_sessions() if sat <= s.date <= end]
    # The card's one way changes every workout of the whole trip (saved with the reply).
    changed = {op["session_id"] for op in again["ops"]}
    assert inside and changed == {s.id for s in inside}
    assert {c["session_id"] for c in again["options"][0]["changes"]} == changed
    reply = _event_reply(again, "I couldn't work the away dates into the plan this time, so "
                                "nothing has changed. Have a good trip!")
    assert reply.startswith("Updated: **")
    assert "couldn't" not in reply and "nothing has changed" not in reply
    assert "Have a good trip!" not in reply  # only the result speaks


def test_equipment_they_named_is_used_without_asking(client):  # noqa: F811
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    sat = _trip_days(plan)
    out = execute_tool("plan_event", {"activity": "family", "date": sat.isoformat(),
                                      "end_day": "the week after", "away_equipment": "nothing"},
                       _ctx(c, plan, "At my parents' from Saturday for the week after, no equipment"))
    assert out["ok"] and out["kit_unknown"] is False
    trip = next(e for e in c.repo.get_plan(plan.id).events if e.equipment is not None)
    assert trip.end_date == ad_hoc.monday(sat) + timedelta(days=13)


@pytest.mark.parametrize("kit", ["nothing", "dumbbells", "bands", "hotel_gym", "kettlebell"])
@pytest.mark.parametrize("days", [2, 3, 4])
def test_an_away_stand_in_is_real_training_never_a_stretch(kit, days):
    # A lift swapped for the away equipment becomes another lift for the same muscles
    # (a pull-up never becomes a stretch), over every workout of a whole plan.
    from app.coach import away, novelty, planner, safety
    from app.data.exercise_db import get_catalog
    from app.models import PlanningInputs, UserModel

    catalog = get_catalog()  # noqa: F811
    user = UserModel(days_per_week=days, goals=["hypertrophy"],
                     equipment=["barbell", "dumbbell", "cable", "machine", "body only"])
    plan = planner.generate_plan(user, catalog, weeks=4, start=date(2026, 11, 30))
    history = novelty.history_for([], user, catalog)
    from app.coach import adaptation
    from app.models.diff import DiffOp, DiffOpType, PlanDiff
    for s in plan.all_sessions():
        new = away.adapt_session(s, catalog, away.equipment_for(kit), user, PlanningInputs(),
                                 history, rationale="away")
        if new:
            # Alpeak's own change follows its own rules: the plan checks take it.
            after = adaptation.apply_diff(plan, PlanDiff(ops=[DiffOp(
                op=DiffOpType.set_exercises, session_id=s.id, new_prescriptions=new)]), catalog)
            assert not safety.pattern_gaps(plan, after, catalog), [p.exercise_id for p in new]
        for p in new or []:
            if p.exercise_id in {q.exercise_id for q in s.prescriptions}:
                continue
            ex = catalog.get(p.exercise_id)
            olds = [catalog.get(o) for o in p.stands_for]
            assert ex is not None and ex.category not in away._NOT_A_STAND_IN, ex
            assert all(o is None or o.category not in away._LOADED
                       or ex.category in away._LOADED for o in olds), (ex.name, olds)


THIB = ("I'm flying on Saturday morning and will have very limited equipment for the week "
        "after that, can you adjust the next couple weeks?")


@pytest.mark.parametrize(("said", "end"), [
    (THIB, date(2026, 12, 27)),  # the week after wins over the couple of weeks to adjust
    ("Until 27/12", date(2026, 12, 27)),
    ("back on the 27th of December", date(2026, 12, 27)),
    ("je pars samedi, jusqu'au 27 décembre", date(2026, 12, 27)),
    ("away for two weeks", date(2027, 1, 1)),
    ("flying out saturday", None),  # a weekday alone is the start, not the end
    # Live run 2026-12-13: "next week" is that one week, not two.
    ("I'm stuck at home all next week with no equipment", date(2026, 12, 20)),  # its Sunday
    ("Work trip Monday to Thursday next week", None),  # the end is named: model's stands
    ("for the next 3 days", date(2026, 12, 21)),
    ("I'm away this weekend, can't train.", date(2026, 12, 20)),
    ("je suis pas là ce week-end", date(2026, 12, 20)),
])
def test_the_athletes_own_message_says_how_long(said, end):
    assert events.stretch_end_in(said, SAT) == end


@pytest.mark.parametrize(("words", "trains"), [
    (THIB, True),
    ("away next week, I'll only have a pair of dumbbells", True),
    ("je n'aurai que le poids du corps", True),
    ("I'm away and can't train at all, no gym there", False),
    ("off to a wedding on Saturday", False),
    ("je ne pourrai pas m'entraîner, pas de salle de sport", False),
    # Asking to keep the workouts going is training there, equipment still to ask.
    ("I'm travelling from Saturday for a week, can you adapt my workouts?", True),
    ("je pars samedi, tu peux adapter mes séances ?", True),
    ("I can't work out on Saturday though, I'm flying.", False),
])
def test_talk_of_equipment_means_training_there(words, trains):
    from app.coach import away
    assert away.trains_there(words) is trains


def test_a_trip_read_as_days_off_is_away_when_they_talk_equipment(client):  # noqa: F811
    # The model read Thib's message as "can't train" ending Sunday: his own words say
    # he'll train with little equipment until the end of the week after.
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    sat = _trip_days(plan)
    out = execute_tool("plan_event", {"activity": "travel", "date": sat.isoformat(),
                                      "end_day": "sunday", "unavailable": True},
                       _ctx(c, plan, THIB))
    assert out["ok"], out
    assert out["kit_unknown"] is True
    trips = c.repo.get_plan(plan.id).events
    assert len(trips) == 1 and not trips[0].unavailable
    assert trips[0].equipment is not None
    assert trips[0].end_date == ad_hoc.monday(sat) + timedelta(days=13)
    # The trip's card is about the trip: every workout in it, nothing else.
    inside = {s.id for s in c.repo.get_plan(plan.id).all_sessions()
              if sat <= s.date <= trips[0].end_date}
    assert {op["session_id"] for op in out["ops"]} <= inside


def test_the_same_trip_saved_as_days_off_is_updated_not_doubled(client):  # noqa: F811
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    sat = _trip_days(plan)
    first = execute_tool("plan_event", {"activity": "travel", "date": sat.isoformat(),
                                        "end_day": "sunday", "unavailable": True},
                         _ctx(c, plan, "flying on Saturday"))
    assert first["ok"]
    again = execute_tool("plan_event", {"activity": "travel", "date": sat.isoformat(),
                                        "end_day": "the week after",
                                        "away_equipment": "dumbbells"},
                         _ctx(c, plan, "for the week after, I'll have dumbbells"))
    assert again["ok"] and again["updated"] is True
    saved = c.repo.get_plan(plan.id).events
    assert len(saved) == 1 and saved[0].equipment == ["dumbbell"], saved


def test_the_reply_never_promises_more_than_the_card():
    out = {"shown": "Travel, Sat 19 Dec to Sun 27 Dec", "options": [
        {"label": "Workouts with body weight", "recommended": True, "kind": "ease"}],
        "kit_unknown": True}
    reply = _event_reply(out, "Two things I've taken from what you told me: with only "
                              "bodyweight available out there, the next two weeks get "
                              "rearranged around the trip. Have a good flight!")
    assert "rearranged" not in reply and "Two things" not in reply
    assert reply.rstrip().endswith("What will you have there?")


def test_a_common_sport_reads_in_the_apps_language():
    from app import i18n
    climb = events.make_event(activity="escalade", day="wednesday", intensity="moderate",
                              today=date(2026, 12, 13))
    with i18n.use("en"):
        assert events.in_sentence(climb) == "climbing"
        assert events.shown(climb).startswith("Climbing,")
    with i18n.use("fr"):
        assert "escalade" in events.in_sentence(climb)


def test_a_day_off_inside_a_trip_takes_only_that_day(client):  # noqa: F811
    # "I can't work out on the 19th" inside a trip: the 19th is off, the trip's other days
    # keep their away workouts (it used to turn the whole trip into days off).
    from app.container import get_container
    from app.models import SessionStatus

    c = get_container()
    plan = _api_plan(4)
    sat = _trip_days(plan)
    end = sat + timedelta(days=8)
    first = execute_tool("plan_event", {"activity": "travel", "date": sat.isoformat(),
                                        "end_day": end.isoformat(), "away_equipment": "dumbbells"},
                         _ctx(c, plan, "away from saturday until the 27th with dumbbells"))
    assert first["ok"]
    from app.coach import plan_service
    from app.models import PlanDiff
    plan_service.apply_diff_versioned(c.repo, c.catalog, plan.id,
                                      PlanDiff.model_validate({"ops": first["ops"]}),
                                      expected_version=first["expected_version"])
    day = next(s.date for s in c.repo.get_plan(plan.id).all_sessions() if sat <= s.date <= end)
    off = execute_tool("plan_event", {"activity": "travel", "date": day.isoformat(),
                                      "unavailable": True},
                       _ctx(c, plan, f"I can't workout on the {day.day}th"))
    assert off["ok"], off
    # The best way is saved with the reply (as the chat does): the whole trip, refitted.
    applied = plan_service.apply_diff_versioned(
        c.repo, c.catalog, plan.id, PlanDiff.model_validate({"ops": off["ops"]}),
        expected_version=off["expected_version"])
    assert applied.applied, applied.rejected_reason
    saved = c.repo.get_plan(plan.id)
    offs = [e for e in saved.events if e.unavailable]
    trips = [e for e in saved.events if e.equipment is not None]
    assert [(e.date, e.end_date) for e in offs] == [(day, None)]
    assert all(not e.covers(day) for e in trips) and trips
    assert min(e.date for e in trips + offs) == sat
    assert max(e.end_date or e.date for e in trips + offs) == end
    # The other days of the trip still have their dumbbell workouts.
    for s in saved.all_sessions():
        if sat <= s.date <= end and s.date != day and s.status == SessionStatus.planned:
            assert all(c.catalog.get(p.exercise_id).equipment in ("dumbbell", "body only", None)
                       for p in s.prescriptions if c.catalog.get(p.exercise_id)), s.date
    # The day off always has a working answer, and the reply speaks plainly.
    assert off["options"], off
    reply = _event_reply(off, "")
    assert "rule" not in reply.lower() and "couldn't" not in reply
    assert "The rest stays as it was" in reply


def test_the_length_said_wins_even_when_shorter_than_the_models():
    flu = events.make_event(activity="flu", day="today", end_day="wednesday", unavailable=True,
                            said="I won't be able to train for the next 3 days",
                            today=date(2026, 12, 13))
    assert (flu.date, flu.end_date) == (date(2026, 12, 13), date(2026, 12, 15))


def test_days_told_about_go_to_plan_event_not_an_edit(client):  # noqa: F811
    # Live run 2026-12-13: « Je ne peux pas m'entraîner jeudi » came back as an edit that
    # moved Wednesday's workout onto Thursday.
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    s = next(x for x in plan.all_sessions() if x.status.value == "planned")
    op = {"op": "move_session", "session_id": s.id, "new_date": s.date.isoformat()}
    out = execute_tool("propose_plan_change", {"ops": [op], "rationale": "x"},
                       _ctx(c, plan, "Je ne peux pas m'entraîner jeudi."))
    assert out["ok"] is False and "plan_event" in out["detail"]
    # Their own named edit still goes through to the plan checks.
    out = execute_tool("propose_plan_change", {"ops": [op], "rationale": "x"},
                       _ctx(c, plan, "I can't train Thursday, move it to Friday"))
    assert "plan_event" not in str(out.get("detail", ""))


def test_no_unasked_edit_on_top_of_the_days_fitted_this_turn(client):  # noqa: F811
    # Live run 2026-12-13: a hotel-gym trip came back as two workout moves nobody asked for.
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    sat = _trip_days(plan)
    ctx = _ctx(c, plan, "Work trip from Saturday to Monday, the hotel has a gym.")
    assert execute_tool("plan_event", {"activity": "work trip", "date": sat.isoformat(),
                                       "end_day": "monday", "away_equipment": "hotel gym"},
                        ctx)["ok"]
    s = next(x for x in c.repo.get_plan(plan.id).all_sessions() if x.status.value == "planned")
    out = execute_tool("propose_plan_change", {"ops": [
        {"op": "move_session", "session_id": s.id, "new_date": s.date.isoformat()}],
        "rationale": "x"}, ctx)
    assert out["ok"] is False and "already fitted" in out["detail"]


def test_the_equipment_answer_is_for_the_whole_trip(client):  # noqa: F811
    # Live run 2026-12-13: after "What will you have there?", "a pair of light dumbbells"
    # came with an end on the Sunday and split the trip in two.
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    sat = _trip_days(plan)
    first = execute_tool("plan_event", {"activity": "travel", "date": sat.isoformat(),
                                        "end_day": "the week after"}, _ctx(c, plan, THIB))
    assert first["ok"] and first["kit_unknown"]
    end = c.repo.get_plan(plan.id).events[0].end_date
    again = execute_tool("plan_event", {"activity": "travel", "date": sat.isoformat(),
                                        "end_day": "sunday", "away_equipment": "dumbbells"},
                         _ctx(c, plan, "i'll have a pair of light dumbbells"))
    assert again["ok"], again
    saved = c.repo.get_plan(plan.id).events
    assert [(e.date, e.end_date, e.equipment) for e in saved] == [(sat, end, ["dumbbell"])]


@pytest.mark.parametrize("given_end", ["", "copied"])
def test_a_day_off_on_the_first_day_of_a_trip_is_that_day_only(client, given_end):  # noqa: F811
    # Live run, 2026-12-13: "I can't work out on Saturday though, I'm flying" after a trip
    # from Saturday turned the whole week into days off (the trip's end was carried over).
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    sat = _trip_days(plan)
    end = sat + timedelta(days=6)
    first = execute_tool("plan_event", {"activity": "travel", "date": sat.isoformat(),
                                        "end_day": end.isoformat(), "away_equipment": "dumbbells"},
                         _ctx(c, plan, "I'm away from Saturday for a week, I'll only have a "
                                       "pair of dumbbells."))
    assert first["ok"]
    args = {"activity": "flight", "date": sat.isoformat(), "unavailable": True}
    if given_end:
        args["end_day"] = end.isoformat()
    off = execute_tool("plan_event", args,
                       _ctx(c, plan, "I can't work out on Saturday though, I'm flying."))
    assert off["ok"], off
    saved = c.repo.get_plan(plan.id).events
    assert [(e.date, e.end_date) for e in saved if e.unavailable] == [(sat, None)]
    trips = [e for e in saved if e.equipment is not None]
    assert [(e.date, e.end_date) for e in trips] == [(sat + timedelta(days=1), end)]


def test_a_day_off_always_gets_a_working_answer(catalog):  # noqa: F811
    # Even when no way of moving the week passes the plan checks, the workouts on days
    # they can't train are dropped: never a dead end, never rule talk.
    from app.coach import rescheduler
    from app.models import Plan
    from tests.test_planned_events import _plan
    plan: Plan = _plan(catalog, 4)
    s = next(x for x in plan.all_sessions())
    ev = events.make_event(activity="sick", iso=s.date.isoformat(), unavailable=True,
                           end_day=(s.date + timedelta(days=6)).isoformat(),
                           today=s.date - timedelta(days=1))
    out = rescheduler.Reschedule(event=ev)
    r = rescheduler._always(out, plan, ev, catalog, s.date - timedelta(days=1))
    assert r.options and r.options[0].kind == "skip" and r.options[0].ops
    assert "rule" not in (r.note or "").lower()


# ------------------------------------------------------------------ one pass over the days

def _say(c, plan, args, words):
    out = execute_tool("plan_event", args, _ctx(c, plan, words))
    assert out["ok"], out
    from app.coach import plan_service
    from app.models import PlanDiff
    if out["ops"]:
        r = plan_service.apply_diff_versioned(c.repo, c.catalog, plan.id,
                                              PlanDiff.model_validate({"ops": out["ops"]}),
                                              expected_version=out["expected_version"],
                                              accepted=out.get("accepted", []))
        assert r.applied, r.rejected_reason
    return out


def test_a_short_week_fits_every_workout_in_the_time(client):  # noqa: F811
    from app.coach import days
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    mon = _trip_days(plan) + timedelta(days=2)
    out = _say(c, plan, {"activity": "busy week", "date": mon.isoformat(),
                         "end_day": "sunday", "max_minutes": 30},
               "Busy week from Monday, only 30 minutes a day")
    saved = c.repo.get_plan(plan.id)
    rec = next(e for e in saved.events if e.max_minutes)
    assert days.kind(rec) == days.SHORT
    inside = [s for s in saved.all_sessions() if rec.covers(s.date)]
    assert inside and all(s.estimated_minutes <= 32 for s in inside), [
        s.estimated_minutes for s in inside]
    assert "30 min" in _event_reply(out, "")
    # Taking it off puts the usual workouts back.
    from app.coach import event_service
    event_service.remove(c.repo, plan.id, rec.id, catalog=c.catalog)
    back = c.repo.get_plan(plan.id)
    assert any(s.estimated_minutes > 32 for s in back.all_sessions() if rec.covers(s.date))


def test_a_workout_moved_onto_a_trip_day_gets_the_trip_version(client):  # noqa: F811
    # One pass: a day off inside a trip moves or drops its workout; a workout moved onto
    # another trip day uses what they'll have there, never the gym version.
    from app.container import get_container
    from app.data.exercise_db import fits
    from app.models import SessionStatus

    c = get_container()
    plan = _api_plan(4)
    sat = _trip_days(plan)
    end = sat + timedelta(days=8)
    _say(c, plan, {"activity": "travel", "date": sat.isoformat(), "end_day": end.isoformat(),
                   "away_equipment": "dumbbells"}, "away until the 27th, only dumbbells")
    for d in [s.date for s in c.repo.get_plan(plan.id).all_sessions() if sat <= s.date <= end]:
        _say(c, plan, {"activity": "travel", "date": d.isoformat(), "unavailable": True},
             f"I can't work out on the {d.day}th")
        break
    saved = c.repo.get_plan(plan.id)
    trips = [e for e in saved.events if e.equipment is not None]
    for s in saved.all_sessions():
        if s.status != SessionStatus.planned:
            continue
        assert not any(e.unavailable and e.covers(s.date) for e in saved.events), s.date
        kit = next((e.equipment for e in trips if e.covers(s.date)), None)
        if kit is not None:
            assert all(fits(c.catalog.get(p.exercise_id), kit) for p in s.prescriptions
                       if c.catalog.get(p.exercise_id)), (s.date, [p.exercise_id for p in s.prescriptions])
