"""The reply shown while it is written (app/coach/draft.py)."""

from __future__ import annotations

import pytest

from app.coach import draft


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
