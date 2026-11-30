"""Capability ladders: what the athlete can do, per movement family (DESIGN.md §5
capability model).

The catalog's one `level` word ("beginner" / "intermediate" / "expert") and the athlete's one
`experience_level` word were the only gate between an athlete and a one-arm chin-up. They
are both blunt: an intermediate barbell lifter who still uses a band for pull-ups is not
ready for a muscle-up, and a beginner who can do ten strict pull-ups is. So the catalog's
skill exercises are placed on hand-curated **ladders**: about fifteen movement families,
each an ordered list of rungs from the easiest variant to the hardest (vertical pull:
scapular pull-up → band-assisted → chin-up → pull-up → weighted → archer / muscle-up →
one-arm chin-up).

Per family the profile holds the athlete's **current rung**: the highest rung they did in
the last 12 weeks (measured from logged and Garmin sets), what they declared in so many
words ("I can do 10 pull-ups", "I can't do a pull-up yet"), or, with neither, an entry rung
from their experience level (unknown: the coach asks once). The rule every pick follows:

- at or below the current rung: fine;
- one rung up: a deliberate **stretch**, flagged and explained. How often follows the
  coaching style's push (low: only when the athlete asks; the planner adds one stretch per
  block at moderate, two at high, and only in a family where they own their rung);
- two rungs up: only when the athlete asks for that exercise;
- three or more: never; the coach offers the next rung instead.

Exercises on no ladder keep the old gate (catalog expert-level skills only for advanced
lifters). Pure: no I/O, no LLM; the catalog is the static seed.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

from app import rulebook
from app.i18n import N_
from app.models import Exercise

#: Highest rung that counts as "current" comes from this window (DESIGN.md §5).
RECENT_WEEKS = 12
#: Older history still says something (a rung below what they did), for up to a year.
HISTORY_WEEKS = 52
#: Sessions on a rung before it counts as theirs rather than a one-off try.
MIN_SESSIONS = 2
#: Best reps on the current rung (bodyweight families) that make a stretch sensible.
READY_REPS = 8
READY_SESSIONS = 3
#: Planner stretches per block by coaching push (rule book: selection.stretch.v1).
STRETCHES_BY_PUSH: dict[str, int] = dict(rulebook.get().rule("selection.stretch.v1")["budget"])

#: Trait keys: what the data shows, and what the athlete said in so many words.
MEASURED_KEY = "capability_rungs"
DECLARED_KEY = "declared_capabilities"


@dataclass(frozen=True)
class Family:
    key: str
    label: str
    #: Rung names, easiest first, and the catalog exercise ids on each rung.
    rung_names: tuple[str, ...]
    rungs: tuple[tuple[str, ...], ...]
    #: Entry rung for an athlete with no history and no word on it, by experience
    #: (beginner, intermediate, advanced). `returning` sits one below intermediate.
    entry: tuple[int, int, int]
    #: True when the family is bodyweight skill work measured in reps (a stretch needs
    #: them to own the current rung); False for loaded lifts measured by e1RM.
    reps_based: bool = True
    #: Extra words an athlete uses for a rung ("pullup", "pistol"), rung index -> words.
    aliases: Mapping[int, tuple[str, ...]] | None = None
    #: Rungs added below the first ladder (2026-11-28: a wall push-up below the incline
    #: push-up, a sit-to-stand below the bodyweight squat). A stored rung counted on the
    #: shorter ladder (its `of` is that many short) moves up by this many (`upgrade`).
    added_below: int = 0

    @property
    def top(self) -> int:
        return len(self.rungs) - 1


FAMILIES: tuple[Family, ...] = (
    Family(
        "vertical_pull", "vertical pull",
        (N_("scapular pull-up"), N_("band-assisted pull-up"), N_("chin-up"), N_("pull-up"),
         N_("weighted pull-up or rope climb"), N_("archer pull-up or muscle-up"), N_("one-arm chin-up")),
        (
            ("scapular_pull_up",),
            ("band_assisted_pull_up",),
            ("chin_up",),
            ("pull_up", "pullups", "v_bar_pullup", "wide_grip_rear_pull_up",
             "gironda_sternum_chins", "rocky_pull_ups_pulldowns", "mixed_grip_chin"),
            ("weighted_pull_ups", "rope_climb"),
            ("side_to_side_chins", "muscle_up", "kipping_muscle_up"),
            ("one_arm_chin_up",),
        ),
        entry=(1, 3, 4),
        aliases={1: ("assisted pull up", "banded pull up", "negative pull up"),
                 2: ("chin up", "chinup", "chin"), 3: ("pull up", "pullup"),
                 4: ("weighted pull up", "weighted chin up"),
                 5: ("muscle up", "archer pull up", "archer"),
                 6: ("one arm chin up", "one arm pull up", "one-arm chin")},
    ),
    Family(
        "bodyweight_row", "bodyweight row",
        (N_("door-frame or band row"), N_("ring or strap row"), N_("inverted row"), N_("feet-elevated row")),
        (
            ("doorway_row", "band_row"),
            ("inverted_row_with_straps", "suspended_row"),
            ("inverted_row",),
            ("bodyweight_mid_row",),
        ),
        entry=(2, 2, 3),
        aliases={0: ("door frame row", "doorway row", "band row"),
                 2: ("inverted row", "australian pull up", "bodyweight row")},
        added_below=1,
    ),
    Family(
        "push_up", "push-up",
        (N_("wall push-up"), N_("incline or kneeling push-up"), N_("push-up"), N_("feet-elevated or close-grip push-up"),
         N_("plyometric push-up"), N_("one-arm push-up")),
        (
            ("wall_push_up",),
            ("incline_push_up", "kneeling_push_up", "incline_push_up_medium", "incline_push_up_wide",
             "incline_push_up_close_grip", "incline_push_up_reverse_grip"),
            ("push_up", "pushups", "push_up_wide", "pushups_close_and_wide_hand_positions"),
            ("decline_push_up", "push_ups_with_feet_elevated", "suspended_push_up",
             "close_grip_push_up_off_of_a_dumbbell", "push_ups_close_triceps_position",
             "push_ups_with_feet_on_an_exercise_ball", "isometric_wipers"),
            ("plyo_push_up", "clock_push_up", "drop_push", "incline_push_up_depth_jump"),
            ("single_arm_push_up", "plyo_kettlebell_pushups"),
        ),
        # A beginner with nothing measured starts against a bench: many people new to
        # training can't do 10 floor push-ups (a tester's 2026-11-27 report).
        entry=(1, 3, 4),
        aliases={0: ("wall push up",), 1: ("incline push up", "knee push up", "kneeling push up"),
                 2: ("push up", "pushup", "press up"),
                 3: ("decline push up", "diamond push up"),
                 4: ("clap push up", "plyo push up"),
                 5: ("one arm push up", "single arm push up")},
        added_below=1,
    ),
    Family(
        "dip", "dip",
        (N_("bench dip"), N_("weighted bench dip"), N_("parallel-bar dip"), N_("ring dip")),
        (
            ("bench_dips",),
            ("weighted_bench_dip",),
            ("parallel_bar_dip", "dips_triceps_version", "dips_chest_version"),
            ("ring_dips",),
        ),
        entry=(0, 2, 3),  # bench dips first; weighted ones are not a start
        aliases={0: ("bench dip",), 2: ("dip", "parallel bar dip"), 3: ("ring dip",)},
    ),
    Family(
        "overhead_press", "overhead press",
        (N_("dumbbell or machine press"), N_("barbell overhead press"), N_("push press"), N_("jerk")),
        (
            ("dumbbell_shoulder_press", "machine_shoulder_military_press",
             "leverage_shoulder_press", "cable_shoulder_press", "arnold_dumbbell_press",
             "seated_dumbbell_press"),
            ("overhead_press", "barbell_shoulder_press", "kettlebell_seated_press",
             "alternating_kettlebell_press"),
            ("push_press", "push_press_behind_the_neck", "double_kettlebell_push_press",
             "one_arm_kettlebell_push_press"),
            ("split_jerk", "power_jerk", "jerk_balance", "double_kettlebell_jerk",
             "one_arm_kettlebell_jerk", "two_arm_kettlebell_jerk"),
        ),
        entry=(1, 2, 3), reps_based=False,
        aliases={1: ("overhead press", "military press"), 2: ("push press",),
                 3: ("jerk", "split jerk")},
    ),
    Family(
        "bench_press", "bench press",
        (N_("dumbbell or machine press"), N_("barbell bench press"), N_("specialty bench press")),
        (
            ("dumbbell_bench_press", "machine_chest_press", "leverage_chest_press",
             "cable_chest_press", "incline_dumbbell_press"),
            ("barbell_bench_press", "barbell_bench_press_medium_grip",
             "close_grip_barbell_bench_press", "barbell_incline_bench_press_medium_grip"),
            ("bench_press_powerlifting", "board_press", "bench_press_with_chains",
             "floor_press_with_chains", "barbell_guillotine_bench_press"),
        ),
        entry=(1, 1, 2), reps_based=False,
    ),
    Family(
        "squat", "squat",
        (N_("sit-to-stand or supported squat"), N_("bodyweight squat"), N_("goblet or dumbbell squat"), N_("barbell back squat"),
         N_("front squat or specialty squat"), N_("overhead squat")),
        (
            ("sit_to_stand", "supported_squat"),
            ("bodyweight_squat",),
            ("goblet_squat", "dumbbell_squat", "plie_dumbbell_squat",
             "front_squats_with_two_kettlebells"),
            ("barbell_back_squat", "barbell_squat", "barbell_full_squat", "box_squat",
             "wide_stance_barbell_squat", "narrow_stance_squats", "barbell_hack_squat"),
            ("front_barbell_squat", "front_squat_clean_grip", "zercher_squats",
             "barbell_squat_to_a_bench", "front_barbell_squat_to_a_bench",
             "box_squat_with_bands", "box_squat_with_chains", "speed_squats",
             "reverse_band_power_squat"),
            ("overhead_squat", "one_arm_overhead_kettlebell_squats"),
        ),
        entry=(3, 3, 4), reps_based=False,
        aliases={0: ("sit to stand", "chair stand"), 3: ("back squat", "barbell squat"),
                 4: ("front squat",), 5: ("overhead squat",)},
        added_below=1,
    ),
    Family(
        "single_leg", "single-leg squat",
        (N_("split squat or lunge"), N_("Bulgarian split squat or step-up"), N_("assisted single-leg squat"),
         N_("pistol squat")),
        (
            ("low_step_up", "split_squat_with_dumbbells", "reverse_lunge", "walking_lunge",
             "bodyweight_walking_lunge", "dumbbell_lunges", "step_up",
             "smith_single_leg_split_squat"),
            ("bulgarian_split_squat", "bodyweight_bulgarian_split_squat", "dumbbell_step_ups",
             "barbell_lunge", "dumbbell_rear_lunge", "single_leg_high_box_squat", "suspended_split_squat", "barbell_step_ups",
             "elevated_back_lunge"),
            ("smith_machine_pistol_squat", "one_leg_barbell_squat"),
            ("kettlebell_pistol_squat",),
        ),
        entry=(0, 1, 2),
        aliases={0: ("lunge", "split squat"), 1: ("bulgarian split squat", "step up"),
                 3: ("pistol", "pistol squat")},
    ),
    Family(
        "hinge", "hinge",
        (N_("glute bridge or back extension"), N_("hip thrust or dumbbell Romanian deadlift"),
         N_("Romanian deadlift or deadlift"), N_("deficit or banded deadlift")),
        (
            ("butt_lift_bridge", "single_leg_glute_bridge", "physioball_hip_bridge",
             "back_extension", "hyperextensions_back_extensions"),
            ("stiff_legged_dumbbell_deadlift", "hip_thrust", "barbell_glute_bridge",
             "trap_bar_deadlift", "kettlebell_one_legged_deadlift"),
            ("romanian_deadlift", "barbell_deadlift", "sumo_deadlift",
             "stiff_legged_barbell_deadlift", "rack_pulls", "good_morning"),
            ("deficit_deadlift", "deadlift_with_bands", "deadlift_with_chains",
             "reverse_band_deadlift", "reverse_band_sumo_deadlift", "one_arm_side_deadlift"),
        ),
        entry=(2, 2, 3), reps_based=False,
        aliases={1: ("hip thrust", "dumbbell romanian deadlift", "dumbbell rdl"),
                 2: ("romanian deadlift", "rdl", "deadlift")},
    ),
    Family(
        "olympic", "Olympic lift",
        (N_("kettlebell swing"), N_("pull or kettlebell clean"), N_("hang or power clean"),
         N_("full clean or power snatch"), N_("clean and jerk or full snatch")),
        (
            ("kettlebell_swing", "one_arm_kettlebell_swings", "vertical_swing",
             "kettlebell_dead_clean"),
            ("clean_pull", "snatch_pull", "clean_deadlift", "dumbbell_clean",
             "kettlebell_hang_clean", "one_arm_kettlebell_clean", "two_arm_kettlebell_clean"),
            ("hang_clean", "hang_clean_below_the_knees", "power_clean", "power_clean_from_blocks",
             "clean_from_blocks", "clean_and_press", "one_arm_kettlebell_snatch",
             "muscle_snatch"),
            ("clean", "split_clean", "power_snatch", "power_snatch_from_blocks", "hang_snatch",
             "hang_snatch_below_knees", "snatch_from_blocks", "snatch_balance",
             "heaving_snatch_balance", "double_kettlebell_snatch"),
            ("clean_and_jerk", "snatch", "split_snatch", "squat_jerk"),
        ),
        entry=(0, 1, 3), reps_based=False,
        aliases={0: ("kettlebell swing", "swing"), 2: ("power clean", "hang clean"),
                 3: ("power snatch",), 4: ("snatch", "clean and jerk")},
    ),
    Family(
        "hamstring_curl", "bodyweight hamstring curl",
        (N_("hamstring slide"), N_("glute-ham raise (machine)"), N_("Nordic curl")),
        (
            ("platform_hamstring_slides",),
            ("glute_ham_raise",),
            ("natural_glute_ham_raise",),
        ),
        entry=(0, 1, 1),
        aliases={2: ("nordic", "nordic curl", "nordic hamstring curl")},
    ),
    Family(
        "anti_extension", "anti-extension core",
        (N_("plank or dead bug"), N_("hollow hold or kneeling rollout"), N_("rollout from a bench"),
         N_("standing rollout")),
        (
            ("plank", "dead_bug", "bird_dog"),
            ("hollow_body_hold", "ab_roller", "barbell_ab_rollout_on_knees", "suspended_fallout"),
            ("barbell_rollout_from_bench",),
            ("barbell_ab_rollout",),
        ),
        entry=(0, 1, 2),
        aliases={0: ("plank",), 1: ("hollow hold", "hollow body", "ab wheel"),
                 3: ("standing rollout", "standing ab wheel")},
    ),
    Family(
        "leg_raise", "leg raise",
        (N_("lying leg raise"), N_("V-up or jackknife"), N_("hanging leg raise"), N_("toes-to-bar or hanging pike")),
        (
            ("lying_leg_raise", "flat_bench_lying_leg_raise", "reverse_crunch", "seated_leg_tucks"),
            ("v_up", "jackknife_sit_up"),
            ("hanging_leg_raise",),
            ("hanging_pike",),
        ),
        entry=(0, 1, 2),
        aliases={2: ("hanging leg raise",), 3: ("toes to bar", "hanging pike")},
    ),
    Family(
        "carry", "loaded carry",
        (N_("dumbbell farmer's carry"), N_("farmer's walk handles"), N_("yoke or rickshaw")),
        (
            ("farmers_carry",),
            ("farmer_s_walk",),
            ("yoke_walk", "rickshaw_carry"),
        ),
        entry=(0, 1, 1), reps_based=False,
    ),
    Family(
        "balance", "balance",
        (N_("tandem stance or heel-to-toe walk"), N_("single-leg balance"),
         N_("single-leg balance with reach")),
        (
            ("tandem_stance", "heel_to_toe_walk"),
            ("single_leg_balance",),
            ("single_leg_balance_reach",),
        ),
        entry=(1, 1, 2), reps_based=False,
        aliases={0: ("tandem stance", "heel to toe"), 1: ("stand on one leg", "single leg balance")},
    ),
)

_BY_KEY = {f.key: f for f in FAMILIES}

#: What the athlete sees for each family on the Level screen: everyday words, never the
#: movement-science name ("vertical pull", "hinge", "anti-extension core").
TITLES: dict[str, str] = {
    "vertical_pull": N_("Pull-ups"),
    "bodyweight_row": N_("Rows with your body weight"),
    "push_up": N_("Push-ups"),
    "dip": N_("Dips"),
    "overhead_press": N_("Pressing overhead"),
    "bench_press": N_("Bench press"),
    "squat": N_("Squats"),
    "single_leg": N_("Lunges and one-leg squats"),
    "hinge": N_("Deadlifts and hip lifts"),
    "olympic": N_("Swings, cleans and snatches"),
    "hamstring_curl": N_("Hamstring curls on the floor"),
    "anti_extension": N_("Planks and rollouts"),
    "leg_raise": N_("Leg raises"),
    "carry": N_("Carrying heavy weights"),
    "balance": N_("Balance"),
}


def title(key: str) -> str:
    """The family's everyday name (TITLES), else its label."""
    fam = _BY_KEY.get(key)
    return TITLES.get(key) or (fam.label if fam else key)


