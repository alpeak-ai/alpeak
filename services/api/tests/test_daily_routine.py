"""The daily routine (rule mobility.daily_routine.v1, switch `mobility_routine`): what it puts
together for many different people and wherever they feel it, how it follows how it felt
after, and what the app and the coach can do with it. Fixed dates, no AI."""

from __future__ import annotations

import random
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from app import clock, features
from app.coach import daily_routine as dr
from app.coach import (
    onboarding,
    plan_service,
    routine_programme,
    routine_service,
    safety,
    tools,
)
from app.coach.routine_moves import (
    ALL_OVER,
    AREAS,
    BONES_LADDERS,
    EVERYDAY,
    HOW_NOW,
    MOVES,
    PICKS,
    PRACTISE,
    SUPPLE,
)
from app.container import get_container
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import ExperienceLevel, SessionStatus, UserModel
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
    sets = (EVERYDAY, SUPPLE)
    named = {i for p in PICKS.values() for i in (*p.ladder, *p.loosen, *p.strengthen)}
    named |= {i for ids in (*(x for s in sets for x in s.soothe.values()), *BONES_LADDERS.values()) for i in ids}
    named |= {i for s in sets for i in (*s.stand_ins, *s.warm_ups)} | {*dr.BALANCE_DRILLS} | {m.harder for m in MOVES.values() if m.harder}
    assert named <= set(MOVES)
    assert all(set(s.soothe) == set(AREAS) == set(s.area_picks) == set(HOW_NOW) for s in sets)
    assert {p for s in sets for picks in s.area_picks.values() for p in picks} == set(PICKS), "none is left unused"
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
            # Nobody of 36 practises getting out of a chair, and nobody of 63 is on all fours.
            if who.supple:
                assert not any(m.pos == "sit" for m in moves), about
            else:
                assert not any("supple" in m.flags for m in moves), about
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


def _step(r, u, n, pick="overhead"):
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


# ------------------------------------------------------------------ the programme

SETUP = {"goal": ["mobility"], "experience": ["some"], "age": ["30_44"], "days_per_week": ["3"],
         "training_days": ["monday", "wednesday", "friday"], "routine_minutes": ["10"],
         "injuries": ["none"]}
AT_63 = {**SETUP, "age": ["60_69"], "injuries": ["shoulder"], "routine_limits": ["no_floor", "bones"]}


def _set_up(repo, answers=SETUP):
    user = UserModel(user_id="u")
    onboarding.apply_form(repo, user, answers)
    repo.save_user_model(user)
    return user, plan_service.create_plan(repo, CATALOG, user, from_day=MONDAY)


@pytest.fixture
def repo(monkeypatch):
    monkeypatch.setattr(clock, "today", lambda: MONDAY)
    r = InMemoryRepository()
    features.set_everyone(r, dr.FEATURE, "on")
    return r


def _say(repo, *areas, worse=False, day=MONDAY):
    return routine_service.say(repo, CATALOG, repo.get_user_model("u"), day, areas, worse)


def _did(repo, day=MONDAY, **kw):
    routine_service.did(repo, CATALOG, repo.get_user_model("u"), day, **{
        "areas": [], "done": ["shoulder_rolls"], "minutes": 5, "finished": True, "after": None,
        "changed": {}, "liked": {}, "hidden": [], **kw})
    return repo.get_routine("u")


def _view(repo, day=MONDAY):
    return routine_service.view(repo, CATALOG, repo.get_user_model("u"), day)


def _ids(session):
    return [p.exercise_id for p in session.prescriptions]


def test_setup_asks_only_what_the_programme_needs(repo):
    user = UserModel(user_id="u")
    assert onboarding.apply_form(repo, user, SETUP) and onboarding.complete(
        user, onboarding.known_inputs(repo, "u"))
    # Changed their mind: a strength programme asks what this one didn't.
    onboarding.apply_form(repo, user, {"goal": ["get_stronger"]})
    missing = set(onboarding.STEP_KEYS) - onboarding.known(user, onboarding.known_inputs(repo, "u"))
    assert missing == {"activity", "sex", "body", "session_minutes", "equipment"}


def test_the_goal_is_offered_only_with_the_switch_on(repo):
    def steps():
        form = onboarding.state(repo, UserModel(user_id="u")).form
        return {q.step for q in form}, [c.value for c in form[0].choices]

    assert "mobility" in steps()[1] and "routine_minutes" in steps()[0]
    features.set_everyone(repo, dr.FEATURE, "off")
    assert "mobility" not in steps()[1] and "routine_minutes" not in steps()[0]


