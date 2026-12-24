"""The daily mobility routine (rule mobility.daily_routine.v1, switch `mobility_routine`):
what it puts together for many different people, how practice goes up a step, and what the
app and the coach can do with it. Fixed dates, no AI."""

from __future__ import annotations

import random
from datetime import date, timedelta

import pytest

from app import features
from app.coach import daily_routine as dr
from app.coach import planner, routine_service, tools
from app.coach.routine_moves import (
    AREAS,
    BONES_LADDERS,
    MOVES,
    PICKS,
    PRACTISE,
    SOOTHE,
    STAND_INS,
    WARM_UPS,
)
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import ExperienceLevel, IntensityType, SessionStatus, UserModel
from app.models.routine import Ease, Effort, Feel, Limit, Routine, RoutinePick
from tests.test_tenancy import AS_BOB, two_user_client

MONDAY = date(2027, 1, 4)
CATALOG = get_catalog()


def _routine(*picks, start=Ease.bit, **kw) -> Routine:
    return Routine(user_id="u", started=MONDAY, picks=[
        RoutinePick(id=p, since=MONDAY, start=start) for p in picks], **kw)


def _user(**kw) -> UserModel:
    return UserModel(user_id="u", **{"age": 45, "equipment": ["bands"], **kw})


def _do(r: Routine, who: dr.Person, n: int, *, feel=Feel.good, area=None,
        effort: Effort | None = Effort.ok) -> dr.Today:
    """Day `n`'s routine, done."""
    day = MONDAY + timedelta(days=n)
    built = dr.build(r, who, day, CATALOG, feel=feel, area=area)
    d = r.day(day)
    d.feel, d.area, d.effort, d.finished = feel, area, effort, True
    d.done = [i.move.id for i in built.items]
    d.practised = [i.pick for i in built.items if i.pick]
    return built


def _people(n: int):
    rng = random.Random(7)
    for _ in range(n):
        limits = [x for x in Limit if rng.random() < 0.15]
        open_to = [p.id for p in PICKS.values()
                   if dr.possible(p, dr.Person(limits=frozenset(limits)))]
        r = _routine(*rng.sample(open_to, rng.choice([1, 2, 3])), start=rng.choice(list(Ease)),
                     minutes=rng.choice([5, 8, 8, 10]), limits=limits,
                     sore=rng.sample(list(AREAS), rng.choice([0, 1, 1, 2])))
        u = _user(age=rng.choice([25, 45, 63, 76]), experience_level=rng.choice(list(ExperienceLevel)),
                  equipment=rng.choice([[], ["bands"], ["bands", "dumbbell"]]))
        yield rng, r, dr.person(r, u), u


# ------------------------------------------------------------------ the data


def test_every_exercise_is_in_the_catalog_and_every_reference_is_known():
    for i, m in MOVES.items():
        ex = CATALOG.get(i)
        assert ex is not None, i
        assert bool(m.reps) != bool(m.hold), f"{i}: reps or seconds"
        assert m.moves <= {*AREAS, "balance"} and m.hard <= set(AREAS), i
        assert set(m.gentle) <= m.moves | {"shoulder", "neck", "low_back"}, i
        assert not set(m.gentle) & m.hard, f"{i} is hard on what it is gentle for"
        assert m.sides == ex.unilateral or i in (
            "tandem_stance", "sit_tall", "bed_roll", "sock_on"), i
    named = {i for p in PICKS.values() for i in (*p.ladder, *p.loosen, *p.strengthen)}
    named |= {i for ids in (*SOOTHE.values(), *BONES_LADDERS.values()) for i in ids}
    named |= {*STAND_INS, *WARM_UPS, *dr.BALANCE_DRILLS} | {m.harder for m in MOVES.values() if m.harder}
    assert named <= set(MOVES)
    assert {e.id for e in CATALOG.everything() if e.routine_only} <= set(MOVES), "none is left unused"
    assert set(SOOTHE) == set(AREAS)


def test_the_coach_can_name_every_pick_and_area():
    schema = tools.ChangeRoutineArgs.model_json_schema()["properties"]
    assert set(schema["want"]["items"]["enum"]) == set(PICKS)
    areas = next(o for o in schema["sore_most_days"]["anyOf"] if o.get("type") == "array")
    assert set(areas["items"]["enum"]) == set(AREAS)


# ------------------------------------------------------------------ many people, many days


