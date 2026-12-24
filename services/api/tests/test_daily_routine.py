"""The daily routine (rule mobility.daily_routine.v1, switch `mobility_routine`): what it puts
together for many different people and wherever they feel it, how it follows how it felt
after, and what the app and the coach can do with it. Fixed dates, no AI."""

from __future__ import annotations

import random
from datetime import date, timedelta

import pytest

from app import features
from app.coach import daily_routine as dr
from app.coach import planner, routine_service, tools
from app.coach.routine_moves import (
    ALL_OVER,
    AREA_PICKS,
    AREAS,
    BONES_LADDERS,
    HOW_NOW,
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
from app.models.routine import After, Limit, Routine
from tests.test_tenancy import AS_BOB, two_user_client

MONDAY = date(2027, 1, 4)
CATALOG = get_catalog()
LEGS = {"hip", "knee", "ankle"}


def _routine(*areas: str, **kw) -> Routine:
    return Routine(user_id="u", started=MONDAY, areas=list(areas), **kw)


def _user(**kw) -> UserModel:
    return UserModel(user_id="u", **{"age": 45, "equipment": ["bands"], **kw})


def _do(r: Routine, u: UserModel, n: int, *, worse=False, after: After | None = After.looser,
        areas: list[str] | None = None) -> dr.Today:
    """Day `n`'s routine, done."""
    day = MONDAY + timedelta(days=n)
    r.areas = r.areas if areas is None else areas
    who = dr.person(r, u)
    r.picks = dr.with_picks(r, who, day).picks
    built = dr.build(r, who, day, CATALOG, worse=worse)
    d = r.day(day)
    d.areas, d.worse, d.after, d.finished = r.areas, worse, after, True
    d.done = [i.move.id for i in built.items]
    d.practised = [i.pick for i in built.items if i.pick]
    return built


def _people(n: int):
    rng = random.Random(7)
    for _ in range(n):
        r = _routine(*rng.sample(list(AREAS), rng.choice([0, 1, 1, 2, 3])),
                     minutes=rng.choice([3, 5, 5, 8, 10]),
                     limits=[x for x in Limit if rng.random() < (0.7 if x == Limit.no_floor else 0.12)])
        u = _user(age=rng.choice([25, 45, 63, 76]), experience_level=rng.choice(list(ExperienceLevel)),
                  equipment=rng.choice([[], ["bands"], ["bands", "dumbbell"]]))
        yield rng, r, u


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
    assert set(SOOTHE) == set(AREAS) == set(AREA_PICKS) == set(HOW_NOW)
    assert {p for picks in AREA_PICKS.values() for p in picks} == set(PICKS), "none is left unused"
    assert set(ALL_OVER) <= set(AREAS)


def test_the_coach_can_name_every_area():
    where = tools.ChangeRoutineArgs.model_json_schema()["properties"]["where"]
    areas = next(o for o in where["anyOf"] if o.get("type") == "array")
    assert set(areas["items"]["enum"]) == set(AREAS)


# ------------------------------------------------------------------ many people, many days


def test_routines_hold_up_for_all_sorts_of_people():
    seen = 0
    for rng, r, u in _people(60):
        for n in range(42):
            if rng.random() < 0.25:
                continue
            worse = bool(r.areas) and rng.random() < 0.1
            built = _do(r, u, n, worse=worse, after=rng.choice([None, *After]))
            moves, about = [i.move for i in built.items], (r, n, worse)
            who = dr.person(r, u)
            seen += 1
            assert len({m.id for m in moves}) == len(moves), about
            assert any(i.role == PRACTISE for i in built.items), about
            assert len(moves) >= 3 or r.minutes == 3, about
            assert abs(built.seconds - r.minutes * 60) <= 130, about
            floor = [m.pos == "floor" for m in moves]
            assert sum(b and not a for a, b in zip([False, *floor], floor, strict=False)) <= 1, about
            if Limit.no_floor in who.limits:
                assert not any(floor) and not any("to_floor" in m.flags for m in moves), about
            if Limit.seated in who.limits:
                assert all(m.pos in ("sit", "any") for m in moves), about
            if Limit.bones in who.limits or who.older:
                assert not any("flex" in m.flags for m in moves), about
            if Limit.bendy in who.limits:
                assert not any("endrange" in m.flags for m in moves), about
            if worse:
                assert not any(set(r.areas) & m.hard for m in moves), about
            # Where they feel it is what it's for. (Little moves the legs of someone seated.)
            for a in r.areas if len(r.areas) <= (2 if r.minutes == 3 else 3) else []:
                if not r.hidden and not (Limit.seated in who.limits and a in LEGS) and not (
                        {Limit.bendy, Limit.seated, Limit.bones} & who.limits):
                    assert any(a in m.moves for m in moves), (a, *about)
    assert seen > 1500


def test_a_workout_day_leaves_the_strength_to_the_workout():
    for _, r, u in _people(60):
        day = dr.build(r, dr.person(r, u), MONDAY, CATALOG, strength_day=True)
        assert all(i.role != "strong" or "balance" in i.move.moves
                   or i.move.id == "shoulder_blade_squeeze"
                   or any(i.move.id in SOOTHE[a] for a in r.areas or ALL_OVER) for i in day.items)


def test_the_same_day_gives_the_same_routine_after_it_is_done():
    r, u = _routine("shoulder", "hip"), _user()
    for n in range(12):
        built = _do(r, u, n)
        again = dr.build(r, dr.person(r, u), MONDAY + timedelta(days=n), CATALOG)
        assert [(i.move.id, i.reps, i.rounds) for i in again.items] == [
            (i.move.id, i.reps, i.rounds) for i in built.items]


# ------------------------------------------------------------------ following how it feels


def test_worse_after_makes_the_next_one_gentle_there_and_only_the_next():
    r, u = _routine("shoulder"), _user()
    _do(r, u, 0, after=After.worse)
    built = _do(r, u, 1)
    assert built.changed == ("since", None)
    assert all("shoulder" not in i.move.hard and (
        "shoulder" not in i.move.moves or "shoulder" in i.move.gentle) for i in built.items)
    assert _do(r, u, 2).changed != ("since", None)


def test_worse_after_a_shoulder_day_changes_nothing_for_the_knees():
    r, u = _routine("shoulder"), _user()
    _do(r, u, 0, after=After.worse)
    assert _do(r, u, 1, areas=["knee"]).changed is None


def test_worse_after_three_of_the_last_ones_says_to_show_it_to_someone():
    r, u = _routine("shoulder"), _user()
    for n, after in enumerate((After.worse, After.looser, After.worse)):
        _do(r, u, n, after=after)
        assert dr.build(r, dr.person(r, u), MONDAY + timedelta(days=n + 1), CATALOG).changed != (
            "keeps", None)
    _do(r, u, 3, after=After.worse)
    assert _do(r, u, 4).changed == ("keeps", None)


def test_what_feels_good_comes_back_more_often():
    counts = []
    for liked in ([], ["pendulum_swing"]):
        r, u = _routine("shoulder", liked=liked), _user()
        counts.append(sum("pendulum_swing" in [i.move.id for i in _do(r, u, n).items] for n in range(28)))
    assert counts[1] > counts[0]
    assert _do(r, u, 28).changed == ("liked", "pendulum_swing")


def test_what_they_hide_stays_hidden():
    r, u = _routine("shoulder", hidden=["pendulum_swing"]), _user()
    for n in range(28):
        assert "pendulum_swing" not in [i.move.id for i in _do(r, u, n).items]


# ------------------------------------------------------------------ going up a step


def _step(r, u, n, pick="shelf"):
    return dr.progress(r, dr.person(r, u), MONDAY + timedelta(days=n)).steps[pick]


def test_practice_goes_up_when_it_leaves_them_fine_and_slower_from_sixty():
    ups = []
    for age in (45, 63):
        r, u = _routine(), _user(age=age)
        for n in range(84):
            _do(r, u, n, after=After.same)
        steps = [sum(dr.progress(r, dr.person(r, u), MONDAY + timedelta(days=n)).steps.values())
                 for n in range(1, 85)]
        assert steps == sorted(steps), "never back while nothing is worse"
        ups.append(next(n for n, s in enumerate(steps) if s))
    assert 6 <= ups[0] < ups[1]


def test_worse_after_never_moves_it_up():
    r, u = _routine("shoulder"), _user()
    for n in range(40):
        _do(r, u, n, after=After.worse)
    assert set(dr.progress(r, dr.person(r, u), MONDAY + timedelta(days=40)).steps.values()) == {0}


def test_a_week_away_is_a_gentler_start():
    r, u = _routine("shoulder"), _user()
    for n in range(40):
        _do(r, u, n)
    was = _step(r, u, 40)
    assert was >= 1 and _step(r, u, 60) == was - 1
    assert dr.build(r, dr.person(r, u), MONDAY + timedelta(days=60), CATALOG).changed == ("away", None)


def test_one_thing_at_a_time_gets_harder():
    r, u = _routine("knee", "shoulder"), _user(age=63)
    was, last_up = {}, None
    for n in range(90):
        _do(r, u, n)
        now = dr.progress(r, dr.person(r, u), MONDAY + timedelta(days=n + 1)).steps
        ups = [p for p in now if now[p] > was.get(p, 0)]
        assert len(ups) <= 1 and not (ups and last_up is not None and n - last_up < 3)
        was, last_up = now, n if ups else last_up
    assert last_up is not None


def test_easier_works_however_much_it_has_grown():
    r, u = _routine("neck"), _user()
    for n in range(40):
        _do(r, u, n)
    who = dr.person(r, u)
    ex, level = max(dr.progress(r, who, MONDAY + timedelta(days=40)).levels.items(), key=lambda x: x[1])
    r.day(MONDAY + timedelta(days=40)).changed = {ex: -1}
    assert level > 0 and dr.progress(r, who, MONDAY + timedelta(days=41)).levels[ex] == level - 1


def test_nobody_who_could_fall_stands_on_one_leg():
    for limit in (Limit.balance, Limit.bones):
        assert not dr.suits(MOVES["single_leg_balance"], dr.Person(limits=frozenset({limit})))


# ------------------------------------------------------------------ the app


@pytest.fixture
def repo():
    r = InMemoryRepository()
    features.set_everyone(r, dr.FEATURE, "on")
    r.save_user_model(_user(goals=["build muscle"], days_per_week=3,
                            equipment=["barbell", "dumbbell", "body only", "bands"]))
    return r


def _say(repo, *areas, worse=False, day=MONDAY):
    return routine_service.say(repo, CATALOG, repo.get_user_model("u"), day, areas, worse,
                               adapting=True)


def _did(repo, day=MONDAY, **kw):
    return routine_service.did(repo, repo.get_user_model("u"), day, **{
        "areas": [], "done": ["shoulder_rolls"], "minutes": 5, "finished": True, "after": None,
        "changed": {}, "liked": {}, "hidden": [], **kw})


def _view(repo, day=MONDAY):
    return routine_service.view(repo, CATALOG, repo.get_user_model("u"), day)


def test_there_is_a_routine_before_anything_is_said(repo):
    seen = _view(repo)
    assert seen["on"] and seen["today"]["items"] and seen["today"]["areas"] == []
    assert repo.get_routine("u") is None, "looking saves nothing"


def test_worse_than_usual_eases_only_what_works_it_and_taking_it_back_puts_it_back(repo):
    plan = planner.generate_plan(repo.get_user_model("u"), CATALOG, start=MONDAY)
    repo.save_plan(plan)
    session = next(s for s in plan.all_sessions() if s.date == MONDAY)
    before = {p.id: (p.sets, p.intensity_value) for p in session.prescriptions}
    assert _say(repo, "shoulder").eased is None, "as usual changes nothing"
    eased = _say(repo, "shoulder", worse=True).eased
    assert eased is not None and eased.note
    now = {p.id: p for s in eased.plan.all_sessions() if s.id == session.id for p in s.prescriptions}
    touched = {i for i, was in before.items() if (now[i].sets, now[i].intensity_value) != was}
    from app.coach.readiness_ease import uses
    works = {p.id for p in session.prescriptions if uses(CATALOG.get(p.exercise_id), "shoulder")
             and p.intensity_type == IntensityType.rir}
    assert touched and touched == works and len(works) < len(before)
    assert _view(repo)["today"]["eased"]

    back = _say(repo, "shoulder").back
    assert back is not None
    after = {p.id: (p.sets, p.intensity_value) for s in back.all_sessions()
             if s.id == session.id for p in s.prescriptions}
    assert after == before
    assert _say(repo, "shoulder", "knee", worse=True).eased is not None, "worse after all"


def test_a_plan_changed_since_keeps_the_easier_workout_and_says_so(repo):
    repo.save_plan(planner.generate_plan(repo.get_user_model("u"), CATALOG, start=MONDAY))
    assert _say(repo, "shoulder", worse=True).eased
    plan = repo.list_plans("u")[-1].model_copy(deep=True)
    plan.version += 1
    repo.save_plan(plan)
    said = _say(repo, "knee", worse=True)
    assert said.back is None and said.stays
    assert said.eased is not None, "the knee gets its easier workout all the same"


def test_done_twice_is_one_day_and_what_feels_good_is_kept(repo):
    for _ in range(2):
        r = _did(repo, areas=["shoulder"], done=["reach_table", "nonsense"], after=After.looser,
                 liked={"reach_table": True, "nonsense": True})
    assert len(r.days) == 1 and r.days[0].done == ["reach_table"] and r.days[0].practised == ["shelf"]
    assert r.days[0].areas == r.areas == ["shoulder"] and r.liked == ["reach_table"]
    assert _view(repo)["looser"] == _view(repo)["answered"] == 1
    assert _did(repo, liked={"reach_table": False}).liked == []


def test_the_next_day_remembers_where(repo):
    _say(repo, "shoulder", "knee", worse=True)
    today = _view(repo, MONDAY + timedelta(days=1))["today"]
    assert today["areas"] == ["shoulder", "knee"] and not today["worse"]


def test_what_they_told_the_app_is_known_already(repo):
    from app.coach.plan_brief import SEATED_NOTE
    from app.models.user import CoachNote

    user = repo.get_user_model("u")
    user.injuries = ["sore left shoulder", "bad lower back"]
    user.coach_notes = [CoachNote(kind="condition", text=SEATED_NOTE)]
    repo.save_user_model(user)
    seen = _view(repo)
    assert set(seen["today"]["areas"]) == {"shoulder", "low_back"} and Limit.seated in seen["limits"]


def test_the_question_after_is_about_where_they_felt_it(repo):
    asks = []
    for areas in ((), ("shoulder",), ("shoulder", "knee")):
        _say(repo, *areas)
        asks.append(_view(repo)["today"]["ask"])
    assert asks == ["How do you feel now?", "How do your shoulders feel now?", "How does it feel now?"]


def test_the_coach_changes_it_and_turns_it_off_and_on(repo, monkeypatch):
    from app import clock
    monkeypatch.setattr(clock, "today", lambda: MONDAY)
    ctx = tools.ToolContext(repo=repo, catalog=CATALOG, memory=None, user_id="u",
                            conversation_id="c", plan_provider=lambda: None)
    out = tools._tool_change_routine({"where": ["shoulder"], "minutes": 8}, ctx)
    assert out["daily_routine"]["where_they_feel_it"] == ["shoulder"]
    out = tools._tool_change_routine({"worse_than_usual": True}, ctx)
    assert out["daily_routine"]["minutes"] == 8 and out["daily_routine"]["today"]["worse_than_usual"]
    assert out["daily_routine"]["where_they_feel_it"] == ["shoulder"]
    assert tools._tool_change_routine({"stop": True}, ctx)["daily_routine"] == {"on": False}
    assert not _view(repo)["on"]
    assert tools._tool_change_routine({"where": []}, ctx)["daily_routine"]["where_they_feel_it"] == "all over"
    features.set_everyone(repo, dr.FEATURE, "off")
    assert not tools._tool_change_routine({"where": ["shoulder"]}, ctx)["ok"]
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
    first = client.get("/routine", params={"day": day}).json()
    assert first["on"] and len(first["areas"]) == 8 and first["today"]["items"]
    state = client.post("/routine/today", json={"day": day, "areas": ["shoulder"], "worse": True}).json()
    assert state["today"]["changed"] and state["today"]["areas"] == ["shoulder"]
    done = [i["exercise_id"] for i in state["today"]["items"]]
    state = client.post("/routine/done", json={
        "day": day, "areas": ["shoulder"], "done": done, "minutes": 5, "finished": True,
        "after": "looser", "liked": {done[0]: True}, "hidden": [done[1]]}).json()
    assert state["today"]["finished"] and state["today"]["after"] == "looser" and state["days"] == [day]
    assert state["hidden"] == 1
    assert client.post("/routine/done", json={"day": "2020-01-01", "done": []}).status_code == 422
    assert client.put("/routine", json={"day": day, "minutes": 7}).status_code == 422
    state = client.put("/routine", json={"day": day, "minutes": 10, "limits": ["bones"], "unhide": True}).json()
    assert (state["minutes"], state["limits"], state["hidden"]) == (10, ["bones"], 0)
    assert client.request("DELETE", "/routine", params={"day": day}).json()["on"] is False
    assert client.put("/routine", json={"day": day}).json()["on"] is True
