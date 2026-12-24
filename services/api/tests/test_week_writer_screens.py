"""The Plan screen and Today go through the week writer when it's theirs (switch
`week_writer`): the sheet's answer is the newest note about their days, the card is the
weeks it wrote, and when it can't write them nothing is saved and the answer says so.

The model's answer is given here as the plain data it returns (a stand-in gateway); the
model itself is exercised by the live scenarios (tag life_days)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app import clock
from app.coach import week_writer
from app.coach.week_writer import WriterDay, WriterOut, WriterWorkout
from app.models import PlannedEvent, SessionStatus
from tests.test_planned_events import _api_plan, catalog, client  # noqa: F401  (fixtures)


class Model:
    """Answers like the writer's model: `answer(pool, asked)` builds its WriterOut."""

    def __init__(self, answer):
        self.answer = answer
        self.asked: list[str] = []

    def is_offline(self, _feature) -> bool:
        return False

    def complete_json(self, **kw):
        self.asked.append(kw["messages"][-1]["content"])
        return self.answer(), None


@pytest.fixture
def writer(client, monkeypatch):  # noqa: F811
    from app.container import get_container

    c = get_container()

    def use(answer):
        m = Model(answer)
        monkeypatch.setattr(c, "gateway", m)
        return m
    return use


def _posted(user_id):
    """The coach's last message in their chat, once the background job ended."""
    from app.coach import week_jobs
    from app.coach.feed import MAIN_CONVERSATION_ID
    from app.container import get_container
    from app.tenancy import conversation_key

    week_jobs.wait()
    return get_container().repo.get_messages(conversation_key(user_id, MAIN_CONVERSATION_ID))[-1]


def _pool(plan):
    today = clock.today()
    first = today - timedelta(days=today.weekday())
    last = first + timedelta(days=7 * week_writer.WEEKS - 1)
    return week_writer._pool(plan, first, last, today)


def _target(plan):
    """An open workout a few days ahead (not today: the day must be ahead)."""
    today = clock.today()
    return min((s for s in _pool(plan).values() if s.date > today), key=lambda s: s.date)


def _off_answer(plan, s):
    pool = _pool(plan)
    return lambda: WriterOut(
        days=[WriterDay(date=s.date.isoformat(), kind="off", label="Trip")],
        workouts=[WriterWorkout(id=x.id, date=None if x.id == s.id else x.date.isoformat())
                  for x in pool.values()],
        summary="Your week is set around your trip.")


def test_a_day_off_from_the_plan_screen_is_written_in_the_background(client, writer):  # noqa: F811
    """The sheet closes at once ("On it"); the weeks are written after, saved with Undo,
    and the coach posts the week in the chat with the change card."""
    from app.container import get_container

    plan = _api_plan(4)
    s = _target(plan)
    m = writer(_off_answer(plan, s))
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "Trip", "date": s.date.isoformat(), "unavailable": True})
    assert r.status_code == 200, r.text
    said = _posted(plan.user_id)
    # The sheet's answer reached the model as their words, dates spelled out.
    assert f"I can't train on {s.date:%A} {s.date.isoformat()}" in m.asked[-1]
    saved = get_container().repo.get_plan(plan.id)
    assert saved is not None
    assert saved.day_notes[-1].said.startswith("(on the Plan screen) I can't train")
    assert [e.activity for e in saved.events] == ["Trip"]
    assert next(x for x in saved.all_sessions() if x.id == s.id).status == SessionStatus.skipped
    assert said.content == "Your week is set around your trip."
    assert said.card is not None and said.card["applied"] is True
    assert [c["session_id"] for c in said.card["changes"]] == [s.id]


@pytest.mark.parametrize(("kit", "said"), [
    (["dumbbells", "machines"], "training with: dumbbell, machine"),
    ("dumbbells", "training with: dumbbell"),  # one answer, as older phones send it
])
def test_everything_there_reaches_the_writer(client, writer, kit, said):  # noqa: F811
    plan = _api_plan(4)
    s = _target(plan)
    m = writer(_off_answer(plan, s))
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "Away", "date": s.date.isoformat(), "kit": kit})
    assert r.status_code == 200, r.text
    _posted(plan.user_id)
    assert said in m.asked[-1]


def test_when_the_writer_gives_up_nothing_is_saved_and_it_says_so(client, writer):  # noqa: F811
    from app.container import get_container

    plan = _api_plan(4)
    s = _target(plan)
    pool = _pool(plan)
    # The answer keeps a workout on the day they can't train.
    writer(lambda: WriterOut(
        days=[WriterDay(date=s.date.isoformat(), kind="off")],
        workouts=[WriterWorkout(id=x.id, date=x.date.isoformat()) for x in pool.values()],
        summary="x"))
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "Trip", "date": s.date.isoformat(), "unavailable": True})
    assert r.status_code == 200
    said = _posted(plan.user_id)
    assert "nothing has changed" in said.content and said.card is None
    saved = get_container().repo.get_plan(plan.id)
    assert saved is not None and saved.version == plan.version
    assert not saved.events and not saved.day_notes


