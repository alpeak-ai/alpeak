"""Contextual quick replies for the Coach chat (app/coach/quick_replies.py, DESIGN.md §8).

The chips answer the coach's last message: a proposal card gets Apply / Keep card actions,
the model's own `Quick replies:` line is parsed and stripped from the reply, and nothing
usable means an empty list (the client then shows its static check-in chips)."""

from __future__ import annotations

from app.coach import quick_replies as qr
from app.coach.intake import IntakeTurn
from app.coach.orchestrator import Orchestrator
from app.coach.schemas import AdaptPreviewOut, ChatResponse


def _preview(*ops: str, applicable: bool = True) -> AdaptPreviewOut:
    return AdaptPreviewOut(
        plan_id="p1",
        loop="short",
        scope="session",
        rationale="",
        ops=[{"op": o, "rationale": "x"} for o in ops],
        applicable=applicable,
        rejected_reason=None if applicable else "too much volume",
        new_issues=[],
        expected_version=1,
    )


def _labels(replies: list[qr.QuickReply]) -> list[tuple[str, str]]:
    return [(r.label, r.action) for r in replies]


class TestSplitTrailer:
    def test_trailer_is_parsed_and_stripped(self):
        text, labels = qr.split_trailer(
            "Want to train Thursday or Saturday?\n\nQuick replies: Thursday | Saturday | Neither works"
        )
        assert text == "Want to train Thursday or Saturday?"
        assert labels == ["Thursday", "Saturday", "Neither works"]

    def test_markdown_decorated_trailer_and_quotes(self):
        text, labels = qr.split_trailer(
            'Done.\n**Quick replies:** "Sounds good" | `Make it shorter` | [Why?]'
        )
        assert text == "Done."
        assert labels == ["Sounds good", "Make it shorter", "Why?"]

    def test_no_trailer_leaves_reply_alone(self):
        assert qr.split_trailer("Rest well tonight.") == ("Rest well tonight.", [])

    def test_trailer_tacked_onto_the_last_sentence(self):
        text, labels = qr.split_trailer(
            "Monday's session is now hinge-free. Tap **Apply** to lock it in. quick replies: "
            "Apply | No change | Explain why"
        )
        assert text == "Monday's session is now hinge-free. Tap **Apply** to lock it in."
        assert labels == ["Apply", "No change", "Explain why"]

    def test_the_words_mid_sentence_are_not_a_trailer(self):
        reply = "I can add quick replies: no, that's not a thing."
        assert qr.split_trailer(reply) == (reply, [])

    def test_only_the_last_trailer_counts_and_all_are_removed(self):
        text, labels = qr.split_trailer("a\nQuick replies: x | y\nb\nquick replies: z")
        assert text == "a\n\nb"
        assert labels == ["z"]

    def test_labels_are_deduped_capped_and_too_long_dropped(self):
        long = "this is a very long suggested reply that nobody would tap on a phone"
        _, labels = qr.split_trailer(f"Hi\nQuick replies: Yes | yes. | {long} | No | Maybe | Later")
        assert labels == ["Yes", "No", "Maybe"]


