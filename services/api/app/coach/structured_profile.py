"""Project the governed traits + the declared intake fields onto the structured profile
(DESIGN.md §5). Pure: no I/O, no LLM.

Precedence per field, the same "manual wins" ladder the trait store uses: a declared or
athlete-confirmed trait, then the intake field the athlete answered in chat (UserModel), then
a measured trait (Garmin / logged data), then a chat inference; nothing → unknown. The
never-lists and the coaching style are declared-only: an inferred value under those keys is
ignored, so only the athlete's own words make something a hard exclusion.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from app import clock
from app.coach import athlete_state, capability
from app.models import (
    ProfileTrait,
    TraitSource,
    TraitStatus,
    UserModel,
    concrete_steerable_value,
    equipment_kinds,
    is_named_gear_only,
    normalize_trait_value,
    preferred_equipment_kinds,
)
from app.models.structured_profile import (
    ASKABLE_FIELDS,
    BODY_MASS_KEY,
    COACHING_PUSH_KEY,
    COACHING_STYLE_MEANING,
    COMFORT_ZONE_KEY,
    DECLARED_ONLY_KEYS,
    EQUIPMENT_PRESET_KEY,
    EQUIPMENT_PRESETS,
    EXPLANATION_KEY,
    LIKED_EXERCISES_KEY,
    NEVER_EQUIPMENT_KEY,
    NEVER_EXERCISES_KEY,
    NOVELTY_KEY,
    FieldSource,
    ProfileField,
    StructuredProfile,
    StyleLevel,
    equipment_preset,
    exercise_phrase,
    preset_for,
    style_level,
)

_MEASURED = {TraitSource.inferred_activity, TraitSource.inferred_health, TraitSource.derived}


def _usable(traits: Iterable[ProfileTrait]) -> dict[str, ProfileTrait]:
    return {
        t.key: t for t in traits
        if t.status not in (TraitStatus.rejected, TraitStatus.superseded)
        and not is_named_gear_only(t)
    }


def _is_declared(t: ProfileTrait) -> bool:
    return t.source == TraitSource.declared or bool(t.metadata.get("confirmed_by_user"))


def _source_of(t: ProfileTrait) -> FieldSource:
    if _is_declared(t):
        return FieldSource.declared
    if t.source in _MEASURED:
        return FieldSource.measured
    return FieldSource.inferred


def _known(value: Any) -> bool:
    return value not in (None, "", [], {})


class _Picker:
    """Field builder over one user's traits, applying the precedence ladder."""

    def __init__(self, user: UserModel, traits: Iterable[ProfileTrait]) -> None:
        self.user = user
        self.by_key = _usable(traits)

    def trait(self, *keys: str, declared_only: bool = False) -> ProfileTrait | None:
        found = [self.by_key[k] for k in keys if k in self.by_key]
        if declared_only:
            found = [t for t in found if _is_declared(t)]
        # Declared beats measured beats chat inference; then the more confident one.
        rank = {FieldSource.declared: 0, FieldSource.measured: 1, FieldSource.inferred: 2}
        found.sort(key=lambda t: (rank[_source_of(t)], -t.confidence))
        return found[0] if found else None

    def field(
        self, *keys: str, intake: Any = None, convert=None, declared_only: bool = False,
        edit_key: str | None = None,
    ) -> ProfileField:
        """The value under `keys` (first key is where a correction goes), with the intake
        answer slotted between declared traits and measured ones."""
        edit_key = edit_key or (keys[0] if keys else None)
        convert = convert or (lambda k, v: normalize_trait_value(k, v))
        t = self.trait(*keys, declared_only=declared_only)
        if t is not None and _is_declared(t):
            value = convert(t.key, t.value)
            if _known(value):
                return ProfileField(value=value, source=FieldSource.declared,
                                    trait_key=edit_key, confidence=t.confidence)
        if _known(intake):
            return ProfileField(value=intake, source=FieldSource.declared, trait_key=edit_key,
                                confidence=1.0)
        if t is not None:
            value = convert(t.key, t.value)
            if _known(value):
                return ProfileField(value=value, source=_source_of(t), trait_key=edit_key,
                                    confidence=t.confidence)
        return ProfileField(trait_key=edit_key)