def family(key: str) -> Family | None:
    return _BY_KEY.get(key)


def upgrade(fam_key: str, info: Mapping[str, Any]) -> dict[str, Any]:
    """A stored rung (measured or declared trait entry) on today's ladder: an entry saved
    before rungs were added below (`of` that many short) moves up by `added_below`."""
    out = dict(info)
    fam = _BY_KEY.get(fam_key)
    rung, of = _int(out.get("rung")), _int(out.get("of"))
    if fam is None or rung is None or not fam.added_below:
        return out
    if of is not None and of == len(fam.rungs) - fam.added_below:
        rung = min(fam.top, rung + fam.added_below)
        out.update(rung=rung, of=len(fam.rungs), rung_name=fam.rung_names[rung])
    return out


@dataclass(frozen=True)
class Placement:
    family: Family
    rung: int

    @property
    def rung_name(self) -> str:
        return self.family.rung_names[self.rung]


@lru_cache(maxsize=1)
def _placements() -> dict[str, Placement]:
    out: dict[str, Placement] = {}
    for fam in FAMILIES:
        for i, ids in enumerate(fam.rungs):
            for ex_id in ids:
                out[ex_id] = Placement(fam, i)
    return out


def place(ex: Exercise | str | None) -> Placement | None:
    """Where an exercise sits on the ladders, or None (not a laddered skill)."""
    if ex is None:
        return None
    return _placements().get(ex if isinstance(ex, str) else ex.id)


