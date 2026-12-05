"""An ask outside training gets a plain answer, not a reply about the plan
(live chat 2026-12-05: "plan my vacation to Greece" got "I didn't mean to change
anything, no new card was coming", and a recipe ask got a reminder about yesterday's
applied move tacked on).

- An offer that waits on the athlete ("tell me your dates and I'll move your workouts")
  claims no change, so it gets no nudge (app/coach/reply_guard.py).
- Every app note the coach answers after says the answer goes to the athlete.
- The note about an applied card rides only the athlete's first message after Apply."""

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
    for note in (reply_guard.NUDGE, reply_guard.ASKED_NUDGE, reply_guard.BLOCKED_NUDGE,
                 reply_guard.CHECKS_NUDGE, reply_guard.BLANK_NUDGE,
                 reply_guard.left_out_nudge(["Thursday is unchanged."])):
        assert note.endswith(reply_guard.TO_ATHLETE)


def test_the_applied_note_rides_only_the_first_message_after_apply():
    plan = Plan(title="Strength")
    user = UserModel()
    pending_proposal.applied(user, plan.id, ["Moved Saturday's workout to Friday"])
    applied_at = datetime.fromisoformat(user.pending_proposal["applied_at"])

    before = applied_at - timedelta(minutes=5)  # the coach's reply with the card
    note = pending_proposal.context_note(user, plan, last_coach_at=before)
    assert note and "Moved Saturday's workout to Friday" in note
    # Naive times from the database are UTC.
    assert pending_proposal.context_note(user, plan,
                                         last_coach_at=before.replace(tzinfo=None))

    after = applied_at + timedelta(minutes=1)  # the coach has answered since
    assert pending_proposal.context_note(user, plan, last_coach_at=after) is None
    assert pending_proposal.context_note(
        user, plan, last_coach_at=after.astimezone(UTC).replace(tzinfo=None)) is None