@pytest.mark.parametrize("answers", [SETUP, AT_63])
def test_it_is_a_plan_on_their_days_that_passes_every_check(repo, answers):
    _, plan = _set_up(repo, answers)
    sessions = plan.all_sessions()
    assert routine_programme.is_one(plan) and len(sessions) == 12
    assert {s.date.weekday() for s in sessions} == {0, 2, 4}
    assert all(8 <= s.estimated_minutes <= 11 and s.warm_up is None for s in sessions)
    assert not safety.validate_plan(plan, CATALOG)
    built = [i["exercise_id"] for i in _view(repo)["today"]["items"]]
    assert built == _ids(sessions[0]), "the plan shows what Start plays"


def test_every_day_of_the_week_is_fine(repo):
    _, plan = _set_up(repo, {**SETUP, "days_per_week": ["5"], "training_days": ["any"]})
    assert not safety.validate_plan(plan, CATALOG)


def test_only_what_fits_them_is_asked(repo):
    _set_up(repo)
    assert _view(repo)["asks"] == [Limit.no_floor], "36: nothing about their bones"
    _set_up(repo, AT_63)
    seen = _view(repo)
    assert set(seen["asks"]) == {Limit.no_floor, Limit.bones, Limit.balance}
    assert set(seen["limits"]) == {Limit.no_floor, Limit.bones}


def test_what_they_said_in_their_own_words_is_planned_around_and_not_asked(repo):
    from app.coach.plan_brief import SEATED_NOTE
    from app.models.user import CoachNote

    user, _ = _set_up(repo)
    user.injuries = ["osteoporosis in my hip", "sore left shoulder"]
    user.coach_notes = [CoachNote(kind="condition", text=SEATED_NOTE)]
    repo.save_user_model(user)
    who = dr.person(repo.get_routine("u"), user)
    assert {Limit.bones, Limit.seated} <= who.limits and not who.supple
    assert _view(repo)["asks"] == [Limit.no_floor]


def test_doing_it_ticks_off_the_workout_and_shapes_the_ones_ahead(repo):
    _set_up(repo)
    first = _view(repo)["today"]["items"]
    ids = [i["exercise_id"] for i in first]
    for _ in range(2):  # sent twice, it counts once
        _did(repo, done=[*ids[:-1], "nonsense"], after=After.looser, hidden=[ids[1]])
    plan = repo.list_plans("u")[-1]
    done, *ahead = plan.all_sessions()
    assert done.status == SessionStatus.done and _ids(done) == ids[:-1]
    assert all(p.actuals for p in done.prescriptions)
    assert all(ids[1] not in _ids(s) for s in ahead), "hidden everywhere"
    assert all(s.change is None for s in ahead), "nothing to announce"
    assert len(repo.get_routine("u").days) == 1


def test_left_part_way_the_workout_waits(repo):
    _set_up(repo)
    _did(repo, done=["rock_backs"], finished=False)
    assert repo.list_plans("u")[-1].all_sessions()[0].status == SessionStatus.planned


def test_worse_than_usual_makes_today_gentle_there(repo):
    _set_up(repo)
    _say(repo, "shoulder", worse=True)
    session = repo.list_plans("u")[-1].all_sessions()[0]
    assert not any("shoulder" in MOVES[i].hard for i in _ids(session))
    assert _view(repo)["today"]["changed"]


def test_the_next_day_remembers_where(repo):
    _set_up(repo)
    _say(repo, "shoulder", "knee", worse=True)
    today = _view(repo, MONDAY + timedelta(days=1))["today"]
    assert today["areas"] == ["shoulder", "knee"] and not today["worse"]


def test_what_feels_good_is_kept(repo):
    _set_up(repo)
    assert _did(repo, liked={"rock_backs": True, "nonsense": True}).liked == ["rock_backs"]
    assert _did(repo, liked={"rock_backs": False}).liked == []


def test_the_question_after_is_about_where_they_felt_it(repo):
    _set_up(repo)
    asks = []
    for areas in ((), ("shoulder",), ("shoulder", "knee")):
        _say(repo, *areas)
        asks.append(_view(repo)["today"]["ask"])
    assert asks == ["How do you feel now?", "How do your shoulders feel now?", "How does it feel now?"]


