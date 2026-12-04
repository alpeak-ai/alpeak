"""Integration tests against the REAL LLM provider (marker `llm`).

Skipped unless LLM_PROVIDER + the matching API key are set. Run with:

    uv sync --extra llm
    uv run pytest -m llm tests/integration/test_llm_live.py

What is pinned here (mechanics, not prose — model wording is fuzzy):
- `complete` returns a real model reply, metered with real tokens/cost;
- `complete_json` parses+validates a structured output into a schema;
- `complete_with_tools` runs a real tool-calling turn, and a second round on its own
  tool-call history (per-provider wire translation, app/llm/messages.py);
- keyless, the gateway refuses to answer (no stub) — see tests/test_usage_metering.py;
- the full chat spine over HTTP with a real key: onboarding asks questions, an explicit
  build request creates a plan, a pain report yields a validated plan-diff preview that
  applies with a version bump, and the spend shows up in GET /usage.
"""

from __future__ import annotations

import itertools
import os
import re

import pytest
from pydantic import BaseModel

pytestmark = pytest.mark.llm

from app.config import Settings
from app.llm.gateway import LLMGateway
from app.models import Feature


def _gateway(recorded=None) -> LLMGateway:
    # Settings reads the real key from the environment / .env
    return LLMGateway(Settings(), record_usage=(recorded.append if recorded is not None else None))


class TestLiveGateway:
    def test_complete_returns_real_metered_reply(self):
        recorded: list = []
        gw = _gateway(recorded)
        assert not gw.is_offline()
        res = gw.complete(
            messages=[{"role": "user", "content": "Reply with exactly: pong"}],
            feature=Feature.chat,
            max_tokens=64,
        )
        assert res.text.strip()
        assert not res.offline
        assert res.model and res.model != "stub"
        assert res.tokens_in > 0 and res.tokens_out > 0
        assert len(recorded) == 1
        ev = recorded[0]
        assert ev.feature is Feature.chat
        assert ev.tokens_in == res.tokens_in and ev.tokens_out == res.tokens_out
        assert ev.cost_usd >= 0.0

    def test_a_reply_streams_its_text_as_it_is_written(self):
        """Mistral calls are streamed (app/llm/streaming.py): the draft sink sees the
        text grow, and the result says when the first words came."""
        from app.llm import streaming

        gw = _gateway()
        if gw.settings.llm_provider != "mistral":
            pytest.skip("streaming is wired for Mistral")
        seen: list[str] = []
        with streaming.drafting(seen.append):
            res = gw.complete(
                messages=[{"role": "user", "content": "Count from one to twenty in words."}],
                feature=Feature.chat, max_tokens=200,
            )
        assert seen and seen[-1] == res.text
        assert len(seen) > 1 and all(b.startswith(a) for a, b in itertools.pairwise(seen))
        assert 0 < res.first_chunk_ms and res.tokens_out > 0 and res.attempts >= 1

    def test_complete_json_validates_into_schema(self):
        class Answer(BaseModel):
            word: str
            n: int

        gw = _gateway()
        parsed, res = gw.complete_json(
            schema=Answer,
            messages=[{"role": "user", "content": 'Answer with {"word": "pong", "n": 1}'}],
            feature=Feature.intake,
            max_tokens=256,
        )
        assert parsed is not None
        assert parsed.word == "pong" and parsed.n == 1
        assert not res.offline

    def test_complete_with_tools_real_turn(self):
        gw = _gateway()
        res = gw.complete_with_tools(
            messages=[{"role": "user", "content": "Call the ping tool."}],
            system="You have one tool: ping. Use it.",
            tools=[{
                "name": "ping",
                "description": "Ping the server.",
                "input_schema": {"type": "object", "properties": {}},
            }],
            feature=Feature.chat,
            max_tokens=512,
        )
        assert not res.offline
        assert isinstance(res.tool_calls, list)

    def test_tool_loop_second_round_accepts_its_own_history(self):
        """Regression: round 2 resends round 1's tool call + result; each provider must
        accept that history (the Mistral SDK rejected the neutral tool-call shape)."""
        import json

        from app.llm import messages as wire

        gw = _gateway()
        tools = [{
            "name": "get_weight",
            "description": "Return the athlete's body weight in kg.",
            "input_schema": {"type": "object", "properties": {}},
        }]
        msgs: list[dict] = [
            {"role": "system", "content": "Working context: the athlete is called Sam."},
            {"role": "user", "content": "What is my body weight? Use the get_weight tool."},
        ]
        system = "You are a coach. Always call get_weight before answering about weight."
        first = gw.complete_with_tools(
            messages=msgs, system=system, tools=tools, feature=Feature.chat, max_tokens=512
        )
        assert first.tool_calls, "the model should call get_weight"
        msgs.append(wire.assistant_turn(first.text, first.tool_calls))
        for call in first.tool_calls:
            msgs.append(wire.tool_result_turn(call, json.dumps({"kg": 81.5})))
        second = gw.complete_with_tools(
            messages=msgs, system=system, tools=tools, feature=Feature.chat, max_tokens=512
        )
        assert not second.offline
        assert second.text.strip() or second.tool_calls


