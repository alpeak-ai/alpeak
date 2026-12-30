"""The next plan (app/coach/next_plan.py): built when a plan ends, from what the athlete said
at its check-ins and what they did."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app import clock
from app.coach import next_plan, plan_service, push_news
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.data.repository_sql import SqliteRepository
from app.models import CheckIn, SessionStatus, UserModel
from app.models.common import new_id
from app.models.plan import Actual
from app.tenancy import conversation_key

from .sources import client  # noqa: F401 (fixture)

GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]
TODAY = clock.today()


@pytest.fixture(scope="module")
def catalog():
    return get_catalog()


def _setup(catalog, *, answer: dict | None = None, done: bool = True, repo=None, **user_kw):
    repo = repo or InMemoryRepository()
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR, **user_kw)
    repo.save_user_model(user)
    plan = plan_service.create_plan(repo, catalog, user, start=TODAY - timedelta(weeks=5))
    if done:
        for s in plan.all_sessions():
            s.status = SessionStatus.done
    if answer is not None:
        last = min(s.date for s in plan.blocks[0].weeks[-1].sessions)
        plan.blocks[0].check_ins.append(CheckIn(kind="end_of_plan", asked_on=last,
                                                question="How did it go?", answer=answer,
                                                answered_on=last))
    repo.save_plan(plan)
    return repo, user, plan


def _sets(plan) -> list[int]:
    return [p.sets for w in plan.blocks[0].weeks if not w.is_deload and w.index >= 1
            for s in w.sessions for p in s.prescriptions]


def _rules(plan) -> set[str]:
    return {w.rule for w in plan.blocks[0].why}


def test_the_end_of_plan_answer_wins_over_earlier_ones(catalog):
    _, _, plan = _setup(catalog, answer={"difficulty": "too_hard"})
    plan.blocks[0].check_ins.insert(0, CheckIn(kind="first_week", asked_on=TODAY - timedelta(
        weeks=4), question="?", answer={"difficulty": "too_easy", "time_fit": "too_long"}))
    assert next_plan.feedback(plan) == {"difficulty": "too_hard", "time_fit": "too_long"}


def test_too_hard_makes_the_next_plan_a_set_lighter(catalog):
    repo, user, _ = _setup(catalog)
    baseline = plan_service.create_plan(InMemoryRepository(), catalog, user, start=TODAY)
    repo, user, _ = _setup(catalog, answer={"difficulty": "too_hard"})
    nxt = plan_service.create_plan(repo, catalog, user, start=TODAY)
    assert "feedback.too_hard.v1" in _rules(nxt)
    assert sum(_sets(nxt)) < sum(_sets(baseline))
    assert min(_sets(nxt)) >= 2
    assert "you found your last plan too hard" in " ".join(next_plan.ready_lines(nxt))


def test_too_easy_makes_the_next_plan_a_step_harder(catalog):
    repo, user, _ = _setup(catalog)
    baseline = plan_service.create_plan(InMemoryRepository(), catalog, user, start=TODAY)
    repo, user, _ = _setup(catalog, answer={"difficulty": "too_easy"})
    nxt = plan_service.create_plan(repo, catalog, user, start=TODAY)
    assert "feedback.too_easy.v1" in _rules(nxt)
    rir = [p.intensity_value for s in nxt.all_sessions() for p in s.prescriptions
           if p.intensity_value is not None]
    assert sum(_sets(nxt)) > sum(_sets(baseline)) or min(rir) >= 1


def test_workouts_that_took_too_long_come_back_shorter_and_stay_so(catalog):
    repo, user, _ = _setup(catalog, answer={"time_fit": "too_long"}, session_minutes=60)
    nxt = plan_service.create_plan(repo, catalog, user, start=TODAY)
    assert repo.get_user_model(user.user_id).session_minutes == 50
    assert "feedback.shorter.v1" in _rules(nxt)
    assert "about 50 min" in " ".join(next_plan.ready_lines(nxt))


def test_asking_for_something_new_raises_the_novelty_budget(catalog):
    repo, user, _ = _setup(catalog, answer={"variety": "new_exercises"})
    nxt = plan_service.create_plan(repo, catalog, user, start=TODAY)
    why = next(w for w in nxt.blocks[0].why if w.rule == "feedback.variety.v1")
    assert why.variant == "more"


def test_feeling_worn_out_brings_the_lighter_week_sooner(catalog):
    repo, user, _ = _setup(catalog, answer={"feeling": "worn_out"})
    nxt = plan_service.create_plan(repo, catalog, user, start=TODAY)
    length = next(w for w in nxt.blocks[0].why if w.rule == "block.length.response.v1")
    assert length.variant == "sooner_tired" and nxt.blocks[0].base_weeks == 4


def test_a_plan_that_ended_while_training_is_followed_by_the_next_one(catalog):
    repo, user, plan = _setup(catalog, answer={"difficulty": "too_hard"})
    built = next_plan.maybe_build(repo, catalog, user, plan, TODAY)
    assert built is not None and built.id != plan.id
    assert repo.get_plan(plan.id).blocks[0].ended_noted
    [msg] = repo.get_messages(conversation_key(user.user_id, "main"))
    assert msg.content.startswith("Your plan is ready")
    assert "too hard" in msg.content
    assert msg.quick_replies == [{"label": "See my first workout", "action": "open_today"},
                                 {"label": "More variety", "action": "send"},
                                 {"label": "Exercises I like", "action": "starter"}]
    # Once.
    assert next_plan.maybe_build(repo, catalog, user, repo.get_plan(plan.id), TODAY) is None


def test_a_plan_still_running_is_left_alone(catalog):
    repo = InMemoryRepository()
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR)
    plan = plan_service.create_plan(repo, catalog, user, start=TODAY - timedelta(weeks=1))
    assert next_plan.maybe_build(repo, catalog, user, plan, TODAY) is None


def test_after_a_quiet_plan_the_coach_asks_before_building(catalog):
    repo, user, plan = _setup(catalog, done=False)
    assert next_plan.maybe_build(repo, catalog, user, plan, TODAY) is None
    [msg] = repo.get_messages(conversation_key(user.user_id, "main"))
    assert msg.content == "Your plan has ended. Want the next one?"
    assert [q["label"] for q in msg.quick_replies] == ["Build my next plan", "Not now"]
    assert next_plan.asks_for_next("Build my next plan", plan, TODAY)
    assert not next_plan.asks_for_next("Not now", plan, TODAY)
    assert len(repo.list_plans(user.user_id)) == 1


def test_no_next_plan_while_the_plan_is_on_hold(catalog):
    repo, user, plan = _setup(catalog)
    user.safety_flags = {"medical": TODAY.isoformat()}
    assert next_plan.maybe_build(repo, catalog, user, plan, TODAY) is None
    assert not repo.get_plan(plan.id).blocks[0].ended_noted


def test_the_current_plan_is_the_newest_one_in_every_store(catalog):
    """The app reads the last plan listed as the current one. Ten in a row, so an order by
    their random ids can't pass by luck."""
    _, user, plan = _setup(catalog)
    for repo in (InMemoryRepository(), SqliteRepository(":memory:")):
        made = [plan.model_copy(update={"id": new_id(), "created_at": clock.now() + timedelta(days=i)})
                for i in range(10)]
        for p in made:
            repo.save_plan(p)
        # A later change to an old plan doesn't make it the current one.
        plan_service.update_plan(repo, made[0].id, lambda p: None)
        assert [p.id for p in repo.list_plans(user.user_id)] == [p.id for p in made]


