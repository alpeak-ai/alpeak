"""Scenario harness: drive the real app end to end for one athlete persona.

Nothing is mocked. The persona's watch history reaches the app the way the phone app
sends it: workouts and nights uploaded from Health Connect (`POST
/integrations/health_connect/upload`). The phone's store has no sets and weights, so the
lifting detail of those workouts is written straight to the store next to the workout it
belongs to (like the declared intake below), standing for what the athlete logged. Storage, sync cursors, observation mapping, extractors, trait governance,
the scheduler, the planner, the validator and the adaptation loops all run for real,
through the HTTP API where one exists (`TestClient` over `create_app()`,
`DATABASE_URL=memory://`, no LLM key).

What this layer deliberately does *not* cover: anything that needs the LLM (chat intake,
the message-driven short loop, LLM profile suggestions). Those journeys belong to the live
eval layer by the maintainers. Here the athlete's *declared* intake (what they would
have told the coach in chat) is written straight to the user model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from fastapi.testclient import TestClient

from app import clock
from app.models import (
    SINGLE_USER_ID,
    ActivityKind,
    ActivitySummary,
    Exercise,
)

from .history import GeneratedHistory

# Whole phrases asking to send workouts to a watch, for the confirmation checks
# (`tools.athlete_confirmed(..., phrases=True)`): "push day" or "watch a video" are not.
WATCH_PHRASES = [
    "garmin", "my watch", "the watch", "to watch", "on watch", "sync", "send it",
    "send them", "send to", "send my", "send the", "push it", "push them", "push to",
    "push my", "push the", "calendar",
]
SOURCE = "health_connect"  # the phone app's health store the history comes through

if TYPE_CHECKING:
    from app.container import Container

    from .personas import Persona


@dataclass
class Scenario:
    persona: Persona
    client: TestClient = field(repr=False)
    container: Container = field(repr=False)
    history: GeneratedHistory = field(repr=False)
    # What the phone app already sent (it sends each workout and day once).
    _sent_activities: set[str] = field(default_factory=set, repr=False)
    _sent_days: set[date] = field(default_factory=set, repr=False)

    # ------------------------------------------------------------------ sources
    def connect_garmin(self) -> dict | None:
        """Connect the phone's health store, upload what is new in the persona's history,
        and let the real daily job run (first run = profile build → analysis message).
        Returns the last-sync status (None while nothing was uploaded). The name is the
        story's: the history is the athlete's watch, read through the phone."""
        from app.scheduler import BackgroundScheduler

        self._upload_whats_new()
        BackgroundScheduler(self.container)._run_daily_pull()
        status = self._source().last_sync_status(SINGLE_USER_ID)
        assert status is None or status["ok"], f"daily pull failed: {status}"
        return status

    def daily_pull(self) -> dict | None:
        """Run the scheduled daily pull again (incremental after the first)."""
        return self.connect_garmin()

    def add_watch_workout(self, activity: ActivitySummary) -> None:
        """A new workout appears on the watch; the next pull uploads it."""
        self.history.activities.append(activity)

    def garmin_connected(self) -> bool:
        return self._source().is_connected(SINGLE_USER_ID)

    def _source(self):
        return next(p for p in self.container.phone_health if p.name == SOURCE)

    def _upload_whats_new(self) -> None:
        """What the phone app sends: every workout and night up to today it hasn't sent
        yet, in the upload's own shape. Sets go to the store with their workout."""
        from app.models import Observation, ObservationKind

        today = clock.today()
        acts = [a for a in self.history.activities
                if a.day <= today and a.external_id not in self._sent_activities]
        days = sorted(d for d in self.history.recovery if d <= today and d not in self._sent_days)
        self.client.post(f"/integrations/{SOURCE}/connect").raise_for_status()
        sets: list[Observation] = []
        workouts = []
        for a in acts:
            workouts.append({
                "id": a.external_id, "start": a.start.isoformat(),
                **({"end": (a.start + timedelta(seconds=a.duration_seconds)).isoformat()}
                   if a.duration_seconds else {}),
                "sport": "strengthTraining" if a.kind is ActivityKind.strength
                else "running" if a.kind is ActivityKind.cardio else "other",
                **({"calories": a.calories} if a.calories else {}),
            })
            for i, pset in enumerate(a.exercise_sets):
                sets.append(Observation(
                    user_id=SINGLE_USER_ID, kind=ObservationKind.activity, source=SOURCE,
                    external_id=f"{a.external_id}_set_{i}", timestamp=a.start, day=a.day,
                    payload={"type": "set", "exercise_name": pset.exercise_name,
                             "reps": pset.reps, "weight_kg": pset.weight_kg,
                             "duration_seconds": pset.duration_seconds, "rpe": pset.rpe,
                             "rir": pset.rir, "parent_external_id": a.external_id},
                ))
            self._sent_activities.add(a.external_id)
        nights = []
        for d in days:
            snap = self.history.recovery[d]
            nights.append({"day": d.isoformat(), "sleep_hours": snap.sleep_hours,
                           "hrv_ms": snap.hrv_ms, "resting_hr": snap.resting_hr})
            self._sent_days.add(d)
        if sets:
            self.container.repo.add_observations(sets)
        for i in range(0, max(len(workouts), len(nights)), 400):
            r = self.client.post(f"/integrations/{SOURCE}/upload", json={
                "workouts": workouts[i:i + 400], "days": nights[i:i + 400]})
            assert r.status_code == 200, r.text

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
        today = clock.today()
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
        today = clock.today().isoformat()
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

    # ------------------------------------------------------------------ coach tools
    def flag_health(self, kind: str) -> str:
        """The model read a health red flag of `kind` in the athlete's message (the test
        app has no model): the app's answer, as chat gives it. Returns the reply."""
        from app.coach import red_flags

        user = self.container.repo.get_user_model(SINGLE_USER_ID)
        said = red_flags.raise_flag(user, kind)
        self.container.repo.save_user_model(user)
        return said.reply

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
            conversation_id="main",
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