class TestBuild:
    def test_a_card_gets_one_chip_about_it_never_its_own_buttons(self):
        """The card has Apply and Dismiss; chips repeating them are noise.
        Every chip on a card turn is about the card, so the app hides it once the card is
        applied or dismissed ("Pick another day" after Apply made no sense)."""
        out = qr.build(plan_diff=_preview("move_session"))
        assert _labels(out) == [("Another day instead", "send")]
        assert all(r.card for r in out)

    def test_the_chip_follows_the_op(self):
        assert qr.build(plan_diff=_preview("swap_exercise"))[0].label == "Show other options"
        assert qr.build(plan_diff=_preview("adjust_sets"))[0].label == "Why this change?"
        assert qr.build(plan_diff=_preview("add_session"))[0].label == "Another day instead"

    def test_model_labels_replace_the_generic_chip_and_never_repeat_the_buttons(self):
        out = qr.build(
            plan_diff=_preview("add_session"),
            model_labels=["Make it Saturday", "Apply it", "Keep the plan", "Shorter please",
                          "Dismiss", "x"],
        )
        assert _labels(out) == [("Make it Saturday", "send"), ("Shorter please", "send"),
                                ("x", "send")]
        assert all(r.card for r in out)
        assert not any(r.action in ("apply", "dismiss") for r in out)

    def test_a_card_that_cant_be_applied_has_no_chips(self):
        # It isn't shown at all (the reply says why and what else works).
        assert qr.build(plan_diff=_preview("add_session", applicable=False)) == []

    def test_chips_without_a_card_are_not_card_chips(self):
        out = qr.build(model_labels=["Thursday", "Saturday"])
        assert not any(r.card for r in out)

    def test_recap_card_carries_the_build_button_not_a_chip(self):
        # "Build my plan" is the recap card's own action (app/coach/onboarding.py).
        assert qr.build(awaiting_build=True) == []

    def test_new_plan_offers_sync_only_when_an_app_is_connected(self):
        first = ("See my first workout", "open_today")
        assert _labels(qr.build(created_plan=True)) == [
            first, ("More variety", "send"), ("Exercises I like", "starter")]
        assert _labels(qr.build(created_plan=True, can_sync=True)) == [
            first, ("Sync", "sync"), ("More variety", "send"), ("Exercises I like", "starter"),
        ]
        labels = " ".join(r.label for r in qr.build(created_plan=True)).lower()
        assert "garmin" not in labels

    def test_model_only_labels_pass_through_and_typed_apply_is_dropped(self):
        out = qr.build(model_labels=["Thursday", "Apply it", "Saturday"])
        assert _labels(out) == [("Thursday", "send"), ("Saturday", "send")]

    def test_nothing_known_means_empty_so_client_falls_back(self):
        assert qr.build() == []
        assert qr.build(plan_diff=_preview()) == []  # a card with no ops shows nothing


class TestWiring:
    def test_chat_response_carries_quick_replies(self):
        r = ChatResponse(
            conversation_id="c", reply="hi",
            quick_replies=qr.build(created_plan=True, can_sync=True),
        )
        dumped = r.model_dump()
        assert dumped["quick_replies"][1] == {"label": "Sync", "action": "sync", "card": False}
        assert ChatResponse(conversation_id="c", reply="hi").quick_replies == []

    def test_intake_schema_accepts_quick_replies(self):
        t = IntakeTurn.model_validate({"reply": "How many days?", "quick_replies": ["3", "4"]})
        assert t.quick_replies == ["3", "4"]
        assert IntakeTurn.model_validate({"reply": "x"}).quick_replies == []

    def test_tool_loop_prompt_asks_for_the_trailer(self):
        from types import SimpleNamespace

        from app.models import UserModel

        orch = Orchestrator.__new__(Orchestrator)
        prefix = orch._stable_prefix(
            UserModel(user_id="u"), SimpleNamespace(prefix="", semantic_snapshot="")
        )
        assert qr.TRAILER_INSTRUCTION in prefix
        # …and what the model writes back in that format is what split_trailer parses.
        assert qr.split_trailer("ok\nQuick replies: a | b")[1] == ["a", "b"]


def test_a_logged_workout_gets_its_way_there():
    """A reply that logged a workout (log_session / log_extra_workout) carries the chip that
    opens that day on Today, named the way people say the day."""
    from datetime import date, timedelta

    from app import clock, i18n
    from app.coach import orchestrator

    today = clock.today()
    assert qr.logged_reply(today, today).label == "See today's workout"
    assert qr.logged_reply(today - timedelta(days=1), today).label == "See yesterday's workout"
    earlier = today - timedelta(days=3)
    chip = qr.logged_reply(earlier, today)
    assert chip.label == f"See {i18n.day_name(earlier)}'s workout"
    assert (chip.action, chip.day) == ("open_day", earlier.isoformat())
    with i18n.use("fr"):
        assert qr.logged_reply(today, today).label != "See today's workout"

    # First among the chips, before the model's own suggestions.
    built = qr.build(model_labels=["Thanks"], logged=chip)
    assert built[0] == chip and built[1].label == "Thanks"

    # The turn's log tool sets the day; nothing logged, no chip.
    token = orchestrator._LOGGED_DAY.set(earlier.isoformat())
    try:
        assert orchestrator._logged_chip() == chip
    finally:
        orchestrator._LOGGED_DAY.reset(token)
    assert orchestrator._logged_chip() is None
    assert date.fromisoformat(chip.day or "") == earlier
