"""Profile REST surface — the "what the coach knows about me" screen (DESIGN.md §5, §13).

* GET  /profile                              — the assembled AthleteProfile: every persisted
  trait with source / confidence / status / evidence / recency, plus the derived
  PlanningInputs, `to_confirm` (the steerable candidate keys worth a Yes/No) and
  `categories` (key → about / preferences / history / strength / training / recovery /
  other, from `trait_category`), and `structured`: the fixed categories the coach and the
  You tab read (app/models/structured_profile.py), each field with its source and the trait
  key a correction goes to. Always answers with what is known so far — there is no "no profile yet"
  state (§5).
* POST /profile/traits                       — declare a new trait by hand (declared source,
  confidence 1.0, active). Manual entries win (§2.6).
* POST /profile/traits/{key}/confirm         — confirm a candidate trait (→ active).
* POST /profile/traits/{key}/correct         — correct a trait's value; stored as `declared`
  so later inference never overrides it (manual wins, §2.6).
* POST /profile/traits/{key}/reject          — reject/delete a trait; suppressed across
  rebuilds — re-derived evidence never resurrects it (§5).
* DELETE /profile/notes/{id}                 — remove a coach note (app/coach/coach_notes.py).
* GET  /exercises?q=                         — catalog name search for the You tab's
  exercise pickers (liked / disliked / never).

GET /profile also serves `options`: the vocabularies the You tab's pickers offer (equipment
kinds and presets, the coaching-style meanings, the capability ladders' rung names).
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app import i18n, i18n_content
from app.auth import get_user_id
from app.coach import (
    athlete_state,
    capability,
    coach_notes,
    confirm_questions,
    planner,
    programme_jobs,
    safety,
    session_edit,
    structured_profile,
)
from app.coach.profile import ProfileService
from app.coach.schemas import (
    MAX_TRAITS_PER_USER,
    CoachNoteOut,
    ExerciseHowTo,
    ExerciseSuggestion,
    LadderOut,
    ProfileOptions,
    ProfileOut,
    TraitCorrectRequest,
    TraitRejectRequest,
    TraitUpsertRequest,
)
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import (
    ProfileTrait,
    TraitSource,
    TraitStatus,
    canonical_trait,
    equipment_kinds,
    needs_confirmation,
    normalize_trait_value,
    trait_category,
    utcnow,
)
from app.models.profile import EQUIPMENT_KINDS
from app.models.structured_profile import (
    COACHING_PUSH_KEY,
    COACHING_STYLE_MEANING,
    EQUIPMENT_PRESET_KEY,
    EQUIPMENT_PRESETS,
    EXPLANATION_KEY,
    NEVER_EQUIPMENT_KEY,
    NOVELTY_KEY,
    equipment_preset,
    preset_for,
    style_level,
)

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.your_plan)])


def _get_trait_or_404(c, key: str, user_id: str) -> ProfileTrait:
    trait = ProfileService(c.repo).get_trait(key, user_id)
    if trait is None:
        raise HTTPException(404, f"no profile trait with key {key!r}")
    return trait


@router.get("/profile", response_model=ProfileOut)
def get_profile(user_id: str = Depends(get_user_id)) -> ProfileOut:
    """The current AthleteProfile — every trait (all statuses, rejected included for audit)
    plus the calibration bridge into the planner. Rebuilt from the observation store on
    read, so it is always current (§5: the profile is continuous, never static)."""
    c = get_container()
    profile = ProfileService(c.repo).get_profile(user_id)
    traits = sorted(
        profile.traits,
        key=lambda t: (t.source.value, -t.confidence, t.key),
    )
    # Tidy history lists stored before normalization existed (display only, not persisted).
    traits = [
        t if (v := normalize_trait_value(t.key, t.value)) == t.value
        else t.model_copy(update={"value": v})
        for t in traits
    ]
    user = c.repo.get_user_model(user_id)
    asked = [t for t in traits if needs_confirmation(t)
             and not structured_profile.answered_in_setup(user, t.key)]
    return ProfileOut(
        user_id=user_id,
        updated_at=profile.updated_at.isoformat(),
        traits=traits,
        planning_inputs=profile.planning_inputs,
        to_confirm=[t.key for t in asked],
        questions=confirm_questions.questions(asked),
        categories={t.key: trait_category(t.key) for t in traits},
        structured=structured_profile.project(user, profile.traits),
        other_facts=[t.key for t in traits if not structured_profile.shown_on_profile(t.key)],
        coach_notes=[CoachNoteOut(id=n.id, text=n.text) for n in user.coach_notes],
        options=_options(),
    )


@router.delete("/profile/notes/{note_id}", response_model=list[CoachNoteOut])
def delete_coach_note(note_id: str, user_id: str = Depends(get_user_id)) -> list[CoachNoteOut]:
    """Remove one coach note (the athlete tapped remove on Profile): the coach stops
    reading it from the next message on. Returns the notes left."""
    c = get_container()
    user = c.repo.get_user_model(user_id).model_copy(deep=True)
    if not coach_notes.forget(user, note_id):
        raise HTTPException(404, "no such note")
    c.repo.save_user_model(user)
    return [CoachNoteOut(id=n.id, text=n.text) for n in user.coach_notes]


def _options() -> ProfileOptions:
    return ProfileOptions(
        equipment_kinds=list(EQUIPMENT_KINDS),
        equipment_presets={k: list(v) for k, v in EQUIPMENT_PRESETS.items()},
        style_meaning=COACHING_STYLE_MEANING,
        ladders=[
            # Titles and rung names in the reader's language; the stored rung keeps its
            # English name (code matches on it), the web shows rung_names[rung].
            LadderOut(key=f.key, label=f.label, title=i18n._(capability.title(f.key)),
                      rung_names=[i18n._(n) for n in f.rung_names], reps_based=f.reps_based)
            for f in capability.FAMILIES
        ],
    )


@router.get("/exercises", response_model=list[ExerciseSuggestion])
def search_exercises(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=12, ge=1, le=50),
    _: str = Depends(get_user_id),
) -> list[ExerciseSuggestion]:
    """Catalog exercises whose name, or another name gyms use for them, holds every word of
    `q` (accents and plurals aside), what most people do first: an exact name, then the
    well-known exercises (selection.staples_first.v1), then the rest, gym equipment before
    bodyweight and bands, short names first."""
    query = structured_profile.exercise_phrase(safety.fold(q))
    words = query.split()
    if not words:
        return []
    hits: list[tuple[tuple, ExerciseSuggestion]] = []
    for ex in get_container().catalog.all():
        # Found by its name in the reader's language or in English; shown in theirs.
        shown = i18n_content.exercise_name(ex.id, ex.name)
        names = [structured_profile.exercise_phrase(safety.fold(n))
                 for n in (shown, ex.name, *ex.also_called)]
        found = [n for n in names if all(w in n for w in words)]
        if not found:
            continue
        # "row" is a word of "Seated Cable Row", only letters of "Narrow Stance Squat".
        inside = not any(all(f" {w}" in f" {n}" for w in words) for n in found)
        hits.append(((query not in names, inside, planner.staple_rank(ex),
                      *session_edit.usual_rank(ex), len(shown), shown),
                     ExerciseSuggestion(id=ex.id, name=shown, equipment=ex.equipment)))
    hits.sort(key=lambda h: h[0])
    # Two entries for one exercise can share a name in some languages: the first is enough.
    unique: dict[str, ExerciseSuggestion] = {}
    for _, hit in hits:
        unique.setdefault(hit.name, hit)
    return list(unique.values())[:limit]


@router.get("/exercises/{exercise_id}", response_model=ExerciseHowTo)
def exercise_how_to(exercise_id: str, _: str = Depends(get_user_id)) -> ExerciseHowTo:
    """How to do one exercise (the workout and log screens' how-to)."""
    return how_to(exercise_id)


def how_to(exercise_id: str) -> ExerciseHowTo:
    ex = get_container().catalog.get(exercise_id)
    if ex is None:
        raise HTTPException(404, "no such exercise")
    own = i18n_content.exercise(ex.id)  # the reader's language, where translated
    return ExerciseHowTo(
        id=ex.id, name=own.get("name") or ex.name, steps=(own.get("steps") or ex.instructions)[:3],
        cue=own.get("cue") or ex.cue, mistake=own.get("mistake") or ex.mistake,
        feel=i18n_content.feel_it_in(ex.primary_muscles, ex.secondary_muscles),
        grip=i18n_content.grip(ex.grip),
    )


def _checked_value(key: str, value):
    """Refuse a value the structured profile can't read for its declared-only keys, so a
    typo never silently becomes "moderate" or "custom"."""
    if key in (COACHING_PUSH_KEY, NOVELTY_KEY, EXPLANATION_KEY):
        level = style_level(value)
        if level is None:
            raise HTTPException(422, f"{key} must be one of low, moderate, high")
        return level.value
    if key == "age":
        # Adults only, and a number.
        from app.models.user import MIN_AGE

        try:
            age = int(value)
        except (TypeError, ValueError):
            raise HTTPException(422, i18n._("Age must be a number.")) from None
        if not MIN_AGE <= age <= 100:
            raise HTTPException(422, i18n._("Age must be between {low} and 100.", low=MIN_AGE))
        return age
    if key == "sex":
        # Male, Female or Prefer not to say: nothing else (first-user feedback, 2026-11-29).
        v = str(value or "").strip().lower()
        v = structured_profile.SEX_UNSAID if re.search(r"prefer not|rather not|unsaid", v) else v
        if v not in structured_profile.SEX_VALUES:
            raise HTTPException(422, i18n._("Pick male, female or prefer not to say."))
        return v
    if key == EQUIPMENT_PRESET_KEY:
        preset = equipment_preset(value)
        if preset is None:
            raise HTTPException(
                422, f"{key} must be one of {', '.join([*EQUIPMENT_PRESETS, 'custom'])}",
            )
        return preset
    if key == NEVER_EQUIPMENT_KEY:
        # An empty list is the athlete taking every never off (only the profile screen does).
        if value == [] or value == "":
            return []
        kinds = equipment_kinds(value)
        if not kinds:
            raise HTTPException(422, f"{key} names no known equipment kind")
        return kinds
    if key == capability.DECLARED_KEY:
        return _declared_rungs(value)
    return value


def _declared_rungs(value: Any) -> dict[str, dict[str, Any]]:
    """{family: {rung, reps?}} from the You tab's rung check, completed into the shape the
    chat refiner stores ("I can do 10 pull-ups"): rung name, ladder length, source."""
    if not isinstance(value, dict):
        raise HTTPException(422, f"{capability.DECLARED_KEY} must map family -> {{rung}}")
    out: dict[str, dict[str, Any]] = {}
    for fam_key, info in value.items():
        fam = capability.family(str(fam_key))
        rung = capability._int(info.get("rung")) if isinstance(info, dict) else None
        if fam is None or rung is None or not 0 <= rung <= fam.top:
            raise HTTPException(422, f"no rung {rung!r} on ladder {fam_key!r}")
        reps = capability._int(info.get("reps")) if isinstance(info, dict) else None
        out[fam.key] = {
            "rung": rung, "rung_name": fam.rung_names[rung], "of": len(fam.rungs),
            "exercise": fam.rung_names[rung], "reps": reps, "source": "declared",
            "ready": bool(fam.reps_based and reps and reps >= capability.READY_REPS),
        }
    return out


def _sync_user_equipment(c, user_id: str, key: str, value) -> None:
    """The planner and the coach's screens read the user model's equipment: a declared
    preset or equipment list on the profile screen replaces it (manual wins, §2.6)."""
    if key == EQUIPMENT_PRESET_KEY and value in EQUIPMENT_PRESETS:
        kinds = list(EQUIPMENT_PRESETS[value])
        if value != "bodyweight_only":
            # A place never wipes small kit they own (first outside tester, 2026-11-29:
            # picking "Home with resistance bands" lost her 3 kg dumbbells): bands, a
            # bench, a pull-up bar, and dumbbells they gave a weight for, stay. "No
            # equipment" means none.
            user = c.repo.get_user_model(user_id)
            owned = {"bands", "bench", "pull-up bar"} | (
                {"dumbbell"} if user.dumbbell_max_kg else set())
            extra = sorted(set(user.equipment) & owned - set(kinds))
            if extra:
                kinds = sorted({*kinds, *extra})
                c.repo.save_trait(_declared(user_id, EQUIPMENT_PRESET_KEY, preset_for(kinds)))
    elif key == "equipment_access":
        kinds = equipment_kinds(value)
        if kinds:
            # A hand-picked list replaces the gym preset (the preset's kit would win in the
            # structured profile): it is the matching preset, else custom.
            c.repo.save_trait(_declared(user_id, EQUIPMENT_PRESET_KEY, preset_for(kinds)))
    elif key == "avoided_exercises":
        # The intake's dislikes are merged into the disliked tier: keep them in step, or a
        # dislike taken off on the profile screen comes straight back.
        user = c.repo.get_user_model(user_id)
        user.dislikes = [str(v).strip() for v in (value if isinstance(value, list) else [value])
                         if str(v).strip()]
        c.repo.save_user_model(user)
        return
    else:
        return
    if not kinds:
        return
    user = c.repo.get_user_model(user_id)
    user.equipment = sorted(kinds)
    c.repo.save_user_model(user)


def _declared(user_id: str, key: str, value: Any) -> ProfileTrait:
    return ProfileTrait(
        user_id=user_id,
        key=key,
        value=value,
        source=TraitSource.declared,
        confidence=1.0,
        status=TraitStatus.active,
        evidence=["declared_by_user"],
        metadata={"declared_via": "profile_page"},
    )


def _sync_user_injuries(c, user_id: str, old: Any, new: Any) -> None:
    """The planner and the coach's screens read the user model's injuries: keep them in
    step, or a corrected-away injury stays protected forever. The workouts still to
    do follow."""
    before = list(c.repo.get_user_model(user_id).injuries)
    keep = {v.strip().lower() for v in athlete_state.injury_values(new)}
    athlete_state.clear_limitations(
        c.repo, user_id,
        [v for v in athlete_state.injury_values(old) if v.strip().lower() not in keep],
        traits=False,
    )
    user = c.repo.get_user_model(user_id)
    for v in athlete_state.injury_values(new):
        if v not in user.injuries:
            user.injuries.append(v)
    c.repo.save_user_model(user)
    programme_jobs.injuries_changed(c, user_id, before)


def _sync_user_sex(c, user_id: str, key: str, value) -> None:
    """The sex the planner plans for follows the Profile (no particular one when unsaid)."""
    if key != "sex":
        return
    user = c.repo.get_user_model(user_id)
    user.sex = value if value in ("male", "female") else None
    if "sex" not in user.onboarding_answered:
        user.onboarding_answered.append("sex")
    c.repo.save_user_model(user)


@router.post("/profile/traits", response_model=ProfileTrait)
def create_trait(
    req: TraitUpsertRequest,
    user_id: str = Depends(get_user_id),
) -> ProfileTrait:
    """Declare a trait by hand. Declared traits have confidence 1.0, are active, and win
    over any inferred trait with the same key (§2.6 manual entries win)."""
    c = get_container()
    key = req.key.strip()
    if not key:
        raise HTTPException(422, "key must not be empty")
    # One fact, one key: "training_days" is stored as the profile's primary_training_days.
    key, value = canonical_trait(key, req.value) or (key, req.value)
    value = _checked_value(key, value)
    existing = ProfileService(c.repo).get_trait(key, user_id)
    if existing is None and len(c.repo.list_traits(user_id)) >= MAX_TRAITS_PER_USER:
        raise HTTPException(422, i18n._("Your profile is full. Remove something before adding more."))
    saved = c.repo.save_trait(_declared(user_id, key, value))
    _sync_user_equipment(c, user_id, key, value)
    _sync_user_sex(c, user_id, key, value)
    if key in athlete_state.INJURY_TRAIT_KEYS:
        old = existing.value if existing is not None else list(
            c.repo.get_user_model(user_id).injuries)
        _sync_user_injuries(c, user_id, old, value)
    return saved


@router.post("/profile/traits/{key}/confirm", response_model=ProfileTrait)
def confirm_trait(key: str, user_id: str = Depends(get_user_id)) -> ProfileTrait:
    """Confirm a candidate trait: promoted to active with a confidence boost (§5 ladder)."""
    c = get_container()
    trait = _get_trait_or_404(c, key, user_id)
    updated = trait.model_copy(
        update={
            "status": TraitStatus.active,
            "confidence": min(0.99, trait.confidence + 0.2),
            "last_seen": utcnow(),
            "metadata": {**trait.metadata, "confirmed_by_user": True},
        }
    )
    return c.repo.save_trait(updated)


@router.post("/profile/traits/{key}/correct", response_model=ProfileTrait)
def correct_trait(
    key: str,
    req: TraitCorrectRequest,
    user_id: str = Depends(get_user_id),
) -> ProfileTrait:
    """Correct a trait's value. The correction is stored as `declared` (confidence 1.0,
    active) on the same key, so re-derived evidence never overwrites it (§2.6, §5)."""
    c = get_container()
    existing = _get_trait_or_404(c, key, user_id)
    value = _checked_value(key, req.value)
    corrected = ProfileTrait(
        user_id=user_id,
        key=key,
        value=value,
        source=TraitSource.declared,
        confidence=1.0,
        status=TraitStatus.active,
        evidence=[*existing.evidence, "corrected_by_user"],
        first_seen=existing.first_seen,
        last_seen=utcnow(),
        half_life=existing.half_life,
        metadata={**existing.metadata, "corrected_by_user": True},
    )
    saved = c.repo.save_trait(corrected)
    _sync_user_equipment(c, user_id, key, value)
    _sync_user_sex(c, user_id, key, value)
    if key in athlete_state.INJURY_TRAIT_KEYS:
        _sync_user_injuries(c, user_id, existing.value, req.value)
    return saved


@router.post("/profile/traits/{key}/reject", response_model=ProfileTrait)
def reject_trait(
    key: str,
    req: TraitRejectRequest,
    user_id: str = Depends(get_user_id),
) -> ProfileTrait:
    """Reject (delete) a trait. Rejected traits are suppressed but kept for audit, and
    stay suppressed across profile rebuilds (§5)."""
    c = get_container()
    existing = _get_trait_or_404(c, key, user_id)
    rejected = ProfileService(c.repo).reject_trait(key, req.reason or "rejected by user", user_id)
    if rejected is None:  # race with a concurrent rebuild — re-check
        raise HTTPException(404, f"no profile trait with key {key!r}")
    if key in athlete_state.INJURY_TRAIT_KEYS:
        _sync_user_injuries(c, user_id, existing.value, [])
    return rejected
