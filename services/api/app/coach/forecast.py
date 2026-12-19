"""Per-lift forecasts and expected vs actual (DESIGN.md §9 Forecasts).

When a block is built, 3-5 of its key lifts get a forecast: an expected e1RM band for every
week, and the same band as the weight to expect for the lift's rep target ("incline DB
press 26 kg × 10 by week 4, likely 24-28"). The weekly rate is the athlete's own: a straight
line through their weekly best e1RM over the last year, blended with a prior by training age
when the history is thin. It is scaled by how many planned sessions they usually do and by
the block's change in weekly sets on the lift's pattern; deload weeks hold. Deterministic,
no LLM numbers (§2.2), and only for lifts with logged weights.

As the block runs, `check` compares what was lifted (the plan's Actuals) with the band:
ahead of it the lift can progress faster, inside it carries on, below it for 2+ weeks
running looks for a visible cause first (missed sessions, short or worse sleep, HRV down,
sport outside the plan loading the same muscles) and names it. The medium loop acts on that
(`adaptation.propose_medium_loop`). At the block's end, `review` says what was predicted,
what happened and what changes next block.

Every number comes from the rule book (`forecast.*` rules, basis convention).
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app import clock, i18n, rulebook
from app.data.dedupe import effective_observations
from app.data.exercise_db import ExerciseCatalog
from app.data.observation import ObservationQuery
from app.data.repository import Repository
from app.models import (
    IntensityType,
    Observation,
    ObservationKind,
    Plan,
    Prescription,
    SessionStatus,
    UserModel,
)
from app.models.plan import Block, ForecastWeek, LiftForecast, Week, is_timed
from app.models.profile import PlanningInputs

from .extractors import E1RMExtractor, movement_pattern

BOOK = rulebook.get()
_LIFTS = BOOK.rule("forecast.lifts.v1")
_RATE = BOOK.rule("forecast.rate.v1")
_ADJUST = BOOK.rule("forecast.adjust.v1")
_BAND = BOOK.rule("forecast.band.v1")
_CHECK = BOOK.rule("forecast.check.v1")

MAX_LIFTS = int(_LIFTS["max_lifts"])
MAX_REPS = int(_LIFTS["max_reps"])
#: Recent window for the baseline: sessions within this many days of the last log.
BASELINE_DAYS = 28


# ------------------------------------------------------------------ e1RM <-> weight
def e1rm(reps: int, weight_kg: float) -> float:
    """The same e1RM estimate the profile uses (mean of Epley and Brzycki)."""
    return E1RMExtractor.estimate_1rm(reps, weight_kg)


def weight_for(e1rm_kg: float, reps: int, rir: float = 0.0) -> float:
    """The weight for `reps` with `rir` in reserve at this e1RM: Epley over the reps to
    failure, the same way the planner sets a starting load (`planner._starting_load`), so
    week 1 of a forecast is the load the plan starts the lift on."""
    return e1rm_kg / (1 + (reps + rir) / 30)


def set_e1rm(reps: int, weight_kg: float, rir: float) -> float:
    """e1RM of a set done with `rir` in reserve: the inverse of `weight_for`."""
    return weight_kg * (1 + (reps + rir) / 30)


def _rir_of(p: Prescription) -> float:
    if p.intensity_type == IntensityType.rir and p.intensity_value is not None:
        return float(p.intensity_value)
    return 0.0


def _step(equipment: str | None) -> float:
    steps = _BAND["round_kg"]
    return float(steps.get(equipment or "", steps["default"]))


def _round(kg: float, step: float, how: str = "nearest") -> float:
    q = kg / step
    n = math.floor(q) if how == "down" else math.ceil(q) if how == "up" else round(q)
    return round(n * step, 2)


# ------------------------------------------------------------------ history
def lift_history(
    observations: list[Observation], catalog: ExerciseCatalog, *, before: date | None = None
) -> dict[str, list[tuple[date, float]]]:
    """Catalog exercise id → (day, e1RM) of every loaded set (1-12 reps) logged before
    `before`. Free-text / Garmin exercise names are resolved to the catalog once each."""
    from app.coach import ad_hoc

    names: dict[str, str | None] = {}
    out: dict[str, list[tuple[date, float]]] = defaultdict(list)
    for o in observations:
        p = o.payload
        if o.kind != ObservationKind.activity or p.get("type") != "set":
            continue
        if before is not None and o.day >= before:
            continue
        reps, kg, name = p.get("reps"), p.get("weight_kg"), p.get("exercise_name")
        if not name or not isinstance(reps, int) or not 0 < reps <= MAX_REPS:
            continue
        if not isinstance(kg, int | float) or kg <= 0:
            continue
        if name not in names:
            ex = ad_hoc.resolve_exercise(catalog, str(name).replace("_", " "))
            names[name] = ex.id if ex is not None else None
        ex_id = names[name]
        if ex_id is not None:
            out[ex_id].append((o.day, e1rm(reps, float(kg))))
    return out


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def weekly_best(points: list[tuple[date, float]]) -> list[tuple[date, float]]:
    """(Monday, best e1RM that week), oldest first."""
    best: dict[date, float] = {}
    for d, v in points:
        m = _monday(d)
        best[m] = max(best.get(m, 0.0), v)
    return sorted(best.items())


def _baseline(points: list[tuple[date, float]]) -> tuple[float, date]:
    """Mean of the best set per session over the last BASELINE_DAYS before the last log."""
    last = max(d for d, _ in points)
    per_day: dict[date, float] = {}
    for d, v in points:
        if (last - d).days < BASELINE_DAYS:
            per_day[d] = max(per_day.get(d, 0.0), v)
    return sum(per_day.values()) / len(per_day), last


# ------------------------------------------------------------------ the forecast
@dataclass
class _Rate:
    pct: float
    basis: str  # own | blend | prior
    points: int
    scatter_pct: float | None  # residual SD around the trend, % of the fitted level


def _level(user: UserModel | None, inputs: PlanningInputs | None) -> str:
    level = getattr(getattr(user, "experience_level", None), "value", None)
    level = level or (inputs.experience_band if inputs else None) or "intermediate"
    return level if level in _RATE["prior_pct"] else "intermediate"


def _rate(points: list[tuple[date, float]], level: str, start: date) -> _Rate:
    """Weekly % gain: the athlete's own line through the last year of weekly bests,
    blended with the prior by training age while there are fewer than
    `full_weight_points` weeks of logs."""
    prior = float(_RATE["prior_pct"][level])
    since = start - timedelta(weeks=int(_RATE["history_weeks"]))
    weekly = [(m, v) for m, v in weekly_best(points) if m >= since]
    n = len(weekly)
    if n < int(_RATE["min_points"]):
        return _Rate(prior, "prior", n, None)
    x = [(m - weekly[0][0]).days / 7 for m, _ in weekly]
    y = [v for _, v in weekly]
    if x[-1] - x[0] < int(_RATE["min_points"]) - 1:
        return _Rate(prior, "prior", n, None)
    slope, intercept = statistics.linear_regression(x, y)
    level_now = max(1e-6, intercept + slope * x[-1])
    own = max(0.0, min(float(_RATE["max_pct"]), 100 * slope / level_now))
    residuals = [v - (intercept + slope * xi) for xi, v in zip(x, y, strict=True)]
    scatter = 100 * statistics.pstdev(residuals) / level_now
    w = min(1.0, n / int(_RATE["full_weight_points"]))
    pct = w * own + (1 - w) * prior
    return _Rate(round(pct, 2), "own" if w >= 1 else "blend", n, scatter)


def _training_weeks(block: Block) -> list[Week]:
    return [w for w in block.weeks if w.index > 0]


def _planned_days(block: Block) -> int:
    weeks = [w for w in _training_weeks(block) if not w.is_deload] or _training_weeks(block)
    if not weeks:
        return 0
    return max(sum(1 for s in w.sessions if not s.ad_hoc) for w in weeks)


def _pattern_sets(block: Block, catalog: ExerciseCatalog, pattern: str | None) -> int:
    """Weekly sets on `pattern` in the block's first full (non-deload) week."""
    week = next((w for w in _training_weeks(block) if not w.is_deload), None)
    if week is None or pattern is None:
        return 0
    total = 0
    for s in week.sessions:
        for p in s.prescriptions:
            ex = catalog.get(p.exercise_id)
            if movement_pattern(ex.name if ex else p.display_name) == pattern:
                total += p.sets
    return total


