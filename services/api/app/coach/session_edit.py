"""Free-form session edits: the coach reshapes a session, the validator keeps it safe
(DESIGN.md §7 short loop, §8 chat spine).

Before this module the coach could only express a fixed menu of nudges on a session:
swap one exercise for a like-for-like one, ±1 RIR, skip, move, or add a session the
server built on its own. "A bit more focus on arms and shoulders" had no way to be said:
no adding an exercise, no removing one ("remove" quietly eased it), no changing sets or
reps, and the plan the coach read didn't even show sets, reps or weekly volume. So it
swapped presses for other presses and called it done.

Now the coach can state what a session should be: an ordered list of exercises, each an
existing prescription it keeps (optionally with new numbers) or a catalog exercise it
adds, with sets, reps and RIR. The server resolves names against the catalog, screens
each exercise for the athlete (equipment, injuries and sore areas, expert-level skills,
dislikes), fills any numbers left out with the planner's defaults, re-derives rests, and
the whole plan goes through the same validator as everything else (per-exercise set cap,
weekly per-muscle ceiling, ~48 h recovery, progression cap). What is screened out comes
back to the coach as a plain note, so it can pick something else instead of being
silently overruled.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date

from pydantic import BaseModel, Field, model_validator

from app import i18n
from app.coach import capability, mobility, planner, rest, safety
from app.data.exercise_db import ExerciseCatalog, fits
from app.models import (
    DiffOp,
    DiffOpType,
    Exercise,
    IntensityType,
    MovementPattern,
    Plan,
    Prescription,
    Session,
    UserModel,
)
from app.models.common import new_id

# A session longer than this many exercises is a typo or a runaway list, not a workout.
MAX_EXERCISES = 12
MAX_REPS = 50
MAX_RIR = 5.0
MIN_WORK_SECONDS, MAX_WORK_SECONDS = 5, 600
#: Notes about kept picks above the athlete's capability rung start with this (they are
#: not "dropped"; the tool result lists them as stretches).
STRETCH_PREFIX = "stretch: "


class ExerciseSpec(BaseModel):
    """One exercise of the session the coach wants. Either keep an existing prescription
    (`prescription_id`) or add a catalog exercise (`exercise`); any number left out keeps
    the existing value, or the planner's default for a new exercise."""

    prescription_id: str | None = Field(
        default=None,
        description="keep this exercise already in the session (id from get_plan); give "
        "`exercise` too to replace it while keeping its slot",
    )
    exercise: str | None = Field(
        default=None,
        description="catalog exercise name for a new exercise (find_exercises lists what "
        "fits the athlete)",
    )
    sets: int | None = Field(default=None, description="working sets, 1-10")
    rep_low: int | None = Field(default=None, description="bottom of the rep range")
    rep_high: int | None = Field(default=None, description="top of the rep range")
    rir: float | None = Field(default=None, description="reps in reserve target, 0-5")
    work_seconds: int | None = Field(
        default=None,
        description="timed work: each set / interval lasts this many seconds instead of "
        "reps (60 = '1 min plank'); per side for one-sided exercises. Leave reps out.",
    )
    rest_seconds: int | None = Field(
        default=None,
        description="the rest you want after each set of this exercise, in seconds. In a "
        "superset/circuit: the pause before the next exercise of the round (0 = straight "
        "on); on its last exercise, the rest between rounds. Omit for the usual rests.",
    )
    superset: str | None = Field(
        default=None,
        description="same letter on adjacent exercises does them back to back as one "
        "round: two = superset, three or more = circuit; `sets` is the number of rounds",
    )
    notes: str | None = Field(default=None, description="a short cue for the athlete")

    @model_validator(mode="before")
    @classmethod
    def _bare_name(cls, data: object) -> object:
        # Models sometimes list an exercise as a bare string ("Dumbbell Lateral Raise")
        # instead of an object; one such slip used to fail the whole proposal.
        if isinstance(data, str):
            return {"exercise": data}
        return data