# --------------------------------------------------------------------- levels
@dataclass(frozen=True)
class Level:
    """The athlete's current rung in one family."""

    rung: int
    #: measured (their sets), declared (their words), default (experience; unknown).
    source: str = "default"
    #: They own this rung (enough recent reps and sessions) — a stretch makes sense.
    ready: bool = False

    @property
    def known(self) -> bool:
        return self.source != "default"


def _entry_index(experience: str | None) -> tuple[int, int]:
    """(index into Family.entry, adjustment): returning lifters sit one below intermediate."""
    exp = (str(getattr(experience, "value", experience) or "")).strip().lower()
    if exp == "advanced":
        return 2, 0
    if exp == "intermediate":
        return 1, 0
    if exp == "returning":
        return 1, -1
    return 0, 0


#: New to lifting (said so at onboarding): the main loaded lifts start on their dumbbell or
#: machine version, and the barbell comes once that version has been practised
#: (selection.simple_versions_first.v1): family key -> entry rung.
_SIMPLE = rulebook.get().rule("selection.simple_versions_first.v1")
SIMPLE_ENTRY: dict[str, int] = {k: int(v) for k, v in dict(_SIMPLE["beginner_entry"]).items()}
SIMPLE_READY_SESSIONS = int(_SIMPLE["ready_sessions"])