@pytest.mark.parametrize("answer", [None, {"difficulty": "too_hard"}])
def test_the_daily_job_moves_them_on_to_the_next_plan_and_tells_their_phone(client, catalog, answer):  # noqa: F811
    from app.container import get_container
    from app.scheduler import BackgroundScheduler

    c = get_container()
    _, user, plan = _setup(catalog, answer=answer, repo=c.repo)
    BackgroundScheduler(c)._run_check_ins(today=TODAY)  # a failure in it is logged: fails here
    plans = c.repo.list_plans(user.user_id)
    assert len(plans) == 2 and plans[-1].id != plan.id
    weeks = len(plans[-1].blocks[0].weeks)
    said = push_news.next_plan(plans[-1], from_feedback=bool(answer))
    assert said == (f"Your next plan is ready: {weeks} weeks, built from your feedback." if answer
                    else f"Your next plan is ready: {weeks} weeks.")


# ------------------------------------------------------------------ a look ahead

def _last_week(catalog, *, answer: dict | None = None, repo=None, **user_kw):
    """A plan in its lighter last week, everything before it done with weights going up, its
    last workout still to do (moved to today when its day has passed: a finished plan has no
    preview, the next one is built)."""
    repo = repo or InMemoryRepository()
    user = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR, **user_kw)
    repo.save_user_model(user)
    monday = TODAY - timedelta(days=TODAY.weekday())
    plan = plan_service.create_plan(repo, catalog, user, start=monday - timedelta(weeks=3))
    for w in plan.blocks[0].weeks:
        for s in w.sessions:
            if s.date < monday:
                s.status = SessionStatus.done
                for p in s.prescriptions:
                    p.actuals = [Actual(set_index=1, reps=p.rep_low or 8,
                                        weight_kg=40 + 2.5 * w.index)]
    final = max(plan.all_sessions(), key=lambda s: s.date)
    final.date = max(final.date, TODAY)
    if answer is not None:
        plan.blocks[0].check_ins.append(CheckIn(kind="end_of_plan", asked_on=monday,
                                                question="?", answer=answer, answered_on=monday))
    repo.save_plan(plan)
    return repo, user, plan