def test_routines_hold_up_for_all_sorts_of_people():
    seen = 0
    for rng, r, who, _ in _people(60):
        for n in range(42):
            if rng.random() < 0.25:
                continue
            feel = rng.choices(list(Feel), (6, 3, 1))[0]
            area = rng.choice(r.sore or list(AREAS)) if feel == Feel.sore else None
            built = _do(r, who, n, feel=feel, area=area, effort=rng.choice(list(Effort)))
            moves, about = [i.move for i in built.items], (r, n, feel, area)
            seen += 1
            assert len({m.id for m in moves}) == len(moves), about
            assert any(i.role == PRACTISE for i in built.items), about
            assert 4 <= len(moves) <= 9, about
            assert abs(built.seconds - r.minutes * 60) <= 100, about
            floor = [m.pos == "floor" for m in moves]
            assert sum(b and not a for a, b in zip([False, *floor], floor, strict=False)) <= 1, about
            if Limit.no_floor in who.limits:
                assert not any(floor) and not any("to_floor" in m.flags for m in moves), about
            if Limit.seated in who.limits:
                assert all(m.pos in ("sit", "any") for m in moves), about
            if Limit.bones in who.limits:
                assert not any("flex" in m.flags for m in moves), about
            if Limit.bendy in who.limits:
                assert not any("endrange" in m.flags for m in moves), about
            if Limit.balance in who.limits and Limit.seated not in who.limits and area not in (
                    "ankle",):
                assert any("balance" in m.moves for m in moves), about
            if area:
                assert not any(area in m.hard for m in moves), about
                if not (Limit.seated in who.limits and area in ("hip", "knee", "ankle")):
                    assert any(area in m.moves for m in moves), about
    assert seen > 1500


def test_the_short_one_is_three_minutes_and_a_workout_day_leaves_the_strength_to_the_workout():
    for _, r, who, _ in _people(60):
        short = dr.build(r, who, MONDAY, CATALOG, short=True)
        assert 90 <= short.seconds <= 240 and any(i.role == PRACTISE for i in short.items)
        day = dr.build(r, who, MONDAY, CATALOG, strength_day=True)
        assert all(i.role != "strong" or "balance" in i.move.moves
                   or i.move.id == "shoulder_blade_squeeze" for i in day.items)


def test_the_same_day_gives_the_same_routine_after_it_is_done():
    r = _routine("shelf", "floor")
    who = dr.person(r, _user())
    for n in range(12):
        built = _do(r, who, n, effort=Effort.easy)
        again = dr.build(r, who, MONDAY + timedelta(days=n), CATALOG, feel=Feel.good)
        assert [(i.move.id, i.reps, i.rounds) for i in again.items] == [
            (i.move.id, i.reps, i.rounds) for i in built.items]


# ------------------------------------------------------------------ going up a step


def _step(r, who, n, pick="shelf"):
    return dr.progress(r, who, MONDAY + timedelta(days=n)).steps[pick]


def test_practice_goes_up_after_a_week_of_it_and_sooner_when_it_is_easy():
    r = _routine("shelf")
    who = dr.person(r, _user())
    for n in range(7):
        _do(r, who, n)
        assert _step(r, who, n) == 0
    assert _step(r, who, 7) == 1

    r = _routine("shelf")
    for n in range(4):
        _do(r, who, n, effort=Effort.easy)
    assert _step(r, who, 4) == 1, "easy twice in a row"


def test_hard_holds_the_step_and_hard_twice_goes_back():
    r = _routine("shelf", start=Ease.fine)
    who = dr.person(r, _user())
    assert _step(r, who, 0) == 1, "someone it's fine for starts a step up"
    _do(r, who, 0, effort=Effort.hard)
    assert _step(r, who, 1) == 1
    _do(r, who, 1, effort=Effort.hard)
    assert _step(r, who, 2) == 0


def test_sorer_the_next_morning_does_not_count_and_wipes_nothing():
    r = _routine("shelf")
    who = dr.person(r, _user())
    for n in range(8):
        if n == 3:
            built = _do(r, who, n, feel=Feel.sore, area="shoulder")
            assert not any("shoulder" in i.move.hard for i in built.items)
        else:
            _do(r, who, n)
    # Day 2 (sorer after it) and day 3 don't count: five others do.
    assert _step(r, who, 7) == 1