def default_rung(fam: Family, experience: str | None) -> int:
    return _start_rung(fam, experience, 0)


def _start_rung(fam: Family, experience: str | None, below: int) -> int:
    """The entry rung for this experience, `below` steps lower; for someone new to lifting
    a main loaded lift starts no higher than its dumbbell or machine version (the two
    don't stack: a beginner starting low on squats still gets the goblet squat)."""
    idx, adj = _entry_index(experience)
    rung = fam.entry[idx] + adj - below
    if fam.key in SIMPLE_ENTRY and \
            (str(getattr(experience, "value", experience) or "")).strip().lower() == "beginner":
        rung = min(rung, SIMPLE_ENTRY[fam.key])
    return max(0, min(fam.top, rung))


def levels_for(
    capabilities: Mapping[str, Mapping[str, Any]] | None,
    experience: str | None,
    *,
    below: int = 0,
) -> dict[str, Level]:
    """Every family's current level: measured or declared (as in PlanningInputs
    `capabilities`), else the experience entry rung, `below` steps lower for a beginner
    starting from a low base (selection.start_below_entry.v1)."""
    capabilities = capabilities or {}
    out: dict[str, Level] = {}
    for fam in FAMILIES:
        got = capabilities.get(fam.key)
        rung = _int(got.get("rung")) if isinstance(got, Mapping) else None
        if rung is not None:
            source = str(got.get("source") or "measured")  # type: ignore[union-attr]
            rung = max(0, min(fam.top, rung))
            if source == "measured" and not fam.reps_based:
                # Loaded lifts: choosing dumbbells over a barbell is a preference, not a
                # limit, so what they do only ever raises the entry rung. Bodyweight skills
                # are different: a band on their pull-ups says what they can do.
                rung = max(rung, default_rung(fam, experience))
            out[fam.key] = Level(rung=rung, source=source,
                                 ready=bool(got.get("ready")))  # type: ignore[union-attr]
        else:
            out[fam.key] = Level(rung=_start_rung(fam, experience, below))
    return out


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