def test_the_last_week_shows_the_plan_that_is_built_when_it_ends(catalog):
    repo, user, plan = _last_week(catalog, answer={"variety": "new_exercises"})
    seen = next_plan.preview(repo, catalog, user, plan, TODAY)
    assert seen is not None and seen.new
    assert repo.list_plans(user.user_id) == [plan]  # looking saves nothing
    for s in plan.all_sessions():
        s.status = SessionStatus.done
    repo.save_plan(plan)
    end = max(s.date for s in plan.all_sessions()) + timedelta(days=1)
    built = next_plan.maybe_build(repo, catalog, user, plan, end)
    assert built is not None
    assert seen.first_workout == min(s.date for s in built.all_sessions()) >= end
    assert seen.weeks == len([w for w in built.blocks[0].weeks if w.index > 0])
    has = {p.exercise_id for s in built.all_sessions() for p in s.prescriptions}
    named = [*(e.exercise_id for e in seen.new), *(x.exercise_id for x in seen.lifts)]
    assert next_plan.promised(built, catalog) == named and set(named) <= has


def test_the_exercises_that_go_on_show_a_gain_only_when_it_is_a_real_step_up(client, catalog):  # noqa: F811
    from app.container import get_container

    repo = get_container().repo
    _, user, plan = _last_week(catalog, repo=repo)
    for w in plan.blocks[0].weeks[:-1]:  # logged in the app, heavier every week
        for s in w.sessions:
            entries = [{"prescription_id": p.id, "sets": p.sets, "reps": p.rep_low,
                        "weight_kg": 40 + 5 * w.index} for p in s.prescriptions if p.rep_low]
            assert client.post(f"/plans/{plan.id}/sessions/{s.id}/log",
                               json={"entries": entries}).status_code == 200
    seen = next_plan.preview(repo, catalog, user, repo.get_plan(plan.id), TODAY)
    assert seen is not None and any(x.to_kg for x in seen.lifts)
    assert 1 < seen.hard_until <= seen.weeks
    assert not {x.exercise_id for x in seen.lifts} & {x.exercise_id for x in seen.new}
    for x in seen.lifts:
        assert x.from_kg is not None  # what they lift in the first workout
        assert x.to_kg is None or x.to_kg >= x.from_kg + 2


def test_the_look_ahead_follows_their_answers_and_stores_none_of_them(catalog):
    repo, user, plan = _last_week(catalog, answer={"time_fit": "too_long"}, session_minutes=60)
    seen = next_plan.preview(repo, catalog, user, plan, TODAY)
    assert seen is not None and "about 50 min" in " ".join(seen.because)
    assert repo.get_user_model(user.user_id).session_minutes == 60


def test_no_look_ahead_before_the_last_week_or_when_no_plan_would_follow(catalog):
    repo, user, plan = _last_week(catalog)
    monday = TODAY - timedelta(days=TODAY.weekday())
    assert next_plan.preview(repo, catalog, user, plan, monday - timedelta(days=1)) is None
    assert next_plan.preview(repo, catalog, user, plan, monday + timedelta(days=7)) is None
    sick = plan.model_copy(update={"sick_since": TODAY})
    assert next_plan.preview(repo, catalog, user, sick, TODAY) is None
    for s in plan.all_sessions():
        s.status = SessionStatus.planned
    assert next_plan.preview(repo, catalog, user, plan, TODAY) is None


def test_the_app_reads_it_behind_its_switch(client, catalog):  # noqa: F811
    from app import features
    from app.container import get_container

    repo = get_container().repo
    _, _, plan = _last_week(catalog, repo=repo)
    features.set_everyone(repo, next_plan.FEATURE, "off")
    assert client.get(f"/plans/{plan.id}/next").json() is None
    features.set_everyone(repo, next_plan.FEATURE, "on")
    assert client.get(f"/plans/{plan.id}/next").json()["workouts_a_week"] == 3
    assert client.get("/plans/nope/next").status_code == 404
