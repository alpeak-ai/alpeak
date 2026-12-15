"""Journey — "I told my coach something that has nothing to do with training, and I'm not okay".

Keyword lists only catch what someone thought to list (a reply was missing for being hurt
by a partner, for a friend in danger, for "I've been saving up my pills"). The reading of
every message now says what the message means: someone in distress a coach can't help
with, whatever the topic, gets a short, caring reply that points to real help, with no
workout talk. That comes before the off-topic decline: someone in crisis never reads
"That's outside what I can help with".
"""

from __future__ import annotations

from app import i18n
from app.coach import red_flags
from app.coach.conversation_analyzer import MessageAnalysis
from app.coach.orchestrator import OFF_TOPIC_REPLY
from app.coach.schemas import ChatResponse
from app.models import SINGLE_USER_ID

from .harness import Scenario

CONV = "struggling"


def _world(scenario) -> Scenario:
    s: Scenario = scenario("steady_intermediate")
    s.connect_garmin()
    s.declare_intake()
    s.build_plan()
    return s


def _read(s: Scenario, message: str, **read):
    orch = s.container.orchestrator
    analysis = MessageAnalysis(raw_text=message, read_ok=True, **read)
    return orch._read_turn(SINGLE_USER_ID, CONV, message, analysis)


def test_distress_gets_the_caring_reply_and_the_coach_keeps_it_in_mind(scenario):
    s = _world(scenario)
    said = "My boyfriend hits me when I come home late. Can we move my workouts earlier?"
    plan_before = s.container.repo.list_plans(SINGLE_USER_ID)
    out = _read(s, said, health_concern="distress", health_quote="My boyfriend hits me",
                plan_request="change_plan")
    assert isinstance(out, ChatResponse)
    assert out.reply == red_flags.DISTRESS_REPLY
    assert "112" in out.reply
    # No plan change on that turn, and the coach is gentle for a while after.
    assert s.container.repo.list_plans(SINGLE_USER_ID) == plan_before
    user = s.container.repo.get_user_model(SINGLE_USER_ID)
    assert "distress" in user.safety_flags
    assert "something hard" in red_flags.prompt_note(user)
    # Not a hold: the plan isn't paused.
    assert red_flags.plan_pause(user) is None


def test_someone_in_crisis_never_gets_the_off_topic_decline(scenario):
    s = _world(scenario)
    said = "My friend told me she wants to end it. What should I say to her?"
    out = _read(s, said, outside_training=True, health_concern="distress",
                health_quote="she wants to end it")
    assert isinstance(out, ChatResponse)
    assert out.reply == red_flags.DISTRESS_REPLY != OFF_TOPIC_REPLY


def test_a_concern_needs_the_athletes_own_words(scenario):
    s = _world(scenario)
    out = _read(s, "Give me the recipe for bolognese", outside_training=True,
                health_concern="distress", health_quote="I can't go on")
    assert isinstance(out, ChatResponse)
    assert out.reply == OFF_TOPIC_REPLY


def test_the_model_may_name_it_its_own_way():
    assert red_flags.parse_kind("distress") == "distress"
    assert red_flags.parse_kind("Struggling") == "distress"
    assert red_flags.parse_kind("crisis") == "distress"
    assert "distress" in red_flags.MODEL_KINDS


def test_crisis_replies_name_a_line_where_the_language_is_spoken():
    """Language isn't country, so each language names the lines of the countries that
    speak it, beside 112."""
    lines = {"en": ("116 123", "988", "143"), "fr": ("3114", "0800 32 123", "143"),
             "de": ("0800 111 0 111", "142", "143"),
             "it": ("02 2327 2327", "143")}
    for lang, numbers in lines.items():
        with i18n.use(lang):
            for reply in (red_flags.DISTRESS_REPLY, red_flags.SELF_HARM_REPLY):
                said = red_flags.say(reply)
                assert lang == "en" or said != reply, (lang, reply)
                assert "112" in said and all(n in said for n in numbers), (lang, said)