@dataclass(frozen=True)
class Verdict:
    """How an exercise sits against the athlete's level in its family."""

    placement: Placement | None
    level: Level | None = None

    @property
    def placed(self) -> bool:
        return self.placement is not None

    @property
    def gap(self) -> int:
        """Rungs above the athlete's current one (0 or less = within)."""
        if self.placement is None or self.level is None:
            return 0
        return self.placement.rung - self.level.rung

    @property
    def current_name(self) -> str:
        if self.placement is None or self.level is None:
            return ""
        return self.placement.family.rung_names[self.level.rung]

    @property
    def next_name(self) -> str:
        if self.placement is None or self.level is None:
            return ""
        fam = self.placement.family
        return fam.rung_names[min(fam.top, self.level.rung + 1)]

    def describe(self) -> str:
        """'one rung above their chin-up (measured)' for prompts and notes."""
        if self.placement is None or self.level is None:
            return ""
        n = self.gap
        how = {"measured": "from their training", "declared": "what they told you",
               "default": "assumed from their experience; not known yet"}.get(
                   self.level.source, self.level.source)
        word = {1: "one rung", 2: "two rungs"}.get(n, f"{n} rungs")
        return f"{word} above their {self.current_name} ({self.placement.family.label}; {how})"


def judge(ex: Exercise, levels: Mapping[str, Level]) -> Verdict:
    p = place(ex)
    if p is None:
        return Verdict(None)
    return Verdict(p, levels.get(p.family.key) or Level(rung=p.family.entry[0]))


