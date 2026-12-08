"""Scenario harness: drive the real app end to end for one athlete persona.

Nothing is mocked. The only substitution is the network edge of the Garmin adapter:
`ScenarioGarminAdapter` subclasses the real `GarminAdapter` and serves the persona's
generated history instead of calling Garmin — storage, sync cursors, backfill chunking,
observation mapping, extractors, trait governance, the scheduler, the planner, the
validator and the adaptation loops all run for real, through the HTTP API where one exists
(`TestClient` over `create_app()`, `DATABASE_URL=memory://`, no LLM key).

What this layer deliberately does *not* cover: anything that needs the LLM (chat intake,
the message-driven short loop, LLM profile suggestions). Those journeys belong to the live
eval layer by the maintainers. Here the athlete's *declared* intake (what they would
have told the coach in chat) is written straight to the user model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from fastapi.testclient import TestClient

from app.integrations.garmin.adapter import GarminAdapter
from app.models import (
    SINGLE_USER_ID,
    ActivityKind,
    ActivitySummary,
    Exercise,
    RecoverySnapshot,
)

from .history import GeneratedHistory

if TYPE_CHECKING:
    from app.container import Container

    from .personas import Persona


class ScenarioGarminAdapter(GarminAdapter):
    """The real adapter with only the two network pulls answered from a generated history."""

    def __init__(self, settings, catalog, repo, history: GeneratedHistory) -> None:
        super().__init__(settings, catalog, repo=repo)
        self.history = history

    def add(self, activity: ActivitySummary) -> None:
        """Simulate a new workout appearing on the watch."""
        self.history.activities.append(activity)

    def pull_activities(self, start: date, end: date) -> list[ActivitySummary]:
        return [a for a in self.history.activities if start <= a.day <= end]

    def pull_recovery(self, day: date) -> RecoverySnapshot | None:
        return self.history.recovery.get(day)


@dataclass
class Scenario:
    persona: Persona
    client: TestClient = field(repr=False)
    container: Container = field(repr=False)
    history: GeneratedHistory = field(repr=False)

    # ------------------------------------------------------------------ sources
    def connect_garmin(self) -> dict:
        """Connect Garmin and let the real daily job run (first run = bounded backfill →
        profile build → analysis message). Returns the last-sync status."""
        from app.scheduler import BackgroundScheduler

        c = self.container
        c.settings.garmin_personal_api_key = "scenario-key"  # only gates "is configured"
        if not isinstance(c.garmin, ScenarioGarminAdapter):
            c.garmin = ScenarioGarminAdapter(c.settings, c.catalog, c.repo, self.history)
        BackgroundScheduler(c)._run_daily_pull()
        status = c.garmin.last_sync_status(SINGLE_USER_ID)
        assert status is not None and status["ok"], f"daily pull failed: {status}"
        return status

    def daily_pull(self) -> dict:
        """Run the scheduled daily pull again (incremental after the first)."""
        return self.connect_garmin()

    def declare_intake(self, **overrides: Any) -> None:
        """What the athlete told the coach (goal, experience, days, equipment, injuries…).
        `overrides` change single answers, e.g. `days_per_week=3`."""
        self.container.repo.save_user_model(self.persona.intake.model_copy(update=overrides))

    # ------------------------------------------------------------------ profile
    def profile(self) -> dict:
        r = self.client.get("/profile")
        assert r.status_code == 200, r.text
        return r.json()

    def traits(self) -> dict[str, dict]:
        return {t["key"]: t for t in self.profile()["traits"]}

    def trait(self, key: str) -> dict | None:
        return self.traits().get(key)

    def value(self, key: str) -> Any:
        t = self.trait(key)
        return None if t is None else t["value"]

    def planning_inputs(self) -> dict:
        return self.profile()["planning_inputs"] or {}

    # ------------------------------------------------------------------ plan
    def build_plan(
        self, *, weeks: int = 4, started_weeks_ago: int = 0, starts_in_weeks: int = 0,
        from_day: date | None = None,
    ) -> dict:
        """Generate the first plan the way the coach does once intake is confirmed (the
        same `plan_service.create_plan` step the chat spine runs), optionally back-dated so a scenario
        can play out weeks of training, or starting `starts_in_weeks` Mondays from now.
        `from_day`: the day the athlete builds it (a short first week runs from then to the
        block's first Monday, as when building from the onboarding recap)."""
        from app.coach import plan_service

        user = self.container.repo.get_user_model(SINGLE_USER_ID)
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        start = None
        if started_weeks_ago:
            start = monday - timedelta(weeks=started_weeks_ago)
        elif starts_in_weeks:
            start = monday + timedelta(weeks=starts_in_weeks)
        plan = plan_service.create_plan(
            self.container.repo, self.container.catalog, user, weeks=weeks, start=start,
            from_day=from_day,
        )
        return self.plan(plan.id)

    def plan(self, plan_id: str) -> dict:
        r = self.client.get(f"/plans/{plan_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def report(self, plan_id: str) -> dict:
        r = self.client.get(f"/plans/{plan_id}/report")
        assert r.status_code == 200, r.text
        return r.json()

    def exercise(self, exercise_id: str) -> Exercise:
        ex = self.container.catalog.get(exercise_id)
        assert ex is not None, f"plan references unknown exercise {exercise_id!r}"
        return ex

    @staticmethod
    def sessions(plan: dict) -> list[dict]:
        return [
            s for b in plan["blocks"] for w in b["weeks"] for s in w["sessions"]
        ]

    @staticmethod
    def weeks(plan: dict) -> list[dict]:
        return [w for b in plan["blocks"] for w in b["weeks"]]

    def past_sessions(self, plan: dict) -> list[dict]:
        today = date.today().isoformat()
        return [s for s in self.sessions(plan) if s["date"] < today]

    # ------------------------------------------------------------------ training
    def log_session(
        self, plan_id: str, session: dict, *, reps: str | int = "top", rpe: float = 8.0,
        load: float = 1.0,
    ) -> dict:
        """Log a session by hand from the Plan screen: every prescription done for its
        prescribed sets, at the top (`"top"`) or bottom (`"bottom"`) of the rep range, at
        the plan's starting weight (`start_kg`, else the forecast's week-1 weight, else
        40 kg) times `load`."""
        entries = []
        plan = self.plan(plan_id)
        forecast_kg = {
            f["exercise_id"]: f["weeks"][0]["weight_mid"]
            for b in plan["blocks"] for f in b.get("forecasts", []) if f["weeks"]
        }
        for p in session["prescriptions"]:
            base = p.get("start_kg") or forecast_kg.get(p["exercise_id"], 40.0)
            kg = round(base * load, 1)
            if isinstance(reps, int):
                n = reps
            else:
                n = (p["rep_high"] if reps == "top" else p["rep_low"]) or p["rep_low"] or 10
            entries.append(
                {"prescription_id": p["id"], "sets": p["sets"], "reps": n, "rpe": rpe,
                 "weight_kg": kg}
            )
        r = self.client.post(
            f"/plans/{plan_id}/sessions/{session['id']}/log", json={"entries": entries}
        )
        assert r.status_code == 200, r.text
        return r.json()

    def skip_session(self, plan_id: str, session: dict) -> dict:
        r = self.client.post(
            f"/plans/{plan_id}/sessions/{session['id']}/status", json={"status": "skipped"}
        )
        assert r.status_code == 200, r.text
        return r.json()

    def review_progress(self, plan_id: str) -> dict:
        """Plan › Review progress: the medium-loop preview (keyless)."""
        r = self.client.post(f"/plans/{plan_id}/adapt/preview", json={})
        assert r.status_code == 200, r.text
        return r.json()

    def apply(self, plan_id: str, preview: dict):
        return self.client.post(
            f"/plans/{plan_id}/adapt/apply",
            json={
                "loop": preview["loop"],
                "ops": preview["ops"],
                "scope": preview["scope"],
                "rationale": preview["rationale"],
                "expected_version": preview["expected_version"],
            },
        )

    # ------------------------------------------------------------------ garmin push / pull
    def garmin_preview(self, plan_id: str, session: dict) -> dict:
        """Send to Garmin › preview: the exact Connect workout the watch would get."""
        r = self.client.post(
            "/sync/garmin",
            params={"plan_id": plan_id, "session_id": session["id"], "dry_run": True},
        )
        assert r.status_code == 200, r.text
        (w,) = r.json()["workouts"]
        assert w["status"] == "dry_run", w
        return w["payload"]

    def train_on_watch(
        self, session: dict, workout: dict, *, rest_scale: float = 1.0, ext: str = "watch-1"
    ) -> None:
        """The athlete does the pushed workout on the watch. The watch records what Garmin
        records: alternating ACTIVE / REST sets carrying the workout's exercise enum, each
        rest `rest_scale` × the prescribed timer (athletes rarely rest exactly on time).
        The raw sets go through the real Garmin set parser, as on a real pull."""
        from app.integrations.garmin.sets import parse_exercise_sets

        raw: list[dict] = []

        def active(step: dict) -> None:
            ex = {"category": step["category"], "name": step["exerciseName"] or step["category"]}
            end = step["endCondition"]["conditionTypeKey"]
            reps = int(step["endConditionValue"]) if end == "reps" else None
            timed = int(step["endConditionValue"]) if end == "time" else None
            raw.append({"setType": "ACTIVE", "repetitionCount": reps,
                        "weight": None if timed else 40000,
                        "duration": timed or 4 * (reps or 10), "exercises": [ex]})

        def rest(seconds: float) -> None:
            raw.append({"setType": "REST", "duration": round(seconds * rest_scale), "exercises": []})

        for step in workout["workoutSegments"][0]["workoutSteps"]:
            if step["type"] == "RepeatGroupDTO":
                n = step["numberOfIterations"]
                for i in range(n):
                    for child in step["workoutSteps"]:
                        if child["stepType"]["stepTypeKey"] == "rest":
                            if i < n - 1 or not step["skipLastRestStep"]:
                                rest(child["endConditionValue"])
                        else:
                            active(child)
            elif step["stepType"]["stepTypeKey"] == "rest":
                rest(step["endConditionValue"])
            elif step["stepType"]["stepTypeKey"] == "warmup":
                # The watch files the warm-up and the lighter sets as WARMUP sets.
                warm = [{"category": step["category"], "name": step["exerciseName"]}] \
                    if step["category"] else []
                raw.append({"setType": "WARMUP", "duration": 30, "exercises": warm})
            else:
                active(step)

        day = date.fromisoformat(session["date"])
        self.container.garmin.add(ActivitySummary(
            provider="garmin", external_id=ext, day=day,
            start=datetime(day.year, day.month, day.day, 18, 0, tzinfo=UTC),
            kind=ActivityKind.strength, name="Strength",
            duration_seconds=workout["estimatedDurationInSecs"],
            exercise_sets=parse_exercise_sets(raw),
        ))

    def import_from_garmin(self, plan_id: str, start: date, end: date) -> dict:
        """Plan › Import from Garmin: pull activities and fold them into the plan."""
        r = self.client.post(
            "/sync/garmin/pull",
            params={"plan_id": plan_id, "start": start.isoformat(), "end": end.isoformat()},
        )
        assert r.status_code == 200, r.text
        return r.json()

    # ------------------------------------------------------------------ coach tools
    def coach_tool(self, name: str, args: dict, *, athlete_words: str = "",
                   message: str = "", coach_words: str = "") -> dict:
        """Run one chat tool exactly as the coach's tool loop does when the model calls it
        (`tools.execute_tool` over the real container). The model's *choice* of tool and
        arguments is LLM behaviour (live eval layer); what the tool then does is not."""
        from app.coach import tools
        from app.coach.orchestrator import _latest_plan

        c = self.container
        ctx = tools.ToolContext(
            repo=c.repo, catalog=c.catalog, memory=c.memory, user_id=SINGLE_USER_ID,
            conversation_id="main", garmin=c.garmin,
            plan_provider=lambda: _latest_plan(c.repo, SINGLE_USER_ID),
            athlete_words=athlete_words, message=message,
            coach_words=coach_words,
            awaited=tools.take_open_questions(c.repo, SINGLE_USER_ID),
        )
        return tools.execute_tool(name, args, ctx)

    # ------------------------------------------------------------------ coach feed
    def coach_messages(self) -> list[dict]:
        r = self.client.get("/chat/messages")
        assert r.status_code == 200, r.text
        return r.json()

    # ------------------------------------------------------------------ onboarding
    def onboarding(self) -> dict:
        """GET /onboarding: the question the coach asks now, or the recap card."""
        r = self.client.get("/onboarding")
        assert r.status_code == 200, r.text
        return r.json()

    def tap(self, step: str, *values: str, kind: str = "answer", hold: bool = False) -> dict:
        """Tap an onboarding answer (or a recap item with kind="ask", or "Build my plan"
        with kind="build"), as the web client does: the chip's label is the message.
        The last answer builds the plan, unless `hold` (their own words follow)."""
        label = ""
        q = self.onboarding().get("question")
        if q and q["step"] == step:
            labels = {c["value"]: c["label"] for c in q["choices"]}
            label = ", ".join(labels.get(v, v) for v in values)
        r = self.client.post("/chat", json={
            "message": label,
            "onboarding": {"kind": kind, "step": step, "values": list(values), "hold": hold},
        })
        assert r.status_code == 200, r.text
        return r.json()

    def build_from_recap(self) -> dict:
        r = self.client.post("/chat", json={
            "message": "Build my plan", "onboarding": {"kind": "build"},
        })
        assert r.status_code == 200, r.text
        return r.json()


def put_today_with(s: Scenario, exercise_id: str, *, trained: bool = False) -> tuple[str, str]:
    """Move the plan's first session to today with `exercise_id` in its second slot, and
    (`trained`) do it on the watch and import it from Garmin. Returns (plan id, slot id)."""
    from app.coach import plan_service
    from app.coach.orchestrator import _latest_plan

    plan = _latest_plan(s.container.repo, SINGLE_USER_ID)
    assert plan is not None
    # The story is "today's session, not trained yet": a generated history workout that
    # happens to fall on today's weekday would otherwise claim the session on import
    # (these tests failed only on the persona's training weekdays).
    s.history.activities[:] = [a for a in s.history.activities if a.day != date.today()]
    ex = s.exercise(exercise_id)
    slot: dict[str, str] = {}

    def _mut(p) -> None:
        session = p.all_sessions()[0]
        session.date = date.today()
        row = session.prescriptions[1]
        row.exercise_id, row.display_name = ex.id, ex.name
        slot["id"] = row.id

    plan = plan_service.update_plan(s.container.repo, plan.id, _mut)
    if trained:
        session = s.sessions(s.plan(plan.id))[0]
        s.train_on_watch(session, s.garmin_preview(plan.id, session))
        s.import_from_garmin(plan.id, date.today(), date.today())
    return plan.id, slot["id"]


def today_then_day_after(s: Scenario) -> tuple[str, str, str]:
    """A week with a workout today, nothing tomorrow, and a workout the day
    after that trains the same muscles, so moving today's workout to tomorrow alone would
    train them two days in a row. Builds the plan (from last week, so today's week is in
    it) and returns (plan id, today's session id, the day-after session id)."""
    from app.coach import ad_hoc, plan_service
    from app.models import SessionStatus

    plan = s.build_plan(started_weeks_ago=1)
    today = date.today()
    days = [today + timedelta(days=k) for k in range(3)]
    ids: dict[str, str] = {}

    def _mut(p) -> None:
        upcoming = sorted((x for x in p.all_sessions()
                           if x.status == SessionStatus.planned and x.date >= today),
                          key=lambda x: x.date)
        first, second = upcoming[0], upcoming[1]
        # Clear the three days, then put the two workouts on today and the day after.
        for x in [*[y for y in p.all_sessions() if y.date in days], first, second]:
            ad_hoc.remove_session(p, x.id)
        first.date, second.date = days[0], days[2]
        ad_hoc.place_session(p, first)
        ad_hoc.place_session(p, second)
        ids["today"], ids["after"] = first.id, second.id

    plan_service.update_plan(s.container.repo, plan["id"], _mut)
    return plan["id"], ids["today"], ids["after"]