def _adjust(rate: float, block: Block, catalog: ExerciseCatalog, pattern: str | None,
            inputs: PlanningInputs | None) -> tuple[float, dict[str, Any]]:
    """Scale the rate by usual attendance and the block's change in weekly sets."""
    planned = _planned_days(block)
    measured = inputs.days_per_week if inputs else None
    if measured and planned:
        adherence = min(1.0, measured / planned)
    else:
        adherence = float(_ADJUST["default_adherence"])
    adherence = max(float(_ADJUST["adherence_floor"]), adherence)
    sets = _pattern_sets(block, catalog, pattern)
    usual = (inputs.weekly_sets_by_pattern.get(pattern) if inputs and pattern else None)
    volume = 1.0
    if usual and sets:
        volume = 1 + float(_ADJUST["volume_weight"]) * (sets / usual - 1)
        volume = max(float(_ADJUST["volume_min"]), min(float(_ADJUST["volume_max"]), volume))
    facts: dict[str, Any] = {"adherence": round(adherence * 100)}
    if usual and sets:
        facts |= {"sets": sets, "usual": round(usual, 1), "pattern": pattern}
    return rate * adherence * volume, facts


def _reps_target(p: Prescription) -> int:
    """The bottom of the rep range: the weight to expect there (double progression adds
    reps up the range, then weight)."""
    reps = p.rep_low or p.rep_high or 8
    return max(1, min(MAX_REPS, reps))