def _list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [v for v in value.replace(";", ",").split(",")]
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(str(v).strip() for v in value if str(v).strip()))


def _steerable(key: str, value: Any) -> Any:
    return concrete_steerable_value(key, value)


def _style(t: ProfileTrait | None, key: str) -> ProfileField:
    level = style_level(t.value) if t is not None else None
    if level is None:
        return ProfileField(value=StyleLevel.moderate.value, source=FieldSource.default,
                            trait_key=key)
    return ProfileField(value=level.value, source=FieldSource.declared, trait_key=key,
                        confidence=t.confidence if t is not None else None)


def never_equipment(traits: Iterable[ProfileTrait]) -> list[str]:
    """Equipment kinds the athlete said never to use (declared only)."""
    t = _usable(traits).get(NEVER_EQUIPMENT_KEY)
    return equipment_kinds(t.value) if t is not None and _is_declared(t) else []


def never_exercises(traits: Iterable[ProfileTrait]) -> list[str]:
    """Exercises / movements the athlete said never to do (declared only)."""
    t = _usable(traits).get(NEVER_EXERCISES_KEY)
    if t is None or not _is_declared(t):
        return []
    return [v for v in _list(t.value) if exercise_phrase(v)]


def project(
    user: UserModel, traits: Iterable[ProfileTrait], today: date | None = None,
) -> StructuredProfile:
    """The structured profile for this athlete, from what is known so far."""
    traits = list(traits)
    today = today or clock.today()
    pick = _Picker(user, traits)
    sp = StructuredProfile()

    # Goals
    goals = list(user.goals)
    sp.goals.primary = pick.field(
        "goal", "primary_goal", "goals", intake=goals[0] if goals else None,
        convert=lambda k, v: (_list(v) or [None])[0] if isinstance(v, list) else v,
    )
    sp.goals.secondary = pick.field(
        "goals", intake=goals[1:] or None,
        convert=lambda k, v: _list(v)[1:] if isinstance(v, list) else None,
    )
    sp.goals.target_event = pick.field("target_event")

    # Schedule
    sp.schedule.days_per_week = pick.field(
        "days_per_week", "avg_sessions_per_week", intake=user.days_per_week,
        convert=_steerable,
    )
    sp.schedule.training_days = pick.field("primary_training_days", convert=_steerable)
    sp.schedule.session_minutes = pick.field(
        "session_minutes", intake=user.session_minutes, convert=_steerable,
    )
    sp.schedule.training_time = pick.field("preferred_training_time", convert=_steerable)
    from app.coach import events

    weekly = events.recurring_from(traits)
    sp.schedule.planned_events = ProfileField(
        value=events.summary_for_profile(weekly) if weekly else [],
        source=FieldSource.declared if weekly else FieldSource.unknown,
        trait_key=events.RECURRING_KEY, confidence=1.0 if weekly else None,
    )

    # Equipment: available / preferred / never
    never_gear = never_equipment(traits)
    preset_t = pick.trait(EQUIPMENT_PRESET_KEY, declared_only=True)
    preset = equipment_preset(preset_t.value) if preset_t is not None else None
    if preset in EQUIPMENT_PRESETS:
        sp.equipment.available = ProfileField(
            value=list(EQUIPMENT_PRESETS[preset]), source=FieldSource.declared,
            trait_key="equipment_access", confidence=preset_t.confidence if preset_t else None,
        )
    else:
        sp.equipment.available = pick.field(
            "equipment_access", intake=list(user.equipment) or None,
            convert=lambda k, v: equipment_kinds(v),
        )
    have = sp.equipment.available.value or []
    if preset in EQUIPMENT_PRESETS or preset == "custom":
        sp.equipment.preset = ProfileField(value=preset, source=FieldSource.declared,
                                           trait_key=EQUIPMENT_PRESET_KEY)
    elif have:
        sp.equipment.preset = ProfileField(value=preset_for(have),
                                           source=sp.equipment.available.source,
                                           trait_key=EQUIPMENT_PRESET_KEY)
    pref = pick.field("preferred_equipment", convert=lambda k, v: preferred_equipment_kinds(v))
    if pref.known:
        kept = [k for k in pref.value if k not in never_gear]
        pref = pref.model_copy(update={"value": kept}) if kept else ProfileField(
            trait_key="preferred_equipment")
    sp.equipment.preferred = pref
    if never_gear:
        sp.equipment.never = ProfileField(value=never_gear, source=FieldSource.declared,
                                          trait_key=NEVER_EQUIPMENT_KEY)

    # Exercises: liked / disliked / never / comfort zone
    never_ex = never_exercises(traits)
    if never_ex:
        sp.exercises.never = ProfileField(value=never_ex, source=FieldSource.declared,
                                          trait_key=NEVER_EXERCISES_KEY)
    never_set = {exercise_phrase(n) for n in never_ex}

    def _minus_never(names: list[str]) -> list[str]:
        return [n for n in names if exercise_phrase(n) not in never_set]

    liked = pick.trait(LIKED_EXERCISES_KEY, "preferred_exercises", declared_only=True)
    if liked is not None and (names := _minus_never(_list(liked.value))):
        sp.exercises.liked = ProfileField(value=names, source=FieldSource.declared,
                                          trait_key=LIKED_EXERCISES_KEY,
                                          confidence=liked.confidence)
    disliked_t = pick.trait("avoided_exercises")
    disliked = _minus_never(list(dict.fromkeys([
        *user.dislikes, *(_list(disliked_t.value) if disliked_t is not None else []),
    ])))
    if disliked:
        src = FieldSource.declared if user.dislikes or (
            disliked_t is not None and _is_declared(disliked_t)
        ) else _source_of(disliked_t) if disliked_t is not None else FieldSource.declared
        sp.exercises.disliked = ProfileField(value=disliked, source=src,
                                             trait_key="avoided_exercises")
    comfort = pick.trait(COMFORT_ZONE_KEY) or pick.trait("preferred_exercises")
    if comfort is not None and (names := _list(comfort.value)):
        sp.exercises.comfort_zone = ProfileField(
            value=names, source=_source_of(comfort), trait_key=None,
            confidence=comfort.confidence,
        )

    # Capabilities (per-family rungs arrive with the capability model)
    sp.capabilities.experience_level = pick.field(
        "experience_level",
        intake=user.experience_level.value if user.experience_level else None,
        convert=_steerable,
    )
    strength = {
        t.key.split(":", 1)[1]: round(t.numeric_value() or 0.0, 1)
        for t in pick.by_key.values()
        if t.key.startswith("e1rm:") and t.status == TraitStatus.active and t.is_numeric()
        and (t.numeric_value() or 0) > 0
    }
    if strength:
        sp.capabilities.strength = ProfileField(value=strength, source=FieldSource.measured)
    rungs = _capability_rungs(pick)
    if rungs:
        declared = any(v.get("source") == "declared" for v in rungs.values())
        sp.capabilities.rungs = ProfileField(
            value=rungs, source=FieldSource.declared if declared else FieldSource.measured,
            trait_key=capability.DECLARED_KEY,
        )
    unknown_families = [f.label for f in capability.FAMILIES if f.key not in rungs]
    if unknown_families:
        sp.capabilities.unknown_families = ProfileField(value=unknown_families,
                                                        source=FieldSource.default)

    # Body and health
    # The onboarding answer is an age or, when a range was tapped, that range ("60 to 69").
    from app.models.user import AGE_BANDS

    band = user.age_group()
    sp.body.age = pick.field("age", intake=user.age if user.age is not None
                             else (AGE_BANDS[band][0] if band else None))
    # "Prefer not to say" is an answer: shown as such, never a guess from chat in its place.
    sp.body.sex = pick.field("sex", intake=user.sex or (
        SEX_UNSAID if "sex" in user.onboarding_answered else None))
    sp.body.body_mass_kg = pick.field(BODY_MASS_KEY)
    if user.injuries:
        sp.body.injuries = ProfileField(value=list(user.injuries), source=FieldSource.declared,
                                        trait_key="injuries")
    sore = athlete_state.active_soreness(user, today)
    if sore:
        sp.body.soreness = ProfileField(
            value={r: d.isoformat() for r, d in sore.items()}, source=FieldSource.declared,
        )
    sp.body.limitations = pick.field("safety_constraints", "constraints")

    # Recovery (measured)
    sp.recovery.hrv_baseline_ms = pick.field("hrv_baseline_ms")
    sp.recovery.rhr_baseline_bpm = pick.field("rhr_baseline_bpm")
    sp.recovery.sleep_baseline_hours = pick.field("sleep_baseline_hours")
    sp.recovery.readiness = pick.field("readiness_today", "hrv_readiness")
    sp.recovery.life_load = pick.field("life_load", "stress_level")

    # Training history (measured)
    sp.history.sessions_per_week = pick.field("avg_sessions_per_week")
    sp.history.weekly_sets_by_pattern = pick.field("weekly_sets_by_pattern")
    sp.history.undertrained_patterns = pick.field("undertrained_patterns")
    sp.history.consistency = pick.field("training_consistency", "consistency")
    sp.history.activity_mix = pick.field("activity_mix")
    endurance = {
        k: pick.by_key[k].value for k in (
            "running_sessions_per_week", "weekly_running_minutes", "longest_recent_run_minutes",
        ) if k in pick.by_key and _known(pick.by_key[k].value)
    }
    if endurance:
        sp.history.endurance = ProfileField(value=endurance, source=FieldSource.measured)
    sp.history.races = pick.field("race_history")
    sp.history.lifetime = pick.field("lifetime_history", intake=user.lifetime_history)

    # Coaching style (declared, default moderate)
    sp.coaching_style.push = _style(pick.trait(COACHING_PUSH_KEY, declared_only=True),
                                    COACHING_PUSH_KEY)
    sp.coaching_style.novelty = _style(pick.trait(NOVELTY_KEY, declared_only=True), NOVELTY_KEY)
    sp.coaching_style.explanation = _style(
        pick.trait(EXPLANATION_KEY, declared_only=True), EXPLANATION_KEY,
    )

    known = dict(sp.fields())
    # Answered in setup, even as "Prefer not to say", "Skip" or "Any days": never asked again.
    sp.unknown = [path for path in ASKABLE_FIELDS
                  if not known[path].known and SETUP_STEP_OF_FIELD.get(path)
                  not in user.onboarding_answered]
    return sp