# ------------------------------------------------------------------------- screening
@dataclass
class Screen:
    """What an exercise the coach picks must respect for this athlete."""

    equipment: set[str | None] | None = None
    constraints: planner._Constraints = field(default_factory=planner._Constraints)
    region_muscles: set[str] = field(default_factory=set)
    region_patterns: set[MovementPattern] = field(default_factory=set)
    regions: tuple[str, ...] = ()
    #: The athlete's own recent words (lowercased): an exercise two rungs up is fine when
    #: they asked for it by name.
    asked: str = ""

    @classmethod
    def for_user(
        cls, user: UserModel | None, *, injuries: tuple[str, ...] = (), inputs=None,
        equipment: list[str] | None = None, asked: str = "",
    ) -> Screen:
        equip = equipment if equipment is not None else (user.equipment if user else None)
        if equip:
            equip = planner.implied_kit(list(equip), inputs)
        constraints = (
            planner._constraints_for(user, inputs) if user is not None else planner._Constraints()
        )
        regions = tuple(i for i in safety.injury_regions(injuries) if i in safety.REGION_MUSCLES)
        return cls(
            equipment=(set(equip) | {"body only", None}) if equip else None,
            constraints=constraints,
            region_muscles={m for r in regions for m in safety.REGION_MUSCLES[r]},
            region_patterns={p for r in regions for p in safety.REGION_PATTERNS.get(r, set())},
            regions=regions,
            asked=capability._norm_words(asked) if asked else "",
        )

    def why_not(self, ex: Exercise) -> str | None:
        """Why this athlete shouldn't get `ex` now, or None when it's fine."""
        never = self.constraints.never_reason(ex)
        if never is not None:
            return f"{never} (their never-list; don't offer it)"
        if self.constraints.seated and not ex.seated:
            # population.trains_seated.v1: offer only work done from a chair.
            return "isn't done seated, and the athlete trains seated"
        if self.equipment is not None and ex.equipment not in self.equipment:
            return f"needs {ex.equipment}, which isn't in the athlete's equipment"
        if self.equipment is not None and not fits(ex, {str(e) for e in self.equipment if e}):
            missing = ", ".join(ex.needs)
            return f"needs {missing}, which the athlete hasn't said they have"
        too_hard = self.capability_block(ex)
        if too_hard is not None:
            return too_hard
        loads = set(ex.primary_muscles or []) | set(ex.secondary_muscles or [])
        # Machine isolation work spares a lower back (safety.spares_lower_back): only the
        # other protected regions count for it.
        # Knee-friendly leg work (safety.spares_knee: sit to stand, a supported squat, a low
        # step-up) stays open for a sore knee, as in a new plan (planner.region_reason).
        # Without it a knee that hurt on lunges left no leg work but hinges to swap to, and
        # the coach searched until it ran out of tool rounds (live, 2026-12-01).
        if safety.spares_lower_back(ex):
            back_muscles, back_patterns = safety.lower_back_only(self.regions)
        elif safety.spares_knee(ex):
            back_muscles, back_patterns = safety.region_only(self.regions, "knee")
        else:
            back_muscles, back_patterns = frozenset(), frozenset()
        if (self.region_muscles - back_muscles) & loads or (
                ex.movement_pattern in self.region_patterns - back_patterns):
            return f"loads the {', '.join(self.regions)} the athlete needs to protect"
        if (why := self.constraints.region_reason(ex)) is not None:
            return why
        name = ex.name.lower()
        for avoid in self.constraints.avoid_names:
            if avoid and avoid in name:
                return f"the athlete said they'd rather avoid {avoid}"
        return None


    def athlete_asked_for(self, ex: Exercise) -> bool:
        """The athlete named this exercise (or its rung) in their own recent words."""
        if not self.asked:
            return False
        phrases = {capability._norm_words(ex.name).strip()}
        p = capability.place(ex)
        if p is not None:
            phrases.add(capability._norm_words(p.rung_name).strip())
            phrases.update(capability._norm_words(a).strip()
                           for a in (p.family.aliases or {}).get(p.rung, ()))
        return any(ph and f" {ph} " in self.asked for ph in phrases)

    def capability_block(self, ex: Exercise) -> str | None:
        """The capability-ladder rule (DESIGN.md §5): at or below their rung is fine, one
        rung up is a flagged stretch (at push low only when they ask), two rungs up only
        when they ask for it by name, three or more never. Off-ladder: expert skills only
        for advanced lifters."""
        v = self.constraints.verdict(ex)
        if not v.placed:
            if not self.constraints.allow_expert and planner.is_expert_level(ex):
                return "an expert-level skill (only for advanced lifters)"
            return None
        if v.gap <= 0 or ex.id in self.constraints.stretch_ids:
            return None
        asked = self.athlete_asked_for(ex)
        if v.gap == 1:
            if self.constraints.push == "low" and not asked:
                return (f"{v.describe()}: a stretch, and their coaching style says hold "
                        f"back; offer it only if they ask")
            return None
        if v.gap == 2 and asked:
            return None
        if v.gap == 2:
            return (f"{v.describe()}; only if they ask for it by name. The next step up "
                    f"is a {v.next_name}")
        return (f"{v.describe()}, too far even if asked; offer the next step instead: "
                f"a {v.next_name}")

    def stretch_note(self, ex: Exercise) -> str | None:
        """For an exercise above the athlete's rung that passed the screen: what the coach
        must tell them."""
        v = self.constraints.verdict(ex)
        if not v.placed or v.gap <= 0:
            return None
        if v.gap == 1:
            return (f"{STRETCH_PREFIX}{ex.name} is {v.describe()}: tell them it's a step "
                    "up and why in a line")
        return (f"{STRETCH_PREFIX}{ex.name} is {v.describe()}, kept because they asked for it: say it's "
                f"a big step, cap it at a few low-rep sets and name the {v.next_name} as "
                "the way to build up to it")


def resolve_name(catalog: ExerciseCatalog, name: str) -> Exercise | None:
    """Catalog exercise for a name the coach wrote: exact first, then the same fuzzy match
    used for logged workouts ("DB lateral raise")."""
    from app.coach import ad_hoc

    wanted = name.strip().lower()
    for ex in catalog.all():
        if ex.name.lower() == wanted:
            return ex
    return ad_hoc.resolve_exercise(catalog, name)


