#!/usr/bin/env python3
"""Enrich the full public-domain free-exercise-db into our catalog schema.

Reads `full_exercises.json` (produced by `fetch_full.py`) and writes
`seed_exercises.json` — the catalog the Planner actually loads — with every entry
enriched with the fields we add on top of free-exercise-db:

  * `movement_pattern` — squat | hinge | horizontal_push | ... (what the Planner selects by)
  * `unilateral`       — one side at a time (doubled across both sides)
  * `garmin_category`  — Garmin's top-level exercise_category enum (for push)

`garmin_exercise_name` is intentionally left null: the Garmin adapter fuzzy-matches the
display name to a real sub-exercise enum on push, and falls back to the category alone
(a valid Garmin step) when no sub-exercise fits. Hand-curated entries in
`CURATED` win verbatim so their tuned mappings / tests stay stable.

Deterministic + offline (needs only the downloaded JSON). Re-run after `fetch_full.py`:

    python3 fetch_full.py && python3 enrich_full.py && python3 fetch_images.py

Each entry also gets a how-to (three short steps and a key cue; hand-written ones in
`curated_how_to.py`), a plain name, and the free-exercise-db picture it shows.

`python3 enrich_full.py --kit` re-applies only the kit fields (`needs`, equipment fixes)
to the committed seed, without the download.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from curated_how_to import HOW_TO, IMAGE_FROM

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
    r"\b(single-?arm|one-?arm|single-?leg|one-?leg|single arm|one arm|single leg|"
    r"one leg|unilateral|bulgarian|split squat|lunge|step-?up|step up|"
    r"pistol|suitcase|concentration)\b"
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


def _unilateral(name: str) -> bool:
    return bool(UNILATERAL_RE.search(name.lower()))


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
        "unilateral": _unilateral(name),
        "garmin_category": _garmin_category(name, pattern),
        "garmin_exercise_name": None,
        "instructions": [],
        **how_to(raw.get("instructions") or []),
        "image_source": (raw.get("images") or [None])[0],
    }


# ---- how-to (first outside tester, 2026-11-29: "I didn't know how to do half of these") ----
# free-exercise-db's instructions run to six long steps; the app shows three short ones and
# one key cue. Setup steps (up to "your starting position") make the first step, the next
# movement the second, the rest the third; "Tip:" sentences and the boilerplate go.
_FILLER = re.compile(
    r"(this (will be|is) your starting position\.?|repeat (for|as needed|to complete|until)[^.]*\.?"
    r"|(and )?repeat (for )?the recommended[^.]*\.?|switch (arms|legs|sides) and repeat[^.]*\.?)",
    re.I,
)
_REPS = re.compile(
    r"(,|\band)?\s*(now\s+)?(repeat|continue)[^.]*?(recommended|prescribed|desired)[^.]*",
    re.I,
)
_REPS_ONLY = re.compile(
    r"(repeat\b|(perform|alternate|continue|complete)\b.*(recommended|prescribed|desired)"
    r"|this (exercise|movement) (is|can be) (best )?(performed|done)|.*\bfor safety\b)", re.I)
_TIP = re.compile(r"\b(tip|note|caution|variations?)\s*:\s*", re.I)
_LEAD = re.compile(r"^(now|then|next|finally|after that|afterwards|once you are ready)[, ]+", re.I)
_CUE = re.compile(r"\b(keep|make sure|avoid|do not|don't|never|maintain)\b", re.I)
_STEP_MAX = 220


def _sentences(text: str) -> list[str]:
    return [t.strip() for t in re.split(r"(?<=[.!?])\s+", text.strip()) if t.strip()]


_REPS_CLAUSE = re.compile(
    r"(after|once) (performing|completing|you have completed|you complete|all of)[^,.]*?"
    r"(recommended|prescribed|desired)[^,.]*,\s*"
    r"|\s*(for|until you (complete|reach)) the (recommended|prescribed|desired) (amount|number)"
    r" of [a-z]+( [a-z]+)?"
    r"|,?\s*rest for the (recommended|prescribed) amount of time( and repeat)?",
    re.I,
)


def _clean(sentence: str) -> str:
    s = _REPS_CLAUSE.sub(lambda m: "" if not m.group(1) else "Then ", sentence)
    s = _LEAD.sub("", _FILLER.sub("", _REPS.sub("", s))).strip(" ,;")
    if re.fullmatch(r"(after|once)[^,]*\.?", s, re.I):
        return ""  # "After a second pause at the contracted position." alone says nothing
    s = re.sub(r"\s+([.,])", r"\1", s)
    if s and not s.endswith((".", "!", "?")):
        s += "."
    return (s[:1].upper() + s[1:]) if s else ""


def _short(sents: list[str], limit: int = _STEP_MAX) -> str:
    out = ""
    for t in sents:
        nxt = f"{out} {t}".strip()
        if out and len(nxt) > limit:
            break
        out = nxt
    if len(out) > 280:
        # One very long sentence: cut at a clause near the limit ("(just a few inches...").
        out = re.sub(r"\s*\([^)]*\)", "", out)
        if len(out) > 280:
            cut = max(out.rfind(", ", 0, limit), out.rfind(" and ", 0, limit))
            out = out[:cut].rstrip(" ,") + "." if cut > 80 else out
    return out


def how_to(raw_steps: list[str]) -> dict:
    """{instructions: up to 3 short steps, cue: one key cue or None} from free-exercise-db's."""
    tips: list[str] = []
    groups: list[list[str]] = []
    start = None
    for i, step in enumerate(raw_steps):
        main, *rest = _TIP.split(step, maxsplit=1)
        if rest:
            tips += _sentences(rest[-1])
        if start is None and re.search(r"(starting|start) position", step, re.I):
            start = i
        sents = [c for c in (_clean(t) for t in _sentences(main)
                             if not _REPS_ONLY.match(t)) if len(c) > 3]
        if sents:
            groups.append(sents)
    if not groups:
        return {"instructions": [], "cue": None}
    split = min(start + 1, len(groups) - 1) if start is not None else 1
    split = max(split, 1)
    setup = [g[0] for g in groups[:split]]
    moves = groups[split:]
    steps = [_short(setup)]
    if moves:
        steps.append(_short(moves[0]))
    if len(moves) > 1:
        steps.append(_short([g[0] for g in moves[1:]]))
    steps = [s for s in steps if s]
    pool = tips + [t for g in groups for t in g if not any(t in s for s in steps)]
    cue = next((_clean(t) for t in pool if _CUE.search(t) and len(t) <= 140), None)
    return {"instructions": steps[:3], "cue": cue}


