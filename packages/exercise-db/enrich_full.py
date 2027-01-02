#!/usr/bin/env python3
"""Enrich the full public-domain free-exercise-db into our catalog schema.

Reads `full_exercises.json` (produced by `fetch_full.py`) and writes
`seed_exercises.json` — the catalog the Planner actually loads — with every entry
enriched with the fields we add on top of free-exercise-db:

  * `movement_pattern` — squat | hinge | horizontal_push | ... (what the Planner selects by)
  * `unilateral`       — its reps or seconds are for each side (doubled across both sides)
  * `alternates`       — `unilateral`, but the sides take turns rep by rep (a walking lunge)
  * `garmin_category`  — Garmin's top-level exercise_category enum (for push)

`garmin_exercise_name` is intentionally left null: the Garmin adapter fuzzy-matches the
display name to a real sub-exercise enum on push, and falls back to the category alone
(a valid Garmin step) when no sub-exercise fits. Hand-curated entries in
`CURATED` win verbatim so their tuned mappings / tests stay stable.

Deterministic + offline (needs only the downloaded JSON). Re-run after `fetch_full.py`:

    python3 fetch_full.py && python3 enrich_full.py

Each entry also gets a how-to written for this project (three short steps and a key cue,
in `curated_how_to.py` or `how_to_more.py`) and a plain name. No pictures: free-exercise-db's
images are not free to use (copied from elsewhere, see packages/exercise-db/README.md).

`python3 enrich_full.py --kit` re-applies the curated entries and the kit fields (`needs`, equipment fixes)
to the committed seed, without the download. `--one-implement`, `--can-add-weight` and `--grips`
refresh that one field the same way.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from curated_how_to import HOW_TO
from grips import GRIPS
from how_to_more import HOW_TO_MORE
from how_to_mistakes import MISTAKES

HERE = Path(__file__).parent
FULL = HERE / "full_exercises.json"
OUT = HERE / "seed_exercises.json"

# Equipment normalization: free-exercise-db uses a wider vocabulary than the user can
# actually pick (see app/coach/intake.py). Map niche gear onto the closest *selectable*
# bucket so these exercises are reachable by the Planner instead of silently unusable.
EQUIPMENT_MAP = {
    "kettlebells": "kettlebell",
    "e-z curl bar": "barbell",
    "bands": "cable",          # elastic resistance ≈ cable stack for selection purposes
    "medicine ball": "body only",
    "exercise ball": "body only",
    "foam roll": "body only",
    "other": "body only",
    None: "body only",
}
SELECTABLE_EQUIPMENT = {"barbell", "dumbbell", "machine", "cable", "kettlebell", "body only"}

# ---- kit beyond the equipment kind ------------------------------------------------
# free-exercise-db files sleds, bands, balls, bars, boxes and ropes under "body only" (or
# "other"), so a plan for someone with no kit could ask for a sled push or a pull-up bar
# (2026-11-27). `needs` names the extra kit an exercise takes; the API only offers it to
# athletes who have that kit (app/data/exercise_db.py `kit_for`). A chair, a table, a wall,
# a towel or stairs count as no kit. First matching name rule adds its kit; KIT_IDS add
# more by id; EQUIPMENT_FIX moves mislabelled loaded lifts to their real equipment.
KIT_RULES: list[tuple[str, str]] = [
    (r"\bsled\b|drag", "sled"),
    (r"medicine ball|\bslam\b|\bthrow\b|chest pass|chest push", "medicine ball"),
    (r"exercise ball|physioball|\bball leg curl|weighted ball", "exercise ball"),
    (r"\bbands?\b|banded|band assisted", "bands"),
    (r"\brings?\b|straps?\b|suspend|suspension|\btrx\b", "rings or straps"),
    (r"pull[- ]?ups?|chin-?ups?|\bchins?\b|chin crunch|hanging|muscle.?up|"
     r"pulldowns", "pull-up bar"),
    (r"parallel bars?|\bdips? -|parallel bar dip|^dips", "dip bars"),
    (r"\bbox\b|depth jump|drop push", "box"),
    # A weight bench: presses, rows and curls on one (flat, incline, decline, chest-
    # supported, preacher). A chair does for dips, squats to a bench and push-ups with the
    # hands up or the feet up (first-user feedback 2026-11-29: a dumbbell bench press went
    # to someone with dumbbells and no bench).
    (r"\bbench\b(?! dips?)(?<!squat to a bench)|\bincline\b(?! push| treadmill| walk)|"
     r"\bdecline\b(?! push)|chest[- ]supported|preacher", "bench"),
    (r"\bplate\b|weighted (crunch|sit|squat)|otis|svend", "weight plate"),
    (r"\bropes?\b|london bridge", "rope"),
    (r"ab roller", "ab wheel"),
    (r"\btire\b|atlas|\bkeg\b|\blog lift|rickshaw|sandbag|yoke|conan|circus bell|"
     r"car deadlift|sledgehammer|heavy bag|chain", "strongman kit"),
    (r"hyperextensions? ?(/|\(|$)|back extensions|45-degree", "hyperextension bench"),
    (r"wrist roller", "wrist roller"),
    (r"\bharness\b", "neck harness"),
    (r"hurdle|\bcone", "cones or hurdles"),
    (r"balance board", "balance board"),
    (r"platform hamstring slides", "sliders"),
    (r"\bswim", "pool"),
]
KIT_IDS: dict[str, tuple[str, ...]] = {
    "inverted_row": ("low bar",),
    "bodyweight_mid_row": ("low bar",),
    "knee_hip_raise_on_parallel_bars": ("dip bars",),
    "power_stairs": ("box",),
    "donkey_calf_raises": ("training partner",),
    "monster_walk": ("bands",),
    "prone_manual_hamstring": ("training partner",),
    # Lying over the end of a flat bench with someone holding the legs down.
    "hyperextensions_with_no_hyperextension_bench": ("training partner",),
    "weighted_bench_dip": ("bench",),
}
EQUIPMENT_FIX = {
    "trap_bar_deadlift": "barbell", "axle_deadlift": "barbell",
    "close_grip_push_up_off_of_a_dumbbell": "dumbbell", "farmer_s_walk": "dumbbell",
    # A barbell bench press with bands added, not a band exercise.
    "bench_press_with_bands": "barbell",
}
#: Push/pull labels that disagree with every other lift for the same muscle. Swaps keep a
#: push for a push, so a lone odd label leaves a lift with nothing to swap for.
FORCE_FIX = {
    # Every other hip abduction lift is filed as a pull.
    "thigh_abductor": "pull",
}
#: Rows the source calls single-joint: the elbow and the shoulder both move.
MECHANIC_FIX = dict.fromkeys(
    ("incline_bench_pull", "lying_cambered_barbell_row", "alternating_kettlebell_row"), "compound")
#: Bends and turns that the sides of the waist do most of; the source calls them all "abdominals".
OBLIQUES_IDS = frozenset({
    "dumbbell_side_bend", "barbell_side_bend", "one_arm_high_pulley_cable_side_bends", "weighted_ball_side_bend",
    "side_plank", "side_bridge", "side_jackknife", "oblique_crunches", "oblique_crunches_on_the_floor",
    "decline_oblique_crunch", "kettlebell_windmill", "advanced_kettlebell_windmill", "double_kettlebell_windmill",
})
#: Resistance-band moves free-exercise-db files under "bands" (mapped to "cable" for the
#: gym). A band is home kit (2026-11-28: a home athlete with a band couldn't get one), so
#: band-only moves are body weight plus the "bands" kit, and a gym still has them all.
_BAND = re.compile(r"\bbands?\b|banded|band assisted|monster walk")


def kit_needs(rec: dict) -> list[str]:
    """The kit `rec` takes beyond its equipment kind (see KIT_RULES)."""
    name = rec["name"].lower()
    out = [kit for pattern, kit in KIT_RULES if re.search(pattern, name)]
    out += [k for k in KIT_IDS.get(rec["id"], ()) if k not in out]
    return out


def with_kit(rec: dict) -> dict:
    """`rec` with its equipment fixed and its `needs` filled in (curated entries too)."""
    rec = dict(rec)
    rec["equipment"] = EQUIPMENT_FIX.get(rec["id"], rec["equipment"])
    rec["force"] = FORCE_FIX.get(rec["id"], rec.get("force"))
    rec["mechanic"] = MECHANIC_FIX.get(rec["id"], rec.get("mechanic"))
    if rec["id"] in OBLIQUES_IDS:
        rec["primary_muscles"] = ["obliques", "abdominals"]
    if rec["equipment"] == "cable" and _BAND.search(rec["name"].lower()):
        rec["equipment"] = "body only"
    rec["needs"] = kit_needs(rec) if rec["equipment"] == "body only" else \
        [k for k in kit_needs(rec) if k in ("bench", "box")]
    return rec


# Categories we never want the Planner to prescribe as resistance training. Dropped
# entirely from the catalog (cardio/stretching have no place in a strength session plan).
DROP_CATEGORIES = {"stretching", "cardio"}

# ---- movement pattern heuristics --------------------------------------------------
# Order matters: the first matching rule wins. Each rule is (regex on the lowercased
# name, movement_pattern). Name-based rules run before the muscle-based fallback.
NAME_RULES: list[tuple[str, str]] = [
    # Calf and shrug work named after a compound lift ("Calf Press On The Leg Press
    # Machine", "Clean Shrug") is still isolation: it must not fill a squat or hinge slot.
    (r"\b(calf|shrug)\b", "isolation"),
    (r"\b(squat|hack squat|leg press|pistol|sissy squat|wall sit)\b", "squat"),
    (
        r"\b(deadlift|romanian|rdl|good ?morning|hip thrust|glute bridge|"
        + r"kettlebell swing|clean|snatch|swing|hyperextension|back extension|"
        + r"pull-?through)\b",
        "hinge",
    ),
    (r"\b(lunge|split squat|step-?up|step up|bulgarian)\b", "lunge"),
    (r"\b(pull-?up|chin-?up|pulldown|pull down|lat pull)\b", "vertical_pull"),
    (r"\b(row|face pull|rear delt|high pull)\b", "horizontal_pull"),
    (
        r"\b(overhead press|shoulder press|military press|push press|arnold|"
        + r"ohp|handstand)\b",
        "vertical_push",
    ),
    (
        r"\b(bench press|chest press|push-?up|dip|fly|flye|pec deck|pullover)\b",
        "horizontal_push",
    ),
    (r"\b(carry|farmer|suitcase|yoke|waiter)\b", "carry"),
    (
        r"\b(pallof|wood ?chop|woodchop|russian twist|twist|rotation|landmine)\b",
        "rotation",
    ),
    (
        r"\b(plank|crunch|sit-?up|leg raise|knee raise|ab |abs|hollow|"
        + r"dead ?bug|bicycle|v-?up|mountain climber|hanging)\b",
        "core",
    ),
    (
        r"\b(curl|extension|raise|pushdown|kickback|shrug|calf|pressdown|"
        + r"preacher|concentration|cable cross)\b",
        "isolation",
    ),
]
NAME_RULES_C = [(re.compile(p), mp) for p, mp in NAME_RULES]

# muscle → movement_pattern fallback when the name is inconclusive.
MUSCLE_PATTERN = {
    "quadriceps": "squat",
    "hamstrings": "hinge",
    "glutes": "hinge",
    "lower back": "hinge",
    "chest": "horizontal_push",
    "shoulders": "vertical_push",
    "lats": "vertical_pull",
    "middle back": "horizontal_pull",
    "traps": "horizontal_pull",
    "biceps": "isolation",
    "triceps": "isolation",
    "forearms": "isolation",
    "calves": "isolation",
    "abductors": "isolation",
    "adductors": "isolation",
    "neck": "isolation",
    "abdominals": "core",
}

# ---- Garmin top-level exercise_category heuristics --------------------------------
# Keyed by movement_pattern first (cheap default), refined by name where Garmin has a
# more specific bucket. The adapter still resolves the sub-exercise name at push time.
GARMIN_BY_PATTERN = {
    "squat": "squat",
    "hinge": "deadlift",
    "lunge": "lunge",
    "vertical_pull": "pull_up",
    "horizontal_pull": "row",
    "vertical_push": "shoulder_press",
    "horizontal_push": "bench_press",
    "carry": "carry",
    "rotation": "chop",
    "core": "core",
    "isolation": "curl",
    "other": "total_body",
}
GARMIN_NAME_RULES: list[tuple[str, str]] = [
    (r"\bpush-?up\b", "push_up"),
    (r"\bpull-?up|chin-?up\b", "pull_up"),
    (r"\b(fly|flye|pec deck)\b", "flye"),
    (r"\bhip thrust|glute bridge|hip raise\b", "hip_raise"),
    (r"\b(kettlebell )?swing\b", "hip_swing"),
    (r"\b(hyperextension|back extension|good ?morning)\b", "hyperextension"),
    (r"\bshrug\b", "shrug"),
    (r"\bcalf\b", "calf_raise"),
    (r"\blateral raise|side raise\b", "lateral_raise"),
    (
        r"\b(triceps|tricep).*(extension|pushdown|kickback|pressdown)\b",
        "triceps_extension",
    ),
    (r"\b(curl)\b", "curl"),
    (r"\b(plank)\b", "plank"),
    (r"\b(crunch)\b", "crunch"),
    (r"\b(sit-?up)\b", "sit_up"),
    (r"\b(leg raise|knee raise|hanging)\b", "leg_raise"),
    (r"\b(leg curl)\b", "leg_curl"),
    (r"\b(wood ?chop|woodchop|chop)\b", "chop"),
    (r"\b(pallof|anti-?rotation)\b", "core"),
    (r"\b(clean|snatch|jerk)\b", "olympic_lift"),
    (r"\b(carry|farmer|suitcase)\b", "carry"),
]
GARMIN_NAME_RULES_C = [(re.compile(p), c) for p, c in GARMIN_NAME_RULES]

UNILATERAL_RE = re.compile(
    r"\b(single-?arm|one-?arm|single-?leg|one-?leg(ged)?|single arm|one arm|single leg|"
    r"one leg|unilateral|bulgarian|split squat|lunges?|step-?ups?|step ups?|"
    r"pistol|suitcase)\b"
)


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return s or "exercise"


def _movement_pattern(name: str, primary: list[str]) -> str:
    low = name.lower()
    for rx, mp in NAME_RULES_C:
        if rx.search(low):
            return mp
    for m in primary:
        if m in MUSCLE_PATTERN:
            return MUSCLE_PATTERN[m]
    return "other"


def _garmin_category(name: str, pattern: str) -> str:
    low = name.lower()
    for rx, cat in GARMIN_NAME_RULES_C:
        if rx.search(low):
            return cat
    return GARMIN_BY_PATTERN.get(pattern, "total_body")


def _transform(raw: dict) -> dict | None:
    if raw.get("category") in DROP_CATEGORIES:
        return None
    name = raw["name"]
    primary = [m.lower() for m in (raw.get("primaryMuscles") or [])]
    secondary = [m.lower() for m in (raw.get("secondaryMuscles") or [])]
    equipment = EQUIPMENT_MAP.get(raw.get("equipment"), raw.get("equipment"))
    if equipment not in SELECTABLE_EQUIPMENT:
        equipment = "body only"
    pattern = _movement_pattern(name, primary)
    return {
        "id": _slugify(name),
        "name": name,
        "primary_muscles": primary,
        "secondary_muscles": secondary,
        "equipment": equipment,
        "mechanic": raw.get("mechanic"),
        "force": raw.get("force"),
        "level": raw.get("level"),
        "category": raw.get("category") or "strength",
        "movement_pattern": pattern,
        "garmin_category": _garmin_category(name, pattern),
        "garmin_exercise_name": None,
        "instructions": [],
        "cue": None,
    }


# ---- how-to (first outside tester, 2026-11-29: "I didn't know how to do half of these") ----
# Every how-to is written for this project (curated_how_to.py, how_to_more.py, or the
# curated entries' own steps). free-exercise-db's instruction text is never used: it was
# copied from Bodybuilding.com (packages/exercise-db/README.md, AGENTS.md rule 10).


#: Names from free-exercise-db that read oddly in a workout (first outside tester,
#: 2026-11-29: "Hyperextensions With No Hyperextension Bench"). Ids stay as they were.
RENAMES: dict[str, str] = {
    "hyperextensions_with_no_hyperextension_bench": "Partner-Held Back Extension",
    "hyperextensions_back_extensions": "Back Extension on a Bench",
    # Machines, as gyms and other fitness apps call them ("Leverage" means nothing there).
    # "Plate-Loaded" only where the same machine also comes with a weight stack.
    "machine_shoulder_military_press": "Machine Shoulder Press",
    "leverage_shoulder_press": "Machine Shoulder Press, Plate-Loaded",
    "smith_machine_overhead_shoulder_press": "Smith Machine Shoulder Press",
    "leverage_chest_press": "Machine Chest Press, Plate-Loaded",
    "leverage_incline_chest_press": "Machine Incline Chest Press",
    "leverage_decline_chest_press": "Machine Decline Chest Press",
    "butterfly": "Pec Deck",
    "reverse_machine_flyes": "Machine Reverse Fly",
    "leverage_iso_row": "Machine Row, Plate-Loaded",
    "leverage_high_row": "Machine High Row",
    "lying_t_bar_row": "Chest-Supported T-Bar Row",
    "leverage_shrug": "Machine Shrug",
    "calf_machine_shoulder_shrug": "Calf Machine Shrug",
    "leverage_deadlift": "Machine Deadlift",
    "chair_squat": "Machine Squat",
    "smith_single_leg_split_squat": "Smith Machine Split Squat",
    "thigh_abductor": "Hip Abduction Machine",
    "thigh_adductor": "Hip Adduction Machine",
    "standing_calf_raises": "Machine Standing Calf Raise",
    "calf_press_on_the_leg_press_machine": "Calf Press on the Leg Press",
}

#: Other names for one exercise: what the app called it before a rename (saved workouts,
#: weights and likes are kept under the name of the day, so a renamed exercise must list
#: its old name here) and what else gyms call it. The search finds it by them.
ALSO_CALLED: dict[str, tuple[str, ...]] = {
    "machine_shoulder_military_press": ("Machine Shoulder, Military Press",),
    "leverage_shoulder_press": ("Leverage Shoulder Press",),
    "smith_machine_overhead_shoulder_press": ("Smith Machine Overhead Shoulder Press",),
    "leverage_chest_press": ("Leverage Chest Press",),
    "leverage_incline_chest_press": ("Leverage Incline Chest Press",),
    "leverage_decline_chest_press": ("Leverage Decline Chest Press",),
    "butterfly": ("Butterfly", "Machine Chest Fly"),
    "reverse_machine_flyes": ("Reverse Machine Flyes", "Reverse Pec Deck", "Rear Delt Fly Machine"),
    "leverage_iso_row": ("Leverage Iso Row",),
    "dual_pulley_row": ("Dual Cable Row", "Double Pulley Row"),
    "leverage_high_row": ("Leverage High Row",),
    "lying_t_bar_row": ("Lying T-Bar Row",),
    "leverage_shrug": ("Leverage Shrug",),
    "calf_machine_shoulder_shrug": ("Calf-Machine Shoulder Shrug",),
    "leverage_deadlift": ("Leverage Deadlift",),
    "chair_squat": ("Chair Squat",),
    "smith_single_leg_split_squat": ("Smith Single-Leg Split Squat",),
    "thigh_abductor": ("Thigh Abductor", "Hip Abductor Machine", "Outer Thigh Machine"),
    "thigh_adductor": ("Thigh Adductor", "Hip Adductor Machine", "Inner Thigh Machine"),
    "standing_calf_raises": ("Standing Calf Raises",),
    "calf_press_on_the_leg_press_machine": ("Calf Press On The Leg Press Machine",),
}
_ODD = re.compile(r"\s+-\s+|\s*\(|/")


def plain_name(name: str) -> str:
    """"Barbell Bench Press - Medium Grip" -> "Barbell Bench Press, Medium Grip";
    "Front Squat (Clean Grip)" -> "Front Squat, Clean Grip"; "Bradford/Rocky Presses" ->
    "Bradford or Rocky Presses"."""
    s = re.sub(r"\s+-\s+", ", ", name)
    s = re.sub(r"\s*\(([^)]*)\)", r", \1", s)
    s = s.replace("/", " or ")
    return re.sub(r"\s+", " ", s).strip(" ,")


# ---- training seated (first outside tester, 2026-11-29: trains from a wheelchair) ----
# `seated`: done sitting in a chair or wheelchair, no standing and no getting onto a bench
# or the floor. Named seated upper-body and core work, plus the lifts below that are
# done seated just as well.
SEATED_IDS: frozenset[str] = frozenset({
    "arm_circles", "shoulder_rolls", "seated_trunk_turns",
    "dumbbell_curl", "hammer_curls", "alternate_hammer_curl", "lateral_raise",
    "front_dumbbell_raise", "dumbbell_one_arm_triceps_extension",
    "standing_dumbbell_triceps_extension", "face_pull", "lat_pulldown",
    "wide_grip_lat_pulldown", "close_grip_front_lat_pulldown", "one_arm_lat_pulldown",
    "machine_chest_press", "leverage_chest_press", "butterfly", "reverse_machine_flyes",
    "machine_shoulder_military_press", "leverage_shoulder_press", "machine_bicep_curl",
    "triceps_pushdown", "cable_hammer_curls_rope_attachment", "pallof_press", "band_row",
    "band_pull_apart", "back_flyes_with_bands", "shoulder_press_with_bands",
    "breathing_pelvic_floor", "pelvic_floor_squeezes", "arm_ergometer", "seated_punches",
    "seated_band_chest_press",
    # Stretches done from a chair (mobility sessions, mobility.sessions.v1).
    "seated_figure_four_stretch", "seated_hamstring_stretch", "seated_chest_opener",
    "seated_side_bend", "neck_side_stretch", "belly_breathing",
    # The daily mobility routine, done from a chair.
    "seated_march", "hand_open_close", "towel_behind_back", "neck_turns", "wrist_circles",
    "seated_curl_and_arch", "seated_push_hold", "towel_squeeze", "shoulder_blade_squeeze",
    "seated_band_diagonal", "seated_hinge_lift", "reach_table", "coat_arm_back", "coat_slow",
    "look_turn", "look_turn_far", "sit_tall", "jar_turn", "jar_loose", "jar_firm",
    "chair_reach", "chair_reach_light", "hold_steady", "lift_overhead_slow", "chair_band_row",
})
_SEATED_WORD = re.compile(r"\b(seated|sitting|chair)\b", re.I)
_LEGS = {"quadriceps", "hamstrings", "glutes", "calves", "adductors", "abductors"}
_NOT_SEATED = frozenset({"seated_flat_bench_leg_pull_in", "seated_good_mornings",
                         "seated_head_harness_neck_resistance", "seated_leg_tucks"})


def is_seated(rec: dict) -> bool:
    if rec["id"] in SEATED_IDS:
        return True
    return bool(_SEATED_WORD.search(rec["name"])) and rec["id"] not in _NOT_SEATED \
        and not (set(rec.get("primary_muscles") or []) & _LEGS) \
        and rec.get("category") != "cardio"


#: Dumbbell / kettlebell exercises done with one implement whose how-to doesn't say "one"
#: or "a dumbbell" (or says it but uses two). Their weight is the weight of that one
#: implement: "a 14 kg dumbbell", never "14 kg per dumbbell" (blind user review
#: 2026-12-18: a goblet squat "per dumbbell" read as holding two).
ONE_IMPLEMENT_YES = {"kettlebell_swing"}
ONE_IMPLEMENT_NO = {"alternating_kettlebell_press", "double_kettlebell_windmill"}
_PAIR = re.compile(r"each hand|\btwo\b|dumbbells|kettlebells|in each|weight in each")
_ONE = re.compile(r"\b(one|a|single|the) (light |heavy )?(dumbbell|kettlebell)\b")


def one_implement(rec: dict) -> bool:
    """Done with a single dumbbell or kettlebell (goblet squat, one-arm row, swing), read
    from our own how-to: its first step doesn't hold one in each hand, and a step names
    one implement."""
    if rec.get("equipment") not in ("dumbbell", "kettlebell"):
        return False
    if rec["id"] in ONE_IMPLEMENT_YES or rec["id"] in ONE_IMPLEMENT_NO:
        return rec["id"] in ONE_IMPLEMENT_YES
    steps = [s.lower() for s in rec.get("instructions") or []]
    if not steps or _PAIR.search(steps[0]):
        return False
    return bool(_ONE.search(" ".join(steps)))


#: One side, then the other, though the how-to doesn't say "do all reps, then switch".
ONE_SIDE_FIRST = {
    "bent_press", "isometric_neck_exercise_sides", "kettlebell_turkish_get_up_squat_style",
    "pallof_press_with_rotation", "prone_manual_hamstring", "seated_band_hamstring_curl", "spell_caster",
    "standing_olympic_plate_hand_squeeze", "standing_towel_triceps_extension", "tandem_stance",
    "tricep_dumbbell_kickback",
}
#: The sides take turns rep by rep: "10 reps" is for each arm or leg, but there is no moment
#: to switch, so a set done for time is that long in all.
ALTERNATES = {
    "walking_lunge", "reverse_lunge", "barbell_walking_lunge", "bodyweight_walking_lunge",
    "dumbbell_lunges", "dumbbell_rear_lunge", "elevated_back_lunge", "lunge_pass_through",
    "lunge_sprint", "lunge_and_reach", "barbell_step_ups", "dumbbell_step_ups",
    "step_up_with_knee_raise", "single_leg_butt_kick",
    "alternate_hammer_curl", "alternate_incline_dumbbell_curl", "alternating_cable_shoulder_press",
    "alternating_deltoid_raise", "alternating_floor_press", "alternating_hang_clean",
    "alternating_kettlebell_press", "alternating_kettlebell_row", "alternating_renegade_row",
    "cross_body_hammer_curl", "double_kettlebell_alternating_hang_clean",
    "dumbbell_alternate_bicep_curl", "kettlebell_seesaw_press", "see_saw_press_alternating_side_press",
    "standing_alternating_dumbbell_press",
}
#: Named or tagged like one-sided work, but both arms do it together.
BOTH_TOGETHER = {"seated_close_grip_concentration_barbell_curl"}
_THEN_SWITCH = re.compile(r"\b(do all reps|hold|hold for the time set), then switch\b", re.I)


def unilateral(rec: dict) -> bool:
    """Its reps or seconds are for each side: our own how-to says to do them all, then
    switch, or its name or the lists above say so."""
    if rec["id"] in BOTH_TOGETHER:
        return False
    return bool(rec.get("unilateral") or rec["id"] in ONE_SIDE_FIRST | ALTERNATES
                or UNILATERAL_RE.search(rec["name"].lower())
                or _THEN_SWITCH.search(" ".join(rec.get("instructions") or [])))


#: Bodyweight exercises people also do holding or wearing a weight (a plate, a dumbbell, a
#: belt), and those done with a plate that the source lists as bodyweight: the workout
#: screen offers "Add weight" on them. Easier versions, balance, bands and holds are left out.
CAN_ADD_WEIGHT = {
    # core
    "russian_twist", "plate_twist", "crunches", "weighted_crunches", "decline_crunch",
    "decline_oblique_crunch", "crunch_legs_on_exercise_ball", "exercise_ball_crunch",
    "sit_up", "3_4_sit_up", "otis_up", "weighted_sit_ups_with_bands", "hanging_leg_raise",
    "back_extension", "hyperextensions_back_extensions", "weighted_ball_hyperextension",
    "weighted_ball_side_bend",
    # pull
    "pull_up", "pullups", "chin_up", "v_bar_pullup", "mixed_grip_chin", "weighted_pull_ups",
    "inverted_row", "bodyweight_mid_row",
    # push
    "push_up", "pushups", "push_up_wide", "push_ups_close_triceps_position",
    "push_ups_with_feet_elevated", "decline_push_up", "bench_dips", "weighted_bench_dip",
    "parallel_bar_dip", "dips_chest_version", "dips_triceps_version", "ring_dips",
    "svend_press", "front_plate_raise",
    # legs
    "bodyweight_squat", "weighted_squat", "bodyweight_walking_lunge",
    "bodyweight_bulgarian_split_squat", "single_leg_high_box_squat", "step_up_with_knee_raise",
    "butt_lift_bridge", "single_leg_glute_bridge",
    # arms, neck
    "reverse_plate_curls", "wrist_roller", "lying_face_down_plate_neck_resistance",
    "lying_face_up_plate_neck_resistance", "seated_head_harness_neck_resistance",
}


def can_add_weight(rec: dict) -> bool:
    return rec["id"] in CAN_ADD_WEIGHT


#: The same exercise filed more than once under another name (checked against the how-tos):
#: disliking one is disliking them all, and a programme never holds two of them.
SAME_EXERCISE: tuple[tuple[str, ...], ...] = (
    ("chest_supported_db_row", "dumbbell_incline_row"),
    ("conventional_deadlift", "barbell_deadlift"),
    ("barbell_back_squat", "barbell_squat", "barbell_full_squat"),
    ("push_up", "pushups"),
    ("decline_push_up", "push_ups_with_feet_elevated"),
    ("hammer_grip_incline_db_bench_press", "incline_dumbbell_bench_with_palms_facing_in"),
    ("decline_smith_press", "smith_machine_decline_press"),
    ("leverage_shoulder_press", "machine_shoulder_military_press"),
    ("machine_chest_press", "leverage_chest_press"),
    ("inverted_row_with_straps", "suspended_row"),
    ("cable_shoulder_press", "seated_cable_shoulder_press"),
    ("cable_rope_overhead_triceps_extension", "triceps_overhead_extension_with_rope"),
    ("machine_bicep_curl", "machine_preacher_curls"),
    ("dumbbell_shoulder_press", "seated_dumbbell_press"),
    ("wide_grip_lat_pulldown", "full_range_of_motion_lat_pulldown"),
    ("reverse_lunge", "dumbbell_rear_lunge"),
    ("step_up", "dumbbell_step_ups"),
)


def with_other_names(recs: list[dict]) -> list[dict]:
    """The finished catalog with, on each exercise of a `SAME_EXERCISE` group, the names of
    the others in it."""
    names = {r["id"]: [r["name"], *ALSO_CALLED.get(r["id"], ())] for r in recs}
    same = {i: [n for o in group if o != i for n in names[o]] for group in SAME_EXERCISE for i in group}
    return [{**r, "same_as": same.get(r["id"], [])} for r in recs]


def finish(rec: dict) -> dict:
    """`rec` with its plain name and how-to (curated_how_to.py, then how_to_more.py) and its
    most common mistake (how_to_mistakes.py)."""
    rec = dict(rec)
    steps, cue = HOW_TO.get(rec["id"]) or HOW_TO_MORE.get(rec["id"]) or (None, None)
    if steps and not rec.get("instructions"):
        rec["instructions"], rec["cue"] = steps, cue
    rec.setdefault("cue", None)
    rec["mistake"] = MISTAKES.get(rec["id"])
    rec["grip"] = GRIPS.get(rec["id"])
    rec["seated"] = is_seated(rec)
    rec["unilateral"] = unilateral(rec)
    rec["alternates"] = rec["id"] in ALTERNATES
    rec["one_implement"] = one_implement(rec)
    rec["can_add_weight"] = can_add_weight(rec)
    rec["name"] = RENAMES.get(rec["id"]) or plain_name(rec["name"])
    if rec["id"] in ALSO_CALLED:
        rec["also_called"] = list(ALSO_CALLED[rec["id"]])
    return rec


def _load_curated() -> list[dict]:
    """The hand-tuned seed, carried over verbatim. We re-read the committed file *before*
    it is overwritten; callers pass it in. Returned entries win over generated ones with
    the same id or (case-insensitive) name."""
    return json.loads((HERE / "curated_exercises.json").read_text())


def main() -> None:
    full = json.loads(FULL.read_text())
    curated = _load_curated()

    curated_ids = {e["id"] for e in curated}
    curated_names = {e["name"].lower() for e in curated}

    out: list[dict] = list(curated)
    seen_ids = set(curated_ids)
    kept = dropped = 0
    for raw in full:
        rec = _transform(raw)
        if rec is None:
            dropped += 1
            continue
        if rec["name"].lower() in curated_names or rec["id"] in seen_ids:
            continue  # curated version wins / de-dupe generated collisions
        seen_ids.add(rec["id"])
        out.append(rec)
        kept += 1

    out = with_other_names([finish(with_kit(r)) for r in out])
    OUT.write_text(json.dumps(out, indent=0, ensure_ascii=False))
    print(
        f"Wrote {OUT.name}: {len(out)} exercises "
        f"({len(curated)} curated + {kept} enriched; {dropped} dropped as cardio/stretch)"
    )


def kit_only() -> None:
    curated = _load_curated()
    ids = {r["id"] for r in curated}
    rest = [r for r in json.loads(OUT.read_text()) if r["id"] not in ids]
    out = [with_kit(r) for r in rest]
    out = with_other_names([finish(with_kit(r)) for r in curated] + out)
    OUT.write_text(json.dumps(out, indent=0, ensure_ascii=False))
    print(f"Wrote {OUT.name}: kit on {sum(1 for r in out if r['needs'])} of {len(out)}")


def names_only() -> None:
    """Refresh the names (RENAMES, ALSO_CALLED) on the built catalog, leaving the rest."""
    out = [{**{k: v for k, v in r.items() if k != "also_called"},
            "name": RENAMES.get(r["id"]) or r["name"],
            **({"also_called": list(ALSO_CALLED[r["id"]])} if r["id"] in ALSO_CALLED else {})}
           for r in json.loads(OUT.read_text())]
    OUT.write_text(json.dumps(with_other_names(out), indent=0, ensure_ascii=False))
    print(f"Wrote {OUT.name}: {len(RENAMES)} names of our own, other names on {len(ALSO_CALLED)}")


def one_field_only(field: str, value: Callable[[dict], object]) -> None:
    """Refresh one field of our own on the built catalog, leaving the rest as it is."""
    out = [{**r, field: value(r)} for r in json.loads(OUT.read_text())]
    OUT.write_text(json.dumps(out, indent=0, ensure_ascii=False))
    print(f"Wrote {OUT.name}: {field} on {sum(1 for r in out if r[field])} of {len(out)}")


if __name__ == "__main__":
    import sys

    if "--kit" in sys.argv:
        kit_only()
    elif "--one-implement" in sys.argv:
        one_field_only("one_implement", one_implement)
    elif "--sides" in sys.argv:
        one_field_only("unilateral", unilateral)
        one_field_only("alternates", lambda r: r["id"] in ALTERNATES)
    elif "--can-add-weight" in sys.argv:
        one_field_only("can_add_weight", can_add_weight)
    elif "--names" in sys.argv:
        names_only()
    elif "--same-as" in sys.argv:
        built = {r["id"]: r["same_as"] for r in with_other_names(json.loads(OUT.read_text()))}
        one_field_only("same_as", lambda r: built[r["id"]])
    elif "--grips" in sys.argv:
        one_field_only("grip", lambda r: GRIPS.get(r["id"]))
    else:
        main()