_REF_NOISE = {
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "mon", "tue", "tues", "wed", "thu", "thur", "thurs", "fri", "sat", "sun",
    "session", "week", "day", "prescription", "presc", "exercise", "the",
}


def _ref_words(text: str) -> set[str]:
    """Name words of an id or name the coach wrote: lowercased, split on anything that
    isn't a letter, weekday/filler/short tokens dropped, a plural 's' folded."""
    import re

    out = set()
    for w in re.split(r"[^a-z]+", (text or "").lower()):
        if len(w) < 3 or w in _REF_NOISE:
            continue
        w = _REF_ALIASES.get(w, w)  # "overhead_press" is the plan's "Shoulder Press"
        out.add(w[:-1] if w.endswith("s") and len(w) > 3 else w)
    return out


_REF_ALIASES = {"overhead": "shoulder", "military": "shoulder", "ohp": "shoulder",
                "rdl": "romanian"}


def match_prescription(
    prescriptions: list[Prescription], hints: list[str], catalog: ExerciseCatalog,
) -> Prescription | None:
    """The one prescription a reference the coach made up points at, or None.

    `hints` are what the coach wrote for it, best first: an exercise name, an invented id
    like "deadlift_monday_3011", or a catalog exercise id. A catalog id matches its
    exercise; a name matches exactly, else by its words (all of the hint's words in the
    exercise's name, fewest extra words wins). Anything ambiguous is no match."""
    for hint in hints:
        if not hint:
            continue
        ex = catalog.get(hint)
        if ex is not None:
            hits = [p for p in prescriptions if p.exercise_id == ex.id]
            if len(hits) == 1:
                return hits[0]
        exact = [p for p in prescriptions
                 if p.display_name.strip().lower() == hint.strip().lower()]
        if len(exact) == 1:
            return exact[0]
        wanted = _ref_words(hint)
        if not wanted:
            continue
        scored = [
            (len(_ref_words(p.display_name) - wanted), p)
            for p in prescriptions if wanted <= _ref_words(p.display_name)
        ]
        if scored:
            fewest = min(n for n, _ in scored)
            top = [p for n, p in scored if n == fewest]
            if len(top) == 1:
                return top[0]
    return None


def safe_alternatives(
    catalog: ExerciseCatalog, screen: Screen, *, like: Exercise | None, limit: int = 3,
) -> list[Exercise]:
    """A few exercises that pass this athlete's screen, closest to `like` first (shared
    primary muscles, then movement pattern), for a note when the coach's pick was refused:
    "loads the knee" alone sent it guessing again until it ran out of tool rounds."""
    if like is None:
        return []
    primary = set(like.primary_muscles or [])
    secondary = set(like.secondary_muscles or [])
    # Same half of the body when nothing closer is safe (overhead press with a sore
    # shoulder: no shoulder work passes, but arms or back work can fill the slot).
    half = (planner._UPPER_MUSCLES if primary and primary <= planner._UPPER_MUSCLES
            else planner._LOWER_MUSCLES if primary and primary <= planner._LOWER_MUSCLES
            else None)
    ranked: list[tuple[tuple, Exercise]] = []
    for index, ex in enumerate(catalog.all()):
        if ex.id == like.id or ex.category not in ("strength", "powerlifting"):
            continue
        if capability.harder_than(ex, like) or screen.why_not(ex) is not None:
            continue
        trains = set(ex.primary_muscles or [])
        closeness = 2 * len(primary & trains) + len(secondary & trains)
        same_pattern = ex.movement_pattern is not None and (
            ex.movement_pattern == like.movement_pattern
        )
        if not closeness and not same_pattern and not (
            half is not None and trains and trains <= half
        ):
            continue
        gap = max(0, screen.constraints.verdict(ex).gap)
        ranked.append(((
            -closeness, not same_pattern, gap, planner._selection_rank(ex),
            _EQUIPMENT_RANK.get(ex.equipment or "", 2), index,
        ), ex))
    ranked.sort(key=lambda t: t[0])
    return [ex for _, ex in ranked[:limit]]


def _alternatives_note(catalog: ExerciseCatalog, screen: Screen, like: Exercise) -> str:
    alts = safe_alternatives(catalog, screen, like=like)
    if not alts:
        return ""
    return f"; these pass instead: {', '.join(a.name for a in alts)}"


_EQUIPMENT_RANK = {
    "dumbbell": 0, "barbell": 0, "cable": 0, "machine": 0, "body only": 1, "e-z curl bar": 1,
}


