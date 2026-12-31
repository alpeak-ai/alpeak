"""The athlete's current state, for the coach and the code that builds sessions (DESIGN.md
§5, §8, §9).

The profile holds durable aggregates; this is what is true *now* and changes day to day:

* **recovery** — HRV against its baseline, last night's sleep, Garmin body battery and
  training readiness, resting HR against its baseline, today's readiness check-in
  (sleep / energy / soreness / stress) and body regions the athlete said are sore. It reads
  to one verdict (`stretched` / `ok` / `unknown`) with the reasons behind it.
* **recent training** — the last two weeks, every source: plan sessions (what was
  prescribed against what was done, or that it was skipped or missed) and training outside
  the plan (Garmin runs, rides, sports and strength workouts that matched no session).
* **where the block is** — week n of m, deload or not, the block's goal.

Built fresh from the stores on every read (no caching, no LLM): the chat turn gets it as a
short context block, `get_plan` returns it, and the code that builds or checks a session
(an extra session, a proposal's advisories) reads the muscles trained off-plan from it.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app import clock
from app.coach import safety
from app.coach.chat_traits import clean_text
from app.data.dedupe import effective_observations
from app.data.exercise_db import ExerciseCatalog
from app.data.observation import ObservationQuery
from app.data.repository import Repository
from app.models import (
    ActivityKind,
    Observation,
    ObservationKind,
    Plan,
    PlannedEvent,
    Session,
    SessionStatus,
    UserModel,
)

#: How far back "recent training" looks.
RECENT_DAYS = 14
#: How long a region the athlete said is sore stays protected (DOMS clears in ~2-4 days).
SORENESS_DAYS = 4
#: HRV 7-day mean at or below this many baseline SDs reads as stretched recovery (the same
#: threshold the medium loop eases a week on).
HRV_STRETCHED_Z = -1.0
SHORT_SLEEP_HOURS = 6.0
LOW_SLEEP_SCORE = 60
LOW_BODY_BATTERY = 30
LOW_GARMIN_READINESS = 40
RHR_ELEVATED_BPM = 5.0
#: How far ahead planned events show in the state.
UPCOMING_DAYS = 14
#: Off-plan endurance/sport sessions shorter than this don't count as loading the legs.
MIN_LOADING_MINUTES = 20

# Sport words (Garmin typeKey or activity name, English, French, German or Italian, accents dropped,
# ß as "ss") → the primary muscles they load. A planned sport is named in the athlete's own
# language, so every language the app speaks is listed.
_SPORT_MUSCLES: list[tuple[tuple[str, ...], frozenset[str]]] = [
    (("run", "trail", "hike", "hiking", "soccer", "football", "basketball", "tennis",
      "padel", "squash", "badminton", "ski", "hockey", "rugby", "volleyball", "handball",
      "course", "footing", "jogging", "randonn", "rando ", "foot", "basket", "volley",
      "match", "danse", "dance", "crossfit", "hyrox", "lauf", "jogg", "wander", "fussball",
      "skifahr", "langlauf", "tanz", "spiel ", "corsa", "correre", "calcio", "calcetto",
      "escursion", " sci ", "sci di fondo", "pallavolo", "pallacanestro", "danza", "ballo",
      "partita"),
     frozenset({"quadriceps", "hamstrings", "calves", "glutes"})),
    (("cycl", "bike", "biking", "spin", "velo", "vtt", "radfahr", "rennrad", "fahrrad", "radeln",
      "radtour", "bici", "ciclismo"), frozenset({"quadriceps", "glutes"})),
    (("row", "aviron", "kayak", "canoe", "paddle", "rudern", "kajak", "kanu", "canottaggio", "canoa"),
     frozenset({"lats", "middle back", "quadriceps"})),
    (("swim", "natation", "nage", "piscine", "schwimm", "nuot", "piscina"), frozenset({"lats", "shoulders"})),
    (("climb", "boulder", "escalade", "grimpe", "bloc", "kletter", "arrampic"),
     frozenset({"lats", "biceps", "forearms"})),
    (("box", "judo", "karate", "jiu", "lutte", "wrestl", "martial", "mma", "ringen", "kampfsport", "lotta", "pugilato",
      "arti marziali"),
     frozenset({"shoulders", "chest", "quadriceps", "glutes"})),
    (("pilates", "gainage"), frozenset({"abdominals"})),
]
_WALKS = ("walk", "marche", "promenade", "balade", "spazier", "camminat", "passeggiat")
#: Activities that don't get anyone out of breath: no part of the week's moving minutes.
_STILL = ("yoga", "stretch", "etirement", "mobility", "mobilite", "meditat", "sauna", "dehn",
          "mobilitat", "allungament", "breath", "respir")
#: Activities that load nothing worth planning around (a walk, yoga, stretching).
_NO_LOAD = (*_WALKS, *_STILL, "golf")
def _fold(text: str) -> str:
    """Lower case, accents dropped ("Randonnée" → "randonnee")."""
    import unicodedata

    plain = unicodedata.normalize("NFKD", text.lower().replace("ß", "ss"))
    return "".join(c for c in plain if not unicodedata.combining(c))


def sport_known(text: str) -> bool:
    """True when the sport map, or the list of activities that load nothing, names it."""
    folded = f" {_fold(text)} "
    return any(w in folded for words, _ in _SPORT_MUSCLES for w in words) or any(
        w in folded for w in _NO_LOAD)


def is_walking(sport: str | None, name: str | None) -> bool:
    """A recorded activity that is a walk: by its sport when it says one we know, else by
    its name (a hike is one too)."""
    text = f" {_fold(f'{sport or ""} {name or ""}')} "
    return any(w in text for w in (*_WALKS, "hik", "randonn", "rando ", "wander", "escursion"))


def gets_moving(kind: str, sport: str | None, name: str | None) -> bool:
    """A recorded activity whose minutes count as moving more (cardio.walks.v1): a walk, a
    run, a ride, a match; not lifting, yoga or stretching, nor something nobody can place."""
    if kind == "strength":
        return False
    text = _fold(f"{sport or ''} {name or ''}")
    if any(w in text for w in _STILL):
        return False
    return kind == "cardio" or sport_known(text)


def _metric(obs: Observation) -> str:
    m = obs.payload.get("metric")
    return str(getattr(m, "value", m) or "")


def metric_of(obs: Observation) -> str:
    """The health metric an observation carries ("sleep_hours", "hrv", ...)."""
    return _metric(obs)


def _kind(payload: dict) -> str:
    k = payload.get("kind")
    return str(getattr(k, "value", k) or "")


def sport_muscles(sport: str | None, name: str | None, minutes: float) -> frozenset[str]:
    """Muscles an off-plan endurance or sport session loaded (empty for short/easy ones)."""
    if minutes < MIN_LOADING_MINUTES:
        return frozenset()
    text = f" {_fold(f'{sport or ""} {name or ""}')} "
    if any(w in text for w in _NO_LOAD):
        return frozenset()
    for words, muscles in _SPORT_MUSCLES:
        if any(w in text for w in words):
            return muscles
    return frozenset()


# ------------------------------------------------------------------ soreness

def active_soreness(user: UserModel, today: date) -> dict[str, date]:
    """Regions the athlete said are sore in the last SORENESS_DAYS days → when they said it."""
    out: dict[str, date] = {}
    for region, iso in (user.sore_regions or {}).items():
        try:
            said = date.fromisoformat(str(iso)[:10])
        except ValueError:
            continue
        if 0 <= (today - said).days < SORENESS_DAYS:
            out[region] = said
    return out


def record_soreness(user: UserModel, regions: list[str], today: date) -> bool:
    """Remember sore regions with today's date (they expire); drop expired ones. True when
    the user model changed."""
    before = dict(user.sore_regions or {})
    kept = {r: d.isoformat() for r, d in active_soreness(user, today).items()}
    for r in regions:
        kept[r] = today.isoformat()
    user.sore_regions = kept
    return kept != before


def protected_regions(user: UserModel, today: date, *, known: set[str] | None = None
                      ) -> list[str]:
    """Durable injuries plus currently sore regions (the regions an edit must work around).
    `known` limits them to regions the screens can route around."""
    regions = list(dict.fromkeys([*safety.injury_regions(user.injuries),
                                  *active_soreness(user, today)]))
    return [r for r in regions if known is None or r in known]


#: Profile trait keys that hold the athlete's injuries (kept in step with UserModel.injuries).
INJURY_TRAIT_KEYS = frozenset({"injuries", "injury", "constraints"})


def clear_limitations(repo: Repository, user_id: str, regions: list[str], *,
                      traits: bool = True) -> list[str]:
    """Stop protecting injuries / sore areas the athlete says are fine: drop them from the
    user model and the soreness memory and retire their crystallized learnings (which
    otherwise keep re-adding them to the coach's view), and take them out of the profile's
    injury trait unless `traits` is False (the caller is editing that trait itself).
    Returns what was cleared."""
    from app.models import LearningStatus, LearningType

    wanted = [r.strip().lower() for r in regions if r and r.strip()]
    user = repo.get_user_model(user_id)

    def hit(stored: str) -> bool:
        s = stored.strip().lower()
        return any(w == s or w in s for w in wanted)

    injuries = [i for i in user.injuries if hit(i)]
    sore = [r for r in user.sore_regions if hit(r)]
    # The profile's injury trait (written from chat) says the same thing to the coach.
    for trait in repo.list_traits(user_id) if traits else []:
        if trait.key not in INJURY_TRAIT_KEYS:
            continue
        values = injury_values(trait.value)
        keep = [v for v in values if not hit(v)]
        if len(keep) == len(values):
            continue
        injuries += [v for v in values if hit(v) and v not in injuries]
        if keep:
            repo.save_trait(trait.model_copy(update={"value": keep}))
        else:
            repo.delete_trait(user_id, trait.key)
    if not injuries and not sore:
        return []
    user.injuries = [i for i in user.injuries if i not in injuries]
    user.sore_regions = {r: d for r, d in user.sore_regions.items() if r not in sore}
    repo.save_user_model(user)
    gone = {i.strip().lower() for i in injuries}
    for learning in repo.list_learnings(user_id):
        if learning.type == LearningType.injury and learning.key in gone:
            repo.add_learning(learning.model_copy(update={"status": LearningStatus.retired}))
    return injuries + sore


def injury_values(value: Any) -> list[str]:
    """An injury trait's value as region strings."""
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return []


# ------------------------------------------------------------------ state

@dataclass
class Recovery:
    status: str = "unknown"  # stretched | ok | unknown
    reasons: list[str] = field(default_factory=list)
    good: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    check_in: dict[str, Any] = field(default_factory=dict)
    sore: dict[str, str] = field(default_factory=dict)  # region -> ISO day reported

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"status": self.status}
        if self.reasons:
            out["why"] = self.reasons
        if self.good:
            out["looks_fine"] = self.good
        if self.metrics:
            out["metrics"] = self.metrics
        if self.check_in:
            out["todays_check_in"] = self.check_in
        if self.sore:
            out["sore_regions"] = self.sore
        return out