def pick_lifts(block: Block, catalog: ExerciseCatalog,
               history: dict[str, list[tuple[date, float]]]) -> list[Prescription]:
    """Up to MAX_LIFTS of the block's lifts with logged weights: main lifts (first in a
    session) first, then other loaded compounds, by how often the block trains them."""
    seen: dict[str, tuple[int, int, Prescription]] = {}
    for w in _training_weeks(block):
        for s in w.sessions:
            if s.ad_hoc:
                continue
            for i, p in enumerate(s.prescriptions):
                if p.exercise_id not in history or is_timed(p):
                    continue
                if p.intensity_type == IntensityType.bodyweight:
                    continue
                ex = catalog.get(p.exercise_id)
                if ex is None or ex.equipment == "body only":
                    continue
                if i > 0 and ex.mechanic != "compound":
                    continue
                main, count, first = seen.get(p.exercise_id, (0, 0, p))
                seen[p.exercise_id] = (main + (i == 0), count + 1, first)
    ranked = sorted(seen.values(), key=lambda t: (-t[0], -t[1], t[2].display_name))
    return [t[2] for t in ranked[:MAX_LIFTS]]


def forecast_lift(
    p: Prescription, block: Block, catalog: ExerciseCatalog,
    points: list[tuple[date, float]], *, start: date, level: str,
    inputs: PlanningInputs | None,
) -> LiftForecast:
    ex = catalog.get(p.exercise_id)
    pattern = movement_pattern(ex.name if ex else p.display_name)
    base, last = _baseline(points)
    # The profile's e1RM for the lift is the one the planner set the starting load from:
    # start the forecast there too, so week 1 reads as the plan's own load.
    if ex is not None and inputs is not None:
        from app.coach.planner import _norm

        for key, value in inputs.e1rm_estimates.items():
            if value and _norm(key.split(":", 1)[-1]) == _norm(ex.name):
                base = float(value)
                break
    rate = _rate(points, level, start)
    pct, adjust_facts = _adjust(rate.pct, block, catalog, pattern, inputs)
    reps = _reps_target(p)
    rir = _rir_of(p)
    step = _step(ex.equipment if ex else None)

    half = max(float(_BAND["min_half_width_pct"]), rate.scatter_pct or 0.0)
    if rate.basis == "prior":
        half *= float(_BAND["prior_widen"])
    weeks_off = (start - last).days // 7
    loss = 0.0
    logged = base
    if (start - last).days > int(_BAND["stale_days"]):
        half *= float(_BAND["stale_widen"])
        # Strength falls during a break, more the longer it lasts (detraining claim).
        loss = min(float(_BAND["break_loss_max_pct"]),
                   float(_BAND["break_loss_pct_per_week"]) * max(0, weeks_off - 2))
        logged = base
        base *= 1 - loss / 100

    weeks: list[ForecastWeek] = []
    gained = 0  # training weeks of gain before this week
    for ahead, w in enumerate(_training_weeks(block)):
        mid = base * (1 + pct / 100) ** gained
        h = half * (1 + float(_BAND["widen_per_week"]) * ahead) / 100
        low, high = mid * (1 - h), mid * (1 + h)
        weeks.append(ForecastWeek(
            index=w.index, deload=w.is_deload,
            low=round(low, 1), mid=round(mid, 1), high=round(high, 1),
            weight_low=_round(weight_for(low, reps, rir), step, "down"),
            weight_mid=_round(weight_for(mid, reps, rir), step),
            weight_high=_round(weight_for(high, reps, rir), step, "up"),
        ))
        if not w.is_deload:
            gained += 1

    name = p.display_name
    why = [_LIFTS.trace(kind="forecast", lift=name)]
    rate_facts: dict[str, Any] = {"lift": name, "rate": f"{pct:.2g}"}
    if rate.basis != "prior":
        rate_facts["points"] = rate.points
    if rate.basis != "own":
        rate_facts["level"] = level
    why.append(_RATE.trace(rate.basis, kind="forecast", **rate_facts))
    if "sets" in adjust_facts:
        why.append(_ADJUST.trace(kind="forecast", **adjust_facts))
    else:
        why.append(_ADJUST.trace(kind="forecast", text=(
            f"Adjusted for how often you train (about {adjust_facts['adherence']}% of "
            "planned sessions); deload weeks hold."), **adjust_facts))
    if loss:
        why.append(_BAND.trace("break", kind="forecast", lift=name, weeks_off=weeks_off,
                               loss=f"{loss:g}", half_width=f"{half:.1f}"))
    else:
        why.append(_BAND.trace(kind="forecast", half_width=f"{half:.1f}"))
    return LiftForecast(
        exercise_id=p.exercise_id, display_name=name, pattern=pattern, reps=reps, rir=rir,
        basis=rate.basis, rate_pct_per_week=round(pct, 2), baseline_e1rm=round(logged, 1),
        last_logged=last, points=rate.points, weeks=weeks, why=why,
    )