def find_exercises(
    catalog: ExerciseCatalog,
    screen: Screen,
    *,
    muscle: str = "",
    pattern: str = "",
    query: str = "",
    limit: int = 12,
) -> list[dict]:
    """Catalog exercises that fit the athlete, filtered by muscle / movement pattern /
    name words, staples first."""
    muscle = muscle.strip().lower()
    pattern = pattern.strip().lower().replace(" ", "_")
    words = [w for w in query.lower().split() if w]
    out: list[tuple[tuple, Exercise]] = []
    # Stretches are found by name or as pattern "mobility" ("a hamstring stretch").
    stretches = pattern in ("mobility", "stretch", "stretching") or any(w.startswith("stretch") for w in words)
    if pattern in ("stretch", "stretching"):
        pattern = "mobility"
    for index, ex in enumerate(catalog.all()):
        if ex.category == "mobility":
            if not stretches or (pattern and pattern != "mobility") \
                    or ex.id not in mobility.stretch_ids():
                continue
        elif ex.category not in ("strength", "powerlifting", "olympic weightlifting") \
                or pattern == "mobility":
            continue
        prim = [m.lower() for m in ex.primary_muscles or []]
        if muscle and not any(muscle in m or m in muscle for m in prim):
            continue
        if pattern and pattern != "mobility" and (
                ex.movement_pattern is None or ex.movement_pattern.value != pattern):
            continue
        name = ex.name.lower()
        if words and not all(w in name for w in words
                             if not (w.startswith("stretch") and ex.category == "mobility")):
            continue
        if screen.why_not(ex) is not None:
            continue
        # Within the athlete's rung first (a stretch is listed after, flagged), then their
        # preferred equipment, then staples: plain strength work with common gym
        # equipment, then the catalog's own curated order.
        liked_gear = ex.equipment in screen.constraints.preferred_equipment
        # An exercise the athlete does or said they prefer ("the row machine over the
        # chest-supported row") beats an equipment preference: it names the lift itself.
        liked = planner._preference_rank(ex, screen.constraints.preferred)
        gap = max(0, screen.constraints.verdict(ex).gap)
        out.append(((
            gap, liked, not liked_gear, planner._selection_rank(ex),
            _EQUIPMENT_RANK.get(ex.equipment or "", 2), index,
        ), ex))
    out.sort(key=lambda t: t[0])
    return [
        {
            "exercise": ex.name,
            "pattern": ex.movement_pattern.value if ex.movement_pattern else None,
            "primary_muscles": list(ex.primary_muscles or []),
            "equipment": ex.equipment,
            "mechanic": ex.mechanic,
            **({"stretch": screen.constraints.verdict(ex).describe()}
               if screen.constraints.verdict(ex).gap > 0 else {}),
        }
        for _, ex in out[: max(1, min(limit, 30))]
    ]


# --------------------------------------------------------------------------- display
def _secs(n: int) -> str:
    if n >= 60 and n % 60 == 0:
        return f"{n // 60} min"
    if n > 60 and n % 30 == 0:
        return f"{n / 60:g} min"
    return f"{n}s"


def numbers(p: Prescription) -> str:
    """'3×8-12 @RIR2', '4×5', '3× hold', '3×60s', '3×45s/side, rest 30s'."""
    if p.work_seconds is not None:
        reps = f"{p.work_seconds}s" + ("/side" if p.per_side else "")
    elif p.rep_low is None and p.rep_high is None:
        reps = " hold"
    elif p.rep_low is not None and p.rep_high is not None and p.rep_low != p.rep_high:
        reps = f"{p.rep_low}-{p.rep_high}"
    else:
        reps = f"{p.rep_low or p.rep_high}"
    text = f"{p.sets}×{reps}"
    if p.intensity_type == IntensityType.rir and p.intensity_value is not None:
        text += f" @RIR{p.intensity_value:g}"
    elif p.intensity_type == IntensityType.rpe and p.intensity_value is not None:
        text += f" @RPE{p.intensity_value:g}"
    elif p.intensity_type == IntensityType.percent_1rm and p.intensity_value is not None:
        text += f" @{p.intensity_value:g}%"
    if p.rest_override_seconds is not None:
        text += f", rest {_secs(p.rest_override_seconds)}" if p.rest_override_seconds else (
            ", no rest"
        )
    return text


def day_label(d: date) -> str:
    """'Thursday 3 Dec'; in another language its short date ('jeu. 3 déc.')."""
    if i18n.current() != i18n.SOURCE:
        from app.i18n_content import short_date

        return short_date(d)
    return f"{d.strftime('%A')} {d.day} {d.strftime('%b')}"


def plain_numbers(p: Prescription) -> str:
    """The dose as the athlete reads it on a change card: '3×8-12, 2 to 3 reps in the
    tank' (`numbers` keeps the coach's shorthand, '@RIR2', for the model's context)."""
    from app.models.effort import effort_words

    dose, _, tail = numbers(p).partition(",")
    dose = dose.split(" @", 1)[0]
    parts = [dose, effort_words(p), tail.strip() or None]
    return ", ".join(x for x in parts if x)


def short_dose(p: Prescription) -> str:
    """The dose on its own, no effort or rest: '3×6-12', '3×45s/side', '3× hold'."""
    return numbers(p).partition(",")[0].split(" @", 1)[0]