@dataclass
class TrainingEntry:
    day: date
    source: str  # plan | off_plan
    title: str
    status: str  # done | skipped | missed | planned
    minutes: int | None = None
    muscles: frozenset[str] = frozenset()
    lines: list[str] = field(default_factory=list)  # prescribed vs done per exercise

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "date": self.day.isoformat(),
            "weekday": self.day.strftime("%A"),
            "source": self.source,
            "what": self.title,
            "status": self.status,
        }
        if self.minutes:
            out["minutes"] = self.minutes
        if self.muscles:
            out["muscles"] = sorted(self.muscles)
        if self.lines:
            out["exercises"] = self.lines
        return out


@dataclass
class AthleteState:
    today: date
    recovery: Recovery = field(default_factory=Recovery)
    recent: list[TrainingEntry] = field(default_factory=list)
    block: dict[str, Any] = field(default_factory=dict)
    # Planned events ahead (DESIGN.md §9): sports the plan works around, days off.
    upcoming: list[PlannedEvent] = field(default_factory=list)
    # The athlete's coach notes, as prompt lines (app/coach/coach_notes.py).
    notes: list[str] = field(default_factory=list)

    # ---- for code
    def off_plan_muscles(self) -> dict[date, frozenset[str]]:
        """Primary muscles trained outside the plan, by day."""
        out: dict[date, set[str]] = defaultdict(set)
        for e in self.recent:
            if e.source == "off_plan" and e.muscles:
                out[e.day] |= e.muscles
        return {d: frozenset(m) for d, m in out.items()}

    def off_plan_near(self, day: date, days: int = 1) -> list[TrainingEntry]:
        """Off-plan sessions that loaded muscles within `days` of `day`."""
        return [
            e for e in self.recent
            if e.source == "off_plan" and e.muscles and abs((e.day - day).days) <= days
        ]

    @property
    def stretched(self) -> bool:
        return self.recovery.status == "stretched"

    # ---- for the model
    def as_dict(self) -> dict[str, Any]:
        return {
            "today": self.today.isoformat(),
            "recovery": self.recovery.as_dict(),
            "recent_training": [e.as_dict() for e in self.recent],
            **({"block": self.block} if self.block else {}),
            **({"coming_up": [_event_line(e) for e in self.upcoming]} if self.upcoming else {}),
        }

    def prompt_block(self) -> str:
        """The short per-turn context block (kept out of the cached prefix: it changes
        daily)."""
        r = self.recovery
        lines = ["Recovery and recent training (today " + self.today.isoformat() + "):"]
        verdict = {
            # Lowercase: the model quoted "STRETCHED" to a tired athlete (coach eval
            # bad_night_today, 2026-11-27).
            "stretched": "stretched (low, go easier)",
            "ok": "ok",
            "unknown": "unknown (no recent recovery data or check-in)",
        }[r.status]
        lines.append(f"- Recovery: {verdict}"
                     + (f" ({'; '.join(r.reasons)})" if r.reasons else "")
                     + (f"; fine: {'; '.join(r.good)}" if r.good else ""))
        if r.sore:
            lines.append("- Sore now (said in chat, protect for a few days): " + ", ".join(
                f"{k} (since {v})" for k, v in r.sore.items()
            ))
        if self.block:
            b = self.block
            text = f"- Block: {b.get('goal', '')} — "
            if b.get("week"):
                text += f"week {b['week']} of {b['weeks']}"
                if b.get("deload"):
                    text += " (deload week)"
            elif b.get("starts"):
                text += f"starts {b['starts']}"
            lines.append(text.rstrip(" —"))
        lines += self.notes
        if self.upcoming:
            lines.append("- Coming up (planned events; the plan works around them, "
                         "plan_event already offered the options):")
            for e in self.upcoming[:8]:
                lines.append(f"  - {_event_line(e)}")
        if self.recent:
            lines.append(f"- Last {RECENT_DAYS} days (newest first):")
            for e in sorted(self.recent, key=lambda e: e.day, reverse=True)[:12]:
                head = f"  - {e.day.strftime('%a')} {e.day.isoformat()}: {e.title}"
                if e.source == "off_plan":
                    head += " [outside the plan]"
                head += f", {e.status}"
                if e.minutes:
                    head += f", {e.minutes} min"
                if e.source == "off_plan" and e.muscles:
                    head += f" (loads {', '.join(sorted(e.muscles))})"
                lines.append(head)
                for ln in e.lines[:6]:
                    lines.append(f"    · {ln}")
        else:
            lines.append(f"- No training recorded in the last {RECENT_DAYS} days.")
        return "\n".join(lines)