#: The stored answer for "Prefer not to say" (the planner plans for no particular sex).
SEX_UNSAID = "unsaid"
SEX_VALUES = ("male", "female", SEX_UNSAID)

#: The setup question that answers each askable Profile field.
SETUP_STEP_OF_FIELD: dict[str, str] = {
    "goals.primary": "goal", "schedule.days_per_week": "days_per_week",
    "schedule.training_days": "training_days", "schedule.session_minutes": "session_minutes",
    "equipment.available": "equipment", "capabilities.experience_level": "experience",
    "body.age": "age", "body.sex": "sex", "body.body_mass_kg": "body",
}

#: The setup question that answers a trait key (what chat or data guessed for the same thing).
_SETUP_STEP_OF_KEY: dict[str, str] = {
    **dict.fromkeys(("goal", "goals"), "goal"),
    **dict.fromkeys(("session_length", "session_minutes", "session_duration"),
                    "session_minutes"),
    **dict.fromkeys(("days_per_week", "typical_frequency", "training_frequency",
                     "avg_sessions_per_week", "sessions_per_week"), "days_per_week"),
    **dict.fromkeys(("primary_training_days", "training_days", "available_days"),
                    "training_days"),
    **dict.fromkeys(("equipment", "equipment_access", "available_equipment"), "equipment"),
    "experience_level": "experience",
}