def _dose_change(old: Prescription, new: Prescription) -> tuple[str, str] | None:
    """(old, new) as the card shows them when the dose changed, else None. The effort is
    named only when it is what changed, so the effort isn't repeated on
    every line."""
    from app.models.effort import effort_words

    a, b = short_dose(old), short_dose(new)
    ea, eb = effort_words(old), effort_words(new)
    if a == b and ea == eb:
        return None
    if ea != eb:
        if a == b:
            # Only the effort moved: the words both share are said once, on the new one
            # ("1 to 2 more" → "stop when you could do 2 to 3 more"), in any language.
            if ea and eb:
                cut = ea.rfind(" ", 0, len(os.path.commonprefix([ea, eb])) + 1) + 1
                if 0 < cut < len(ea):
                    return ea[cut:], eb
            return ea or i18n._("no effort target"), eb or i18n._("no effort target")
        a = ", ".join(x for x in (a, ea) if x)
        b = ", ".join(x for x in (b, eb) if x)
    return a, b


def change_rows(before: list[Prescription], after: list[Prescription]) -> list[dict]:
    """A session's change as card rows, one per exercise, in the order of the new session:

    * swap   {"from", "to", "dose"}  one exercise in place of another ("dose" is None
      unless its sets × reps differ from the old one's);
    * dose   {"name", "from_dose", "to_dose"}  same exercise, new numbers ("sets_more":
      the sets added, or taken off when negative, when only the set count changed);
    * add    {"name", "dose"};
    * remove {"name"}  (last).

    An exercise removed at the place a new one now stands is a swap (the coach writes the
    session's whole list, so "Romanian deadlift out, stiff-legged in" is one row); so are
    the leftovers when exactly as many came in as went out."""
    old_by_id = {p.id: p for p in before}
    new_ids = {p.id for p in after}
    removed = {i: p for i, p in enumerate(before) if p.id not in new_ids}
    added = [i for i, p in enumerate(after) if p.id not in old_by_id]
    pair: dict[int, Prescription] = {}
    for i in added:
        if i in removed:
            pair[i] = removed.pop(i)
    rest = [i for i in added if i not in pair]
    if rest and len(rest) == len(removed):
        pair.update(zip(rest, removed.values(), strict=True))
        removed = {}
    rows: list[dict] = []
    for i, p in enumerate(after):
        o = old_by_id.get(p.id) or pair.get(i)
        if o is None:
            rows.append({"kind": "add", "name": p.display_name, "dose": short_dose(p)})
        elif o.exercise_id != p.exercise_id or o.id != p.id:
            # A new exercise's effort target is its own: only sets × reps count here.
            rows.append({"kind": "swap", "from": o.display_name, "to": p.display_name,
                         "dose": short_dose(p) if short_dose(p) != short_dose(o) else None})
        elif (d := _dose_change(o, p)) is not None:
            row = {"kind": "dose", "name": p.display_name, "from_dose": d[0], "to_dose": d[1]}
            if (p.sets != o.sets and (p.rep_low, p.rep_high, p.work_seconds)
                    == (o.rep_low, o.rep_high, o.work_seconds)
                    and (p.intensity_type, p.intensity_value)
                    == (o.intensity_type, o.intensity_value)):
                # Only the number of sets moved: the card's summary says "one more set".
                row["sets_more"] = p.sets - o.sets
            rows.append(row)
    rows += [{"kind": "remove", "name": p.display_name} for p in removed.values()]
    return rows


def card_op(op: DiffOp, plan: Plan, base: Plan | None = None) -> dict:
    """The op as JSON, plus what the change card shows for a reshaped session: its day and
    one row per exercise that changes (`change_rows`), against the session as it is in
    `plan` now (what Apply changes), else in `base` (a session only a pending proposal
    has)."""
    out = op.model_dump(mode="json")
    if op.op == DiffOpType.set_warm_up and op.warm_up_style is not None:
        session = next((s for p in (plan, base) if p is not None
                        for s in p.all_sessions() if s.id == op.session_id), None)
        if session is not None:
            out["card"] = {"day": day_label(session.date),
                           "rows": [warm_up_row(session, op.warm_up_style)]}
        return out
    if op.op != DiffOpType.set_exercises or op.new_prescriptions is None:
        return out
    session = next((s for p in (plan, base) if p is not None
                    for s in p.all_sessions() if s.id == op.session_id), None)
    if session is None:
        return out
    out["card"] = {
        "day": day_label(session.date),
        "rows": change_rows(session.prescriptions, op.new_prescriptions),
    }
    return out


def warm_up_row(session: Session, style) -> dict:
    """The change card's row for a warm-up change: "Warm-up 5 min → 2 min" (a dose row,
    which every version of the app shows as name, old and new)."""
    def words(s: Session) -> str:
        w = s.warm_up
        if w is None:
            return i18n._("none")
        cardio = any(step.kind == "cardio" for step in w.steps)
        return (i18n._("{minutes} min", minutes=w.minutes) if cardio else
                i18n._("{minutes} min, moves only", minutes=w.minutes))

    after = session.model_copy(update={"warm_up_style": style})
    return {"kind": "dose", "warm_up": True, "name": i18n._("Warm-up"),
            "from_dose": words(session), "to_dose": words(after)}


