"""Explaining the plan from its decision trace (DESIGN.md §10, roadmap PR 6).

Real planner, real catalog, real rule book: the `explain` tool answers "why?" with the
reasons the planner recorded, resolves what the coach names (an id, an invented id, an
exercise as the athlete said it, a day), and keeps research out unless asked.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

from app import rulebook
from app.coach import explain, planner
from app.coach.orchestrator import _reasons
from app.coach.schemas import ChatResponse
from app.coach.tools import ToolContext, execute_tool
from app.coach.trace import note_change
from app.data.exercise_db import get_catalog
from app.data.repository import InMemoryRepository
from app.models import SINGLE_USER_ID, UserModel

CATALOG = get_catalog()
TODAY = date(2026, 11, 25)  # a Wednesday; the block starts Monday 30 Nov
GEAR = ["barbell", "dumbbell", "cable", "machine", "body only"]


def _plan():
    u = UserModel(days_per_week=3, goals=["hypertrophy"], equipment=GEAR)
    return planner.generate_plan(u, CATALOG, start=TODAY)


def _first(plan):
    session = plan.blocks[0].weeks[0].sessions[0]
    return session, session.prescriptions[0]


def _ctx(plan, repo=None):
    return ToolContext(
        repo=repo or InMemoryRepository(), catalog=CATALOG, memory=None,
        user_id=SINGLE_USER_ID, conversation_id="conv-1", garmin=None,
        plan_provider=lambda: plan,
    )


class TestResolve:
    def test_a_real_prescription_id(self):
        plan = _plan()
        session, presc = _first(plan)
        t = explain.resolve(plan, prescription_id=presc.id, today=TODAY)
        assert t.about == "exercise" and t.prescription is presc and t.session is session

    def test_an_invented_id_is_read_for_its_words(self):
        plan = _plan()
        session, presc = _first(plan)
        assert presc.display_name == "Barbell Back Squat"
        t = explain.resolve(plan, prescription_id="back_squat_monday_3011", today=TODAY)
        assert t.prescription is presc
        assert t.session is session  # Monday's, not a later week's

    def test_the_exercise_as_the_athlete_named_it_on_a_day(self):
        plan = _plan()
        friday = plan.blocks[0].weeks[0].sessions[2]
        name = friday.prescriptions[0].display_name
        t = explain.resolve(plan, exercise=name.lower() + "s", day="friday", today=TODAY)
        assert t.session is friday and t.prescription is friday.prescriptions[0]

    def test_a_name_alone_is_the_next_session_with_it(self):
        plan = _plan()
        t = explain.resolve(plan, exercise="squats", today=TODAY)
        assert t.prescription is not None and "squat" in t.prescription.display_name.lower()
        assert t.session is not None and t.session.date >= TODAY
        later = [s for s in plan.all_sessions() if s.date < t.session.date and s.date >= TODAY
                 and any("squat" in p.display_name.lower() for p in s.prescriptions)]
        assert not later

    def test_a_day_alone_is_that_session(self):
        plan = _plan()
        monday = plan.blocks[0].weeks[0].sessions[0]
        t = explain.resolve(plan, day="monday", today=TODAY)
        assert t.about == "session" and t.session is monday

    def test_nothing_named_is_the_block(self):
        plan = _plan()
        t = explain.resolve(plan, exercise="", today=TODAY)
        assert t.about == "plan" and t.why == plan.blocks[0].why

    def test_an_unknown_exercise_falls_back_instead_of_guessing(self):
        plan = _plan()
        t = explain.resolve(plan, exercise="zercher carry", today=TODAY)
        assert t.prescription is None


class TestAnswer:
    def test_reasons_are_the_trace_in_plain_words(self):
        plan = _plan()
        _, presc = _first(plan)
        out = explain.answer(plan, prescription_id=presc.id, today=TODAY)
        decided = {r["decided"] for r in out["reasons"]}
        assert {"Why this exercise", "Sets and reps", "Rest"} <= decided
        assert [r["reason"] for r in out["reasons"]] == [w.text for w in presc.why]
        assert all(r["rule"] for r in out["reasons"])
        assert out["session_reasons"], "the session's own reasons come along"
        assert "evidence" not in out, "no research unless asked"
        assert "how_to_answer" in out

    def test_evidence_only_on_request_with_real_sources(self):
        plan = _plan()
        _, presc = _first(plan)
        out = explain.answer(plan, prescription_id=presc.id, with_evidence=True, today=TODAY)
        book = rulebook.get()
        backed = [e for e in out["evidence"] if e.get("claims")]
        assert backed
        years = {str(s.year) for s in book.sources}
        for e in backed:
            for c in e["claims"]:
                assert c["certainty"] in ("low", "moderate", "high")
                assert all(any(y in s for y in years) for s in c["sources"])

    def test_a_convention_says_it_is_practice(self):
        notes = explain.evidence(["dose.hold.v1"])
        assert notes[0]["basis"] == "Coaching practice"
        assert "no study" in notes[0]["note"]

    def test_an_edited_exercise_explains_the_change_not_the_stale_pick(self):
        plan = _plan()
        _, presc = _first(plan)
        note_change(presc, "You asked for dumbbells.", exercise_changed=True)
        out = explain.answer(plan, prescription_id=presc.id, today=TODAY)
        decided = [r["decided"] for r in out["reasons"]]
        assert "Changed since" in decided and "Why this exercise" not in decided
        assert "You asked for dumbbells." in [r["reason"] for r in out["reasons"]]

    def test_an_unnamed_question_gets_the_next_session_too(self):
        """"Why so much rest on my first exercise?" names nothing; the next session's
        reasons are there to answer it from."""
        plan = _plan()
        out = explain.answer(plan, today=TODAY)
        nxt = out["next_session"]
        first = plan.blocks[0].weeks[0].sessions[0]
        assert nxt["session_id"] == first.id
        assert nxt["exercises"][0]["exercise"] == first.prescriptions[0].display_name
        rest = [r for r in nxt["exercises"][0]["reasons"] if r["decided"] == "Rest"]
        assert rest and "2:30" in rest[0]["reason"]
        assert len(json.dumps(out)) < 8_000, "fits the explain tool-result budget"

    def test_a_deload_week_says_so(self):
        plan = _plan()
        deload = next(w for w in plan.blocks[0].weeks if w.is_deload)
        out = explain.answer(plan, session_id=deload.sessions[0].id, today=TODAY)
        assert "lighter week" in out["week"]

    def test_a_session_with_no_trace_is_told_not_to_invent_one(self):
        plan = _plan()
        session, _ = _first(plan)
        session.why = []
        out = explain.answer(plan, session_id=session.id, today=TODAY)
        assert "don't invent" in out["note"]


class TestTool:
    def test_why_question_answers_from_the_trace(self):
        plan = _plan()
        out = execute_tool("explain", {"question": "why squats on monday?", "exercise": "squats",
                                       "day": "monday"}, _ctx(plan))
        assert out["ok"] and out["plan"]["about"] == "exercise"
        assert "answer" not in out, "a targeted why-question needs no profile dump"

    def test_profile_question_keeps_the_profile_answer(self):
        plan = _plan()
        out = execute_tool("explain", {"question": "what do you know about me?",
                                       "about": "profile"}, _ctx(plan))
        assert "plan" not in out and "Active plan" in out["answer"]

    def test_untargeted_question_gets_block_reasons_and_profile(self):
        plan = _plan()
        out = execute_tool("explain", {"question": "why this plan?"}, _ctx(plan))
        assert out["plan"]["about"] == "plan" and out["answer"]
        decided = {r["decided"] for r in out["plan"]["reasons"]}
        assert {"Goal", "How often", "Which days"} <= decided

    def test_bad_ids_never_error(self):
        plan = _plan()
        out = execute_tool("explain", {"session_id": "nope", "prescription_id": "x_1"},
                           _ctx(plan))
        assert out["ok"]


class TestReplyChips:
    def test_reasons_are_real_rules_once_without_the_edit_marker(self):
        plan = _plan()
        _, presc = _first(plan)
        note_change(presc, "swap", exercise_changed=False)
        out = explain.answer(plan, prescription_id=presc.id, today=TODAY)
        ids = explain.rule_ids(out) + ["no.such.v1"] + explain.rule_ids(out)
        chips = _reasons(ids)
        assert chips and len({c.rule for c in chips}) == len(chips) <= 6
        assert all(not c.rule.startswith("change.") for c in chips)
        book = rulebook.get()
        assert all(book.rule(c.rule).title == c.title for c in chips)

    def test_chat_response_defaults_to_no_reasons(self):
        assert ChatResponse(conversation_id="c", reply="hi").reasons == []


def test_plan_api_carries_the_trace():
    """The app reads `why` straight off the plan."""
    plan = _plan()
    dumped = plan.model_dump(mode="json")
    block = dumped["blocks"][0]
    assert block["why"] and block["weeks"][0]["sessions"][0]["why"]
    assert block["weeks"][0]["sessions"][0]["prescriptions"][0]["why"][0]["rule"]
    assert TODAY + timedelta(days=5) == plan.blocks[0].weeks[0].sessions[0].date