def harder_than(candidate: Exercise, current: Exercise) -> bool:
    """A substitute must not be a harder rung of the same family than what it replaces."""
    a, b = place(candidate), place(current)
    return bool(a and b and a.family.key == b.family.key and a.rung > b.rung)


def stretch_budget(push: str | None) -> int:
    return STRETCHES_BY_PUSH.get(str(push or "moderate").lower(), 1)


def band(levels: Mapping[str, Level]) -> str | None:
    """An experience band from what the athlete can do (only known levels count): two or
    more families at or above the advanced entry rung reads advanced; two at or above the
    intermediate one reads intermediate. None with too little to go on."""
    known = [(family(k), lv) for k, lv in levels.items() if lv.known and family(k) is not None]
    if len(known) < 2:
        return None
    adv = sum(1 for f, lv in known if f is not None and lv.rung >= f.entry[2])
    mid = sum(1 for f, lv in known if f is not None and lv.rung >= f.entry[1])
    if adv >= 2:
        return "advanced"
    if mid >= 2:
        return "intermediate"
    return "beginner"


# ----------------------------------------------------------------- measuring
@dataclass(frozen=True)
class PerformedSet:
    """What measuring needs from one performed set."""

    exercise_name: str
    day: date
    reps: int | None = None
    weight_kg: float | None = None


def _resolver():
    """Name -> placement for logged / Garmin exercise names, memoized per call site."""
    from app.coach import ad_hoc
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    cache: dict[str, Placement | None] = {}
    names: dict[str, str] = {}

    def resolve(name: str) -> tuple[Placement | None, str]:
        key = name.strip().lower()
        if key not in cache:
            ex = catalog.get(key.replace(" ", "_").replace("-", "_"))
            ex = ex or ad_hoc.resolve_exercise(catalog, name)
            cache[key] = place(ex) if ex is not None else None
            names[key] = ex.name if ex is not None else name
        return cache[key], names[key]

    return resolve


def _e1rm(reps: int | None, weight: float | None) -> float | None:
    if not reps or not weight or reps <= 0 or weight <= 0 or reps > 12:
        return None
    return weight * (1 + reps / 30)