def answered_in_setup(user: UserModel, key: str) -> bool:
    """Whether the athlete already answered this trait's question in setup (a guess about
    it from chat or data is then not worth a Quick question)."""
    step = _SETUP_STEP_OF_KEY.get(key.strip().lower())
    return step is not None and step in user.onboarding_answered


def _capability_rungs(pick: _Picker) -> dict[str, dict[str, Any]]:
    """Measured rungs, each family overridden by what the athlete said (declared wins)."""
    out: dict[str, dict[str, Any]] = {}
    measured = pick.by_key.get(capability.MEASURED_KEY)
    if measured is not None and isinstance(measured.value, dict):
        out.update({k: capability.upgrade(str(k), v) for k, v in measured.value.items()
                    if capability.family(str(k)) and isinstance(v, dict)})
    declared = pick.by_key.get(capability.DECLARED_KEY)
    if declared is not None and _is_declared(declared) and isinstance(declared.value, dict):
        out.update({k: {**capability.upgrade(str(k), v), "source": "declared"}
                    for k, v in declared.value.items()
                    if capability.family(str(k)) and isinstance(v, dict)})
    return out


def usable_equipment(available: list[str] | None, never: list[str]) -> list[str] | None:
    """The equipment filter a plan uses: what they have minus the never-list. None = no
    filter (nothing declared and nothing excluded)."""
    if not never:
        return list(available) if available else None
    base = list(available) if available else list(EQUIPMENT_PRESETS["full_gym"])
    return [k for k in base if k not in never] or ["body only"]