def summarize_change(before: list[Prescription], after: list[Prescription]) -> str:
    """What changed in a session, in the athlete's words: added / removed / new numbers."""
    old_by_id = {p.id: p for p in before}
    new_ids = {p.id for p in after}
    parts: list[str] = []
    added = [p for p in after if p.id not in old_by_id]
    removed = [p for p in before if p.id not in new_ids]
    if added:
        parts.append(i18n._("added {exercises}", exercises=", ".join(
            f"{p.display_name} ({plain_numbers(p)})" for p in added)))
    if removed:
        parts.append(i18n._("removed {exercises}", exercises=", ".join(
            p.display_name for p in removed)))
    for p in after:
        o = old_by_id.get(p.id)
        if o is None:
            continue
        if o.exercise_id != p.exercise_id:
            parts.append(f"{o.display_name} → {p.display_name} ({plain_numbers(p)})")
        elif plain_numbers(o) != plain_numbers(p):
            parts.append(f"{p.display_name} {plain_numbers(o)} → {plain_numbers(p)}")
    kept_order = [p.id for p in after if p.id in old_by_id]
    if not parts and kept_order != [p.id for p in before if p.id in new_ids]:
        parts.append(i18n._("reordered"))
    return "; ".join(parts) if parts else NO_CHANGE


#: What `summarize_change` says when nothing changed (English: code compares it).
NO_CHANGE = "no change"


# ------------------------------------------------------------------------- building
def _clamp_numbers(p: Prescription, spec: ExerciseSpec, notes: list[str]) -> None:
    if spec.sets is not None:
        sets = max(1, min(safety.MAX_SETS_PER_SESSION, spec.sets))
        if sets != spec.sets:
            notes.append(f"{p.display_name}: {spec.sets} sets is out of range, used {sets}")
        p.sets = sets
    lo, hi = spec.rep_low, spec.rep_high
    if spec.work_seconds is not None:
        secs = max(MIN_WORK_SECONDS, min(MAX_WORK_SECONDS, int(spec.work_seconds)))
        if secs != spec.work_seconds:
            notes.append(f"{p.display_name}: {spec.work_seconds} s is out of range, used {secs}")
        p.work_seconds = secs
        if spec.rir is None and p.intensity_type in (IntensityType.rir, IntensityType.rpe):
            # "1 min of leg raises" is a time target, not a reps-in-reserve one.
            p.intensity_type, p.intensity_value = IntensityType.none, None
    elif lo is not None or hi is not None:
        lo = lo if lo is not None else hi
        hi = hi if hi is not None else lo
        assert lo is not None and hi is not None
        lo, hi = sorted((max(1, min(MAX_REPS, lo)), max(1, min(MAX_REPS, hi))))
        p.rep_low, p.rep_high = lo, hi
        p.work_seconds = None
    if p.work_seconds is not None:
        p.rep_low = p.rep_high = None
    if spec.rir is not None:
        p.intensity_type = IntensityType.rir
        p.intensity_value = max(0.0, min(MAX_RIR, float(spec.rir)))
    if spec.rest_seconds is not None:
        p.rest_override_seconds = max(0, min(rest.MAX_REST, int(spec.rest_seconds)))
    if spec.notes is not None:
        p.notes = spec.notes.strip() or None