def build(
    plan: Plan, observations: list[Observation], catalog: ExerciseCatalog, *,
    user: UserModel | None = None, inputs: PlanningInputs | None = None,
) -> list[LiftForecast]:
    """Forecasts for the plan's block from the history logged before it starts."""
    if not plan.blocks:
        return []
    block = plan.blocks[0]
    start = plan.start_date() or clock.today()
    history = lift_history(observations, catalog, before=start)
    level = _level(user, inputs)
    return [
        forecast_lift(p, block, catalog, history[p.exercise_id], start=start, level=level,
                      inputs=inputs)
        for p in pick_lifts(block, catalog, history)
    ]


def history_for(repo: Repository, user_id: str, plan: Plan) -> list[Observation]:
    """The observations a forecast or a check reads: a year before the block to today."""
    start = plan.start_date() or clock.today()
    return effective_observations(repo, ObservationQuery(
        user_id=user_id,
        start_day=start - timedelta(weeks=int(_RATE["history_weeks"]) + 1),
        end_day=max(clock.today(), start),
    ))


def attach(plan: Plan, repo: Repository, catalog: ExerciseCatalog, *,
           user: UserModel | None = None, inputs: PlanningInputs | None = None) -> Plan:
    """Put the block's forecasts on the plan (called when the block is built)."""
    if plan.blocks:
        plan.blocks[0].forecasts = build(
            plan, history_for(repo, plan.user_id, plan), catalog, user=user, inputs=inputs,
        )
    return plan