def test_someone_sore_most_days_still_gets_further():
    """Sore as usual is "Good" or "Stiff" for them: only more than usual holds them back."""
    r = _routine("shelf", "coat", "floor", sore=["shoulder"])
    who = dr.person(r, _user(age=63))
    for n in range(84):
        _do(r, who, n, feel=Feel.stiff if n % 2 else Feel.good)
    now = dr.progress(r, who, MONDAY + timedelta(days=84))
    assert now.steps["shelf"] >= 3 and now.steps["floor"] == 2


def test_weak_bones_and_poor_balance_go_up_slowly_and_only_when_it_is_easy():
    r = _routine("stairs", limits=[Limit.balance])
    who = dr.person(r, _user(age=76))
    for n in range(20):
        _do(r, who, n)
    assert _step(r, who, 20, "stairs") == 0, "OK is not easy"
    for n in range(20, 24):
        _do(r, who, n, effort=Effort.easy)
    assert _step(r, who, 24, "stairs") == 1
    r = _routine("socks", "pickup", limits=[Limit.bones])
    who = dr.person(r, _user(age=71))
    assert [m.id for m in dr.ladder(PICKS["socks"], who)] == ["sock_stool"]
    assert "pick_floor" not in [m.id for m in dr.ladder(PICKS["pickup"], who)]


def test_a_week_away_is_one_step_back_and_up_again_from_there():
    r = _routine("shelf")
    who = dr.person(r, _user())
    for n in range(8):
        _do(r, who, n)
    assert _step(r, who, 8) == 1
    back = MONDAY + timedelta(days=20)
    assert dr.build(r, who, back, CATALOG).changed == ("away", None)
    assert _step(r, who, 20) == 0
    for n in range(20, 24):
        _do(r, who, n)
        assert _step(r, who, n + 1) == 0, "not just on the first day"
    for n in range(24, 28):
        _do(r, who, n)
    assert _step(r, who, 28) == 1


def test_older_people_and_a_sore_area_go_up_slowly_and_one_thing_at_a_time():
    for kw, sore in (({"age": 63}, []), ({"age": 45}, ["knee", "shoulder"])):
        r = _routine("floor", "shelf", start=Ease.hard, sore=sore)
        who = dr.person(r, _user(**kw))
        was, last_up = {"floor": 0, "shelf": 0}, None
        for n in range(60):
            _do(r, who, n, effort=Effort.easy)
            now = dr.progress(r, who, MONDAY + timedelta(days=n + 1)).steps
            ups = [p for p in now if now[p] > was[p]]
            assert len(ups) <= 1 and not (ups and last_up is not None and n - last_up < 3)
            assert not ups or n >= 6
            was, last_up = now, n if ups else last_up
        assert was["floor"] == 2


def test_easier_works_however_much_it_has_grown():
    r = _routine("look")
    who = dr.person(r, _user())
    for n in range(40):
        _do(r, who, n)
    ex, level = max(dr.progress(r, who, MONDAY + timedelta(days=40)).levels.items(), key=lambda x: x[1])
    assert level == 3
    r.day(MONDAY + timedelta(days=40)).changed = {ex: -1}
    assert dr.progress(r, who, MONDAY + timedelta(days=41)).levels[ex] == 2


def test_nobody_who_could_fall_stands_on_one_leg_and_sitting_picks_get_somewhere():
    for limit in (Limit.balance, Limit.bones):
        assert not dr.suits(MOVES["single_leg_balance"], dr.Person(limits=frozenset({limit})))
    seated = dr.Person(limits=frozenset({Limit.seated}))
    open_to = {p.id for p in PICKS.values() if dr.possible(p, seated)}
    assert open_to == {"look", "coat", "jar", "sit", "chair_reach"}


def test_an_exercise_hidden_stays_hidden_even_when_it_is_also_a_step():
    r = _routine("shelf", start=Ease.fine, hidden=["reach_table"])
    who = dr.person(r, _user())
    for n in range(40):
        built = _do(r, who, n)
        assert not any(i.move.id == "reach_table" and i.role != PRACTISE for i in built.items)


def test_strength_grows_and_then_turns_into_a_harder_exercise():
    r = _routine("floor")
    who = dr.person(r, _user())
    reps, ids = [], set()
    for n in range(28):
        built = _do(r, who, n)
        ids |= {i.move.id for i in built.items}
        reps += [i.reps for i in built.items if i.move.id == "sit_to_stand"]
    assert reps[0] < max(reps) and "supported_squat" in ids


