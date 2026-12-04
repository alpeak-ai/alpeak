"""Journey — "that exercise is too hard" about a proposal still on screen (DESIGN.md §7, §8).

The live failure on 0.6.0: the coach proposed two extra sessions (Thursday, Saturday), one
with a One Arm Chin-Up. The athlete answered "One arm chin up is too difficult" and the
coach replied "I started working on that — let me pull it together and get back to you",
with the generic check-in chips under it. That line was the tool loop's out-of-rounds
fallback: the proposed sessions aren't in the plan until Apply, so they had no ids the
coach could address; every swap was dropped as an unknown id and the model kept retrying
until it ran out of rounds.

Now the proposal on screen is remembered: its extra sessions show in get_plan and in the
working set with their ids, an edit aimed at them comes back as a revised card, and a loop
that still runs out of rounds says what went wrong instead of promising to get back.
"""

from __future__ import annotations

from datetime import date, timedelta

from app.coach import quick_replies
from app.coach.orchestrator import _out_of_rounds_reply, _schedule_reply
from app.coach.pending_proposal import context_note
from app.coach.planner import is_expert_level
from app.coach.schemas import AdaptPreviewOut
from app.models import Plan
from app.models.user import SINGLE_USER_ID

from .harness import Scenario


def _propose_two_extras(s: Scenario) -> tuple[dict, dict]:
    s.connect_garmin()
    s.declare_intake()
    plan = s.build_plan(starts_in_weeks=2)
    today = date.today()
    preview = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "date": (today + timedelta(days=1)).isoformat()},
        {"action": "add_session", "date": (today + timedelta(days=3)).isoformat()},
    ]})
    assert preview["applicable"] and len(preview["ops"]) == 2, preview
    return plan, preview


def _user(s: Scenario):
    return s.container.repo.get_user_model(SINGLE_USER_ID)


def test_swapping_an_exercise_in_a_proposed_session_revises_the_card(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, first = _propose_two_extras(s)
    thursday = first["ops"][0]["new_session"]
    target = thursday["prescriptions"][-1]

    # The coach can see the proposed sessions, marked as not applied, with their ids.
    seen = s.coach_tool("get_plan", {})
    (pending,) = [x for x in seen["upcoming"]["sessions"] if x["session_id"] == thursday["id"]]
    assert pending["pending"]
    assert target["id"] in {p["prescription_id"] for p in pending["prescriptions"]}
    note = context_note(_user(s), Plan.model_validate(s.plan(plan["id"])))
    assert note is not None and target["id"] in note and "NOT applied" in note

    # "That one is too hard": a swap on the proposed session's prescription.
    revised = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "swap", "session_id": thursday["id"], "prescription_id": target["id"]},
    ]})

    assert revised["ok"] and revised["applicable"], revised
    assert revised["dropped"] == []
    assert [op["op"] for op in revised["ops"]] == ["add_session", "add_session"]
    new_thursday = revised["ops"][0]["new_session"]
    names = [p["display_name"] for p in new_thursday["prescriptions"]]
    assert target["display_name"] not in names
    assert names[:-1] == [p["display_name"] for p in thursday["prescriptions"]][:-1]
    assert revised["ops"][0]["new_display_name"] == ", ".join(names)
    assert revised["ops"][1] == first["ops"][1], "Saturday is carried over untouched"
    assert revised["revised"] and target["display_name"] in revised["revised"][0]

    reply = _schedule_reply(revised, [])
    assert "updated the proposal" in reply and target["display_name"] in reply
    assert "tap **Apply**" in reply
    card = AdaptPreviewOut(**{k: v for k, v in revised.items() if k in AdaptPreviewOut.model_fields})
    chips = quick_replies.build(model_labels=[], plan_diff=card)
    assert [(c.action, c.card) for c in chips] == [("send", True)]

    # Apply the revised card: the plan gets both sessions with the swap made, and the
    # pending proposal is gone.
    assert s.apply(plan["id"], revised).status_code == 200
    after = s.plan(plan["id"])
    (applied,) = [x for x in s.sessions(after) if x["id"] == thursday["id"]]
    assert [p["display_name"] for p in applied["prescriptions"]] == names
    assert (_user(s).pending_proposal or {}).get("applied_at"), "only the applied note is left"
    assert s.report(plan["id"])["issues"] == []


