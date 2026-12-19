"""Deterministic, realistic training histories for scenario tests.

A `History` is a chronological list of `Phase`s ending *today*. Each phase describes how
the athlete trained (which weekdays, which workouts, how loads progressed, how often they
actually showed up) and how they recovered (HRV / resting HR / sleep, with optional
trends). `History.generate()` turns that into the same provider-neutral objects the real
Garmin adapter returns (`ActivitySummary` with `PerformedSet`s, `RecoverySnapshot`s), so
everything downstream of the network call runs for real.

Same spec + same seed ⇒ byte-identical history, so expectations are stable.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from app import clock
from app.models import ActivityKind, ActivitySummary, PerformedSet, RecoverySnapshot

PROVIDER = "garmin"


@dataclass(frozen=True)
class Lift:
    """One exercise inside a workout, as Garmin names it."""

    name: str
    sets: int
    reps: int
    start_kg: float | None  # None = bodyweight (no load recorded)
    weekly_gain_kg: float = 0.0
    rpe: float = 8.0
    rpe_weekly_drift: float = 0.0  # RPE creeping up (fatigue) or down (getting easier)

    def load_at(self, week: int) -> float | None:
        if self.start_kg is None:
            return None
        raw = self.start_kg + self.weekly_gain_kg * week
        return round(raw / 2.5) * 2.5  # plates: 2.5 kg steps

    def top_load(self, weeks: int) -> float | None:
        """Load used in the last week of a phase of `weeks` weeks."""
        return self.load_at(weeks - 1)


@dataclass(frozen=True)
class Phase:
    """A stretch of weeks with one training pattern (or a layoff when `workouts` is empty)."""

    weeks: int
    weekdays: tuple[int, ...] = ()  # 0 = Monday
    workouts: tuple[tuple[Lift, ...], ...] = ()  # rotated A/B/C… across sessions
    session_minutes: int = 55
    attendance: float = 1.0  # probability a scheduled session actually happened
    hrv_ms: float = 55.0
    hrv_weekly_change: float = 0.0
    resting_hr: int = 52
    rhr_weekly_change: float = 0.0
    sleep_hours: float = 7.5
    hour: int = 18  # local hour the session starts
    kind: ActivityKind = ActivityKind.strength
    # Garmin only has per-set data when the athlete logs sets on the watch; plenty of
    # strength activities (and every run) arrive with no sets at all.
    record_sets: bool = True

    @property
    def is_layoff(self) -> bool:
        return not self.workouts


@dataclass
class GeneratedHistory:
    activities: list[ActivitySummary] = field(default_factory=list)
    recovery: dict[date, RecoverySnapshot] = field(default_factory=dict)

    @property
    def strength_days(self) -> list[date]:
        return sorted(a.day for a in self.activities if a.kind is ActivityKind.strength)


@dataclass(frozen=True)
class History:
    phases: tuple[Phase, ...]
    seed: int = 7

    @property
    def total_weeks(self) -> int:
        return sum(p.weeks for p in self.phases)

    def generate(self, end: date | None = None) -> GeneratedHistory:
        end = end or clock.today()
        rng = random.Random(self.seed)
        out = GeneratedHistory()
        day = end - timedelta(weeks=self.total_weeks) + timedelta(days=1)
        session_no = 0
        for phase_idx, phase in enumerate(self.phases):
            for week in range(phase.weeks):
                for _ in range(7):
                    if day > end:
                        break
                    out.recovery[day] = self._recovery(phase, week, day, rng)
                    # Workouts stop yesterday: today's session is the scenario's to do, so
                    # a history workout on a training-day "today" can't double up with it.
                    if (
                        not phase.is_layoff
                        and day < end
                        and day.weekday() in phase.weekdays
                        and rng.random() < phase.attendance
                    ):
                        workout = phase.workouts[session_no % len(phase.workouts)]
                        out.activities.append(
                            self._activity(phase, week, day, workout, rng, phase_idx, session_no)
                        )
                        session_no += 1
                    day += timedelta(days=1)
        return out

    @staticmethod
    def _recovery(phase: Phase, week: int, day: date, rng: random.Random) -> RecoverySnapshot:
        hrv = phase.hrv_ms + phase.hrv_weekly_change * week + rng.uniform(-2.5, 2.5)
        rhr = phase.resting_hr + phase.rhr_weekly_change * week + rng.choice((-1, 0, 0, 1))
        sleep = phase.sleep_hours + rng.uniform(-0.4, 0.4)
        return RecoverySnapshot(
            provider=PROVIDER,
            day=day,
            hrv_ms=round(hrv, 1),
            resting_hr=round(rhr),
            sleep_hours=round(sleep, 2),
            sleep_score=int(min(100, max(30, 45 + sleep * 5))),
            body_battery=int(min(100, max(10, hrv * 1.3))),
        )

    @staticmethod
    def _activity(
        phase: Phase,
        week: int,
        day: date,
        workout: tuple[Lift, ...],
        rng: random.Random,
        phase_idx: int,
        session_no: int,
    ) -> ActivitySummary:
        sets: list[PerformedSet] = []
        for lift in workout if phase.record_sets else ():
            rpe = lift.rpe + lift.rpe_weekly_drift * week
            for _ in range(lift.sets):
                sets.append(
                    PerformedSet(
                        exercise_name=lift.name,
                        reps=lift.reps,
                        weight_kg=lift.load_at(week),
                        rpe=round(min(10.0, max(5.0, rpe + rng.choice((-0.5, 0, 0, 0.5)))), 1),
                    )
                )
        return ActivitySummary(
            provider=PROVIDER,
            external_id=f"p{phase_idx}-s{session_no}",
            start=datetime(day.year, day.month, day.day, phase.hour, 0, tzinfo=UTC),
            day=day,
            kind=phase.kind,
            name="Strength" if phase.kind is ActivityKind.strength else "Run",
            duration_seconds=(phase.session_minutes + rng.randint(-5, 5)) * 60,
            exercise_sets=sets,
        )