def forecasts_of(plan: Plan, repo: Repository, catalog: ExerciseCatalog) -> list[LiftForecast]:
    """The block's stored forecasts, or (for a block built before forecasts existed) the
    same forecast made now from the history before the block started."""
    if not plan.blocks:
        return []
    if plan.blocks[0].forecasts:
        return plan.blocks[0].forecasts
    from app.coach.profile import ProfileService

    user = repo.get_user_model(plan.user_id)
    inputs = ProfileService(repo).get_planning_inputs(plan.user_id)
    return build(plan, history_for(repo, plan.user_id, plan), catalog, user=user, inputs=inputs)


# ------------------------------------------------------------------ expected vs actual
@dataclass
class LiftStatus:
    exercise_id: str
    lift: str
    status: str  # ahead | inside | below | no_data | not_started
    week: int | None = None  # the latest block week with logs
    actual: float | None = None  # best e1RM that week
    actual_set: str | None = None  # the set behind it, "24 kg × 10"
    low: float | None = None
    mid: float | None = None
    high: float | None = None
    weeks_below: int = 0
    sessions_ahead: int = 0  # logged sessions above their week's band
    causes: list[str] = field(default_factory=list)
    text: str = ""

    @property
    def ahead_confirmed(self) -> bool:
        """Ahead on enough sessions to act on (one good day never moves the plan)."""
        return self.status == "ahead" and self.sessions_ahead >= int(_CHECK["ahead_sessions"])

    @property
    def behind(self) -> bool:
        """Below the band long enough to act on."""
        return self.status == "below" and self.weeks_below >= int(_CHECK["below_weeks"])

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"exercise_id": self.exercise_id, "lift": self.lift,
                               "status": self.status, "text": self.text}
        for k in ("week", "actual", "actual_set", "low", "mid", "high"):
            v = getattr(self, k)
            if v is not None:
                out[k] = v
        if self.weeks_below:
            out["weeks_below"] = self.weeks_below
        if self.causes:
            out["causes"] = self.causes
        return out


def _week_dates(w: Week) -> tuple[date, date] | None:
    days = [s.date for s in w.sessions]
    if not days:
        return None
    monday = _monday(min(days))
    return monday, monday + timedelta(days=6)


def _sessions_above(block: Block, exercise_id: str, bands: dict[int, ForecastWeek],
                    as_of: date) -> int:
    """Logged sessions whose best set of the lift beat the top of that week's band."""
    n = 0
    for w in _training_weeks(block):
        band = bands.get(w.index)
        if band is None or band.deload:
            continue
        for s in w.sessions:
            if s.date > as_of:
                continue
            best = max((_set_value(a, p) for p in s.prescriptions if p.exercise_id == exercise_id
                        for a in p.actuals), default=0.0)
            n += best > band.high
    return n


def _set_value(a, p: Prescription) -> float:
    if not a.reps or not a.weight_kg or not 0 < a.reps <= MAX_REPS:
        return 0.0
    rir = max(0.0, min(5.0, 10 - a.rpe)) if a.rpe is not None else _rir_of(p)
    return set_e1rm(a.reps, a.weight_kg, rir)


