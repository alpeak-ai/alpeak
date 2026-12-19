"""An ask outside training gets a plain answer, not a reply about the plan
(live chat 2026-12-05: "plan my vacation to Greece" got "I didn't mean to change
anything, no new card was coming", and a recipe ask got a reminder about yesterday's
applied move tacked on).

- An offer that waits on the athlete ("tell me your dates and I'll move your workouts")
  claims no change, so it gets no nudge (app/coach/reply_guard.py).
- Every app note the coach answers after says the answer goes to the athlete.
- The note about the coach's last saved change rides only the athlete's next message."""

from datetime import UTC, datetime, timedelta

from app.coach import pending_proposal, reply_guard
from app.models import Plan, UserModel


def test_an_offer_that_waits_on_the_athlete_claims_no_change():
    for offer in (
        "I can't plan trips, but tell me your dates and I'll move your workouts around them.",
        "If you'll be away, I'll adjust your plan around it.",
        "Let me know which days you're gone and I'll move the sessions.",
        "Dis-moi tes dates et je vais déplacer tes séances.",
        "Si tu pars, je vais adapter ton plan.",
    ):
        assert not reply_guard.claims_change(offer), offer


def test_a_change_promised_for_now_still_claims_one():
    for claim in (
        "I'll move Friday's workout to Saturday.",
        "Sure. I'll swap the deadlifts out of Monday's session.",
        "Got it, tell me how it feels. I'll move Friday's workout to Saturday.",
        "Je vais déplacer ta séance de vendredi à samedi.",
    ):
        assert reply_guard.claims_change(claim), claim


def test_every_nudge_says_the_answer_goes_to_the_athlete():
    for note in (reply_guard.NUDGE, reply_guard.ASKED_NUDGE, reply_guard.BLOCKED_NUDGE, reply_guard.APPLY_NUDGE,
                 reply_guard.CHECKS_NUDGE, reply_guard.BLANK_NUDGE, reply_guard.EFFORT_NUDGE,
                 reply_guard.left_out_nudge(["Thursday is unchanged."])):
        assert note.endswith(reply_guard.TO_ATHLETE)


def test_the_saved_change_note_rides_only_the_next_message():
    plan = Plan(title="Strength")
    user = UserModel()
    pending_proposal.applied(user, plan.id, ["Moved Saturday's workout to Friday"])
    saved_at = datetime.fromisoformat(user.pending_proposal["applied_at"])

    # The next message: the one before it was the ask that made the change.
    ask = saved_at - timedelta(seconds=20)
    note = pending_proposal.context_note(user, plan, earlier_message_at=ask)
    assert note and "Moved Saturday's workout to Friday" in note
    # Naive times from the database are UTC.
    assert pending_proposal.context_note(user, plan,
                                         earlier_message_at=ask.replace(tzinfo=None))

    # A message later: the athlete has written since the change, so it's no longer news.
    since = saved_at + timedelta(minutes=1)
    assert pending_proposal.context_note(user, plan, earlier_message_at=since) is None
    assert pending_proposal.context_note(
        user, plan, earlier_message_at=since.astimezone(UTC).replace(tzinfo=None)) is None