# ------------------------------------------------------------------ the app


@pytest.fixture
def repo():
    r = InMemoryRepository()
    features.set_everyone(r, dr.FEATURE, "on")
    r.save_user_model(_user(goals=["build muscle"], days_per_week=3,
                            equipment=["barbell", "dumbbell", "body only", "bands"]))
    return r


def _set_up(repo, day=MONDAY, picks=None, **kw):
    return routine_service.set_up(repo, repo.get_user_model("u"), day,
                                  picks=picks or {"shelf": Ease.hard},
                                  **{"sore": [], "limits": [], "minutes": 8, **kw})


def _answer(repo, feel, area=None, day=MONDAY):
    return routine_service.answer(repo, CATALOG, repo.get_user_model("u"), day, feel, area,
                                  adapting=True)


def test_a_sore_shoulder_eases_only_what_works_it_and_good_puts_it_back(repo):
    plan = planner.generate_plan(repo.get_user_model("u"), CATALOG, start=MONDAY)
    repo.save_plan(plan)
    _set_up(repo)
    session = next(s for s in plan.all_sessions() if s.date == MONDAY)
    before = {p.id: (p.sets, p.intensity_value) for p in session.prescriptions}
    eased = _answer(repo, Feel.sore, "shoulder").eased
    assert eased is not None and eased.note
    now = {p.id: p for s in eased.plan.all_sessions() if s.id == session.id for p in s.prescriptions}
    touched = {i for i, was in before.items() if (now[i].sets, now[i].intensity_value) != was}
    from app.coach.readiness_ease import uses
    works = {p.id for p in session.prescriptions if uses(CATALOG.get(p.exercise_id), "shoulder")
             and p.intensity_type == IntensityType.rir}
    assert touched and touched == works and len(works) < len(before)
    assert repo.get_readiness("u", MONDAY.isoformat()).soreness == 4

    back = _answer(repo, Feel.good).back
    assert back is not None
    after = {p.id: (p.sets, p.intensity_value) for s in back.all_sessions()
             if s.id == session.id for p in s.prescriptions}
    assert after == before
    eased = _answer(repo, Feel.sore, "shoulder").eased
    assert eased is not None, "sore after all: it eases again"


def test_a_plan_changed_since_keeps_the_easier_workout_and_says_so(repo):
    repo.save_plan(planner.generate_plan(repo.get_user_model("u"), CATALOG, start=MONDAY))
    _set_up(repo)
    assert _answer(repo, Feel.sore, "shoulder").eased
    plan = repo.list_plans("u")[-1].model_copy(deep=True)
    plan.version += 1
    repo.save_plan(plan)
    said = _answer(repo, Feel.sore, "knee")
    assert said.back is None and said.stays
    assert said.eased is not None, "the knee gets its easier workout all the same"


def test_the_answer_keeps_the_rest_of_the_check_in(repo):
    from app.models.readiness import ReadinessEntry

    repo.save_readiness(ReadinessEntry(user_id="u", day=MONDAY, sleep=2, energy=4))
    _set_up(repo)
    _answer(repo, Feel.stiff)
    entry = repo.get_readiness("u", MONDAY.isoformat())
    assert (entry.sleep, entry.energy, entry.soreness) == (2, 4, 3)


def test_done_twice_is_one_day_and_changing_what_it_is_for_keeps_the_days(repo):
    _set_up(repo, picks={"shelf": Ease.hard, "floor": Ease.bit})
    for _ in range(2):
        routine_service.did(repo, "u", MONDAY, done=["reach_table", "nonsense"], minutes=8,
                            finished=True, short=False, effort=Effort.easy, changed={}, hidden=[])
    r = repo.get_routine("u")
    assert len(r.days) == 1 and r.days[0].practised == ["shelf"] and r.days[0].done == ["reach_table"]
    r = _set_up(repo, day=MONDAY + timedelta(days=9), picks={"shelf": Ease.fine, "jar": Ease.hard})
    assert [(p.id, p.since) for p in r.picks] == [
        ("shelf", MONDAY), ("jar", MONDAY + timedelta(days=9))] and r.days