def _actual_by_week(block: Block, exercise_id: str, as_of: date
                    ) -> dict[int, tuple[float, str]]:
    """Block week → (best e1RM, the set) from the plan's Actuals of that lift. A set's
    reps in reserve come from its RPE when logged, else the prescription's target: done as
    prescribed, a set reads exactly on the plan's e1RM."""
    out: dict[int, tuple[float, str]] = {}
    for w in _training_weeks(block):
        for s in w.sessions:
            if s.date > as_of:
                continue
            for p in s.prescriptions:
                if p.exercise_id != exercise_id:
                    continue
                for a in p.actuals:
                    v = _set_value(a, p)
                    if not v:
                        continue
                    if w.index not in out or v > out[w.index][0]:
                        out[w.index] = (v, f"{a.weight_kg or 0:g} kg × {a.reps}")
    return out


def check(plan: Plan, forecasts: list[LiftForecast], observations: list[Observation],
          catalog: ExerciseCatalog, *, as_of: date | None = None) -> list[LiftStatus]:
    """Each forecast lift against its band, as of `as_of`."""
    as_of = as_of or clock.today()
    if not plan.blocks:
        return []
    block = plan.blocks[0]
    weeks = {w.index: w for w in _training_weeks(block)}
    out: list[LiftStatus] = []
    for f in forecasts:
        bands = {fw.index: fw for fw in f.weeks}
        actual = _actual_by_week(block, f.exercise_id, as_of)
        tested = [i for i in sorted(actual) if i in bands and not bands[i].deload]
        start = plan.start_date()
        if not tested:
            out.append(LiftStatus(
                f.exercise_id, f.display_name,
                "not_started" if start is None or start > as_of else "no_data",
                text=(i18n._("No logged weights on {lift} in this plan yet.", lift=f.display_name)
                      if start is not None and start <= as_of else
                      i18n._("{lift}: the plan hasn't started yet.", lift=f.display_name)),
            ))
            continue
        latest = tested[-1]
        band, (value, top_set) = bands[latest], actual[latest]
        status = ("ahead" if value > band.high else "below" if value < band.low else "inside")
        below_run: list[int] = []
        for i in reversed(tested):
            if actual[i][0] < bands[i].low:
                below_run.append(i)
            else:
                break
        st = LiftStatus(
            f.exercise_id, f.display_name, status, week=latest, actual=round(value, 1),
            actual_set=top_set, low=band.low, mid=band.mid, high=band.high,
            weeks_below=len(below_run),
            sessions_ahead=_sessions_above(block, f.exercise_id, bands, as_of),
        )
        facts = _in_weights(f, value, band)
        if st.behind:
            spans = [_week_dates(weeks[i]) for i in below_run if i in weeks]
            spans = [s for s in spans if s is not None]
            ex = catalog.get(f.exercise_id)
            st.causes = causes(plan, observations, set(ex.primary_muscles if ex else []),
                               min(s[0] for s in spans), min(as_of, max(s[1] for s in spans)),
                               as_of=as_of)
            cause = (i18n._("Likely why: {causes}.", causes="; ".join(st.causes)) if st.causes
                     else i18n._("No visible cause in your workouts, sleep, recovery or other sport."))
            st.text = _CHECK.said("below", weeks=st.weeks_below, cause=cause, **facts)
        else:
            st.text = _CHECK.said("ahead" if status == "ahead" else "inside", **facts)
            if status == "below":
                st.text = i18n._("{lift} dipped under its forecast this week (about {actual} kg × "
                                 "{reps} against {low}-{high}); one week is not a trend yet.",
                                 lift=f.display_name, actual=facts["actual"], reps=f.reps,
                                 low=facts["low"], high=facts["high"])
        out.append(st)
    return out


def _in_weights(f: LiftForecast, value: float, band: ForecastWeek) -> dict[str, Any]:
    """An e1RM against a week's band, said the way the athlete reads it: the weight for the
    forecast's reps ("about 70 kg × 4 against 72.5-77.5")."""
    actual = weight_for(value, f.reps, f.rir)
    return {"lift": f.display_name, "reps": f.reps, "actual": f"{round(actual * 2) / 2:g}",
            "low": f"{band.weight_low:g}", "high": f"{band.weight_high:g}"}


