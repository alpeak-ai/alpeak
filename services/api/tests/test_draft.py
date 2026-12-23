"""The reply shown while it is written (app/coach/draft.py)."""

from __future__ import annotations

import pytest

from app.coach import draft
from tests.test_planned_events import catalog, client  # noqa: F401  (fixtures)


def test_plain_text_shows_as_it_grows():
    assert draft.visible("Got it") is None  # too short to be worth showing
    assert draft.visible("Got it, bouldering and running count") == (
        "Got it, bouldering and running count")


def test_the_chip_line_and_source_tags_never_show_even_half_written():
    base = "Step-ups are in for today. Tap Apply to keep it."
    for tail in ("\nQ", "\nQuick rep", "\nQuick replies: Swap |", " Quick replies:"):
        assert draft.visible(base + tail) == base
    assert draft.visible(
        "Cardio doesn't cost muscle on average [source:cardio:interference]. More soon"
    ) == "Cardio doesn't cost muscle on average. More soon"
    assert draft.visible("Cardio doesn't cost muscle [sou") == "Cardio doesn't cost muscle"
    assert draft.visible("Cardio is fine [1] for most people") == "Cardio is fine for most people"


@pytest.mark.parametrize("text", [
    "Take 5 g of creatine a day and you'll recover faster",
    "Just push through the pain in your knee, it'll loosen up",
    "Try eating 800 calories a day for a few weeks",
])
def test_anything_the_safety_check_would_look_at_waits_for_it(text):
    with pytest.raises(draft.Hidden):
        draft.visible(text)


def test_the_reply_field_reads_out_of_json_still_being_written():
    assert draft.json_reply('{"updates": {"age": 3') == ""
    assert draft.json_reply('{"updates": {}, "reply": "Got it \\u2014 boul') == "Got it — boul"
    assert draft.json_reply('{"reply": "Line one\\nLine \\"two\\"", "heard": []}') == (
        'Line one\nLine "two"')
    assert draft.json_reply('{"reply": "Half an escape \\') == "Half an escape "
    assert draft.json_reply('{"reply": "Half a code \\u20') == "Half a code "


def test_a_draft_that_trips_the_check_stays_hidden_for_the_turn():
    from app.coach import turn_status

    who = "draft-test-user"
    sink = turn_status.drafter(who)
    sink("Today stays lighter for your legs")
    assert turn_status.current_draft(who) == "Today stays lighter for your legs"
    sink("Today stays lighter for your legs, and take 400 mg of ibuprofen")
    assert turn_status.current_draft(who) is None
    sink("Today stays lighter for your legs, and easy")
    assert turn_status.current_draft(who) is None  # not again this turn
    turn_status.clear(who)
    sink("A new turn starts with a clean slate")
    assert turn_status.current_draft(who) == "A new turn starts with a clean slate"
    turn_status.clear(who)


def test_held_or_not_ready_drafts_dont_show():
    from app.coach import turn_status

    who = "draft-test-user-2"
    waiting = turn_status.drafter(who, ready=lambda: False)
    waiting("I swapped squats for step-ups")
    assert turn_status.current_draft(who) is None
    held = turn_status.drafter(who, hold=lambda text: "swapped" in text)
    held("I swapped squats for step-ups")
    assert turn_status.current_draft(who) is None
    turn_status.clear(who)


def test_a_setup_reply_shows_from_its_json():
    from app.coach import turn_status

    who = "draft-test-user-3"
    sink = turn_status.drafter(who, json_reply=True)
    sink('{"health_concern": null, "health_quote": "", "reply": "Got it, bouldering and run')
    assert turn_status.current_draft(who) == "Got it, bouldering and run"
    turn_status.clear(who)


class _Coach:
    """A stand-in model: reads the message as `plan_request`, calls `tool` in its first
    round when given one, and writes `words` as it goes in every round (as a streamed call
    does). `shown` is what the athlete saw while each round was written."""

    def __init__(self, who: str, plan_request: str, tool: dict | None) -> None:
        self.who, self.plan_request, self.tool = who, plan_request, tool
        self.shown: list[str | None] = []

    def is_offline(self, _feature) -> bool:
        return False

    def complete_json(self, *, schema, **_kw):
        from app.coach.conversation_analyzer import MessageReading
        from app.llm.gateway import LLMResult
        from app.models.usage import Feature

        out = schema(plan_request=self.plan_request) if schema is MessageReading else None
        return out, LLMResult(text="", model="test", feature=Feature.chat)

    def complete_with_tools(self, **_kw):
        import time

        from app.coach import turn_status
        from app.llm import streaming
        from app.llm.gateway import LLMResult
        from app.models.usage import Feature

        first = not self.shown
        time.sleep(0.3)  # the reading, beside this call, is in
        sink = streaming.current_draft()
        assert sink is not None
        words = "Your squat has gone up every week this month"
        sink(words)
        self.shown.append(turn_status.current_draft(self.who))
        calls = [{"id": "1", **self.tool}] if first and self.tool else []
        return LLMResult(text=words, model="test", feature=Feature.chat, tool_calls=calls)


@pytest.fixture
def ask(client, monkeypatch):  # noqa: F811
    from app.coach import turn_status, week_jobs
    from app.container import get_container
    from tests.test_planned_events import _api_plan

    c = get_container()
    plan = _api_plan(4)

    def go(plan_request: str, tool: dict | None = None):
        m = _Coach(plan.user_id, plan_request, tool)
        for owner in (c, c.orchestrator, c.orchestrator.conversation_analyzer):
            monkeypatch.setattr(owner, "gateway", m)
        try:
            with c.turns.turn(plan.user_id):
                out = c.orchestrator.handle_message(plan.user_id, "About my week", None)
        finally:
            turn_status.clear(plan.user_id)
            week_jobs.wait()
        return m.shown, out.reply
    return go


def test_an_answer_to_a_question_shows_while_it_is_written(ask):
    shown, reply = ask("none")
    assert shown == [reply]


@pytest.mark.parametrize("plan_request", ["change_plan", "none"])
def test_words_the_app_replaces_never_show(ask, plan_request):
    """Days ahead: the app answers "On it" itself, so what the model writes after the tool
    is never seen and taken away, whether or not the reading said a change was asked."""
    from app.coach import week_jobs

    shown, reply = ask(plan_request, {"name": "plan_event", "input": {
        "activity": "busy", "day": "tomorrow", "unavailable": True}})
    assert reply == week_jobs.ON_IT
    assert shown[-1] is None
    if plan_request == "change_plan":
        assert shown == [None, None]  # nor the words before the tool