def measure(sets: Iterable[PerformedSet], as_of: date) -> dict[str, dict[str, Any]]:
    """Per family, from performed sets: the current rung (highest rung done in ≥ 2 sessions
    over the last 12 weeks; else the highest of the past year, one rung down), the exercise,
    best reps or e1RM on it, sessions, the 12-month trend and whether they own the rung."""
    resolve = _resolver()
    recent_from = as_of - timedelta(weeks=RECENT_WEEKS)
    year_from = as_of - timedelta(weeks=HISTORY_WEEKS)
    # family -> rung -> list of (day, reps, weight, name)
    seen: dict[str, dict[int, list[tuple[date, int | None, float | None, str]]]] = defaultdict(
        lambda: defaultdict(list))
    for s in sets:
        if not s.exercise_name or s.day < year_from or s.day > as_of:
            continue
        p, name = resolve(s.exercise_name)
        if p is None:
            continue
        seen[p.family.key][p.rung].append((s.day, s.reps, s.weight_kg, name))

    out: dict[str, dict[str, Any]] = {}
    for fam_key, by_rung in seen.items():
        fam = _BY_KEY[fam_key]

        def sessions(rung: int, since: date, by_rung=by_rung) -> set[date]:
            return {d for d, *_ in by_rung.get(rung, []) if d >= since}

        recent = [r for r in by_rung if len(sessions(r, recent_from)) >= MIN_SESSIONS]
        older = [r for r in by_rung if len(sessions(r, year_from)) >= MIN_SESSIONS]
        if recent:
            rung, is_recent = max(recent), True
        elif older:
            rung, is_recent = max(older), False
        else:
            continue
        # By day only: a set can lack reps (timed, watch rows), and None < int raises.
        rows = sorted(by_rung[rung], key=lambda r: r[0])
        window = [r for r in rows if r[0] >= (recent_from if is_recent else year_from)]
        reps = [r[1] for r in window if r[1]]
        e1rms = [e for r in window if (e := _e1rm(r[1], r[2])) is not None]
        exercise = max((r[3] for r in window), key=[r[3] for r in window].count)
        days = sessions(rung, recent_from if is_recent else year_from)
        best_reps = max(reps) if reps else None
        level = rung if is_recent else max(0, rung - 1)
        out[fam_key] = {
            "rung": level,
            "rung_name": fam.rung_names[level],
            "of": len(fam.rungs),
            "exercise": exercise,
            "best_reps": best_reps,
            "best_e1rm_kg": round(max(e1rms), 1) if e1rms else None,
            "sessions": len(days),
            "last": max(days).isoformat(),
            "recent": is_recent,
            "trend": _trend(by_rung, rung, as_of),
            "ready": bool(
                is_recent and fam.reps_based and best_reps is not None
                and best_reps >= READY_REPS and len(days) >= READY_SESSIONS
            ) or bool(
                # The dumbbell or machine version of a main lift, practised: the barbell
                # one can come as the next plan's stretch (selection.simple_versions_first).
                is_recent and not fam.reps_based and fam.key in SIMPLE_ENTRY
                and level <= SIMPLE_ENTRY[fam.key] and len(days) >= SIMPLE_READY_SESSIONS
            ),
            "source": "measured",
        }
    return out


def _trend(by_rung: Mapping[int, list[tuple[date, int | None, float | None, str]]],
           rung: int, as_of: date) -> str:
    """12-month direction: the highest rung of the last 12 weeks against the highest one
    before them, else best reps / e1RM on the current rung, last 6 weeks vs before."""
    recent_from = as_of - timedelta(weeks=RECENT_WEEKS)
    early = [r for r, rows in by_rung.items() if any(d < recent_from for d, *_ in rows)]
    late = [r for r, rows in by_rung.items()
            if any(d >= as_of - timedelta(weeks=RECENT_WEEKS) for d, *_ in rows)]
    if early and late:
        if max(late) > max(early):
            return "up"
        if max(late) < max(early):
            return "down"
    rows = by_rung.get(rung, [])
    split = as_of - timedelta(weeks=RECENT_WEEKS // 2)

    def best(sel) -> float | None:
        vals = [(_e1rm(r, w) or float(r or 0)) for d, r, w, _ in rows if sel(d)]
        vals = [v for v in vals if v]
        return max(vals) if vals else None

    before, after = best(lambda d: d < split), best(lambda d: d >= split)
    if before is None or after is None:
        return "new" if not early else "flat"
    if after > before * 1.05:
        return "up"
    if after < before * 0.95:
        return "down"
    return "flat"


# ------------------------------------------------------------ what they say
_NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "single": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15,
    "twenty": 20,
}
_CAN = re.compile(
    r"\bi\s+(?:(?:can|could)\s*(?:not|n't|'t)?|cannot|can't|can’t|am able to|'m able to)"
    r"\s+(?:only\s+|even\s+|now\s+|already\s+|still\s+|easily\s+)*"
    r"(?:do|manage|get|hold|bang out|rep out|perform)?\s*(?P<rest>[^.!?;\n]{1,60})",
    re.IGNORECASE,
)
_NEG = re.compile(r"(can\s*not|cannot|can't|can’t|couldn't|could not|n't)", re.IGNORECASE)