def _metric(o: Observation) -> str:
    m = o.payload.get("metric")
    return str(getattr(m, "value", m) or "")


def _values(observations: list[Observation], metric: str, start: date, end: date
            ) -> list[float]:
    out = []
    for o in observations:
        if o.kind != ObservationKind.health or _metric(o) != metric:
            continue
        v = o.payload.get("value")
        if start <= o.day <= end and isinstance(v, int | float) and not isinstance(v, bool):
            out.append(float(v))
    return out


_MISSED = i18n.N_("you missed {missed} of {due} workouts in those weeks")


def is_missed_cause(cause: str) -> bool:
    """The cause `causes` gives for missed workouts, in the reader's language."""
    return cause.startswith(i18n._(_MISSED).split("{", 1)[0])


def causes(plan: Plan, observations: list[Observation], muscles: set[str], start: date,
           end: date, *, as_of: date) -> list[str]:
    """Visible reasons a lift fell behind between `start` and `end`, in plain words."""
    from app.coach.athlete_state import sport_muscles

    found: list[str] = []
    due = [s for s in plan.all_sessions()
           if not s.ad_hoc and start <= s.date <= end and s.date < as_of]
    missed = [s for s in due if s.status != SessionStatus.done]
    if due and len(missed) / len(due) >= float(_CHECK["missed_share"]):
        found.append(i18n._(_MISSED, missed=len(missed), due=len(due)))

    before = (start - timedelta(days=28), start - timedelta(days=1))
    sleep = _values(observations, "sleep_hours", start, end)
    usual_sleep = _values(observations, "sleep_hours", *before)
    if sleep:
        mean = sum(sleep) / len(sleep)
        usual = sum(usual_sleep) / len(usual_sleep) if usual_sleep else None
        if mean < float(_CHECK["short_sleep_hours"]):
            found.append(i18n._("sleep averaged {hours} h a night", hours=f"{mean:.1f}"))
        elif usual is not None and usual - mean >= float(_CHECK["sleep_drop_hours"]):
            found.append(i18n._("sleep dropped from {usual} to {hours} h a night",
                                usual=f"{usual:.1f}", hours=f"{mean:.1f}"))

    hrv = _values(observations, "hrv", start, end)
    usual_hrv = _values(observations, "hrv", *before)
    if hrv and len(usual_hrv) >= 7:
        sd = statistics.pstdev(usual_hrv)
        if sd > 0:
            z = (sum(hrv) / len(hrv) - statistics.fmean(usual_hrv)) / sd
            if z <= -float(_CHECK["hrv_drop_sd"]):
                found.append(i18n._("your recovery readings ran well under their usual level"))

    minutes: dict[str, float] = defaultdict(float)
    loaded: set[str] = set()
    for o in observations:
        p = o.payload
        if o.kind != ObservationKind.activity or p.get("type") == "set":
            continue
        kind = str(getattr(p.get("kind"), "value", p.get("kind")) or "")
        if kind == "strength" or not start <= o.day <= end:
            continue
        mins = (p.get("duration_seconds") or 0) / 60
        hit = sport_muscles(p.get("sport"), p.get("name"), mins) & muscles
        if hit:
            minutes[str(p.get("sport") or p.get("name") or kind or "sport").replace("_", " ")] += mins
            loaded |= hit
    weeks = max(1.0, ((end - start).days + 1) / 7)
    per_week = sum(minutes.values()) / weeks
    if per_week >= float(_CHECK["off_plan_minutes"]):
        sports = ", ".join(sorted(minutes, key=lambda k: -minutes[k])[:2])
        from app.i18n_content import muscle_name

        found.append(i18n._("about {hours} h a week of {sports} outside the plan, working your "
                            "{muscles}", hours=f"{per_week / 60:.1f}", sports=sports,
                            muscles=i18n.join_and([muscle_name(m) for m in sorted(loaded)])))
    return found


