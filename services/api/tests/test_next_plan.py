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