def _norm_words(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower().replace("’", "'"))
    out = []
    for w in words:
        if w.endswith("s") and len(w) >= 3 and not w.endswith(("ss", "us", "is")):
            w = w[:-1]
        out.append(w)
    return " " + " ".join(out) + " "


@lru_cache(maxsize=1)
def _alias_table() -> list[tuple[str, Family, int]]:
    """(normalized phrase, family, rung), longest first: rung names, aliases and the
    catalog names of every laddered exercise."""
    from app.data.exercise_db import get_catalog

    catalog = get_catalog()
    rows: list[tuple[str, Family, int]] = []
    for fam in FAMILIES:
        for i, ids in enumerate(fam.rungs):
            phrases = [fam.rung_names[i], *((fam.aliases or {}).get(i, ()))]
            phrases += [ex.name for ex_id in ids if (ex := catalog.get(ex_id)) is not None]
            for ph in phrases:
                if " or " in ph:
                    continue  # "archer pull-up or muscle-up" names two rungs' worth
                rows.append((_norm_words(ph).strip(), fam, i))
    rows.sort(key=lambda r: -len(r[0]))
    return rows


def stated_capabilities(message: str) -> dict[str, dict[str, Any]]:
    """What the athlete says they can or can't do, in so many words: "I can do 10
    pull-ups" -> vertical_pull at the pull-up rung, 10 reps; "I can't do a pull-up yet"
    -> one rung below it. Only first-person "I can / can't" statements count."""
    out: dict[str, dict[str, Any]] = {}
    found: list[tuple[Family, int, bool, int | None, str]] = []
    # One statement per clause: "I can do 10 pull-ups and I can't do a muscle-up".
    clauses = re.split(r"[.,;!?\n]|\b(?:and|but|or|though|while)\s+(?=i\b)", message or "",
                       flags=re.IGNORECASE)
    for clause_text in clauses:
        m = _CAN.search(clause_text or "")
        if m is None:
            continue
        head = clause_text[m.start(): m.start("rest")]
        clause = m.group("rest")
        rest = _norm_words(clause)
        negative = bool(_NEG.search(head))
        num = re.match(r"\s*(\d{1,3}|[a-z]+)\b", rest)
        reps = None
        if num:
            tok = num.group(1)
            reps = int(tok) if tok.isdigit() else _NUMBER_WORDS.get(tok)
        # The first exercise named in the clause (the longest phrase at that spot).
        hits = [(rest.find(f" {ph} "), -len(ph), ph, fam, rung)
                for ph, fam, rung in _alias_table() if f" {ph} " in rest]
        if not hits:
            continue
        _, _, phrase, fam, rung = min(hits, key=lambda h: (h[0], h[1]))
        found.append((fam, rung, negative, reps, phrase))

    # Per family: the hardest thing they say they can do; with only "can't"s, one rung
    # below the easiest thing they can't do.
    for fam in FAMILIES:
        mine = [f for f in found if f[0].key == fam.key]
        can = [f for f in mine if not f[2]]
        if can:
            _, rung, _, reps, phrase = max(can, key=lambda f: f[1])
            level = rung
        elif mine:
            _, rung, _, _, phrase = min(mine, key=lambda f: f[1])
            level, reps = max(0, rung - 1), 0
        else:
            continue
        out[fam.key] = {
            "rung": level, "rung_name": fam.rung_names[level], "of": len(fam.rungs),
            "exercise": phrase, "reps": reps, "source": "declared",
            "ready": bool(can and fam.reps_based and reps and reps >= READY_REPS),
        }
    return out


# ----------------------------------------------------------------- rendering
def summary(fam_key: str, info: Mapping[str, Any]) -> str:
    """'pull-up (rung 4 of 7), best 8 reps, trend up, measured'."""
    fam = _BY_KEY.get(fam_key)
    if fam is None:
        return ""
    rung = _int(upgrade(fam_key, info).get("rung")) or 0
    rung = max(0, min(fam.top, rung))
    parts = [f"{fam.rung_names[rung]} (rung {rung + 1} of {len(fam.rungs)})"]
    if info.get("best_reps"):
        parts.append(f"best {info['best_reps']} reps")
    elif info.get("reps"):
        parts.append(f"{info['reps']} reps")
    if info.get("best_e1rm_kg"):
        parts.append(f"e1RM {info['best_e1rm_kg']} kg")
    if info.get("trend") and info.get("trend") != "new":
        parts.append(f"trend {info['trend']}")
    if info.get("source") == "measured" and not info.get("recent", True):
        parts.append("not done lately")
    parts.append(str(info.get("source") or "measured"))
    return ", ".join(parts)