def test_taking_back_written_days_writes_the_weeks_again(client, writer):  # noqa: F811
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    s = _target(plan)
    writer(_off_answer(plan, s))
    client.post(f"/plans/{plan.id}/events", json={
        "activity": "Trip", "date": s.date.isoformat(), "unavailable": True})
    _posted(plan.user_id)
    now = c.repo.get_plan(plan.id)
    assert now is not None
    assert next(x for x in now.all_sessions() if x.id == s.id).status == SessionStatus.skipped
    [trip] = now.events
    # "I'm not away after all": off at once; the newest note takes the day back and the
    # model puts the workout back on its day.
    pool = _pool(now)
    m = writer(lambda: WriterOut(
        workouts=[WriterWorkout(id=x.id, date=(x.base_date or x.date).isoformat())
                  for x in pool.values()], summary="Back to your usual week."))
    r = client.delete(f"/plans/{plan.id}/events/{trip.id}")
    assert r.status_code == 200, r.text
    assert not r.json()["events"]
    assert _posted(plan.user_id).content == "Back to your usual week."
    assert "Forget what I said about Trip" in m.asked[-1]
    after = c.repo.get_plan(plan.id)
    assert after is not None and not after.events
    back = next(x for x in after.all_sessions() if x.id == s.id)
    assert (back.status, back.date) == (SessionStatus.planned, s.date)


def test_days_saved_before_the_writer_become_notes(client, writer):  # noqa: F811
    from app.coach import change_commit, event_service, plan_service
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    s = _target(plan)

    def _add(p):
        p.events.append(PlannedEvent(date=s.date, activity="Wedding", unavailable=True))
        p.version += 1
    plan = plan_service.update_plan(c.repo, plan.id, _add)
    m = writer(_off_answer(plan, s))
    # The next time their weeks are written, whatever they said this time.
    w = event_service.write_days(c.repo, c.catalog, c.gateway, c.turns, plan.user_id, plan, "")
    change_commit.commit(c.repo, c.catalog, plan.user_id, event_service.preview_out(w),
                         before=w.before)
    # The old day is one of their notes now, so the model writes it again.
    assert f"I can't train on {s.date:%A} {s.date.isoformat()} (Wedding)" in m.asked[-1]
    saved = c.repo.get_plan(plan.id)
    assert saved is not None
    assert all(e.note == "written" for e in saved.events)
    assert next(x for x in saved.all_sessions() if x.id == s.id).status \
        == SessionStatus.skipped


def test_a_trip_further_ahead_makes_it_write_that_far():
    plan_day = clock.today()
    first = plan_day - timedelta(days=plan_day.weekday())
    far = first + timedelta(days=7 * 6 + 2)
    e = PlannedEvent(date=far, end_date=far + timedelta(days=3), activity="Lyon",
                     equipment=["dumbbells"])
    assert week_writer.note_for(e) == (
        f"(on the Plan screen) I'm away, training with: dumbbells from {far:%A} "
        f"{far.isoformat()} to {far + timedelta(days=3):%A} "
        f"{(far + timedelta(days=3)).isoformat()} (Lyon).")


def test_in_chat_the_reply_is_on_it_and_the_week_comes_after(client, writer):  # noqa: F811
    """No wait in the chat: the tool queues the weeks and the reply says "On it"; the
    week the writer wrote is posted after."""
    from app.coach.tools import ToolContext, _tool_plan_event
    from app.container import get_container
    from app.models import SINGLE_USER_ID

    c = get_container()
    plan = _api_plan(4)
    s = _target(plan)
    m = writer(_off_answer(plan, s))
    ctx = ToolContext(repo=c.repo, catalog=c.catalog, memory=None, user_id=SINGLE_USER_ID,
                      conversation_id="main", plan_provider=lambda: plan, gateway=m,
                      message=f"I can't train on {s.date:%A}")
    out = _tool_plan_event({"activity": "busy", "date": s.date.isoformat(),
                            "unavailable": True}, ctx)
    assert out["ok"] is True and out["queued"] is True
    said = _posted(plan.user_id)
    assert said.content == "Your week is set around your trip." and said.card is not None
    assert f"I can't train on {s.date:%A}" in m.asked[-1]


