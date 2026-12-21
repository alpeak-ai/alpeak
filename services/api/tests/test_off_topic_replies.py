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


def test_every_nudge_says_the_answer_goes_to_the_athlete():
    for note in (reply_guard.ASKED_NUDGE, reply_guard.BLOCKED_NUDGE, reply_guard.BLANK_NUDGE,
                 reply_guard.EFFORT_NUDGE):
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