def test_setting_up_again_keeps_what_felt_good(repo):
    _set_up(repo)
    _did(repo, liked={"rock_backs": True})
    _set_up(repo, {**SETUP, "routine_minutes": ["5"], "injuries": ["knee"]})
    r = repo.get_routine("u")
    assert (r.minutes, r.areas, r.liked) == (5, ["knee"], ["rock_backs"])


def test_the_coach_changes_it_but_not_its_exercises(repo):
    _set_up(repo)
    ctx = tools.ToolContext(repo=repo, catalog=CATALOG, memory=None, user_id="u",
                            conversation_id="c", plan_provider=lambda: repo.list_plans("u")[-1])
    out = tools._tool_change_routine({"where": ["shoulder"], "minutes": 8}, ctx)["mobility_programme"]
    assert out["where_they_feel_it"] == ["shoulder"] and out["minutes"] == 8
    out = tools._tool_change_routine({"worse_than_usual": True}, ctx)["mobility_programme"]
    assert out["today"]["worse_than_usual"] and out["where_they_feel_it"] == ["shoulder"]
    s = repo.list_plans("u")[-1].all_sessions()[2]
    out = tools._tool_propose_plan_change({"ops": [{
        "action": "adjust", "session_id": s.id, "prescription_id": s.prescriptions[0].id,
        "sets": 3}], "rationale": "more"}, ctx)
    assert not out["ok"], out


def test_the_model_leaves_it_alone(repo):
    from types import SimpleNamespace

    from app.coach import check_ins, programme_jobs

    user, plan = _set_up(repo)
    live = SimpleNamespace(settings=SimpleNamespace(llm_offline=False))
    assert not programme_jobs.available(live, plan)
    assert check_ins.due(repo, CATALOG, user, plan, MONDAY + timedelta(days=20)) is None


def test_everyone_else_sees_nothing_of_it(repo):
    user = _user(goals=["build muscle"], days_per_week=3, equipment=["body only"])
    repo.save_user_model(user)
    plan_service.create_plan(repo, CATALOG, user, from_day=MONDAY)
    assert not routine_service.on(repo, "u")
    assert "change_routine" not in str(tools.tool_dicts())


@pytest.fixture
def client():
    yield from two_user_client()


def test_the_routes(client):
    client.headers.update(AS_BOB)
    repo = get_container().repo
    day = clock.today().isoformat()
    features.set_everyone(repo, dr.FEATURE, "on")
    assert client.get("/routine", params={"day": day}).status_code == 404, "not chosen"
    user = repo.get_user_model("bob")
    onboarding.apply_form(repo, user, {**SETUP, "training_days": ["any"]})
    repo.save_user_model(user)
    plan_service.create_plan(repo, CATALOG, user, from_day=clock.today(), weeks=4)
    first = client.get("/routine", params={"day": day}).json()
    assert len(first["areas"]) == 8 and first["today"]["items"] and first["plan"] is None
    state = client.post("/routine/today", json={"day": day, "areas": ["shoulder"], "worse": True}).json()
    assert state["today"]["changed"] and state["today"]["areas"] == ["shoulder"] and state["plan"]
    done = [i["exercise_id"] for i in state["today"]["items"]]
    state = client.post("/routine/done", json={
        "day": day, "areas": ["shoulder"], "done": done, "minutes": 5, "finished": True,
        "after": "looser", "liked": {done[0]: True}, "hidden": [done[1]]}).json()
    assert state["today"]["finished"] and state["today"]["after"] == "looser" and state["hidden"] == 1
    assert client.post("/routine/done", json={"day": "2020-01-01", "done": []}).status_code == 422
    assert client.put("/routine", json={"day": day, "minutes": 7}).status_code == 422
    state = client.put("/routine", json={"day": day, "minutes": 5, "limits": ["no_floor"], "unhide": True}).json()
    assert (state["minutes"], state["limits"], state["hidden"]) == (5, ["no_floor"], 0)
    features.set_everyone(repo, dr.FEATURE, "off")
    assert client.get("/routine", params={"day": day}).status_code == 404


def test_every_exercise_can_be_followed():
    """A mobility workout is followed by watching: no exercise without its figure."""
    figures = Path(__file__).parents[3] / "apps/web/src/figure"
    code = "\n".join(f.read_text() for f in figures.glob("*.ts"))
    without = (figures / "movements.ts").read_text().split("export const NO_FIGURE", 1)[1].split("\n}", 1)[0]
    assert [i for i in MOVES if f"  {i}: " in without or not re.search(rf"\b{i}\b", code)] == [
        "breathing_pelvic_floor"]  # breathing: nothing to see
