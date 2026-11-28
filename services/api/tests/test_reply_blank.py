"""A coach reply that is only scaffolding (chip line, source tags) is blank to the athlete
and gets one more round (app/coach/reply_guard.py; coach eval `never_squats`)."""

from app.coach import reply_guard


def test_scaffolding_only_reply_is_blank():
    assert reply_guard.is_blank("")
    assert reply_guard.is_blank("Quick replies: Yes | No")
    assert reply_guard.is_blank("[source:science-core:volume] \nQuick replies: Tell me more")
    assert reply_guard.is_blank("  …  ")


def test_reply_with_words_is_not_blank():
    assert not reply_guard.is_blank("Yes, start with goblet squats. [source:science-core:x]")
    assert not reply_guard.is_blank("Sure.\nQuick replies: Add it | Not now")
