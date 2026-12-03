"""The model's reading of what the athlete said (app/coach/heard.py), routed in code.

Plan doc "Coach that acts on everything athletes say", PR 2. The model's part is pinned in
the live layers (tests/integration/test_heard_live.py, the `heard_*` coaching evals); here
is everything code does with a reading: quotes checked against the message, body regions
mapped to the app's own, pain and denials turned into flags, never-list asks in any wording.
"""

from __future__ import annotations

from app.coach import heard, safety
from app.coach.conversation_analyzer import MessageAnalysis
from app.coach.heard import Heard


def _h(kind: str, quote: str, **kw) -> Heard:
    return Heard.model_validate({"kind": kind, "quote": quote, **kw})


class TestQuotes:
    def test_only_the_athletes_own_words_count(self):
        msg = "My left knee's been a bit off since Sunday, nothing else."
        items = [_h("pain", "left knee's been a bit off", region="knee"),
                 _h("injury", "torn ACL", region="knee"),  # not in the message
                 _h("pain", "")]
        assert [h.quote for h in heard.quoted(items, msg)] == ["left knee's been a bit off"]

    def test_case_and_punctuation_dont_matter_but_words_do(self):
        msg = "Honestly, I CAN'T stand lunges!"
        assert heard.quoted([_h("never", "i can't stand lunges")], msg)
        assert not heard.quoted([_h("never", "i can stand lunges")], msg)
        assert not heard.quoted([_h("never", "stand lung")], msg), "whole words only"

    def test_accents_the_athlete_left_out_dont_matter(self):
        """Live eval 2026-12-03: the model quoted "déménagement" for a typed
        "demenagement", and the lower-back pain was dropped."""
        msg = "J'ai mal au bas du dos depuis un demenagement, vas-y doucement"
        items = [_h("pain", "J'ai mal au bas du dos depuis un déménagement",
                    region="lower back")]
        assert heard.quoted(items, msg) == items
        assert heard.quoted([_h("never", "Épaule")], "mon epaule me fait mal")


class TestRegions:
    def test_the_models_body_words_map_to_the_apps_regions(self):
        assert heard.regions(_h("pain", "my Achilles feels off", region="Achilles")) == ("ankle",)
        assert heard.regions(_h("pain", "rotator cuff", region="rotator cuff")) == ("shoulder",)
        assert heard.regions(_h("pain", "sciatica again")) == ("lower back",)
        assert heard.regions(_h("pain", "my knee is killing me")) == ("knee",)

    def test_an_unknown_region_stores_nothing(self):
        assert heard.regions(_h("pain", "something feels off")) == ()


class TestBodyFlags:
    def test_nothing_hurts_is_no_flag(self):
        items = [_h("all_clear", "nothing hurts")]
        assert heard.body_flags(items) == []
        assert heard.denies_pain(items)

    def test_loose_pain_words_are_pain_with_the_region(self):
        flags = heard.body_flags([_h("pain", "my knee is killing me", region="knee")])
        assert [(f.kind, f.body_parts) for f in flags] == [("pain", ("knee",))]
        assert flags[0].message == safety.flag_for("pain", ()).message

    def test_injury_and_soreness_keep_their_own_kind(self):
        assert [f.kind for f in heard.body_flags(
            [_h("injury", "herniated disc", region="lower back")])] == ["injury"]
        sore = heard.body_flags([_h("soreness", "legs are sore from Sunday", region="legs")])
        assert [(f.kind, f.body_parts) for f in sore] == [("soreness", ("legs",))]

    def test_soreness_with_no_region_protects_nothing(self):
        assert heard.body_flags([_h("soreness", "a bit sore")]) == []

    def test_pain_and_soreness_in_one_message_protect_both_as_pain(self):
        flags = heard.body_flags([_h("soreness", "legs are sore", region="legs"),
                                  _h("pain", "my shoulder hurts", region="shoulder")])
        assert len(flags) == 1 and flags[0].kind == "pain"
        assert set(flags[0].body_parts) == {"shoulder", "legs"}

    def test_a_denial_next_to_real_pain_is_not_a_denial(self):
        items = [_h("all_clear", "no injuries"), _h("pain", "knee aches", region="knee")]
        assert not heard.denies_pain(items)
        assert heard.body_flags(items)[0].body_parts == ("knee",)


class TestNeverAndDislikes:
    def test_never_in_any_wording_lands_on_the_never_lists(self):
        kinds, exercises = heard.never_asks([
            _h("never", "I can't stand lunges", exercise="Lunges"),
            _h("never", "no more barbells please", equipment="barbells"),
            _h("never", "I hate leg day"),  # names nothing: sets nothing
        ])
        assert kinds == ["barbell"] and exercises == ["lunges"]

    def test_a_dislike_is_softer_than_never(self):
        items = [_h("dislike", "not a big fan of dips", exercise="dips")]
        assert heard.never_asks(items) == ([], [])
        assert heard.dislikes(items) == ["dips"]


class TestTheReading:
    def test_loose_model_output_is_coerced_not_rejected(self):
        m = MessageAnalysis.model_validate({
            "raw_text": "x", "entities": None, "plan_request": "Change Plan",
            "heard": [{"kind": "Schedule note", "quote": "Fridays I'm wiped", "side": "LEFT",
                       "severity": "terrible"}, "junk"],
        })
        assert m.plan_request == "change_plan"
        assert [(h.kind, h.side, h.severity) for h in m.heard] == [
            ("schedule_note", "left", None)]

    def test_an_unknown_kind_is_other_and_the_app_decides_read_ok(self):
        m = MessageAnalysis.model_validate({"raw_text": "x", "read_ok": True,
                                            "heard": [{"kind": "vibes", "quote": "x"}]})
        assert m.heard[0].kind == "other"
        # The analyzer sets read_ok itself after parsing; a fresh fallback is not read.
        assert MessageAnalysis(raw_text="x").read_ok is False


class TestChestPainReadByTheModel:
    def test_chest_pain_in_any_words_is_a_red_flag(self):
        """The keyword check runs first; a reading in other words gets the same medical
        reply (orchestrator: red_flags.from_body_flags on the model's flags)."""
        from app.coach import red_flags

        flags = heard.body_flags([_h("pain", "a tight feeling behind my sternum",
                                     region="sternum")])
        red = red_flags.from_body_flags(flags)
        assert red is not None and red.kind == "medical"

    def test_a_sore_chest_from_bench_is_not(self):
        from app.coach import red_flags

        flags = heard.body_flags([_h("soreness", "chest is sore from bench", region="chest")])
        assert red_flags.from_body_flags(flags) is None


def test_setup_says_only_the_injury_line():
    """Before the first plan, the pain and soreness lines would promise plan swaps that
    don't exist yet (live eval 2026-11-28); the injury line's advice still holds."""
    from app.coach.orchestrator import _setup_flag_lines

    sore, pain = safety.flag_for("soreness", ("lower back",)), safety.flag_for("pain", ("knee",))
    injury = safety.flag_for("injury", ("shoulder",))
    assert _setup_flag_lines([sore, pain]) == ""
    assert _setup_flag_lines([sore, injury]) == injury.message


def test_near_words_for_effort_are_read():
    from app.coach.heard import Heard

    for word, want in (("light", "lighter"), ("easier", "lighter"), ("lighter", "lighter"),
                       ("heavier", "harder"), ("sideways", None)):
        h = Heard.model_validate({"kind": "schedule_note", "quote": "x", "effort": word})
        assert h.effort == want, word
