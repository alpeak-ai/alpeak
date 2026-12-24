"""The AI-written programme in the app (app/coach/programme_jobs.py): what is saved, said and
asked. The model's answers are given here as the data it returns; the model itself is judged
by the programme tests."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app import clock
from app.coach import change_commit, check_ins, plan_service, programme_jobs, week_jobs
from app.coach.feed import MAIN_CONVERSATION_ID
from app.coach.programme_writer import BigDay, Learned, Question, Questions
from app.models import CheckIn, PlannedEvent, SessionStatus
from app.tenancy import conversation_key
from tests.test_planned_events import client  # noqa: F401  (fixture)
from tests.test_programme_writer import PEOPLE, _glutes, _programme

WORDS = "I want stronger glutes"


class Model:
    """Hands out its answers by what is asked for."""

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def complete_json(self, *, schema, messages, **_kw):
        self.asked.append((schema.__name__, messages[0]["content"]))
        out = self.answers.get(schema.__name__)
        return out() if callable(out) else out, SimpleNamespace(cost_usd=0.01)


@pytest.fixture
def c(client, monkeypatch):  # noqa: F811
    from app.container import get_container

    box = get_container()
    box.repo.save_user_model(PEOPLE["glutes"].model_copy(deep=True))
    monkeypatch.setattr(programme_jobs, "available", lambda _c: True)
    return box


def _use(c, monkeypatch, **answers) -> Model:
    m = Model(**answers)
    monkeypatch.setattr(c, "gateway", m)
    return m


def _user(c):
    return c.repo.get_user_model(PEOPLE["glutes"].user_id)


def _build(c, **kw):
    return plan_service.create_plan(c.repo, c.catalog, _user(c), asked=WORDS, **kw)


def _posts(c):
    week_jobs.wait()
    return c.repo.get_messages(conversation_key(_user(c).user_id, MAIN_CONVERSATION_ID))


def _names(plan):
    return {p.display_name for s in plan.all_sessions() for p in s.prescriptions}


ASK = Questions(questions=[
    Question(ask="Where do you feel it?", answers=["Hips", "Thighs"], decides="x"),
    Question(ask="Any favourite?", answers=["Squats", "Hinges"], decides="x")])


def test_the_first_programme_is_written_then_asks_one_thing_at_a_time(c, monkeypatch):
    m = _use(c, monkeypatch, WrittenProgramme=_programme(*_glutes()), Questions=ASK)
    plan = _build(c)
    programme_jobs.first(c, plan, from_day=clock.today(), ask=True)
    post = _posts(c)[-1]
    now = c.repo.get_plan(plan.id)
    assert "Barbell Hip Thrust" in _names(now) and now.version > plan.version
    assert len(c.repo.list_plans(plan.user_id)) == 1
    why = now.all_sessions()[0].prescriptions[0].why[0]
    assert (why.rule, why.text) == ("coach.words", "For you")
    assert now.blocks[0].why[0].text == "Built around you"
    assert "Built around you" in post.content and "First workout" in post.content
    assert "Where do you feel it?" in post.content
    assert [x["label"] for x in post.quick_replies] == ["Hips", "Thighs", "See my first workout"]

    # A tap brings the next question, with no model; the last one writes it again.
    n = len(m.asked)
    orch = c.orchestrator
    key = conversation_key(plan.user_id, MAIN_CONVERSATION_ID)
    again = orch.handle_message(plan.user_id, "Hips", key)
    assert again.reply == "Any favourite?" and [q.label for q in again.quick_replies] == ["Squats", "Hinges"]
    assert len(m.asked) == n
    done = orch.handle_message(plan.user_id, "Squats", key)
    assert "working that into your plan" in done.reply
    last = _posts(c)[-1]
    assert "Built around you" in last.content and "with your answers" in last.content
    assert [x["action"] for x in last.quick_replies] == ["open_today"]
    kind, said = m.asked[-1]
    assert kind == "WrittenProgramme"
    assert WORDS in said and "Where do you feel it? Hips" in said and "Any favourite? Squats" in said
    assert all(x.offered for x in c.repo.get_plan(plan.id).blocks[0].check_ins)


def test_a_day_named_in_words_sets_the_length(c, monkeypatch):
    day = clock.today() + timedelta(weeks=9)
    _use(c, monkeypatch, WrittenProgramme=_programme(*_glutes()),
         BigDay=BigDay(what="ski season", date=day))
    plan = _build(c, from_day=clock.today())
    programme_jobs.first(c, plan, from_day=clock.today())
    _posts(c)
    now = c.repo.get_plan(plan.id)
    assert [e.activity for e in now.events] == ["ski season"]
    assert now.blocks[0].asked == WORDS


def test_no_usable_answer_leaves_their_programme_and_says_it_is_ready(c, monkeypatch):
    _use(c, monkeypatch)
    plan = _build(c)
    programme_jobs.first(c, plan, ask=True)
    [post] = _posts(c)  # they were told to wait for word
    assert post.content.startswith("Done, here's your plan.") and "First workout" in post.content
    assert [x["action"] for x in post.quick_replies] == ["open_today"]
    assert c.repo.get_plan(plan.id).version == plan.version


def test_a_workout_logged_meanwhile_stays_as_they_did_it(c, monkeypatch):
    plan = _build(c)

    def _logs_first():
        def _log(p):
            p.all_sessions()[0].status = SessionStatus.done
            p.version += 1  # as session_log does
        plan_service.update_plan(c.repo, plan.id, _log)
        return _programme(*_glutes())
    _use(c, monkeypatch, WrittenProgramme=_logs_first)
    programme_jobs.first(c, plan, ask=True)
    assert [m.content for m in _posts(c)] == ["Done, here's your plan."]
    now = c.repo.get_plan(plan.id)
    assert now.all_sessions()[0].status == SessionStatus.done and _names(now) == _names(plan)


def _started(c, weeks_ago: int = 1):
    """On a programme since `weeks_ago` Mondays ago, everything until today done."""
    today = clock.today()
    monday = today - timedelta(days=today.weekday(), weeks=weeks_ago)
    plan = _build(c, start=monday, weeks=6)

    def _done(p):
        for s in p.all_sessions():
            if s.date <= today:
                s.status = SessionStatus.done
        p.blocks[0].check_ins.append(CheckIn(
            kind="first_week", asked_on=today, question="How did it feel?",
            answer={"difficulty": "too_hard"}, said="Too hard", answered_on=today))
    return plan_service.update_plan(c.repo, plan.id, _done)


def _later(c, plan, **learned):
    week = programme_jobs.next_week(plan, clock.today())
    written = _programme(*_glutes())
    written.phases[0].from_week = week
    return week, {"WrittenProgramme": written, "Learned": Learned(**learned)}


def test_the_weeks_ahead_are_written_again_with_undo(c, monkeypatch):
    plan = _started(c)
    week, answers = _later(c, plan, different=["Less, it was too hard"])
    m = _use(c, monkeypatch, **answers)
    programme_jobs.ahead(c, plan)
    post = _posts(c)[-1]
    now = c.repo.get_plan(plan.id)
    for old, new in zip(plan.blocks[0].weeks, now.blocks[0].weeks, strict=True):
        same = [s.prescriptions for s in old.sessions] == [s.prescriptions for s in new.sessions]
        assert same is (new.index < week)
    assert "Too hard" in m.asked[-1][1] and "Less, it was too hard" in m.asked[-1][1]
    card = post.card
    assert card["applied"] and card["ops"] and card["changes"]
    assert card["expected_version"] == now.version
    back = change_commit.undo(c.repo, plan.user_id, plan.id, now.version)
    assert _names(back) == _names(plan)


def test_weeks_that_fit_stay_and_it_is_said(c, monkeypatch):
    plan = _started(c)
    _use(c, monkeypatch, Learned=Learned())
    programme_jobs.ahead(c, plan)
    post = _posts(c)[-1]
    assert "stay as they are" in post.content and post.card is None
    assert c.repo.get_plan(plan.id).version == plan.version


def test_a_week_fitted_around_a_trip_is_left_alone(c, monkeypatch):
    plan = _started(c)
    week, answers = _later(c, plan, different=["Less"])
    trip = next(w for w in plan.blocks[0].weeks if w.index == week + 1)
    plan = plan_service.update_plan(c.repo, plan.id, lambda p: p.events.append(PlannedEvent(
        date=trip.sessions[0].date, activity="trip", unavailable=True)))
    _use(c, monkeypatch, **answers)
    programme_jobs.ahead(c, plan)
    _posts(c)
    now = {w.index: w for w in c.repo.get_plan(plan.id).blocks[0].weeks}
    assert now[week + 1].sessions == trip.sessions
    assert now[week].sessions != next(w for w in plan.blocks[0].weeks if w.index == week).sessions


def test_nothing_is_rewritten_while_they_are_sick(c):
    plan = _started(c)
    assert programme_jobs.next_week(plan, clock.today()) is not None
    plan.sick_since = date.today()
    assert programme_jobs.next_week(plan, clock.today()) is None
    assert check_ins.lasting(plan, clock.today()) is not None