#: Names from free-exercise-db that read oddly in a workout (first outside tester,
#: 2026-11-29: "Hyperextensions With No Hyperextension Bench"). Ids stay as they were.
RENAMES: dict[str, str] = {
    "hyperextensions_with_no_hyperextension_bench": "Partner-Held Back Extension",
    "hyperextensions_back_extensions": "Back Extension on a Bench",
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


def finish(rec: dict, full_by_id: dict[str, dict]) -> dict:
    """`rec` with its plain name, how-to and picture source (curated ones from
    curated_how_to.py)."""
    rec = dict(rec)
    steps, cue = HOW_TO.get(rec["id"], (None, None))
    if steps and not rec.get("instructions"):
        rec["instructions"], rec["cue"] = steps, cue
    rec.setdefault("cue", None)
    src = full_by_id.get(IMAGE_FROM.get(rec["id"], ""))
    if src is not None and src.get("images"):
        rec["image_source"] = src["images"][0]
    rec.setdefault("image_source", None)
    rec["seated"] = is_seated(rec)
    rec["name"] = RENAMES.get(rec["id"]) or plain_name(rec["name"])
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

    full_by_id = {r["id"]: r for r in full}
    out = [finish(with_kit(r), full_by_id) for r in out]
    OUT.write_text(json.dumps(out, indent=0, ensure_ascii=False))
    print(
        f"Wrote {OUT.name}: {len(out)} exercises "
        f"({len(curated)} curated + {kept} enriched; {dropped} dropped as cardio/stretch)"
    )


def kit_only() -> None:
    seed = json.loads(OUT.read_text())
    out = [with_kit(r) for r in seed]
    OUT.write_text(json.dumps(out, indent=0, ensure_ascii=False))
    print(f"Wrote {OUT.name}: kit on {sum(1 for r in out if r['needs'])} of {len(out)}")


if __name__ == "__main__":
    import sys

    kit_only() if "--kit" in sys.argv else main()
