"""The exercises of the daily routine (rule book `mobility.daily_routine.v1`), and the everyday
movements each area works towards: data only, `daily_routine.py` puts them together.

`hard` says which joints an exercise loads or stretches a lot, checked against published
measurements of joint load and muscle work (sources in the rule). `gentle` has the words for
an exercise that suits an area on a bad day. An exercise that moves a sore area without a
gentle version is left out that day.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from app.i18n import N_

WARM, OPEN, STRONG, PRACTISE = "warm", "open", "strong", "practise"

#: Where it can be sore, as a person says it.
AREAS: dict[str, str] = {
    "neck": N_("Neck"),
    "shoulder": N_("Shoulders"),
    "upper_back": N_("Upper back"),
    "low_back": N_("Lower back"),
    "hip": N_("Hips"),
    "knee": N_("Knees"),
    "ankle": N_("Ankles or feet"),
    "hand": N_("Wrists or hands"),
}

#: Asked right after, by where they feel it.
HOW_NOW: dict[str, str] = {
    "neck": N_("How does your neck feel now?"),
    "shoulder": N_("How do your shoulders feel now?"),
    "upper_back": N_("How does your upper back feel now?"),
    "low_back": N_("How does your lower back feel now?"),
    "hip": N_("How do your hips feel now?"),
    "knee": N_("How do your knees feel now?"),
    "ankle": N_("How do your ankles and feet feel now?"),
    "hand": N_("How do your wrists and hands feel now?"),
}


@dataclass(frozen=True)
class Move:
    id: str
    roles: frozenset[str]
    moves: frozenset[str]  # areas it moves
    hard: frozenset[str]  # areas it loads or stretches a lot
    pos: str  # "stand" | "sit" | "any" (sitting or standing) | "floor" | "bed"
    reps: int = 0
    hold: int = 0  # seconds
    pace: int = 4  # seconds a rep takes
    sides: bool = False
    #: "endrange" a stretch held at its end; "flex" rounds the back; "stands" gets up from
    #: a chair; "own_time" done once through at their own pace, not counted for them.
    flags: frozenset[str] = frozenset()
    level: int = 1  # 2: someone who trains; 3: an experienced one
    #: The next exercise up, once this one has grown as far as it goes.
    harder: str | None = None
    gentle: dict[str, str] = field(default_factory=dict)
    #: Said every time, not only to someone sore.
    note: str = ""


MOVES: dict[str, Move] = {}


def _add(id: str, roles: str, moves: str, *, hard: str = "", pos: str = "stand", reps: int = 0,
         hold: int = 0, pace: int = 4, sides: bool = False, flags: str = "", level: int = 1,
         harder: str | None = None, gentle: dict[str, str] | None = None) -> None:
    MOVES[id] = Move(id, frozenset(roles.split()), frozenset(moves.split()),
                     frozenset(hard.split()), pos, reps, hold, pace, sides, frozenset(flags.split()),
                     level, harder, gentle or {})


_EASY = N_("Only as far as is easy.")
_SMALL = N_("Small and slow.")
_HANDS = N_("Push up with your hands.")
_HELP = N_("Let your hands do most of the work.")
_CUSHION = N_("Put a cushion on the chair and push up with your hands.")
_HALFWAY = N_("Lift only halfway.")
_ARMS_DOWN = N_("Keep your arms down.")

# ---------------------------------------------------------------- warm up
_add("marching_in_place", WARM, "hip knee", hold=60)
_add("seated_march", WARM, "hip knee", pos="sit", reps=16, pace=2, gentle={"hip": _SMALL, "knee": _SMALL})
_add("shoulder_rolls", WARM, "shoulder neck upper_back", pos="any", reps=10, pace=3,
     gentle={"shoulder": _SMALL, "neck": _SMALL, "upper_back": _SMALL})
_add("arm_circles", WARM, "shoulder upper_back", hard="shoulder", pos="any", reps=12, pace=3)
_add("leg_swings", WARM, "hip", hard="hip", reps=10, sides=True)
_add("breathing_pelvic_floor", WARM, "low_back", pos="floor", hold=60, gentle={"low_back": _SMALL})
_add("seated_trunk_turns", f"{WARM} {OPEN}", "upper_back low_back", pos="sit", reps=10,
     gentle={"low_back": _EASY, "upper_back": _EASY})
_add("standing_ankle_rocks", f"{WARM} {OPEN}", "ankle", reps=8, sides=True,
     gentle={"ankle": N_("Small rocks.")})
_add("hand_open_close", f"{WARM} {OPEN}", "hand", pos="any", reps=12, gentle={"hand": _EASY})
_add("heel_slide", WARM, "knee hip", pos="floor", reps=8, sides=True,
     gentle={"knee": _EASY, "hip": _EASY})
_add("rock_backs", WARM, "hip low_back", hard="knee hand", pos="floor", reps=8, flags="flex")

# ---------------------------------------------------------------- loosen
_add("wall_slide", OPEN, "shoulder upper_back", reps=8,
     gentle={"shoulder": N_("Only up to shoulder height."), "upper_back": _EASY})
_add("pendulum_swing", OPEN, "shoulder", reps=12, sides=True,
     gentle={"shoulder": N_("Let the arm hang and sway.")})
_add("reach_table", f"{OPEN} {PRACTISE}", "shoulder upper_back", pos="sit", reps=8,
     gentle={"shoulder": _EASY, "upper_back": _EASY})
_add("doorway_chest_stretch", OPEN, "shoulder upper_back", hard="shoulder", hold=30, sides=True,
     flags="endrange")
_add("seated_chest_opener", OPEN, "upper_back shoulder", pos="sit", reps=6,
     gentle={"shoulder": _EASY, "upper_back": _EASY})
_add("towel_behind_back", OPEN, "shoulder", hard="shoulder", pos="any", reps=6, sides=True)
_add("neck_turns", OPEN, "neck", pos="any", reps=10,
     gentle={"neck": N_("Stop before it pulls.")})
_add("neck_side_stretch", OPEN, "neck", hard="neck", pos="any", hold=20, sides=True,
     flags="endrange")
_add("standing_side_bend", OPEN, "upper_back low_back", reps=5, sides=True,
     gentle={"low_back": N_("Small bends."), "upper_back": N_("Small bends.")})
_add("seated_side_bend", OPEN, "upper_back low_back", pos="sit", reps=5, sides=True,
     gentle={"low_back": N_("Small bends."), "upper_back": N_("Small bends.")})
_add("seated_curl_and_arch", OPEN, "low_back upper_back", pos="sit", reps=8, flags="flex",
     gentle={"low_back": _SMALL, "upper_back": _SMALL})
_add("standing_hip_flexor_stretch", OPEN, "hip", hold=25, sides=True, flags="endrange",
     gentle={"hip": N_("Take a short step only.")})
_add("kneeling_hip_flexor_stretch", OPEN, "hip", hard="knee hip", pos="floor", hold=30,
     sides=True, flags="endrange")
_add("seated_figure_four_stretch", OPEN, "hip", hard="hip knee", pos="sit", hold=30, sides=True,
     flags="endrange")
_add("lying_figure_four_stretch", OPEN, "hip low_back", hard="hip knee", pos="floor", hold=30,
     sides=True, flags="endrange")
_add("butterfly_stretch", OPEN, "hip", hard="hip knee", pos="floor", hold=40, flags="endrange")
_add("seated_hamstring_stretch", OPEN, "hip knee", hard="low_back", pos="sit", hold=30,
     sides=True, flags="endrange flex")
_add("lying_hamstring_stretch", OPEN, "hip knee", pos="floor", hold=30, sides=True,
     flags="endrange", gentle={"knee": _EASY, "hip": _EASY})
_add("wall_calf_stretch", OPEN, "ankle", hard="ankle", hold=30, sides=True, flags="endrange")
_add("childs_pose", OPEN, "low_back hip", hard="knee", pos="floor", hold=40, flags="flex endrange")
_add("cobra", OPEN, "low_back upper_back", hard="low_back shoulder hand", pos="floor", reps=6)
_add("wrist_circles", OPEN, "hand", pos="any", reps=8, gentle={"hand": N_("Small circles.")})
_add("deep_squat_hold", f"{OPEN} {PRACTISE}", "hip ankle knee", hard="knee hip", hold=30,
     flags="endrange", level=2)

# ---------------------------------------------------------------- slow strength
_add("band_pull_apart", STRONG, "shoulder upper_back", hard="shoulder", pos="any", reps=10)
_add("chair_band_row", STRONG, "upper_back shoulder", pos="sit", reps=10,
     gentle={"shoulder": N_("Light band, elbows low."), "upper_back": N_("Light band, elbows low.")})
_add("external_rotation_with_band", STRONG, "shoulder", pos="any", reps=10,
     gentle={"shoulder": N_("Light band, elbows at your sides.")})
_add("seated_band_chest_press", STRONG, "shoulder", hard="shoulder", pos="sit", reps=10)
_add("seated_band_diagonal", STRONG, "upper_back shoulder", hard="shoulder", pos="sit", reps=8,
     sides=True)
_add("wall_push_up", STRONG, "shoulder", hard="shoulder hand", reps=10, harder="incline_push_up")
_add("incline_push_up", STRONG, "shoulder", hard="shoulder hand", reps=8, level=2)
_add("front_dumbbell_raise", STRONG, "shoulder", hard="shoulder low_back", pos="any", reps=8,
     level=2)
_add("wall_push_hold", STRONG, "shoulder", reps=5, pace=7, sides=True,
     gentle={"shoulder": N_("Push at half strength.")})
_add("seated_push_hold", STRONG, "shoulder", pos="sit", reps=5, pace=7,
     gentle={"shoulder": N_("Push at half strength.")})
_add("shoulder_blade_squeeze", STRONG, "upper_back", pos="any", reps=6, pace=7,
     gentle={"upper_back": _SMALL, "shoulder": _ARMS_DOWN, "neck": _ARMS_DOWN})
_add("sit_to_stand", STRONG, "hip knee", pos="sit", reps=8, flags="stands",
     gentle={"knee": _CUSHION, "hip": _CUSHION, "low_back": _HANDS}, harder="supported_squat")
_add("supported_squat", STRONG, "hip knee ankle", hard="hip", reps=8,
     gentle={"knee": N_("Go down only a little."), "ankle": N_("Go down only a little.")},
     harder="bodyweight_squat")
_add("bodyweight_squat", STRONG, "hip knee ankle", hard="knee hip", reps=10, level=2)
_add("low_step_up", STRONG, "hip knee", hard="hip", reps=6, sides=True,
     gentle={"knee": N_("Use a low step and hold on.")})
_add("wall_sit", STRONG, "knee", hard="knee", hold=25)
_add("supported_calf_raise", STRONG, "ankle", hard="ankle", reps=12)
_add("bodyweight_good_morning", STRONG, "hip low_back", hard="low_back", reps=8)
_add("butt_lift_bridge", STRONG, "hip low_back", pos="floor", reps=10,
     gentle={"low_back": _HALFWAY, "hip": _HALFWAY})
_add("bird_dog", STRONG, "low_back shoulder hip", hard="hand knee shoulder", pos="floor", reps=8)
_add("dead_bug", STRONG, "low_back", hard="low_back", pos="floor", reps=8)
_add("standing_hip_abduction", STRONG, "hip", hard="hip", reps=10, sides=True)
_add("seated_hinge_lift", STRONG, "low_back hip", pos="sit", reps=8,
     gentle={"low_back": N_("Keep your hands on your thighs."), "hip": _SMALL})
_add("towel_squeeze", STRONG, "hand", pos="any", reps=8, pace=6,
     gentle={"hand": N_("Squeeze at half strength.")})
_add("tandem_stance", STRONG, "balance ankle", hard="ankle", hold=25, sides=True,
     harder="single_leg_balance")
_add("single_leg_balance", STRONG, "balance ankle hip", hard="ankle hip knee", hold=20, sides=True)

# ---------------------------------------------------------------- practise the real thing
_P = PRACTISE
_HOLD_ON = N_("Hold on to a sturdy chair or counter.")
_add("reach_wall", _P, "shoulder", hard="shoulder", reps=4, sides=True)
_add("reach_shelf", _P, "shoulder", hard="shoulder", reps=6, sides=True)
_add("reach_shelf_light", _P, "shoulder", hard="shoulder", reps=6, sides=True)
_add("reach_shelf_half", _P, "shoulder low_back", hard="shoulder low_back", reps=6)
_add("coat_arm_back", _P, "shoulder", hard="shoulder", pos="any", reps=6, sides=True)
_add("coat_slow", _P, "shoulder", pos="any", hold=60, flags="own_time",
     gentle={"shoulder": N_("The sore arm goes in first.")})
_add("floor_half", _P, "hip knee", hard="knee", reps=5, sides=True)
_add("floor_knee", _P, "hip knee", hard="knee hip", reps=4, sides=True, flags="to_floor")
_add("floor_full", _P, "hip knee", hard="knee hip shoulder hand", hold=75,
     flags="own_time to_floor")
_add("chair_hands", _P, "hip knee", pos="sit", reps=6, flags="stands",
     gentle={"knee": _HELP, "hip": _HELP, "low_back": _HELP})
_add("chair_nohands", _P, "hip knee", hard="knee hip low_back", pos="sit", reps=8, flags="stands")
_add("chair_low", _P, "hip knee", hard="knee hip low_back", pos="sit", reps=6, flags="stands")
_add("look_turn", _P, "neck upper_back", pos="sit", reps=8,
     gentle={"neck": _EASY, "upper_back": _EASY})
_add("look_turn_far", _P, "neck upper_back low_back", hard="neck low_back", pos="sit", reps=8)
_add("sock_stool", _P, "hip", hard="hip", pos="sit", reps=5, sides=True, flags="stands")
_add("sock_reach", _P, "hip", hard="hip knee low_back", pos="sit", reps=5, sides=True,
     flags="flex stands")
_add("sock_on", _P, "hip", hard="hip knee low_back", pos="sit", hold=75, flags="flex own_time stands")
_add("stairs_down_low", _P, "knee hip ankle", hard="hip", reps=6, sides=True,
     gentle={"knee": N_("Use the lowest step and hold on."), "ankle": _SMALL})
_add("stairs_down_few", _P, "knee hip ankle", hard="knee hip", hold=60, flags="own_time")
_add("stairs_down", _P, "knee hip ankle", hard="knee hip ankle", hold=60, flags="own_time")
_add("pick_seat", _P, "hip low_back", reps=8,
     gentle={"low_back": N_("Hands on the seat, nothing to lift."), "hip": _SMALL})
_add("pick_low", _P, "hip low_back knee", hard="low_back knee", reps=8)
_add("pick_floor", _P, "hip low_back knee", hard="low_back knee", reps=8, flags="flex")
_add("squat_half", _P, "hip knee ankle", hard="knee hip", reps=6,
     gentle={"ankle": N_("Hold on and go only as low as is easy.")})
_add("squat_deep", _P, "hip knee ankle", hard="knee hip ankle", reps=6)
_add("bed_edge", _P, "hip knee low_back", pos="bed", reps=5, flags="stands",
     gentle={"hip": _HANDS, "knee": _HANDS, "low_back": _HANDS})
_add("bed_roll", _P, "low_back hip", pos="bed", reps=3, sides=True, flags="stands",
     gentle={"low_back": _SMALL, "hip": _SMALL})
_add("sit_tall", _P, "low_back upper_back", pos="sit", reps=6, sides=True,
     gentle={"low_back": N_("Small leans."), "upper_back": N_("Small leans.")})
_add("sit_reset", _P, "low_back upper_back hip shoulder", hard="shoulder", pos="sit", reps=5,
     flags="stands", gentle={"low_back": _HANDS, "hip": _HANDS})
_add("jar_turn", _P, "hand", pos="any", reps=6, sides=True, gentle={"hand": _EASY})
_add("jar_loose", _P, "hand", hard="hand", pos="any", reps=5, sides=True)
_add("jar_firm", _P, "hand", hard="hand", pos="any", reps=4, sides=True)
_add("overhead_stick", _P, "shoulder upper_back", hard="shoulder", reps=8)
_add("overhead_squat_stick", _P, "shoulder hip ankle upper_back knee", hard="shoulder knee hip",
     reps=6)
_add("chair_reach", _P, "upper_back shoulder", pos="sit", reps=5, sides=True,
     gentle={"shoulder": N_("Keep your hand below your shoulder."), "upper_back": _EASY})
_add("chair_reach_light", _P, "upper_back shoulder", hard="shoulder", pos="sit", reps=5, sides=True)
_add("hold_steady", _P, "shoulder", hard="shoulder", pos="any", reps=5, sides=True)
_add("lift_overhead_slow", _P, "shoulder", hard="shoulder", pos="any", reps=6, sides=True)


# ---------------------------------------------------------------- for a body that gets down to
# the floor easily (`SUPPLE`): never given to anyone else
_add("rock_backs", f"{WARM} {OPEN}", "low_back hip shoulder", hard="hand knee", pos="floor",
     reps=8, flags="flex supple",
     gentle={"low_back": _SMALL, "hip": _SMALL, "shoulder": _SMALL})
_add("ankle_rocks", f"{WARM} {OPEN}", "ankle", hard="knee", pos="floor", reps=8, sides=True,
     flags="supple", gentle={"ankle": N_("Small rocks.")})
_add("knee_hug", OPEN, "low_back hip", pos="floor", hold=30, flags="flex supple",
     gentle={"low_back": _EASY, "hip": _EASY})
_add("standing_quad_stretch", OPEN, "knee hip", hard="knee", hold=30, sides=True,
     flags="endrange supple")
_add("lunge_and_reach", f"{OPEN} {PRACTISE}", "hip upper_back", hard="hip knee hand", pos="floor",
     reps=4, pace=8, sides=True, flags="endrange supple")
_add("downward_dog", f"{OPEN} {PRACTISE}", "shoulder upper_back ankle", hard="shoulder hand",
     pos="floor", hold=30, flags="endrange supple")


for _id in ("floor_half", "floor_knee", "squat_half", "supported_squat", "low_step_up",
            "supported_calf_raise", "standing_hip_abduction", "tandem_stance",
            "single_leg_balance", "leg_swings"):
    MOVES[_id] = replace(MOVES[_id], note=_HOLD_ON)
for _id in ("shoulder_blade_squeeze", "wall_push_hold", "seated_push_hold"):
    MOVES[_id] = replace(MOVES[_id], note=N_("Hold for five seconds."))


@dataclass(frozen=True)
class Pick:
    """An everyday movement, practised in steps. `ladder`: each step a little closer to the
    real thing. `loosen` and `strengthen`: what helps it, best first. Nobody picks one: it
    comes with where they feel it (`AREA_PICKS`)."""

    id: str
    ladder: tuple[str, ...]
    loosen: tuple[str, ...]
    strengthen: tuple[str, ...]
    #: Only for people who sit in a wheelchair ("seated"), or whose joints bend far ("bendy").
    only: str | None = None


def suits_seated(move: Move) -> bool:
    return move.pos in ("sit", "any") and "stands" not in move.flags


def _pick(id: str, ladder: str, loosen: str, strengthen: str, *, only: str | None = None) -> Pick:
    return Pick(id, tuple(ladder.split()), tuple(loosen.split()), tuple(strengthen.split()), only)


PICKS: dict[str, Pick] = {p.id: p for p in (
    _pick("floor",
          "floor_half floor_knee floor_full",
          "standing_ankle_rocks standing_hip_flexor_stretch wall_calf_stretch deep_squat_hold",
          "sit_to_stand low_step_up supported_calf_raise supported_squat"),
    _pick("stairs",
          "stairs_down_low stairs_down_few stairs_down",
          "standing_ankle_rocks wall_calf_stretch standing_hip_flexor_stretch",
          "sit_to_stand supported_calf_raise low_step_up standing_hip_abduction wall_sit"),
    _pick("socks",
          "sock_reach sock_on",
          "seated_figure_four_stretch standing_hip_flexor_stretch lying_figure_four_stretch "
          "seated_trunk_turns butterfly_stretch",
          "seated_hinge_lift sit_to_stand standing_hip_abduction butt_lift_bridge"),
    _pick("shelf",
          "reach_table reach_wall reach_shelf reach_shelf_light reach_shelf_half",
          "wall_slide seated_chest_opener doorway_chest_stretch reach_table",
          "external_rotation_with_band chair_band_row band_pull_apart shoulder_blade_squeeze "
          "wall_push_up seated_push_hold"),
    _pick("look",
          "look_turn look_turn_far",
          "neck_turns seated_trunk_turns seated_chest_opener neck_side_stretch",
          "shoulder_blade_squeeze chair_band_row band_pull_apart wall_push_up"),
    _pick("pickup",
          "pick_seat pick_low pick_floor",
          "standing_hip_flexor_stretch seated_trunk_turns lying_hamstring_stretch "
          "seated_figure_four_stretch",
          "bodyweight_good_morning sit_to_stand butt_lift_bridge seated_hinge_lift"),
    _pick("chair",
          "chair_hands chair_nohands chair_low",
          "standing_ankle_rocks standing_hip_flexor_stretch seated_figure_four_stretch",
          "supported_squat supported_calf_raise low_step_up butt_lift_bridge"),
    _pick("coat",
          "coat_arm_back coat_slow",
          "seated_chest_opener wall_slide towel_behind_back doorway_chest_stretch",
          "external_rotation_with_band chair_band_row shoulder_blade_squeeze seated_push_hold"),
    _pick("jar",
          "jar_turn jar_loose jar_firm",
          "hand_open_close wrist_circles seated_chest_opener",
          "towel_squeeze chair_band_row wall_push_up shoulder_blade_squeeze"),
    _pick("sit",
          "sit_tall sit_reset",
          "seated_chest_opener seated_trunk_turns standing_hip_flexor_stretch standing_side_bend",
          "shoulder_blade_squeeze sit_to_stand chair_band_row seated_hinge_lift"),
    _pick("squat",
          "squat_half deep_squat_hold squat_deep",
          "standing_ankle_rocks wall_calf_stretch butterfly_stretch kneeling_hip_flexor_stretch",
          "supported_squat supported_calf_raise low_step_up wall_sit"),
    _pick("chair_reach",
          "chair_reach chair_reach_light",
          "seated_trunk_turns seated_side_bend seated_chest_opener reach_table",
          "chair_band_row shoulder_blade_squeeze seated_push_hold seated_band_diagonal",
          only="seated"),
    _pick("steady",
          "hold_steady lift_overhead_slow",
          "seated_trunk_turns shoulder_rolls",
          "external_rotation_with_band chair_band_row shoulder_blade_squeeze wall_push_up",
          only="bendy"),
    # For `SUPPLE`: moving freely in full, rather than an everyday movement.
    _pick("back",
          "bird_dog",
          "childs_pose knee_hug rock_backs lying_hamstring_stretch",
          "butt_lift_bridge dead_bug"),
    _pick("lunge",
          "lunge_and_reach",
          "kneeling_hip_flexor_stretch lying_figure_four_stretch butterfly_stretch "
          "standing_quad_stretch",
          "butt_lift_bridge supported_squat standing_hip_abduction"),
    _pick("overhead",
          "wall_slide downward_dog",
          "doorway_chest_stretch childs_pose rock_backs",
          "wall_push_up shoulder_blade_squeeze band_pull_apart external_rotation_with_band"),
)}

#: What helps each area for good, beyond loosening it: the everyday movement it is needed for.
AREA_PICKS: dict[str, tuple[str, ...]] = {
    "neck": ("look",),
    "shoulder": ("shelf", "coat", "steady", "chair_reach"),
    "upper_back": ("sit", "look", "chair_reach"),
    "low_back": ("sit", "pickup"),
    "hip": ("chair", "socks", "floor", "squat"),
    "knee": ("chair", "stairs", "floor", "squat"),
    "ankle": ("squat", "stairs"),
    "hand": ("jar",),
}
#: Nothing named: all over.
ALL_OVER = ("shoulder", "low_back", "hip", "neck")

#: With osteoporosis nothing is lifted off the floor: no rounded back.
BONES_LADDERS: dict[str, tuple[str, ...]] = {
    "socks": ("sock_stool",),
    "pickup": ("pick_seat", "pick_low"),
}

#: What loosens each area, gentle enough for a bad day, best first.
SOOTHE: dict[str, tuple[str, ...]] = {
    "neck": ("neck_turns", "shoulder_rolls", "shoulder_blade_squeeze"),
    "shoulder": ("pendulum_swing", "reach_table", "wall_push_hold", "seated_push_hold"),
    "upper_back": ("seated_trunk_turns", "seated_chest_opener", "shoulder_rolls"),
    "low_back": ("seated_trunk_turns", "seated_curl_and_arch", "butt_lift_bridge"),
    "hip": ("standing_hip_flexor_stretch", "heel_slide", "seated_march"),
    "knee": ("heel_slide", "seated_march", "supported_squat"),
    "ankle": ("standing_ankle_rocks",),
    "hand": ("hand_open_close", "wrist_circles"),
}

#: Practised instead when a bad day rules out the rest.
STAND_INS = ("sit_tall", "chair_hands", "look_turn", "chair_reach", "jar_turn")

WARM_UPS = ("shoulder_rolls", "marching_in_place", "seated_march", "seated_trunk_turns",
            "standing_ankle_rocks", "arm_circles", "hand_open_close", "leg_swings")


@dataclass(frozen=True)
class Selection:
    """What a routine is put together from."""

    area_picks: dict[str, tuple[str, ...]]
    soothe: dict[str, tuple[str, ...]]
    stand_ins: tuple[str, ...]
    warm_ups: tuple[str, ...]


#: From 60, and for anyone who has something to plan around: chairs, walls and everyday movements.
EVERYDAY = Selection(AREA_PICKS, SOOTHE, STAND_INS, WARM_UPS)
#: Everyone else: on the floor and standing, further into each movement. Someone of 36 isn't
#: practising getting out of a chair.
SUPPLE = Selection(
    area_picks={
        "neck": ("overhead",), "shoulder": ("overhead",), "upper_back": ("overhead", "back"),
        "low_back": ("back", "lunge"), "hip": ("lunge", "squat"), "knee": ("squat", "lunge"),
        "ankle": ("squat",), "hand": ("jar",),
    },
    soothe={
        "neck": ("neck_turns", "shoulder_rolls"),
        "shoulder": ("wall_slide", "rock_backs", "pendulum_swing"),
        "upper_back": ("childs_pose", "standing_side_bend", "shoulder_rolls"),
        "low_back": ("rock_backs", "knee_hug", "butt_lift_bridge"),
        "hip": ("standing_hip_flexor_stretch", "knee_hug", "rock_backs"),
        "knee": ("heel_slide", "supported_squat"),
        "ankle": ("ankle_rocks", "standing_ankle_rocks"),
        "hand": ("hand_open_close", "wrist_circles"),
    },
    stand_ins=("wall_slide", "jar_turn"),
    warm_ups=("leg_swings", "rock_backs", "shoulder_rolls", "marching_in_place",
              "standing_ankle_rocks", "arm_circles", "hand_open_close"),
)