def build_prescriptions(
    specs: list[ExerciseSpec],
    current: list[Prescription],
    catalog: ExerciseCatalog,
    screen: Screen,
    notes: list[str],
    *,
    deload: bool = False,
    label: str = "",
) -> list[Prescription]:
    """The session's new prescriptions from the coach's specs. Kept prescriptions keep
    their id (and logged actuals); every new exercise is screened for the athlete, and
    what doesn't pass is left out with a note saying why."""
    by_id = {p.id: p for p in current}
    out: list[Prescription] = []
    seen_ex: set[str] = set()
    dosed: list[ExerciseSpec] = []  # the spec behind each entry of `out`
    where = f" ({label})" if label else ""
    for spec in specs:
        base = by_id.get(spec.prescription_id or "")
        if spec.prescription_id and base is None and not spec.exercise:
            # An id the coach made up ("lunges_thursday_1"): keep the exercise it names.
            base = match_prescription(current, [spec.prescription_id], catalog)
            if base is None:
                listed = "; ".join(f"{p.display_name} = {p.id}" for p in current)
                notes.append(
                    f"unknown prescription_id {spec.prescription_id!r}{where}"
                    + (f"; this session's prescription_ids: {listed}" if listed else "")
                )
                continue
        if base is None and not spec.prescription_id and spec.exercise:
            # A bare name (or id) of an exercise already in the session keeps that slot.
            key = spec.exercise.strip().lower()
            base = next(
                (p for p in current if key in (p.id.lower(), p.display_name.lower())), None
            )
        if base is None and not spec.exercise:
            # Numbers with neither a prescription_id nor an exercise name: nothing to build
            # (this used to crash the whole proposal).
            notes.append(
                f"an entry{where} has neither prescription_id nor exercise; give one"
            )
            continue
        ex: Exercise | None = None
        if spec.exercise and (base is None or spec.exercise.strip().lower()
                              != base.display_name.lower()):
            ex = resolve_name(catalog, spec.exercise)
            if ex is None:
                from app.coach import ad_hoc

                near = ad_hoc.suggestions(catalog, spec.exercise)
                notes.append(
                    f"{spec.exercise!r} isn't in the exercise catalog{where}"
                    + (f"; closest: {', '.join(near)}" if near else "")
                    + " (find_exercises lists real names)"
                )
                continue
            why = screen.why_not(ex)
            if why is not None:
                notes.append(
                    f"left out {ex.name}{where}: {why}"
                    + _alternatives_note(
                        catalog, screen,
                        (catalog.get(base.exercise_id) if base else None) or ex,
                    )
                )
                continue
            stretch = screen.stretch_note(ex)
            if stretch is not None:
                notes.append(stretch + where)
        if base is not None:
            p = base.model_copy(deep=True)
            if ex is not None and ex.id != base.exercise_id:
                fresh = planner._prescribe(ex, planner.DEFAULT_PARAMS, is_deload=deload,
                                           power=False)
                p.exercise_id, p.display_name = ex.id, ex.name
                p.per_side = fresh.per_side
                p.notes, p.actuals = None, []
                if (spec.rep_low is None and spec.rep_high is None) and (
                    fresh.rep_low is None or p.rep_low is None
                ):
                    p.rep_low, p.rep_high = fresh.rep_low, fresh.rep_high
                if spec.rir is None and base.work_seconds is None:
                    p.intensity_type, p.intensity_value = (
                        fresh.intensity_type, fresh.intensity_value
                    )
                # A timed slot of a circuit stays timed when its exercise changes (another
                # 1 min core interval); a solo slot takes the new exercise's own dose, and
                # reps from the coach always win.
                if fresh.work_seconds is None and not base.superset_group:
                    p.work_seconds = None
                    if spec.rep_low is None and spec.rep_high is None:
                        p.rep_low, p.rep_high = fresh.rep_low, fresh.rep_high
                    if spec.rir is None:
                        p.intensity_type, p.intensity_value = (
                            fresh.intensity_type, fresh.intensity_value
                        )
                elif fresh.work_seconds is not None and p.work_seconds is None:
                    p.work_seconds = fresh.work_seconds
        else:
            assert ex is not None
            if ex.id in mobility.stretch_ids():
                # A stretch is one hold per side, as when the planner closes a workout
                # with it (mobility.stretches.v1).
                p = mobility.finish_prescription(ex)
            else:
                p = planner._prescribe(ex, planner.DEFAULT_PARAMS, is_deload=deload,
                                       power=False)
                load = planner._starting_load(ex, p, screen.constraints)
                if load:
                    planner.set_start(p, ex, load, screen.constraints)
        replaces: int | None = None
        if p.exercise_id in seen_ex:
            first = next(i for i, q in enumerate(out) if q.exercise_id == p.exercise_id)
            if _gives_dose(spec) and not _gives_dose(dosed[first]):
                # Kept as it was, then listed again with the athlete's new dose ("...1 min
                # plank" in a finisher): the new one wins, in the new place, same slot id.
                p.id = out[first].id
                replaces = first
                notes.append(f"{p.display_name} moved to its new place{where}")
            else:
                notes.append(f"{p.display_name} is listed twice{where}; kept the first")
                continue
        seen_ex.add(p.exercise_id)
        _clamp_numbers(p, spec, notes)
        _guessed_level_dose(p, catalog, screen, notes, where)
        if spec.superset is not None:
            p.superset_group = spec.superset.strip().upper() or None
        elif base is None:
            p.superset_group = None
        if replaces is not None:
            del out[replaces], dosed[replaces]
        out.append(p)
        dosed.append(spec)
    if len(out) > MAX_EXERCISES:
        notes.append(f"kept the first {MAX_EXERCISES} exercises{where}")
        out = out[:MAX_EXERCISES]
    fix_supersets(out)
    return out


def _guessed_level_dose(p: Prescription, catalog: ExerciseCatalog, screen: Screen,
                        notes: list[str], where: str) -> None:
    """Bodyweight work on a ladder where the athlete's level is still a guess gets reps
    anyone at that rung can reach, as in a new plan (dose.guessed_level.v1), whoever wrote
    the numbers: neither the coach nor the plan knows yet what they can do there."""
    if p.rep_low is None or p.work_seconds is not None or _reps_asked(screen.asked, p):
        return
    ex = catalog.get(p.exercise_id)
    if ex is None or ex.equipment != "body only" or not screen.constraints.guessed(ex):
        return
    lo, hi = int(planner._GUESSED["rep_low"]), int(planner._GUESSED["rep_high"])
    if p.rep_low <= lo and (p.rep_high or p.rep_low) <= hi:
        return
    was = f"{p.rep_low}-{p.rep_high}" if p.rep_high and p.rep_high != p.rep_low else f"{p.rep_low}"
    p.rep_low = min(p.rep_low, lo)
    p.rep_high = max(p.rep_low, min(p.rep_high or p.rep_low, hi))
    notes.append(
        f"{p.display_name}{where}: {was} reps set to {p.rep_low}-{p.rep_high}; what they "
        "can do there isn't known yet (ask, or let a logged workout show it)"
    )