# ------------------------------------------------------------------- prompt rendering

def _fmt(value: Any) -> str:
    """A bounded one-line rendering (values partly come from chat)."""
    from app.coach.chat_traits import clean_text

    if isinstance(value, list):
        out = ", ".join(clean_text(v, 60) for v in value[:20])
    elif isinstance(value, dict):
        out = ", ".join(f"{clean_text(k, 40)} {clean_text(v, 60)}"
                        for k, v in list(value.items())[:20])
    else:
        out = clean_text(value, 200)
    return out if len(out) <= 300 else out[:297] + "..."


def _note(f: ProfileField) -> str:
    return "" if f.source == FieldSource.declared else f" ({f.source.value})"


#: Structured fields the prompt shows; the trait list under it skips these keys.
RENDERED_TRAIT_KEYS = frozenset({
    "goal", "goals", "primary_goal", "target_event", "days_per_week", "avg_sessions_per_week",
    "primary_training_days", "session_minutes", "preferred_training_time",
    "equipment_access", EQUIPMENT_PRESET_KEY,
    "preferred_equipment", NEVER_EQUIPMENT_KEY, NEVER_EXERCISES_KEY, LIKED_EXERCISES_KEY,
    "avoided_exercises", COMFORT_ZONE_KEY, "preferred_exercises", "experience_level", "age",
    "sex", BODY_MASS_KEY, "injuries", "safety_constraints", "weekly_sets_by_pattern",
    "undertrained_patterns", "activity_mix", "race_history", "lifetime_history",
    "capability_rungs", "declared_capabilities", "recurring_events", *DECLARED_ONLY_KEYS,
})

#: Every trait the profile screen already shows in a category or in "What the coach has
#: learned"; its "Other details" list carries only the rest, so nothing shows twice.
SHOWN_TRAIT_KEYS = RENDERED_TRAIT_KEYS | {
    "constraints", "hrv_baseline_ms", "rhr_baseline_bpm", "sleep_baseline_hours",
    "readiness_today", "hrv_readiness", "life_load", "stress_level", "training_consistency",
    "consistency", "running_sessions_per_week", "weekly_running_minutes",
    "longest_recent_run_minutes", COACHING_PUSH_KEY, NOVELTY_KEY, EXPLANATION_KEY,
}


def shown_on_profile(key: str) -> bool:
    """True when the profile screen shows this trait outside "Other details"."""
    return key in SHOWN_TRAIT_KEYS or key.startswith("e1rm:")