def test_the_look_back_comes_after_four_weeks_of_it_and_once(repo):
    _set_up(repo)
    for n in (1, 4, 9, 15):
        routine_service.did(repo, "u", MONDAY + timedelta(days=n), done=["reach_table"], minutes=3,
                            finished=True, short=True, effort=None, changed={}, hidden=[])
    day = MONDAY + timedelta(days=28)
    assert not dr.check_due(repo.get_routine("u"), day - timedelta(days=1))
    assert dr.check_due(repo.get_routine("u"), day)
    routine_service.look_back(repo, "u", day, {"shelf": Ease.bit, "floor": Ease.hard})
    r = repo.get_routine("u")
    assert not dr.check_due(r, day) and r.checks[-1].answers == {"shelf": Ease.bit}


def test_what_they_told_us_is_ticked_already(repo):
    from app.coach.plan_brief import SEATED_NOTE
    from app.models.user import CoachNote

    user = repo.get_user_model("u")
    user.injuries = ["sore left shoulder", "bad lower back"]
    user.coach_notes = [CoachNote(kind="condition", text=SEATED_NOTE)]
    known = routine_service.known(repo, user)
    assert set(known["sore"]) == {"shoulder", "low_back"} and known["limits"] == ["seated"]


def test_a_pick_their_limits_rule_out_is_left_out(repo):
    r = _set_up(repo, picks={"stairs": Ease.hard, "coat": Ease.hard}, limits=[Limit.seated])
    assert [p.id for p in r.picks] == ["coat"]
    with pytest.raises(routine_service.RoutineError):
        _set_up(repo, picks={"stairs": Ease.hard}, limits=[Limit.seated])


def test_the_coach_sets_it_up_changes_it_and_turns_it_off(repo):
    ctx = tools.ToolContext(repo=repo, catalog=CATALOG, memory=None, user_id="u",
                            conversation_id="c", plan_provider=lambda: None)
    out = tools._tool_change_routine({"want": ["shelf", "coat"], "sore_most_days": ["shoulder"]}, ctx)
    assert out["ok"] and [w["id"] for w in out["daily_routine"]["wants"]] == ["shelf", "coat"]
    out = tools._tool_change_routine({"minutes": 5}, ctx)
    assert out["daily_routine"]["minutes"] == 5 and out["daily_routine"]["sore_most_days"] == ["shoulder"]
    assert tools._tool_change_routine({"stop": True}, ctx)["ok"]
    assert routine_service.current(repo, "u") is None
    features.set_everyone(repo, dr.FEATURE, "off")
    assert not tools._tool_change_routine({"want": ["shelf"]}, ctx)["ok"]
    assert "change_routine" not in str(tools.tool_dicts())
    assert "change_routine" in str(tools.tool_dicts(routine=True))


def test_a_skipped_workout_is_no_strength_day(repo):
    plan = planner.generate_plan(repo.get_user_model("u"), CATALOG, start=MONDAY)
    assert routine_service.strength_today(plan, MONDAY)
    for s in plan.all_sessions():
        s.status = SessionStatus.skipped
    assert not routine_service.strength_today(plan, MONDAY)


@pytest.fixture
def client():
    yield from two_user_client()


def test_the_routes(client):
    client.headers.update(AS_BOB)
    from app import clock
    from app.container import get_container

    day = clock.today().isoformat()
    features.set_everyone(get_container().repo, dr.FEATURE, "off")
    assert client.get("/routine", params={"day": day}).status_code == 404
    features.set_everyone(get_container().repo, dr.FEATURE, "on")
    empty = client.get("/routine", params={"day": day}).json()
    assert empty["on"] is False and len(empty["picks"]) == 15 and empty["today"] is None
    state = client.put("/routine", json={"day": day, "picks": {"shelf": "hard", "floor": "bit"},
                                         "sore": ["shoulder"]}).json()
    assert state["on"] and state["today"]["full"]["items"] and state["today"]["short"]["items"]
    assert client.post("/routine/feel", json={"day": day, "feel": "sore"}).status_code == 422
    state = client.post("/routine/feel", json={"day": day, "feel": "sore", "area": "shoulder"}).json()
    assert state["today"]["full"]["changed"]
    done = [i["exercise_id"] for i in state["today"]["full"]["items"]]
    state = client.post("/routine/done", json={"day": day, "done": done, "minutes": 8,
                                               "finished": True, "effort": "ok"}).json()
    assert state["today"]["finished"] and state["week"] == [day]
    assert client.post("/routine/done", json={"day": "2020-01-01", "done": []}).status_code == 422
    assert client.request("DELETE", "/routine", params={"day": day}).json()["on"] is False