# ------------------------------------------------------------------ block-end review
def block_finished(plan: Plan, as_of: date) -> bool:
    days = [s.date for s in plan.all_sessions() if not s.ad_hoc]
    return bool(days) and max(days) < as_of


def review(plan: Plan, forecasts: list[LiftForecast], observations: list[Observation],
           catalog: ExerciseCatalog, *, as_of: date | None = None) -> list[dict[str, Any]] | None:
    """What each forecast predicted, what happened and what changes next block. None
    while the block is still running."""
    as_of = as_of or clock.today()
    if not plan.blocks or not block_finished(plan, as_of):
        return None
    block = plan.blocks[0]
    statuses = {s.exercise_id: s for s in check(plan, forecasts, observations, catalog,
                                               as_of=as_of)}
    out: list[dict[str, Any]] = []
    for f in forecasts:
        last = next((w for w in reversed(f.weeks) if not w.deload), None)
        if last is None:
            continue
        actual = _actual_by_week(block, f.exercise_id, as_of)
        best = max(actual.values(), default=None)
        item: dict[str, Any] = {
            "exercise_id": f.exercise_id, "lift": f.display_name, "week": last.index,
            "predicted": {"low": last.low, "mid": last.mid, "high": last.high,
                          "weight": f"{last.weight_mid:g} kg × {f.reps}"},
        }
        if best is None:
            item |= {"verdict": "no_data",
                     "text": i18n._("{lift}: no logged weights this plan, so nothing to compare. "
                                    "Log the sets next plan and the forecast tightens.",
                                    lift=f.display_name)}
            out.append(item)
            continue
        value, top_set = best
        verdict = "ahead" if value > last.high else "below" if value < last.low else "inside"
        st = statuses.get(f.exercise_id)
        if verdict == "ahead":
            nxt = i18n._("Your next plan starts from there and climbs a bit faster.")
        elif verdict == "inside":
            nxt = i18n._("On track: your next plan carries on from there.")
        elif st is not None and st.causes:
            nxt = i18n._("Below forecast, likely because {causes}. Your next plan starts from where "
                         "you are, and that is the thing to fix.", causes="; ".join(st.causes))
        else:
            nxt = i18n._("Below forecast with no visible cause: your next plan starts from where you "
                         "are, with one less set on it while your body catches up.")
        item |= {
            "verdict": verdict, "actual": round(value, 1), "actual_set": top_set,
            "text": _CHECK.said("review", week=last.index, mid=f"{last.weight_mid:g}",
                                next=nxt, **_in_weights(f, value, last)),
        }
        out.append(item)
    return out


def review_message(items: list[dict[str, Any]]) -> str | None:
    """The block-end review as one chat message."""
    lines = [i["text"] for i in items if i.get("verdict") != "no_data"]
    if not lines:
        return None
    return i18n._("**How your last plan went: what we expected and what you did**") + "\n\n" + "\n".join(
        f"- {ln}" for ln in lines)


# ------------------------------------------------------------------ one read for API + coach
def report(plan: Plan, repo: Repository, catalog: ExerciseCatalog, *,
           as_of: date | None = None) -> dict[str, Any]:
    """Forecasts, where each lift stands, and the block review once the block is over."""
    as_of = as_of or clock.today()
    forecasts = forecasts_of(plan, repo, catalog)
    observations = history_for(repo, plan.user_id, plan)
    statuses = check(plan, forecasts, observations, catalog, as_of=as_of)
    return {
        "plan_id": plan.id,
        "forecasts": [f.model_dump(mode="json") for f in forecasts],
        "status": [s.as_dict() for s in statuses],
        "review": review(plan, forecasts, observations, catalog, as_of=as_of),
    }


def statuses_for(plan: Plan, repo: Repository, catalog: ExerciseCatalog, *,
                 as_of: date | None = None) -> list[LiftStatus]:
    forecasts = forecasts_of(plan, repo, catalog)
    if not forecasts:
        return []
    return check(plan, forecasts, history_for(repo, plan.user_id, plan), catalog, as_of=as_of)