# ------------------------------------------------------------------ builders

def _recovery(repo: Repository, user: UserModel, health: list[Observation], today: date
              ) -> Recovery:
    from app.coach.extractors import ExtractionContext, HRVReadinessExtractor

    rec = Recovery()
    by_metric: dict[str, list[tuple[date, float]]] = defaultdict(list)
    for o in health:
        v = o.payload.get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            by_metric[_metric(o)].append((o.day, float(v)))
    for series in by_metric.values():
        series.sort()

    def latest(metric: str, max_age: int = 1) -> tuple[date, float] | None:
        series = [x for x in by_metric.get(metric, []) if 0 <= (today - x[0]).days <= max_age]
        return series[-1] if series else None

    # HRV: the same 7-day vs 28-day reading the profile uses, only if recent.
    hrv_recent = latest("hrv", max_age=2)
    if hrv_recent is not None:
        ctx = ExtractionContext(user_id=user.user_id, observations=health)
        traits = {t.key: t.value for t in HRVReadinessExtractor.extract(ctx).traits}
        z = traits.get("hrv_readiness")
        if isinstance(z, (int, float)):
            rec.metrics["hrv_vs_baseline_sd"] = round(float(z), 2)
            rec.metrics["hrv_ms"] = round(hrv_recent[1])
            if z <= HRV_STRETCHED_Z:
                rec.reasons.append(f"HRV {abs(z):.1f} SD below its 4-week baseline")
            else:
                rec.good.append("HRV near baseline" if z < 0.5 else "HRV above baseline")
    sleep = latest("sleep_hours")
    if sleep is not None:
        rec.metrics["sleep_hours_last_night"] = round(sleep[1], 1)
        if sleep[1] < SHORT_SLEEP_HOURS:
            rec.reasons.append(f"short sleep ({sleep[1]:.1f} h)")
        else:
            rec.good.append(f"slept {sleep[1]:.1f} h")
    score = latest("sleep_score")
    if score is not None:
        rec.metrics["sleep_score"] = round(score[1])
        if score[1] < LOW_SLEEP_SCORE:
            rec.reasons.append(f"poor sleep score ({score[1]:.0f})")
    bb = latest("body_battery", max_age=0)
    if bb is not None:
        rec.metrics["body_battery"] = round(bb[1])
        if bb[1] < LOW_BODY_BATTERY:
            rec.reasons.append(f"low body battery ({bb[1]:.0f})")
    ready = latest("readiness", max_age=0)
    if ready is not None:
        rec.metrics["garmin_training_readiness"] = round(ready[1])
        if ready[1] < LOW_GARMIN_READINESS:
            rec.reasons.append(f"low Garmin training readiness ({ready[1]:.0f})")
        else:
            rec.good.append(f"Garmin readiness {ready[1]:.0f}")
    rhr = by_metric.get("resting_heart_rate", [])
    rhr_today = latest("resting_heart_rate")
    baseline = [v for d, v in rhr if 0 < (today - d).days <= 28]
    if rhr_today is not None and len(baseline) >= 7:
        mean = sum(baseline) / len(baseline)
        rec.metrics["resting_hr"] = round(rhr_today[1])
        rec.metrics["resting_hr_baseline"] = round(mean)
        if rhr_today[1] - mean >= RHR_ELEVATED_BPM:
            rec.reasons.append(f"resting HR {rhr_today[1] - mean:.0f} bpm above baseline")

    entry = repo.get_readiness(user.user_id, today.isoformat())
    if entry is not None:
        check = {k: getattr(entry, k) for k in ("sleep", "energy", "soreness", "stress")
                 if getattr(entry, k) is not None}
        if entry.note:
            check["note"] = entry.note
        rec.check_in = {**check, "scale": "1-5 (soreness/stress: 5 = very)"}
        if (entry.sleep or 5) <= 2:
            rec.reasons.append(f"rated sleep {entry.sleep}/5")
        if (entry.energy or 5) <= 2:
            rec.reasons.append(f"rated energy {entry.energy}/5")
        if (entry.soreness or 0) >= 4:
            rec.reasons.append(f"rated soreness {entry.soreness}/5")
        if (entry.stress or 0) >= 4:
            rec.reasons.append(f"rated stress {entry.stress}/5")
        if not any(r.startswith("rated") for r in rec.reasons):
            rec.good.append("check-in looks fine")

    rec.sore = {r: d.isoformat() for r, d in active_soreness(user, today).items()}
    if rec.sore:
        rec.reasons.append("sore: " + ", ".join(rec.sore))
    if rec.reasons:
        rec.status = "stretched"
    elif rec.metrics or rec.check_in:
        rec.status = "ok"
    return rec


