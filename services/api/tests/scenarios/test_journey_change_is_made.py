"""Journey — the coach makes the change; there is no Apply step (DESIGN.md §7, §8).

Thib, 2026-12-05: "either the app works and does what I ask, in which case I don't need to
validate it, or it doesn't and I'm not going to use it." A change the coach proposes in a
chat turn is saved with its reply (app/coach/change_commit.py), still through the plan
checks and the version check, and its card carries Undo, which puts the plan back exactly
while nothing else has changed it.
"""

from __future__ import annotations

from app.coach import change_commit, pending_proposal, reply_guard
from app.coach.orchestrator import _latest_plan
from app.coach.schemas import AdaptPreviewOut
from app.models import SINGLE_USER_ID

from .harness import Scenario
from .test_journey_named_day_edit import _ctx, _more_sets, _tomorrow_and_later


def _proposed(s: Scenario, message: str = "Make tomorrow harder") -> tuple[str, AdaptPreviewOut]:
    from app.coach import tools

    tomorrow, _ = _tomorrow_and_later(s)
    out = tools.execute_tool("propose_plan_change", _more_sets(s, tomorrow), _ctx(s, message))
    assert out["ok"] and out["applicable"], out
    # What the model reads: the change is saved with its reply, nothing to tap.
    note = tools.for_model("propose_plan_change", out)["note"]
    assert "saved" in note and "Apply" not in note
    return tomorrow, AdaptPreviewOut(**{k: v for k, v in out.items()
                                         if k in AdaptPreviewOut.model_fields})


def _sets(s: Scenario, session_id: str) -> list[int]:
    plan = _latest_plan(s.container.repo, SINGLE_USER_ID)
    assert plan is not None
    session = next(x for x in plan.all_sessions() if x.id == session_id)
    return [p.sets for p in session.prescriptions]


def test_a_change_is_saved_and_undo_puts_the_plan_back(scenario):
    s: Scenario = scenario("steady_intermediate")
    tomorrow, preview = _proposed(s)
    repo = s.container.repo
    before = _sets(s, tomorrow)
    version = _latest_plan(repo, SINGLE_USER_ID).version  # type: ignore[union-attr]

    saved = change_commit.commit(repo, s.container.catalog, SINGLE_USER_ID, preview)
    assert saved is not None and saved.applied
    assert saved.expected_version == version + 1
    after = _sets(s, tomorrow)
    assert sum(after) > sum(before), (before, after)

    # The coach's next turn knows it is in the plan.
    user = repo.get_user_model(SINGLE_USER_ID)
    plan = _latest_plan(repo, SINGLE_USER_ID)
    assert plan is not None
    note = pending_proposal.context_note(user, plan)
    assert note and "saved in the plan" in note

    # An older card (another version) can't undo this change.
    stale = s.client.post(f"/plans/{saved.plan_id}/undo", params={"version": version})
    assert stale.status_code == 409
    r = s.client.post(f"/plans/{saved.plan_id}/undo", params={"version": saved.expected_version})
    assert r.status_code == 200, r.text
    assert r.json()["version"] == version + 2  # a new version, never a rewind
    assert _sets(s, tomorrow) == before
    note = pending_proposal.context_note(repo.get_user_model(SINGLE_USER_ID),
                                         _latest_plan(repo, SINGLE_USER_ID))  # type: ignore[arg-type]
    assert note and "Undo" in note and "NOT in the plan" in note

    # Undo once: a second tap has nothing to put back.
    again = s.client.post(f"/plans/{saved.plan_id}/undo")
    assert again.status_code == 409
    assert "Ask your coach" in again.json()["detail"]["message"]


def test_undo_is_refused_once_the_plan_has_changed_since(scenario):
    from app.coach import plan_service

    s: Scenario = scenario("steady_intermediate")
    tomorrow, preview = _proposed(s)
    repo = s.container.repo
    saved = change_commit.commit(repo, s.container.catalog, SINGLE_USER_ID, preview)
    assert saved is not None

    def _bump(p) -> None:  # another writer (a sync, a logged workout)
        p.version += 1

    plan_service.update_plan(repo, saved.plan_id, _bump)
    changed = _sets(s, tomorrow)
    r = s.client.post(f"/plans/{saved.plan_id}/undo")
    assert r.status_code == 409 and r.json()["detail"]["reason"] == "undo_changed"
    assert _sets(s, tomorrow) == changed  # nothing overwritten


def test_a_change_meeting_a_concurrent_write_is_checked_again_and_saved(scenario):
    from app.coach import plan_service

    s: Scenario = scenario("steady_intermediate")
    tomorrow, preview = _proposed(s)
    repo = s.container.repo
    before = _sets(s, tomorrow)

    def _bump(p) -> None:
        p.version += 1

    plan_service.update_plan(repo, preview.plan_id, _bump)
    saved = change_commit.commit(repo, s.container.catalog, SINGLE_USER_ID, preview)
    assert saved is not None and saved.applied
    assert sum(_sets(s, tomorrow)) > sum(before)


def test_a_reply_that_asks_to_tap_apply_is_rewritten():
    reply = "I've added a set to tomorrow's first two lifts. Tap **Apply** to lock it in."
    assert reply_guard.next_step(reply, has_card=True, nudged=False, acted=set()) == "apply_nudge"
    assert reply_guard.next_step(reply, has_card=True, nudged=True, acted=set()) == "checks_replace"
    assert "Apply" not in reply_guard.checks_reply({"applicable": True, "ops": [{}]})