def _reps_asked(words: str, p: Prescription) -> bool:
    """The athlete's own words give a number of reps for this exercise ("15 push-ups",
    "planks for 10 reps"): that number is theirs to choose."""
    if not words:
        return False
    names = {w for w in re.findall(r"[a-z]{3,}", p.display_name.lower())}
    stems = {n[:4] for n in names} | {"rep"}
    for m in re.finditer(r"\d+", words):
        after = re.findall(r"[a-z]+", words[m.end():m.end() + 40])[:4]
        if any(w[:4] in stems or w.startswith("rep") for w in after):
            return True
    return False


def _gives_dose(spec: ExerciseSpec) -> bool:
    return any(v is not None for v in (
        spec.sets, spec.rep_low, spec.rep_high, spec.work_seconds, spec.rest_seconds,
        spec.superset,
    ))


def fix_supersets(ps: list[Prescription]) -> None:
    """A superset / circuit is a run of two or more adjacent exercises with the same tag;
    a lone tag is dropped."""
    from app.models.plan import groups

    for group in groups(ps):
        if len(group) == 1:
            group[0].superset_group = None


def with_rests(session: Session, prescriptions: list[Prescription], catalog, goal) -> Session:
    out = session.model_copy(deep=True)
    out.prescriptions = [p.model_copy(deep=True) for p in prescriptions]
    rest.assign_rests(out, catalog, goal)
    return out


def infer_focus(prescriptions: list[Prescription], catalog: ExerciseCatalog) -> str:
    muscles: set[str] = set()
    for p in prescriptions:
        ex = catalog.get(p.exercise_id)
        if ex is not None:
            muscles |= set(ex.primary_muscles or [])
    if muscles and muscles <= planner._UPPER_MUSCLES:
        return "upper_body"
    if muscles and muscles <= planner._LOWER_MUSCLES:
        return "lower_body"
    return "full_body"


# ------------------------------------------------------------------- whole-block edits
def same_template_later(plan: Plan, session_id: str) -> list[tuple[Session, bool]]:
    """Later planned sessions of the same block that run the same exercises as
    `session_id` (the same day of the program in later weeks), with each one's deload
    flag. This is how "more arms from now on" reaches the rest of the block."""
    from app.models import SessionStatus

    for block in plan.blocks:
        target = next((s for w in block.weeks for s in w.sessions if s.id == session_id), None)
        if target is None:
            continue
        template = [p.exercise_id for p in target.prescriptions]
        out: list[tuple[Session, bool]] = []
        for week in block.weeks:
            for s in week.sessions:
                if (
                    s.id != target.id and not s.ad_hoc and s.date > target.date
                    and s.status == SessionStatus.planned
                    and [p.exercise_id for p in s.prescriptions] == template
                ):
                    out.append((s, week.is_deload))
        return sorted(out, key=lambda t: t[0].date)
    return []


def carry_over(
    target_before: list[Prescription],
    target_after: list[Prescription],
    other: list[Prescription],
    *,
    deload: bool,
) -> list[Prescription]:
    """Apply the change made to one session to a later session of the same template,
    keeping that session's own progression: a kept exercise keeps its id, logged actuals
    and week-to-week offsets (sets, RIR) with the coach's change added on top; a new
    exercise comes in as written (one set fewer in a deload week, never below 2)."""
    before_by_id = {p.id: p for p in target_before}
    other_by_ex = {p.exercise_id: p for p in other}
    out: list[Prescription] = []
    for p in target_after:
        t0 = before_by_id.get(p.id)
        mine = other_by_ex.get(t0.exercise_id) if t0 is not None else None
        if t0 is not None and mine is not None:
            q = mine.model_copy(deep=True)
            if p.exercise_id != t0.exercise_id:
                q.exercise_id, q.display_name, q.per_side = (
                    p.exercise_id, p.display_name, p.per_side
                )
                q.actuals, q.notes = [], p.notes
                q.rep_low, q.rep_high = p.rep_low, p.rep_high
                q.work_seconds = p.work_seconds
                q.intensity_type, q.intensity_value = p.intensity_type, p.intensity_value
            else:
                q.sets = max(1, min(safety.MAX_SETS_PER_SESSION, q.sets + p.sets - t0.sets))
                if (p.rep_low, p.rep_high, p.work_seconds) != (
                    t0.rep_low, t0.rep_high, t0.work_seconds
                ):
                    q.rep_low, q.rep_high = p.rep_low, p.rep_high
                    q.work_seconds = p.work_seconds
                if p.intensity_type != t0.intensity_type:
                    q.intensity_type, q.intensity_value = p.intensity_type, p.intensity_value
                elif p.intensity_value != t0.intensity_value:
                    if q.intensity_value is None or t0.intensity_value is None:
                        q.intensity_value = p.intensity_value
                    elif p.intensity_value is not None:
                        q.intensity_value = max(
                            0.0, q.intensity_value + p.intensity_value - t0.intensity_value
                        )
                if p.notes != t0.notes:
                    q.notes = p.notes
            q.superset_group = p.superset_group
            q.rest_override_seconds = p.rest_override_seconds
            out.append(q)
        else:
            q = p.model_copy(deep=True)
            q.id = new_id()
            q.actuals = []
            if deload:
                q.sets = max(2, q.sets - 1) if q.sets > 2 else q.sets
            out.append(q)
    return out