def recovery_on(repo: Repository, user: UserModel, health: list[Observation], day: date
                ) -> Recovery:
    """Recovery as it read on `day` (device numbers, that day's readiness ratings)."""
    return _recovery(repo, user, health, day)


_DONE_ON = re.compile(r"\(done (\d{4}-\d{2}-\d{2})\)")


def session_day(s: Session) -> date:
    """When a done session was actually trained: a fuzzy-matched Garmin pull keeps the
    planned date but records the real one (in the focus note, and on the actuals)."""
    m = _DONE_ON.search(s.focus or "")
    if m:
        return date.fromisoformat(m.group(1))
    stamps = [a.performed_at.date() for p in s.prescriptions for a in p.actuals if a.performed_at]
    return min(stamps) if stamps else s.date


def _did(actuals) -> str:
    """'3 sets: 8, 8, 6 reps @60 kg, RPE 9' from the Actuals of one prescription, with the
    sets skipped and why ('1 set, skipped 2 (pain)'). Sets logged by hand count instead of
    the watch's (manual wins)."""
    actuals = [a for a in actuals if a.source != "garmin" and a.sets is not None] or actuals
    sets = sum(a.sets if a.sets is not None else 1 for a in actuals)
    # Sets all the same are said once ("3 sets: 10 reps").
    done = [x for a in actuals for x in (a.each_set or a.every_set()[:1])]
    reps = [str(x.reps) for x in done if x.reps is not None]
    weights = sorted({x.weight_kg for x in done if x.weight_kg})
    rpes = [a.rpe for a in actuals if a.rpe is not None]
    text = f"{sets} set{'s' if sets != 1 else ''}"
    if reps:
        text += ": " + ", ".join(reps) + " reps"
    if weights:
        text += " @" + "/".join(f"{w:g}" for w in weights) + " kg"
    if rpes:
        text += f", RPE {max(rpes):g}"
    skipped = sum(a.skipped_sets or 0 for a in actuals)
    if skipped:
        why = sorted({a.skip_reason.replace("_", " ") for a in actuals if a.skip_reason})
        text += f", skipped {skipped}" + (f" ({', '.join(why)})" if why else "")
    liked = [a.liked for a in actuals if a.liked is not None]
    if liked:
        text += ", liked it" if liked[-1] else ", didn't like it"
    return text