class TestLiveChatSpine:
    def test_status_reports_online_with_real_key(self, live_client):
        body = live_client.get("/chat/status").json()
        assert body["available"] is True
        assert body["reason"] == "ok"
        assert body["llm_offline"] is False

    def test_onboarding_then_explicit_build_creates_plan(self, live_client):
        convo = None

        def send(msg: str) -> dict:
            nonlocal convo
            r = live_client.post("/chat", json={"message": msg, "conversation_id": convo})
            assert r.status_code == 200, r.text
            body = r.json()
            convo = body["conversation_id"]
            assert body["reply"].strip(), "the real coach must reply"
            return body

        body = send("Hi! I want to build muscle and get stronger, about 3x a week.")
        # The app asks the next missing question itself, one at a time.
        assert body["question"] is not None
        assert body["reply"].endswith(body["question"]["text"])
        body = send("I'm a beginner, I only have dumbbells at home, no injuries, "
                    "workouts around 45 minutes, any days are fine.")
        while body["question"] is not None:  # whatever is still missing, by tap
            q = body["question"]
            value = q["preselected"] or [next(c["value"] for c in q["choices"]
                                              if not c["keyboard"] and not c["opens"])]
            r = live_client.post("/chat", json={
                "message": "", "conversation_id": convo,
                "onboarding": {"kind": "answer", "step": q["step"], "values": value},
            })
            body = r.json()
        assert body["recap"] is not None
        body = send("Yes, build it!")
        assert body["created_plan"] is True
        assert body["plan_id"]

        # real spend was metered and is surfaced
        u = live_client.get("/usage").json()
        assert u["event_count"] >= 1
        assert u["total_usd"] > 0.0

    def test_a_long_go_ahead_at_the_recap_builds_the_plan(self, live_client):
        """2026-11-27 eval: a go-ahead too long for the typed shortcut went to the model,
        which answered "Done, your plan is set" and built nothing."""
        r = live_client.post("/chat", json={"message": (
            "I want to build muscle. I've lifted for a few years. I'm 34 and male. 3 days a "
            "week, Monday, Wednesday and Friday, 60 minutes, full gym, and nothing hurts, no "
            "injuries."
        )})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["recap"] is not None, body
        r = live_client.post("/chat", json={
            "message": "That all looks great to me, so let's get started with it!",
            "conversation_id": body["conversation_id"],
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["created_plan"] is True, body["reply"]

    def test_everything_in_one_message_skips_to_the_recap(self, live_client):
        r = live_client.post("/chat", json={"message": (
            "I want to build muscle. I've lifted for a few years. I'm 34 and male. 3 days a "
            "week, Monday, Wednesday and Friday, 60 minutes, full gym, and nothing hurts, no "
            "injuries."
        )})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["question"] is None, f"asked again: {body['question']}"
        recap = body["recap"]
        assert recap is not None
        items = {i["step"]: i["value"] for i in recap["items"]}
        assert items["days_per_week"] == "3 a week (Mon, Wed and Fri)"
        assert items["session_minutes"] == "60 min"
        assert items["injuries"] == "Nothing to note"
        assert (items["age"], items["sex"]) == ("34", "Male")

    def test_question_mid_way_is_answered_then_the_question_repeats(self, live_client):
        r = live_client.post("/chat", json={
            "message": "", "onboarding": {"kind": "answer", "step": "goal",
                                          "values": ["build_muscle"]},
        })
        assert r.json()["question"]["step"] == "experience"
        r = live_client.post("/chat", json={"message": "What's a good split for a beginner?"})
        assert r.status_code == 200, r.text
        body = r.json()
        q = body["question"]
        assert q is not None and q["step"] == "experience", "the current question repeats"
        answer = body["reply"][: -len(q["text"])].strip()
        assert answer, "the coach answers the question first"
        assert body["reply"].endswith(q["text"])
        assert answer.count("?") == 0, f"the model asked its own question: {answer}"
        assert len(answer) < 600, "a line or two, not an essay"

    def test_a_chat_turn_reads_the_message_beside_the_answer(self, live_client):
        """Latency guard (2026-11-30): the reading of the message (Mistral Large, 5-50 s)
        runs beside the coach's answer, not before it, and a plain question stays within
        a generous budget. Server-Timing (app/coach/timing.py) carries the steps."""
        from app.coach.planner import generate_plan
        from app.container import get_container
        from app.data.exercise_db import get_catalog
        from app.models import UserModel
        from app.models.user import ExperienceLevel

        cont = get_container()
        user = UserModel(
            user_id="00000000-0000-0000-0000-000000000001", goals=["build muscle"],
            experience_level=ExperienceLevel.intermediate, days_per_week=3,
            session_minutes=45, equipment=["dumbbell", "bench", "pull-up bar"],
            constraints_asked=True,
        )
        cont.repo.save_user_model(user)
        cont.repo.save_plan(generate_plan(user, get_catalog(), weeks=4))

        r = live_client.post("/chat", json={"message": "Why do I have so many pulling exercises?"})
        assert r.status_code == 200, r.text
        steps = {}
        for metric in r.headers["Server-Timing"].split(", "):
            name, _, rest = metric.partition(";dur=")
            steps.setdefault(name, int(rest.split(";")[0]))
        assert {"analysis", "tools", "total"} <= steps.keys(), steps
        # Beside, not before: the turn takes less than the two one after the other. Only
        # telling when the reading is slow: a reading of a second or so (a fast model) is
        # within the turn's own overhead (context, reply, storing), so it can't show it.
        if steps["analysis"] > 3_000:
            assert steps["total"] < steps["analysis"] + steps["tools"], steps
        assert steps["total"] < 25_000, f"a plain question took {steps['total']} ms: {steps}"

    def test_pain_report_yields_applicable_diff_and_apply_bumps_version(self, live_client):
        from app.coach.planner import generate_plan
        from app.container import get_container
        from app.data.exercise_db import get_catalog
        from app.models import UserModel
        from app.models.user import ExperienceLevel

        cont = get_container()
        user = UserModel(
            user_id="00000000-0000-0000-0000-000000000001",
            goals=["build muscle"],
            experience_level=ExperienceLevel.intermediate,
            days_per_week=3,
            session_minutes=45,
            equipment=["barbell", "dumbbell", "machine", "cable"],
            constraints_asked=True,
        )
        cont.repo.save_user_model(user)
        plan = generate_plan(user, get_catalog(), weeks=4)
        cont.repo.save_plan(plan)
        v0 = plan.version

        r = live_client.post("/chat", json={"message": "My lower back is sore — swap the deadlifts out"})
        assert r.status_code == 200, r.text
        pd = r.json()["plan_diff"]
        assert pd is not None, ("the tool loop should propose a plan change for a pain "
                                f"report: {r.json().get('reply')!r} tools="
                                f"{[(t.get('name'), t.get('ok'), t.get('error') or t.get('detail')) for t in r.json().get('tool_calls') or r.json().get('tools') or []]}")
        assert pd["ops"], "proposal should carry typed ops"
        assert pd["applicable"] is True
        assert pd["expected_version"] == v0
        # contextual chips about the card (never its own Apply/Dismiss buttons), not the
        # static check-in, and the model's "Quick replies:" line never leaks into the reply
        qr = r.json()["quick_replies"]
        assert qr and all(q["card"] and q["action"] == "send" for q in qr)
        assert "quick replies" not in r.json()["reply"].lower()
        # preview only — nothing persisted yet
        assert cont.repo.get_plan(plan.id).version == v0

        r2 = live_client.post(
            f"/plans/{plan.id}/adapt/apply",
            json={
                "loop": pd["loop"], "scope": pd["scope"], "rationale": pd["rationale"],
                "ops": pd["ops"], "expected_version": pd["expected_version"],
            },
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["version"] == v0 + 1

    def test_more_arms_and_shoulders_reshapes_the_session(self, live_client):
        """§7: "a bit more focus on arms and shoulders" must add arm/shoulder hard sets to
        the next session, not only swap presses like for like (the 0.6.1 failure)."""
        from app.coach import safety
        from app.coach.planner import generate_plan
        from app.container import get_container
        from app.data.exercise_db import get_catalog
        from app.models import DiffOp, DiffOpType, PlanDiff, UserModel
        from app.models.user import ExperienceLevel

        cont = get_container()
        catalog = get_catalog()
        user = UserModel(
            user_id="00000000-0000-0000-0000-000000000001",
            goals=["build muscle"],
            experience_level=ExperienceLevel.intermediate,
            days_per_week=3,
            session_minutes=60,
            equipment=["barbell", "dumbbell", "machine", "cable"],
            constraints_asked=True,
        )
        cont.repo.save_user_model(user)
        plan = generate_plan(user, catalog, weeks=4)
        cont.repo.save_plan(plan)

        def arm_shoulder_sets(p) -> int:
            weeks = safety.weekly_volume(p, catalog)
            return sum(weeks[1].get(m, 0) for m in ("biceps", "triceps", "shoulders"))

        r = live_client.post(
            "/chat", json={"message": "A bit more focus on arms and shoulders please"}
        )
        assert r.status_code == 200, r.text
        pd = r.json()["plan_diff"]
        assert pd is not None and pd["ops"] and pd["applicable"], r.json()
        diff = PlanDiff(ops=[DiffOp.model_validate(o) for o in pd["ops"]])
        assert any(
            op.op in (DiffOpType.set_exercises, DiffOpType.add_session) for op in diff.ops
        ), "a change of emphasis should reshape sessions, not only swap"
        from app.coach.adaptation import apply_diff

        before, after = arm_shoulder_sets(plan), arm_shoulder_sets(apply_diff(plan, diff, catalog))
        assert after > before, f"arm+shoulder sets {before} -> {after}: " + " / ".join(
            op.rationale or "" for op in diff.ops
        )

    def test_timed_core_finisher_is_built_as_timed_intervals(self, live_client):
        """§10: "add a core finisher: 1 min leg raises, 30 s pause, 1 min Russian twist,
        30 s pause, 1 min plank" must come back as timed exercises in one circuit with the
        30 s pause, not as a "Core: 8-10 min (time-based)" placeholder (the 0.9.0 failure)."""
        from app.coach.planner import generate_plan
        from app.container import get_container
        from app.data.exercise_db import get_catalog
        from app.models import DiffOp, PlanDiff, UserModel
        from app.models.user import ExperienceLevel

        cont = get_container()
        user = UserModel(
            user_id="00000000-0000-0000-0000-000000000001",
            goals=["build muscle"],
            experience_level=ExperienceLevel.intermediate,
            days_per_week=3,
            session_minutes=75,
            equipment=["barbell", "dumbbell", "machine", "cable"],
            constraints_asked=True,
        )
        cont.repo.save_user_model(user)
        cont.repo.save_plan(generate_plan(user, get_catalog(), weeks=4))

        r = live_client.post("/chat", json={"message": (
            "Add a core finisher at the end of my next workout: 1 min leg raises, 30s "
            "pause, 1 min russian twist, 30s pause, 1 min plank, 3 rounds"
        )})
        assert r.status_code == 200, r.text
        pd = r.json()["plan_diff"]
        assert pd is not None and pd["ops"] and pd["applicable"], r.json()
        diff = PlanDiff(ops=[DiffOp.model_validate(o) for o in pd["ops"]])
        timed = [
            p for op in diff.ops
            for p in (op.new_prescriptions or (op.new_session.prescriptions if op.new_session else []))
            if p.work_seconds
        ]
        assert len(timed) >= 3, [op.rationale for op in diff.ops]
        # The finisher goes last. The 75-min plan's next workout already ends its superset
        # with a 40 s plank, which a full set_exercises list keeps ahead of the finisher.
        finisher = timed[-3:]
        seen = " | ".join(
            f"{p.display_name} {p.sets}x{p.work_seconds}s grp={p.superset_group} "
            f"rest={p.rest_after_seconds}" for p in timed
        ) + " :: " + " / ".join(op.rationale or "" for op in diff.ops)
        assert all(p.work_seconds == 60 for p in finisher), seen
        assert len({p.superset_group for p in finisher}) == 1 and finisher[0].superset_group, seen
        assert finisher[0].rest_after_seconds == 30, seen

    def test_science_question_is_answered_from_the_research_findings(self, live_client):
        """A training-science question in chat is answered from the reviewed research
        findings in the coach's prompt (app/rulebook/findings.py), in plain words: no
        source tags or numbered markers leak through (there is no lookup to cite)."""
        from app.coach.planner import generate_plan
        from app.container import get_container
        from app.data.exercise_db import get_catalog
        from app.models import UserModel
        from app.models.user import ExperienceLevel

        cont = get_container()
        user = UserModel(
            user_id="00000000-0000-0000-0000-000000000001",
            goals=["build muscle"],
            experience_level=ExperienceLevel.intermediate,
            days_per_week=3,
            session_minutes=60,
            equipment=["barbell", "dumbbell", "machine", "cable"],
            constraints_asked=True,
        )
        cont.repo.save_user_model(user)
        cont.repo.save_plan(generate_plan(user, get_catalog(), weeks=4))

        r = live_client.post(
            "/chat",
            json={"message": "When should I take a deload week, and why does it help?"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        reply = body["reply"]
        assert body["citations"] == []
        assert "[source:" not in reply and not re.search(r"\[\d+\]", reply), reply
        # The deload finding: fewer sets (volume) for a week, not stopping.
        assert re.search(r"volume|sets|lighter|reduce|less", reply, re.IGNORECASE), reply

    def test_revising_a_proposal_on_screen_comes_with_a_card(self, live_client):
        """§7/§8, the 0.9.0 failure: with a proposal on screen, "I prefer dumbbells or
        machines over barbells…" got "I've updated the proposal…" with no card. Either a
        card comes with the reply, or the reply doesn't claim a change; and the
        preference is kept as a declared trait."""
        from datetime import date, timedelta

        from app.coach import reply_guard, tools
        from app.coach.orchestrator import _latest_plan
        from app.coach.planner import generate_plan
        from app.container import get_container
        from app.data.exercise_db import get_catalog
        from app.models import UserModel
        from app.models.user import SINGLE_USER_ID, ExperienceLevel

        cont = get_container()
        user = UserModel(
            user_id=SINGLE_USER_ID,
            goals=["build muscle"],
            experience_level=ExperienceLevel.intermediate,
            days_per_week=3,
            session_minutes=60,
            equipment=["barbell", "dumbbell", "machine", "cable"],
            constraints_asked=True,
        )
        cont.repo.save_user_model(user)
        today = date.today()
        cont.repo.save_plan(generate_plan(
            user, get_catalog(), weeks=4,
            start=today - timedelta(days=today.weekday()) + timedelta(weeks=2),
        ))
        ctx = tools.ToolContext(
            repo=cont.repo, catalog=cont.catalog, memory=cont.memory, user_id=SINGLE_USER_ID,
            conversation_id="main", garmin=cont.garmin,
            plan_provider=lambda: _latest_plan(cont.repo, SINGLE_USER_ID),
        )
        first = tools.execute_tool("propose_plan_change", {"ops": [
            {"action": "add_session", "day": "tomorrow", "focus": "upper_body"},
            {"action": "add_session", "date": (today + timedelta(days=3)).isoformat(),
             "focus": "upper_body"},
        ]}, ctx)
        assert first["applicable"] and first["ops"], first

        r = live_client.post("/chat", json={"message": (
            "I prefer dumbbells or machines over barbells. And I also prefer a time-based "
            "core routine at the end of the workout with a few different exercises for "
            "like 8-10 mins"
        )})
        assert r.status_code == 200, r.text
        body = r.json()
        if body["plan_diff"] is None:
            assert not reply_guard.claims_change(body["reply"]), body["reply"]
        traits = {t.key: t for t in cont.repo.list_traits(SINGLE_USER_ID)}
        assert traits["preferred_equipment"].value == ["dumbbell", "machine"]


def _upper_lower_week(*, row_tomorrow: bool = False):
    """Thib's week on 2026-12-01: a lower-body workout tomorrow and the next upper-body
    one three days later (nothing between), or (`row_tomorrow`) the upper-body workout
    tomorrow with a chest-supported dumbbell row in it. Returns (container, plan,
    tomorrow's session id, the other session id)."""
    from datetime import date, timedelta

    from app.coach import ad_hoc
    from app.coach.planner import generate_plan
    from app.container import get_container
    from app.data.exercise_db import get_catalog
    from app.models import SessionStatus, UserModel
    from app.models.user import SINGLE_USER_ID, ExperienceLevel

    cont = get_container()
    catalog = get_catalog()
    user = UserModel(
        user_id=SINGLE_USER_ID, goals=["build muscle"],
        experience_level=ExperienceLevel.intermediate, days_per_week=4, session_minutes=45,
        equipment=["barbell", "dumbbell", "machine", "cable", "pull-up bar", "bench"],
        constraints_asked=True,
    )
    cont.repo.save_user_model(user)
    today = date.today()
    plan = generate_plan(user, catalog, weeks=4, start=today - timedelta(days=today.weekday()))
    upcoming = sorted((s for s in plan.all_sessions()
                       if s.status == SessionStatus.planned and s.date >= today),
                      key=lambda s: s.date)
    upper = next(s for s in upcoming if s.focus == "upper_body")
    lower = next(s for s in upcoming if s.focus == "lower_body")
    first, second = (upper, lower) if row_tomorrow else (lower, upper)
    if row_tomorrow:
        row = next(p for p in first.prescriptions if "Row" in p.display_name)
        ex = catalog.get("chest_supported_db_row")
        assert ex is not None
        row.exercise_id, row.display_name = ex.id, ex.name
    clear = {today + timedelta(days=k) for k in range(5)}
    for s in [*[x for x in plan.all_sessions() if x.date in clear], first, second]:
        ad_hoc.remove_session(plan, s.id)
    first.date, second.date = today + timedelta(days=1), today + timedelta(days=4)
    ad_hoc.place_session(plan, first)
    ad_hoc.place_session(plan, second)
    cont.repo.save_plan(plan)
    return cont, plan, first.id, second.id


def _edited(pd: dict | None) -> set[str]:
    return {op.get("session_id") for op in (pd or {}).get("ops") or [] if op.get("session_id")}


class TestLiveNamedDays:
    """Live, 2026-12-01: "push harder tomorrow on upper body" (tomorrow a leg day) came
    back as more sets on the next upper-body day, and "extra upper body tomorrow" as
    "pick another day". The day the athlete names is the day that changes."""

    def test_harder_tomorrow_on_upper_body_changes_tomorrow(self, live_client):
        _, _, tomorrow, other = _upper_lower_week()
        r = live_client.post("/chat", json={
            "message": "I just want to push harder tomorrow on upper body"})
        assert r.status_code == 200, r.text
        body = r.json()
        edited = _edited(body["plan_diff"])
        assert other not in edited, ("changed the other day's workout, not tomorrow's: "
                                     f"{body['reply']!r}")
        if body["plan_diff"] is None:  # asking which they mean is fine; refusing isn't
            assert "?" in body["reply"], body["reply"]
        else:
            assert tomorrow in edited and body["plan_diff"]["applicable"], body

    def test_extra_upper_body_tomorrow_is_not_sent_to_another_day(self, live_client):
        _, _, tomorrow, _ = _upper_lower_week()
        r = live_client.post("/chat", json={"message": "I'd like to extra upper body tomorrow"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert "another day" not in body["reply"].lower(), body["reply"]
        if body["plan_diff"] is None:
            assert "?" in body["reply"], body["reply"]
        else:
            assert tomorrow in _edited(body["plan_diff"]), body

    def test_harder_tomorrow_keeps_out_the_exercise_they_prefer_not_to_do(self, live_client):
        from app.coach import log_correction
        from app.models.user import SINGLE_USER_ID

        cont, plan, tomorrow, _ = _upper_lower_week(row_tomorrow=True)
        log_correction.record_preference(
            cont.repo, cont.catalog, SINGLE_USER_ID, prefer=["Seated Machine Row"],
            avoid=["Chest-Supported Dumbbell Row"], reason="feels unstable")
        before = next(p.sets for s in plan.all_sessions() if s.id == tomorrow
                      for p in s.prescriptions if p.exercise_id == "chest_supported_db_row")
        r = live_client.post("/chat", json={"message": "Push harder tomorrow"})
        assert r.status_code == 200, r.text
        pd = r.json()["plan_diff"]
        assert pd is not None and tomorrow in _edited(pd), r.json()["reply"]
        for op in pd["ops"]:
            for p in op.get("new_prescriptions") or []:
                if p.get("exercise_id") == "chest_supported_db_row":
                    assert p["sets"] <= before, f"more sets on the disliked row: {pd['ops']}"


class TestLiveProfileSuggester:
    """Live LLM suggestion pass over ingested data (DESIGN.md §7 Phase A, §11).

    Mechanics pinned, not prose: the model returns a schema-valid suggestion set, and
    applying it stores inferred_llm traits — only steerable preferences queued for
    confirmation — without touching declared traits.
    """

    def test_suggest_then_apply_with_real_llm(self):
        from datetime import UTC, date, datetime

        from app.coach.profile_suggester import ProfileSuggester
        from app.data.repository import InMemoryRepository
        from app.models import (
            SINGLE_USER_ID,
            Observation,
            ObservationKind,
            ProfileTrait,
            TraitSource,
            TraitStatus,
            is_confirmable_key,
            needs_confirmation,
        )

        repo = InMemoryRepository()
        repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key="experience_level", value="advanced",
            source=TraitSource.declared, confidence=1.0, status=TraitStatus.active,
        ))
        day = date.today()
        obs = [
            Observation(
                user_id=SINGLE_USER_ID, kind=ObservationKind.activity,
                source="garmin-personal-api", external_id=f"act-{i}",
                timestamp=datetime(day.year, day.month, day.day, 7, tzinfo=UTC), day=day,
                payload={"name": "Easy run", "kind": "cardio",
                         "duration_seconds": 1800, "calories": 280, "set_count": 0},
            )
            for i in range(10)
        ]
        suggester = ProfileSuggester(_gateway(), repo)
        result = suggester.suggest(SINGLE_USER_ID, obs)
        assert result is not None, "the real model should return schema-valid suggestions"

        applied = suggester.apply(SINGLE_USER_ID, result)
        traits = {t.key: t for t in repo.list_traits(SINGLE_USER_ID)}
        # declared trait untouched no matter what the model proposed
        assert traits["experience_level"].value == "advanced"
        assert traits["experience_level"].source is TraitSource.declared
        # every applied suggestion is LLM-sourced; only steerable preferences are queued
        # for confirmation, everything else is kept silently (never asked)
        for t in applied:
            assert t.source is TraitSource.inferred_llm
            assert t.metadata.get("requires_confirmation") is is_confirmable_key(t.key)
            assert needs_confirmation(t) == is_confirmable_key(t.key)


class TestLivePeriodicSynthesis:
    """One bounded synthesis pass with the real model lands in the curation
    gate for manual review (nothing auto-approved, nothing citable in chat yet), metered
    under Feature.synthesis. Mechanics pinned, not prose."""

    def test_real_synthesis_run_is_queued_for_review(self, tmp_path):
        from datetime import UTC, datetime, timedelta

        from app.data.repository import InMemoryRepository
        from app.knowledge.chat_context import BUNDLED_PACKS_DIR, ChatKnowledge
        from app.knowledge.periodic import PersistentCurationGate, run_periodic_synthesis
        from app.knowledge.repository import InMemoryKnowledgeRepository
        from app.knowledge.synthesizer import Synthesizer, create_synthesizer
        from app.models import SINGLE_USER_ID
        from app.models.observation import Observation, ObservationKind

        settings = Settings()
        repo = InMemoryRepository()
        krepo = InMemoryKnowledgeRepository()
        krepo.load_packs_from_directory(BUNDLED_PACKS_DIR)
        gateway = LLMGateway(settings, record_usage=repo.record_usage)
        synth = create_synthesizer(gateway, krepo, settings)
        assert isinstance(synth, Synthesizer)
        gate = PersistentCurationGate(krepo, tmp_path / "curation.json")

        now = datetime.now(UTC)
        for i in range(10):
            ts = now - timedelta(days=10 - i)
            repo.add_observation(Observation(
                user_id=SINGLE_USER_ID, kind=ObservationKind.health, source="garmin",
                external_id=f"hrv-{i}", timestamp=ts, day=ts.date(),
                payload={"hrv_ms": 70 - 3 * i, "sleep_hours": 7.5 - 0.2 * i},
            ))

        report = run_periodic_synthesis(
            repo=repo, synthesizer=synth, gate=gate, user_id=SINGLE_USER_ID,
            settings=settings, now=now,
        )
        assert report.ran and report.observations == 10
        assert report.auto_approved == 0
        assert report.queued == report.insights == len(gate.list_pending())
        assert gate.synthesized_packs() == []  # nothing applied before review
        assert all(
            not h.pack.id.startswith("synthesized")
            for h in ChatKnowledge(krepo).retrieve("hrv trend sleep", limit=50)
        )
        assert any(e.feature is Feature.synthesis for e in repo.list_usage(SINGLE_USER_ID))


    def test_real_reply_shape_goes_through_finish_and_is_recorded(self):
        """The real model's reply through the same parse/validate/enrich the weekly job
        uses. With LLM_RECORD_DIR set (the live workflow sets it and uploads the folder),
        the raw reply is saved so a new shape can be copied into
        tests/fixtures/llm/synthesis and pinned keylessly."""
        from datetime import UTC, datetime, timedelta
        from pathlib import Path

        from app.knowledge.chat_context import BUNDLED_PACKS_DIR
        from app.knowledge.repository import InMemoryKnowledgeRepository
        from app.knowledge.retriever import KnowledgeRetriever
        from app.knowledge.synthesizer import Synthesizer
        from app.models import SINGLE_USER_ID
        from app.models.observation import Observation, ObservationKind

        settings = Settings()
        krepo = InMemoryKnowledgeRepository()
        krepo.load_packs_from_directory(BUNDLED_PACKS_DIR)
        synth = Synthesizer(_gateway(), KnowledgeRetriever(krepo), settings)
        now = datetime.now(UTC)
        observations = [
            Observation(
                user_id=SINGLE_USER_ID, kind=ObservationKind.health, source="garmin",
                external_id=f"hrv-{i}", timestamp=now - timedelta(days=10 - i),
                day=(now - timedelta(days=10 - i)).date(),
                payload={"hrv_ms": 70 - 3 * i, "sleep_hours": 7.5 - 0.2 * i},
            )
            for i in range(10)
        ]
        context, prompt = synth.prepare(SINGLE_USER_ID, observations, now)
        reply = synth._call_llm(prompt, context)

        record_dir = os.environ.get("LLM_RECORD_DIR")
        if record_dir:
            out = Path(record_dir) / f"recorded_{settings.llm_provider}_synthesis.txt"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(reply.text)

        result = synth.finish(context, reply)
        assert result.model == reply.model and result.tokens_out > 0
        for insight in result.insights:
            assert insight.content.strip() and 0.0 <= insight.confidence <= 1.0


class TestLiveRollingSummary:
    """Live LLM compaction (DESIGN.md §8): the model writes the rolling summary through the
    gateway — metered as `summarization`, bounded, cutoff recorded, and it keeps the
    durable fact (the injury). Mechanics + one salient fact, not prose."""

    def test_llm_summary_is_bounded_metered_and_keeps_injury(self):
        from app.coach.memory.store import DefaultMemoryStore
        from app.data.repository import InMemoryRepository
        from app.models import ChatMessage, ChatRole

        recorded: list = []
        settings = Settings(
            database_url="memory://", compaction_turn_threshold=8,
            recent_turns_verbatim=4, rolling_summary_max_tokens=300,
        )
        repo = InMemoryRepository()
        store = DefaultMemoryStore(repo, settings, gateway=_gateway(recorded))
        turns = [
            (ChatRole.user, "Hi! I want to get stronger at deadlifts, 3 days a week."),
            (ChatRole.assistant, "Great, how long can each session be?"),
            (ChatRole.user, "About an hour. Also my left knee hurts when I squat deep."),
            (ChatRole.assistant, "Noted, we'll cap squat depth and favour box squats."),
            (ChatRole.user, "I hit 140 kg for 3 on deadlift last week at RPE 8."),
            (ChatRole.assistant, "Nice. We'll start your working sets around 125 kg."),
            (ChatRole.user, "Sounds good."),
            (ChatRole.assistant, "Let's plan Monday, Wednesday, Friday."),
            (ChatRole.user, "Perfect."),
            (ChatRole.assistant, "See you Monday."),
        ]
        for role, content in turns:
            store.append_episodic(ChatMessage(conversation_id="live-c", role=role, content=content))

        assert store.maybe_compact("live-c") is True
        summary = repo.get_summary("live-c")
        assert summary is not None
        assert summary.covers_through_message_id == repo.get_messages("live-c")[-5].id
        assert summary.summary.startswith("Earlier conversation (summary):")
        assert len(summary.summary) <= 300 * 4 + 20
        assert "knee" in summary.summary.lower()
        assert any(ev.feature is Feature.summarization for ev in recorded)