def test_the_equipment_question_goes_with_its_card(client, writer):  # noqa: F811
    """Away with no equipment said: the post asks what they'll have, and its answers are
    about the trip on the card, so they go once the trip is undone."""
    plan = _api_plan(4)
    s = _target(plan)
    pool = _pool(plan)
    writer(lambda: WriterOut(
        days=[WriterDay(date=s.date.isoformat(), kind="equipment", equipment=["nothing"])],
        workouts=[WriterWorkout(id=x.id, date=x.date.isoformat()) for x in pool.values()],
        ask_equipment=True, summary="You train where you are that day."))
    r = client.post(f"/plans/{plan.id}/events", json={
        "activity": "Trip", "date": s.date.isoformat(), "equipment": ["nothing"]})
    assert r.status_code == 200, r.text
    said = _posted(plan.user_id)
    assert said.card is not None
    assert said.quick_replies and all(q["card"] is True for q in said.quick_replies)


def test_no_workout_goes_before_the_day_they_train_next(client, writer):  # noqa: F811
    """"I'll run tomorrow, next workout on <day>": a workout placed on a day between is sent
    back, whatever that day holds, and those days are kept free on the plan."""
    from app.container import get_container

    plan = _api_plan(4)
    pool = _pool(plan)
    today = clock.today()
    ahead = sorted((x for x in pool.values() if x.date > today), key=lambda x: x.date)
    early, nxt = ahead[:2], ahead[2].date
    run = today + timedelta(days=1)

    def answer(first_try):
        return WriterOut(
            next_workout=nxt.isoformat(),
            days=[WriterDay(date=run.isoformat(), kind="sport", label="run")],
            workouts=[WriterWorkout(id=x.id, date=None if x in early and not (
                first_try and x is early[0]) else (run if x in early else x.date).isoformat())
                      for x in pool.values()],
            summary="You run tomorrow, and your next workout is after that.")
    answers = [answer(True), answer(False)]
    m = writer(lambda: answers.pop(0))
    client.post(f"/plans/{plan.id}/events", json={
        "activity": "Run", "date": run.isoformat()})
    said = _posted(plan.user_id)
    assert len(m.asked) == 2 and f"before {nxt.isoformat()}" in m.asked[-1]
    saved = get_container().repo.get_plan(plan.id)
    assert saved is not None
    assert not [x for x in saved.all_sessions() if today < x.date < nxt
                and x.status == SessionStatus.planned]
    d = run + timedelta(days=1)
    while d < nxt:
        assert any(e.covers(d) and e.unavailable for e in saved.events), d
        d += timedelta(days=1)
    assert [e.unavailable for e in saved.events if e.covers(run)] == [False]
    assert said.card is not None


def test_days_already_over_stay_and_never_head_the_card(client, writer):  # noqa: F811
    from app.coach import plan_service
    from app.container import get_container

    c = get_container()
    plan = _api_plan(4)
    s = _target(plan)
    past = clock.today() - timedelta(days=1)

    def _add(p):
        p.events.append(PlannedEvent(date=past, activity="Lyon", equipment=["dumbbells"],
                                     note="written"))
        p.version += 1
    plan = plan_service.update_plan(c.repo, plan.id, _add)
    off = _off_answer(plan, s)

    def answer():
        out = off()
        out.days.insert(0, WriterDay(date=past.isoformat(), kind="equipment",
                                     equipment=["dumbbells"], label="Lyon again"))
        return out
    writer(answer)
    client.post(f"/plans/{plan.id}/events", json={
        "activity": "Trip", "date": s.date.isoformat(), "unavailable": True})
    said = _posted(plan.user_id)
    assert said.card is not None and said.card["event"]["date"] == s.date.isoformat()
    saved = c.repo.get_plan(plan.id)
    assert saved is not None
    assert [e.activity for e in saved.events] == ["Lyon", "Trip"]


def test_one_message_naming_several_days_is_written_once(client, writer):  # noqa: F811
    from app.coach.feed import MAIN_CONVERSATION_ID
    from app.coach.tools import ToolContext, _tool_plan_event
    from app.container import get_container
    from app.tenancy import conversation_key

    c = get_container()
    plan = _api_plan(4)
    s = _target(plan)
    m = writer(_off_answer(plan, s))
    ctx = ToolContext(repo=c.repo, catalog=c.catalog, memory=None, user_id=plan.user_id,
                      conversation_id="main", plan_provider=lambda: plan, gateway=m,
                      message="A run tomorrow, then no training for two days")
    key = conversation_key(plan.user_id, MAIN_CONVERSATION_ID)
    before = len(c.repo.get_messages(key))
    with c.turns.turn(plan.user_id):
        for args in ({"activity": "run", "day": "tomorrow"},
                     {"activity": "busy", "date": s.date.isoformat(), "unavailable": True}):
            assert _tool_plan_event(args, ctx)["ok"] is True
    _posted(plan.user_id)
    assert len(m.asked) == 1
    assert len(c.repo.get_messages(key)) == before + 1