def _plan_entries(plan: Plan, catalog: ExerciseCatalog, today: date, start: date
                  ) -> list[TrainingEntry]:
    from app.coach import session_edit

    out: list[TrainingEntry] = []
    for s in plan.all_sessions():
        day = session_day(s) if s.status == SessionStatus.done else s.date
        if not (start <= day < today or (day == today and s.status == SessionStatus.done)):
            continue
        if s.status == SessionStatus.done:
            status = "done"
        elif s.status == SessionStatus.skipped:
            status = "skipped"
        else:
            status = "missed"  # a past planned session nobody logged
        muscles: set[str] = set()
        lines: list[str] = []
        for p in s.prescriptions:
            ex = catalog.get(p.exercise_id)
            if ex is not None and status == "done":
                muscles.update(ex.primary_muscles or [])
            planned = session_edit.numbers(p)
            if status == "done":
                did = _did(p.actuals) if p.actuals else "no sets logged"
                name = p.display_name
                if p.planned_display_name:
                    name += f" (done instead of {p.planned_display_name})"
                elif p.added_in_log:
                    name += " (added, not planned)"
                lines.append(f"{name}: planned {planned} → did {did}")
            else:
                lines.append(f"{p.display_name}: planned {planned}")
        title = ("extra " if s.ad_hoc else "") + (s.focus or "session").split(" (done")[0]
        out.append(TrainingEntry(
            day=day, source="plan", title=title.replace("_", " "), status=status,
            minutes=s.estimated_minutes or None, muscles=frozenset(muscles),
            lines=lines if status == "done" else [],
        ))
    return out