def render_for_prompt(sp: StructuredProfile) -> list[str]:
    """The structured profile as the coach's prompt lines (stable across a day: soreness and
    readiness ride the per-turn athlete-state note instead)."""
    lines: list[str] = []

    def add(label: str, *parts: str) -> None:
        body = "; ".join(p for p in parts if p)
        if body:
            lines.append(f"- {label}: {body}")

    g = sp.goals
    add("Goals",
        f"{_fmt(g.primary.value)}{_note(g.primary)}" if g.primary.known else "",
        f"also {_fmt(g.secondary.value)}" if g.secondary.known else "",
        f"target event {_fmt(g.target_event.value)}" if g.target_event.known else "")
    s = sp.schedule
    add("Schedule",
        f"{_fmt(s.days_per_week.value)} days/week{_note(s.days_per_week)}"
        if s.days_per_week.known else "",
        f"on {_fmt(s.training_days.value)}{_note(s.training_days)}"
        if s.training_days.known else "",
        f"~{_fmt(s.session_minutes.value)} min{_note(s.session_minutes)}"
        if s.session_minutes.known else "",
        f"usually starts {_fmt(s.training_time.value)}{_note(s.training_time)} (move "
        "workouts within this time when you can)" if s.training_time.known else "",
        f"weekly events {_fmt(s.planned_events.value)}" if s.planned_events.known else "")
    e = sp.equipment
    add("Equipment",
        f"has {_fmt(e.available.value)}{_note(e.available)}" if e.available.known else "",
        f"prefers {_fmt(e.preferred.value)} (rank first)" if e.preferred.known else "",
        f"NEVER {_fmt(e.never.value)} (hard exclusion)" if e.never.known else "")
    x = sp.exercises
    add("Exercises",
        f"likes {_fmt(x.liked.value)}" if x.liked.known else "",
        f"dislikes {_fmt(x.disliked.value)} (only if they ask)" if x.disliked.known else "",
        f"NEVER {_fmt(x.never.value)} (hard exclusion)" if x.never.known else "",
        f"comfort zone {_fmt(x.comfort_zone.value)}" if x.comfort_zone.known else "")
    c = sp.capabilities
    add("Capabilities",
        f"experience {_fmt(c.experience_level.value)}{_note(c.experience_level)}"
        if c.experience_level.known else "",
        "e1RM kg " + _fmt(c.strength.value) if c.strength.known else "")
    if c.rungs.known and isinstance(c.rungs.value, dict):
        lines.append("- Capability rungs (pick at or below; one up = a flagged stretch): " + "; ".join(
            f"{fam.label} {capability.summary(fam.key, c.rungs.value[fam.key])}"
            for fam in capability.FAMILIES if fam.key in c.rungs.value))
    if c.unknown_families.known:
        lines.append("- Capability not known yet (ask once before giving a skill from it): "
                     + _fmt(c.unknown_families.value))
    b = sp.body
    add("Body and health",
        f"age {b.age.value}" if b.age.known else "",
        f"sex {b.sex.value}" if b.sex.known and b.sex.value != SEX_UNSAID else "",
        f"{b.body_mass_kg.value} kg" if b.body_mass_kg.known else "",
        f"injuries {_fmt(b.injuries.value)}" if b.injuries.known else "",
        f"limitations {_fmt(b.limitations.value)}" if b.limitations.known else "")
    h = sp.history
    add("Training history [history]",
        f"weekly hard sets by pattern {_fmt(h.weekly_sets_by_pattern.value)}"
        if h.weekly_sets_by_pattern.known else "",
        f"undertrained {_fmt(h.undertrained_patterns.value)}"
        if h.undertrained_patterns.known else "",
        f"activities {_fmt(h.activity_mix.value)}" if h.activity_mix.known else "",
        f"races {_fmt(h.races.value)}" if h.races.known else "",
        f"background {_fmt(h.lifetime.value)}" if h.lifetime.known else "")
    st = sp.coaching_style
    add("Coaching style",
        f"push {st.push.value} ({COACHING_STYLE_MEANING['push'][st.push.value]})",
        f"novelty {st.novelty.value} ({COACHING_STYLE_MEANING['novelty'][st.novelty.value]})",
        f"explanations {st.explanation.value} "
        f"({COACHING_STYLE_MEANING['explanation'][st.explanation.value]})")
    if sp.unknown:
        lines.append("- Not known yet: " + ", ".join(p.split(".", 1)[1].replace("_", " ")
                                                     for p in sp.unknown))
    return lines