def put_today_with(s: Scenario, exercise_id: str) -> tuple[str, str]:
    """Move the plan's first session to today with `exercise_id` in its second slot.
    Returns (plan id, slot id)."""
    from app.coach import plan_service
    from app.coach.orchestrator import _latest_plan

    plan = _latest_plan(s.container.repo, SINGLE_USER_ID)
    assert plan is not None
    # The story is "today's session, not trained yet": a generated history workout that
    # happens to fall on today's weekday would otherwise claim the session on import
    # (these tests failed only on the persona's training weekdays).
    s.history.activities[:] = [a for a in s.history.activities if a.day != clock.today()]
    ex = s.exercise(exercise_id)
    slot: dict[str, str] = {}

    def _mut(p) -> None:
        session = p.all_sessions()[0]
        session.date = clock.today()
        row = session.prescriptions[1]
        row.exercise_id, row.display_name = ex.id, ex.name
        slot["id"] = row.id

    plan = plan_service.update_plan(s.container.repo, plan.id, _mut)
    return plan.id, slot["id"]


def lay_out_days(p, targets: list[date], clear: set[date]) -> list[str]:
    """Put a planned workout on each of `targets` and leave the other `clear` days free,
    without changing what any week holds: each workout comes from the target's own week
    (one already on the day first, then a later one, then an earlier one, today's last),
    and a workout in the way moves to a free day of its own week. Moving a workout into
    another week changes two weeks' volume, so what the checks say (a week-to-week jump)
    would depend on the weekday the test runs on. Mutates `p` (call inside `plan_service.update_plan`); returns the
    session ids, one per target."""
    from app.coach import ad_hoc
    from app.models import SessionStatus

    today = clock.today()

    def _monday(d: date) -> date:
        return d - timedelta(days=d.weekday())

    def _rank(x) -> tuple:  # later workouts first, then earlier ones, today's last
        when = 0 if x.date > today else 1 if x.date < today else 2
        return (when, abs((x.date - today).days))

    ids: list[str] = []
    for day in targets:
        pool = [x for x in p.all_sessions() if x.status == SessionStatus.planned
                and _monday(x.date) == _monday(day) and x.id not in ids
                and (x.date == day or x.date not in targets)]
        assert pool, f"no planned workout in the week of {day} to put on it"
        chosen = min(pool, key=lambda x: (x.date != day, *_rank(x)))
        ids.append(chosen.id)
        if chosen.date != day:
            ad_hoc.remove_session(p, chosen.id, keep_empty_weeks=True)
            chosen.date = day
            ad_hoc.place_session(p, chosen)
    taken = set(targets) | clear
    for x in [y for y in p.all_sessions() if y.date in taken and y.id not in ids]:
        week = [_monday(x.date) + timedelta(days=k) for k in range(7)]
        busy = {y.date for y in p.all_sessions()}
        free = [d for d in week if d not in taken and d not in busy]
        ad_hoc.remove_session(p, x.id, keep_empty_weeks=True)
        if free:  # else the week has no room: the workout goes
            x.date = min(free, key=lambda d: (d < today, abs((d - today).days)))
            ad_hoc.place_session(p, x)
    return ids


def today_then_day_after(s: Scenario) -> tuple[str, str, str]:
    """A week with a workout today, nothing tomorrow, and a workout the day
    after that trains the same muscles, so moving today's workout to tomorrow alone would
    train them two days in a row. Builds the plan (from last week, so today's week is in
    it) and returns (plan id, today's session id, the day-after session id)."""
    from app.coach import ad_hoc, plan_service
    from app.models import SessionStatus

    plan = s.build_plan(started_weeks_ago=1)
    today = clock.today()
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