def _off_plan_entries(observations: list[Observation], plan_days: set[date],
                      catalog: ExerciseCatalog, today: date, start: date
                      ) -> list[TrainingEntry]:
    from app.coach import ad_hoc

    sets_by_parent: dict[str, list[dict]] = defaultdict(list)
    for o in observations:
        if o.kind == ObservationKind.activity and o.payload.get("type") == "set":
            parent = o.payload.get("parent_external_id")
            if parent:
                sets_by_parent[str(parent)].append(o.payload)
    out: list[TrainingEntry] = []
    for o in observations:
        p = o.payload
        if o.kind != ObservationKind.activity or p.get("type") == "set":
            continue
        if not (start <= o.day <= today):
            continue
        minutes = round((p.get("duration_seconds") or 0) / 60)
        kind = _kind(p)
        # Device text anyone can type: one short plain line in the prompt.
        name = _device_text(p.get("name") or p.get("sport") or kind or "activity")
        if kind == ActivityKind.strength.value:
            if o.day in plan_days:
                continue  # this is a plan session's Garmin recording
            muscles: set[str] = set()
            per_ex: dict[str, list[dict]] = defaultdict(list)
            for s in sets_by_parent.get(o.external_id, []):
                n = s.get("exercise_name")
                if n:
                    per_ex[str(n)].append(s)
                    ex = ad_hoc.resolve_exercise(catalog, str(n).replace("_", " "))
                    if ex is not None:
                        muscles.update(ex.primary_muscles or [])
            lines = []
            for n, rows in list(per_ex.items())[:8]:
                reps = [f"{r['reps']:g}" for r in rows if _is_num(r.get("reps"))]
                w = sorted({r["weight_kg"] for r in rows if _is_num(r.get("weight_kg"))
                            and r["weight_kg"]})
                lines.append(
                    f"{_device_text(n.replace('_', ' ').lower())}: {len(rows)} sets"
                    + (f" ({', '.join(reps)} reps)" if reps else "")
                    + (" @" + "/".join(f"{x:g}" for x in w) + " kg" if w else "")
                )
            out.append(TrainingEntry(
                day=o.day, source="off_plan", title=str(name), status="done",
                minutes=minutes or None, muscles=frozenset(muscles), lines=lines,
            ))
        else:
            out.append(TrainingEntry(
                day=o.day, source="off_plan", title=str(name), status="done",
                minutes=minutes or None,
                muscles=sport_muscles(p.get("sport"), p.get("name"), minutes),
            ))
    return out