def test_dropping_or_replacing_a_proposed_day(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, first = _propose_two_extras(s)
    thursday, saturday = (op["new_session"] for op in first["ops"])

    # "Make Thursday upper body instead": a new add_session on the proposed day replaces it.
    upper = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "add_session", "date": thursday["date"], "focus": "upper_body"},
    ]})
    assert upper["applicable"] and upper["dropped"] == [], upper
    by_date = {op["new_date"]: op["new_session"] for op in upper["ops"]}
    assert sorted(by_date) == [thursday["date"], saturday["date"]]
    assert by_date[thursday["date"]]["focus"] == "upper_body"
    assert by_date[saturday["date"]]["id"] == saturday["id"]

    # "Skip Saturday": only the remaining extra session is left on the card.
    fewer = s.coach_tool("propose_plan_change", {"ops": [
        {"action": "skip_session", "session_id": saturday["id"]},
    ]})
    assert fewer["applicable"], fewer
    assert [op["new_date"] for op in fewer["ops"]] == [thursday["date"]]
    assert any("Dropped" in r for r in fewer["revised"])
    assert s.plan(plan["id"])["version"] == plan["version"], "still only a proposal"


def test_a_proposal_goes_stale_once_the_plan_changes(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, first = _propose_two_extras(s)
    assert s.apply(plan["id"], first).status_code == 200

    # Applied: its sessions are real now, and nothing is "pending" any more; the coach
    # is only told it was applied.
    seen = s.coach_tool("get_plan", {})
    assert not any("pending" in x for x in seen["upcoming"]["sessions"])
    note = context_note(_user(s), Plan.model_validate(s.plan(plan["id"])))
    assert note is not None and note.startswith("The athlete tapped Apply")
    assert "NOT applied" not in note


def test_extra_sessions_never_prescribe_expert_skills_to_an_intermediate(scenario):
    s: Scenario = scenario("steady_intermediate")
    plan, first = _propose_two_extras(s)
    picked = [
        s.exercise(p["exercise_id"])
        for op in first["ops"] for p in op["new_session"]["prescriptions"]
    ] + [s.exercise(p["exercise_id"]) for x in s.sessions(plan) for p in x["prescriptions"]]
    assert picked and not [e.name for e in picked if is_expert_level(e)]


def test_running_out_of_rounds_says_what_went_wrong():
    reply = _out_of_rounds_reply(None, [{
        "tool": "propose_plan_change", "ok": True, "ops": [],
        "dropped": ["swap: unknown prescription_id 'p-1'"],
    }])
    text, labels = quick_replies.split_trailer(reply)
    assert "get back to you" not in text
    assert "nothing has changed" in text
    assert "prescription_id" not in text and "What went wrong" not in text
    assert labels == ["Show me the plan", "Never mind"]


def test_out_of_rounds_reasons_are_worded_for_the_athlete():
    """Coach eval `knee_lunges` (2026-11-26): the tool's model-facing reasons were pasted
    into the reply, tool names and "the athlete" included."""
    reply = _out_of_rounds_reply(None, [{
        "tool": "propose_plan_change", "ok": True, "ops": [],
        "dropped": [
            "set_exercises: unknown or past session_id '2026-11-27-full_body'",
            "left out Trap Bar Deadlift (Friday 4 Dec): loads the knee the athlete needs to protect",
            ("'Step-Up (Low)' isn't in the exercise catalog (Friday 4 Dec); closest: Dumbbell "
            "Step-Up (find_exercises lists real names)"),
            "Friday 4 Dec: nothing to change",
        ],
    }])
    text, _ = quick_replies.split_trailer(reply)
    assert "find_exercises" not in text and "session_id" not in text
    assert "the athlete" not in text and "nothing to change" not in text
    assert "loads the knee you need to protect" in text and "closest: Dumbbell Step-Up" in text



def test_scheduled_change_reply_rewords_what_was_not_changed():
    """Coach evals forearms_fried / change_my_plan (2026-11-26): "Not changed:" lines
    pasted the tool's notes, tool names included."""
    reply = _schedule_reply({"applicable": True, "ops": [], "dropped": [
        "set_exercises: give the exercises",
        ("'Bodyweight Glute Bridge' isn't in the exercise catalog (Thursday 26 Nov); closest: "
        "Barbell Glute Bridge (find_exercises lists real names)"),
    ]}, [])
    assert "set_exercises" not in reply and "find_exercises" not in reply
    assert "give the exercises" not in reply
    assert "Not changed: 'Bodyweight Glute Bridge' isn't in the exercise catalog" in reply


def test_out_of_rounds_never_claims_a_change_on_a_card_that_isnt_shown():
    """Live tests, 2026-12-03: the loop ran out on a card the checks blocked, and its
    rationale ("I've made Friday upper body") went out as the reply, with no card under it."""
    from app.coach.schemas import AdaptPreviewOut

    blocked = AdaptPreviewOut(
        plan_id="p", loop="short", scope="session", rationale="I've made Friday upper body.",
        ops=[{"op": "set_exercises"}], applicable=False,
        blocked_why="I can't make that change as it is: it would mean too many hard sets.")
    reply = _out_of_rounds_reply(blocked, [])
    assert "I've made" not in reply and "too many hard sets" in reply
    shown = blocked.model_copy(update={"applicable": True})
    assert _out_of_rounds_reply(shown, []) == "I've made Friday upper body."