def _block(plan: Plan, today: date) -> dict[str, Any]:
    if not plan.blocks:
        return {}
    block = plan.blocks[0]
    weeks = [w for w in block.weeks if w.index > 0]
    out: dict[str, Any] = {"goal": block.goal, "weeks": len(weeks)}
    start = plan.start_date()
    if start is not None and start > today:
        out["starts"] = start.isoformat()
        return out
    monday = today - timedelta(days=today.weekday())
    for n, w in enumerate(weeks, 1):
        first = min((s.date for s in w.sessions), default=None)
        if first is not None and first - timedelta(days=first.weekday()) == monday:
            out["week"] = n
            out["deload"] = w.is_deload
            break
    else:
        out["finished"] = bool(weeks) and all(
            s.date < today for w in weeks for s in w.sessions
        )
    return out


def build(
    repo: Repository,
    catalog: ExerciseCatalog,
    user: UserModel,
    plan: Plan | None,
    *,
    today: date | None = None,
) -> AthleteState:
    """The athlete's state today, from the observation store, the readiness check-in, the
    user model (soreness) and the plan."""
    today = today or clock.today()
    start = today - timedelta(days=RECENT_DAYS)
    observations = effective_observations(repo, ObservationQuery(
        user_id=user.user_id, start_day=today - timedelta(days=35), end_day=today,
    ))
    health = [o for o in observations if o.kind == ObservationKind.health]
    state = AthleteState(today=today)
    from app.coach import coach_notes

    state.notes = coach_notes.prompt_lines(user)
    state.recovery = _recovery(repo, user, health, today)
    plan_entries = _plan_entries(plan, catalog, today, start) if plan is not None else []
    plan_days = {e.day for e in plan_entries if e.status == "done"}
    state.recent = sorted(
        plan_entries + _off_plan_entries(observations, plan_days, catalog, today, start),
        key=lambda e: e.day,
    )
    if plan is not None:
        state.block = _block(plan, today)
        horizon = today + timedelta(days=UPCOMING_DAYS)
        state.upcoming = [e for e in plan.events
                          if (e.end_date or e.date) >= today and e.date <= horizon]
    return state


def _event_line(e: PlannedEvent) -> str:
    """'Wed 2026-12-02: bouldering, 90 min, hard (loads lats, biceps)'."""
    text = f"{e.date.strftime('%a')} {e.date.isoformat()}"
    if e.end_date and e.end_date > e.date:
        text += f" to {e.end_date.strftime('%a')} {e.end_date.isoformat()}"
    text += f": {_device_text(e.activity)}"
    if e.unavailable:
        return text + " (can't train)"
    text += "".join(f", {b}" for b in (f"{e.minutes} min" if e.minutes else "",
                                         e.intensity.value) if b)
    if e.muscles:
        text += f" (loads {', '.join(_device_text(m, 30) for m in e.muscles[:12])})"
    return text + (" [weekly]" if e.series else "")


def _device_text(value: object, limit: int = 60) -> str:
    """A name typed on a device or in chat, as it may appear in the coach's prompt: one
    short line with no markup or control characters."""
    return clean_text(value, limit) or "activity"


def _is_num(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def build_for(repo: Repository, catalog: ExerciseCatalog, user_id: str, plan: Plan | None,
              *, today: date | None = None) -> AthleteState:
    return build(repo, catalog, repo.get_user_model(user_id), plan, today=today)
