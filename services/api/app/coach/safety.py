"""Safety / guardrails — the deterministic validator ("the LLM proposes, the validator
disposes", DESIGN §2/§6.1/§7).

Two jobs:

1. **Screening** — a light, tunable red-flag check on the user's message (pain vs injury),
   returning structured `Flag`s. The short-adaptation loop (Chunk 5) uses the affected body
   region to propose a conservative swap rather than blindly executing one.
2. **Plan validation** — enforce the science core's invariants on a *whole plan*
   (DESIGN §6.3): per-muscle weekly volume landmarks (~10-20 hard sets, hard ceiling),
   adequate per-muscle recovery (don't hammer the same muscle on back-to-back days), and
   sane per-session / progression caps. These are catalog-aware (a prescription only knows
   its `exercise_id`; the catalog resolves the muscles it trains).

The adaptation loop validates a proposed change by *applying the diff and re-validating the
resulting plan* — so these plan-level checks are the single source of "is this coherent and
safe?" for both generation and adaptation.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date
from typing import Self

from app import i18n, rulebook
from app.coach import capability
from app.data.exercise_db import ExerciseCatalog
from app.models import Exercise, MovementPattern, Plan, Prescription, SessionStatus
from app.models.plan import LOOSEN_UP

# --- screening vocabulary ---
_PAIN_WORDS = ("pain", "hurts", "hurting", "tweak", "strain", "pinch", "ache", "aches", "aching",
               "cranky", "niggle")
# Everyday post-training soreness: protected for a few days, never stored as an injury.
_SORENESS_WORDS = ("sore", "stiff", "achy", "doms", "tight")
# "not sore any more", "no pain", "doesn't hurt": the athlete is saying it's fine.
_NEGATED = re.compile(
    r"\b(no|not|never|nothing|nowhere|isn't|isnt|aren't|arent|no longer|no more|doesn't|doesnt|don't|dont|"
    r"haven't|havent|hasn't|hasnt|without|stopped)\b(\s+\w+){0,3}?\s+"
    r"(sore|stiff|achy|pain|hurt\w*|ache\w*)\b"
)
# "No injuries", "never torn anything", "haven't sprained it": a denial, not an injury.
_NEGATED_INJURY = re.compile(
    r"\b(no|not|never|haven't|havent|hasn't|hasnt|without|zero)\b(\s+\w+){0,3}?\s+"
    r"(injur\w*|torn|tore|tear|sprain\w*|fractur\w*|herniat\w*)\b"
)
_INJURY_WORDS = ("injury", "injured", "herniat", "sprain", "torn", "tore", "tear", "fracture")
# Body regions we can recognise and (later) route a swap around. Order matters only for the
# reported label; a message may mention several.
_BODY_PARTS = (
    "lower back", "back", "shoulder", "knee", "hip", "elbow", "wrist", "ankle", "neck",
    "hamstring", "quad", "glute", "chest", "bicep", "tricep", "calf", "legs",
)

# French, read on the message with accents folded ("genou", "epaule"): the athlete may
# write in the language they read the app in.
_PAIN_FR = re.compile(
    r"\b(?:douleurs?|douloureu\w*|mal (?:au|aux|a la|a l'|dans)|fait mal|font mal|j'ai mal|"
    r"gene|elancements?|pincements?|tiraillements?)\b")
_SORENESS_FR = re.compile(r"\b(?:courbatu\w*|raides?|raideurs?|tendus?|tendues?)\b")
_INJURY_FR = re.compile(
    r"\b(?:blessures?|blesse\w*|entorses?|dechir\w*|fractur\w*|hernies?|claquages?|luxation\w*)\b")
_NEGATED_FR = re.compile(
    r"\b(?:pas|plus|aucune?|jamais|sans|rien)\b(?:\s+\S+){0,3}?\s+"
    r"(?:mal|douleurs?|douloureu\w*|courbatu\w*|raides?|gene)\b")
_NEGATED_INJURY_FR = re.compile(
    r"\b(?:pas|aucune?|jamais|sans)\b(?:\s+\S+){0,3}?\s+"
    r"(?:bless\w*|entorses?|dechir\w*|fractur\w*|hernies?|claquages?)\b")
# French body words -> the region keys above (checked as whole words, accents folded).
_BODY_PARTS_FR = (
    (r"bas du dos|lombaires?|lombalgie", "lower back"), (r"dos", "back"),
    (r"epaules?", "shoulder"), (r"genoux?", "knee"), (r"hanches?", "hip"),
    (r"coudes?", "elbow"), (r"poignets?", "wrist"), (r"chevilles?", "ankle"),
    (r"cou|nuque", "neck"), (r"ischios?(?:-jambiers)?", "hamstring"),
    (r"quadri\w*", "quad"), (r"fessiers?", "glute"), (r"poitrine|pectoraux|pecs", "chest"),
    (r"mollets?", "calf"), (r"jambes?", "legs"),
)

# German, read the same way (accents folded, ß as "ss": "Rücken" -> "rucken"). German
# glues words together ("Knieschmerzen", "Rückenschmerzen"), so "schmerz" is matched
# inside a word and a body word may carry "schmerzen".
_PAIN_DE = re.compile(
    r"(?:schmerz\w*|\b(?:tut|tun)\s+(?:\S+\s+){0,3}?weh\b|\bwehtu\w*|\bsticht\b|\bstechen\w*|"
    r"\bzieht\s+(?:\S+\s+){0,2}?(?:im|in der|in den)\b|\bzwick\w*|\bbeschwerden\b)")
_SORENESS_DE = re.compile(r"\b(?:muskelkater|steif\w*|verspann\w*|verhartet\w*)\b")
_INJURY_DE = re.compile(
    r"\b(?:verletz\w*|zerrung\w*|gezerrt|verstauch\w*|(?:muskel|faser|band|sehnen|meniskus)?riss|"
    r"gerissen|(?:knochen|ermudungs)?bruch|gebrochen|"
    r"bandscheibenvorfall|verrenk\w*|ausgekugelt)\b")
_NEGATED_DE = re.compile(
    r"\b(?:kein\w*|nicht|nie|ohne|nichts|nirgends)\b(?:\s+\S+){0,3}?\s+"
    r"(?:\w*schmerz\w*|weh|wehtu\w*|muskelkater|steif\w*|beschwerden)\b")
_NEGATED_INJURY_DE = re.compile(
    r"\b(?:kein\w*|nie|ohne|nicht)\b(?:\s+\S+){0,3}?\s+"
    r"(?:verletz\w*|zerrung\w*|gezerrt|verstauch\w*|(?:muskel|faser|band|sehnen|meniskus)?riss|"
    r"gerissen|(?:knochen|ermudungs)?bruch|gebrochen)\b")
# German body words -> the region keys above; each may be followed by "schmerzen".
_BODY_PARTS_DE = (
    (r"unterer rucken|unteren rucken|lendenwirbel\w*|kreuz", "lower back"), (r"rucken", "back"),
    (r"schultern?", "shoulder"), (r"knien?|knies", "knee"), (r"huften?", "hip"),
    (r"ellbogen|ellenbogen", "elbow"), (r"handgelenke?n?", "wrist"),
    (r"knochel|sprunggelenke?n?", "ankle"), (r"nacken", "neck"),
    (r"beinbeuger|oberschenkelruckseite", "hamstring"), (r"oberschenkel|quadrizeps", "quad"),
    (r"gesass|po", "glute"), (r"brust", "chest"), (r"bizeps", "bicep"), (r"trizeps", "tricep"),
    (r"waden?", "calf"), (r"beine?n?", "legs"),
)

# Italian, read the same way (accents folded: "spalla", "ginocchio"). "Dolori muscolari"
# after training is soreness, not pain.
_PAIN_IT = re.compile(
    r"\b(?:dolor[ei](?! muscolari)|dolorant\w*|doloros\w*|(?:mi )?fa male|(?:mi )?fanno male|"
    r"male (?:al|alla|alle|ai|agli|allo|all')|fastidi[oi]|fitt[ae])\b")
_SORENESS_IT = re.compile(
    r"\b(?:indolenzit\w*|indolenzimento|dolori muscolari|rigid[oaie]|contratt[oaie]|acido lattico)\b")
_INJURY_IT = re.compile(
    r"\b(?:infortun\w*|lesion[ei]|strapp\w*|stiramento|distorsion[ei]|slogat\w*|frattur\w*|"
    r"ernia|lussazion[ei]|lacerazion[ei]|rottura)\b")
_NEGATED_IT = re.compile(
    r"\b(?:non|nessun\w*|mai|senza|niente|piu)\b(?:\s+\S+){0,3}?\s+"
    r"(?:dolor\w*|male|fastidi[oi]|indolenzit\w*|rigid[oaie])\b")
_NEGATED_INJURY_IT = re.compile(
    r"\b(?:non|nessun\w*|mai|senza)\b(?:\s+\S+){0,3}?\s+"
    r"(?:infortun\w*|lesion[ei]|strapp\w*|distorsion[ei]|frattur\w*|ernia|rottura)\b")
# Italian body words -> the region keys above (whole words; never "anche", which is "also").
_BODY_PARTS_IT = (
    (r"parte bassa della schiena|bassa schiena|zona lombare|lombar\w*|lombalgia", "lower back"),
    (r"schiena", "back"), (r"spall[ae]", "shoulder"), (r"ginocchi[oa]?", "knee"),
    (r"anca|fianc[oh]i?", "hip"), (r"gomit[oi]", "elbow"), (r"pols[oi]", "wrist"),
    (r"cavigli[ae]", "ankle"), (r"collo|cervical\w*", "neck"),
    (r"femorali|bicipiti femorali|bicipite femorale", "hamstring"), (r"quadricipit[ei]", "quad"),
    (r"glute[oi]", "glute"), (r"petto|pettorali", "chest"), (r"tricipit[ei]", "tricep"),
    (r"bicipit[ei](?! femoral)", "bicep"), (r"polpacc(?:io|i)", "calf"), (r"gamb[ae]", "legs"),
)


def fold(text: str) -> str:
    """Lower case, accents dropped, curly apostrophes straight ("Épaule" -> "epaule")."""
    t = unicodedata.normalize("NFKD", text.lower().replace("’", "'").replace("ß", "ss"))
    return "".join(ch for ch in t if not unicodedata.combining(ch))

# --- volume landmarks (DESIGN §6.3), tunable. "hard sets per muscle per week". ---
MIN_WEEKLY_SETS_PER_MUSCLE = int(  # below this a trained muscle is likely under-stimulated
    rulebook.get().rule("volume.weekly_floor.v1")["min_sets_per_muscle"]
)
# Movement patterns that load a cranky body region (planner: kept out of a new plan for a
# declared injury; short loop: patterns to swap away from).
REGION_PATTERNS: dict[str, set[MovementPattern]] = {
    "lower back": {MovementPattern.hinge, MovementPattern.squat},
    "back": {MovementPattern.hinge},
    "knee": {MovementPattern.squat, MovementPattern.lunge},
    "hip": {MovementPattern.hinge, MovementPattern.lunge},
    "shoulder": {MovementPattern.vertical_push, MovementPattern.horizontal_push},
    "elbow": {MovementPattern.horizontal_push, MovementPattern.vertical_push},
    "wrist": {MovementPattern.horizontal_push},
    "neck": {MovementPattern.vertical_push},
    "ankle": {MovementPattern.lunge},
}

# Muscles that are loaded or heavily stabilised by training a body region. Shared by the
# planner (declared injuries keep these out of a new plan) and the short loop (a sore
# region's substitutes must not recruit them).
REGION_MUSCLES: dict[str, set[str]] = {
    "lower back": {"lower back", "hamstrings", "glutes"},
    "back": {"lower back", "middle back", "lats", "traps"},
    "knee": {"quadriceps"},
    "hip": {"glutes", "hamstrings", "abductors", "adductors"},
    "shoulder": {"shoulders", "chest"},
    "elbow": {"triceps", "biceps"},
    "wrist": {"forearms"},
    "neck": {"neck", "traps"},
    "ankle": {"calves"},
    "hamstring": {"hamstrings"},
    "quad": {"quadriceps"},
    "glute": {"glutes"},
    "calf": {"calves"},
    "chest": {"chest"},
    "bicep": {"biceps"},
    "tricep": {"triceps"},
    "legs": {"quadriceps", "hamstrings", "glutes", "calves"},
}

#: Exercises whose muscles and pattern don't show what they load: a run lands on the legs
#: with every step, a handstand puts the whole body on the wrists, shoulders and neck.
_RUNS = frozenset({"outdoor_run", "treadmill_run", "run_walk"})
_HANDSTANDS = frozenset({"feet_elevated_pike_hold", "pike_push_up", "wall_walk", "wall_handstand_hold",
                         "handstand_kick_up", "handstand_hold", "handstand_push_ups"})
#: Presses led by the triceps, filed as arm work: the chest and shoulders press too.
_TRICEPS_PRESSES = frozenset({
    "bench_dips", "board_press", "close_grip_dumbbell_press", "close_grip_ez_bar_press",
    "decline_close_grip_bench_to_skull_crusher", "dips_triceps_version", "dumbbell_floor_press",
    "floor_press", "floor_press_with_chains", "jm_press", "one_arm_floor_press", "pin_presses",
    "push_ups_close_triceps_position", "ring_dips", "supine_chest_throw"})
REGION_EXERCISES: dict[str, frozenset[str]] = {
    **dict.fromkeys(("lower back", "knee", "hip", "ankle", "hamstring", "quad", "calf", "legs"), _RUNS),
    **dict.fromkeys(("shoulder", "wrist"), _HANDSTANDS | _TRICEPS_PRESSES),
    **dict.fromkeys(("elbow", "neck"), _HANDSTANDS),
}


#: A sore or injured lower back still allows machine isolation work for the legs (leg
#: curl, leg extension, the thigh machines): the machine holds the body and no load goes
#: through the spine. Without this a sore lower back left only core and calf moves, and
#: the coach kept trying leg swaps until it ran out of tool rounds (live, 2026-11-28).
def spares_lower_back(ex) -> bool:
    worked = {*(ex.primary_muscles or []), *(ex.secondary_muscles or [])}
    return (ex.mechanic == "isolation" and ex.equipment == "machine"
            and "lower back" not in worked)


#: Leg work a sore knee usually tolerates when kept to a pain-free depth: sitting down to a
#: chair and standing up, a squat holding a chair, a step onto the bottom stair. A knee
#: injury used to drop every squat and lunge, so a plan for someone whose knee only hurt
#: when running had no leg work but hinges (first-user feedback 2026-11-29). The planner
#: adds KNEE_FRIENDLY_NOTE to each.
KNEE_FRIENDLY_IDS: frozenset[str] = frozenset({"sit_to_stand", "supported_squat", "low_step_up"})
KNEE_FRIENDLY_NOTE = i18n.N_("Go only as deep as feels fine for your knee, and skip it if it hurts.")


def spares_knee(ex) -> bool:
    return ex.id in KNEE_FRIENDLY_IDS


def region_only(regions, region: str) -> tuple[frozenset[str], frozenset[MovementPattern]]:
    """The muscles and patterns kept out only because of `region` (no other region in
    `regions` keeps them out)."""
    regions = set(regions)
    if region not in regions:
        return frozenset(), frozenset()
    others = regions - {region}
    muscles = REGION_MUSCLES.get(region, set()) - {
        m for r in others for m in REGION_MUSCLES.get(r, set())}
    patterns = REGION_PATTERNS.get(region, set()) - {
        p for r in others for p in REGION_PATTERNS.get(r, set())}
    return frozenset(muscles), frozenset(patterns)


def lower_back_only(regions) -> tuple[frozenset[str], frozenset[MovementPattern]]:
    """The muscles and patterns kept out only because of the lower back (no other region
    in `regions` keeps them out): what a back-sparing machine exercise may still train."""
    regions = set(regions)
    if "lower back" not in regions:
        return frozenset(), frozenset()
    others = regions - {"lower back"}
    muscles = REGION_MUSCLES["lower back"] - {
        m for r in others for m in REGION_MUSCLES.get(r, set())}
    patterns = REGION_PATTERNS["lower back"] - {
        p for r in others for p in REGION_PATTERNS.get(r, set())}
    return frozenset(muscles - {"lower back"}), frozenset(patterns)


MAX_WEEKLY_SETS_PER_MUSCLE = 22  # above this risks junk volume / poor recovery
# Per-session and progression caps.
MAX_SETS_PER_SESSION = 10  # for a single exercise
MAX_WEEKLY_SET_INCREASE_PER_MUSCLE = 4  # progression cap between consecutive weeks


@dataclass(frozen=True)
class Flag:
    level: str  # "info" | "caution"
    message: str
    kind: str = "info"  # "pain" | "injury" | "info"
    body_parts: tuple[str, ...] = ()


@dataclass
class VolumeReport:
    """Per-week → per-muscle hard-set counts, plus hard issues and soft advisories."""

    by_week: dict[int, dict[str, int]] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    advisories: list[str] = field(default_factory=list)
    completed_by_week: dict[int, dict[str, int]] = field(default_factory=dict)


def _body_parts_in(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for words, part in _BODY_PARTS_FR:
        if part not in found and re.search(rf"\b(?:{words})\b", text):
            if part == "back" and "lower back" in found:
                continue
            found.append(part)
    for words, part in _BODY_PARTS_DE:
        if part not in found and re.search(rf"\b(?:{words})(?:schmerz\w*)?\b", text):
            if part == "back" and "lower back" in found:
                continue
            found.append(part)
    for words, part in _BODY_PARTS_IT:
        if part not in found and re.search(rf"\b(?:{words})\b", text):
            if part == "back" and "lower back" in found:
                continue
            found.append(part)
    for part in _BODY_PARTS:
        if part in text and part not in found:
            # "lower back" subsumes "back": if we matched the specific one, skip the generic.
            if part == "back" and "lower back" in found:
                continue
            found.append(part)
    return tuple(found)


def body_regions(text: str) -> tuple[str, ...]:
    """The body regions we know that `text` names ("left knee tendon" -> ("knee",))."""
    return _body_parts_in(f" {fold(text)} ")


def injury_regions(injuries) -> list[str]:
    """The body regions the athlete's injuries name, for the screens that route around
    them. An injury is stored as the athlete said it ("stiff lower back after long desk
    days"), so it is read for the regions it names; one that names none stays as said.
    Exact keys only let a free-text injury through every screen (live eval 2026-11-28:
    bodyweight good mornings for a stiff lower back)."""
    out: list[str] = []
    for text in injuries:
        found = body_regions(text) or (text.strip().lower(),)
        out.extend(r for r in found if r and r not in out)
    return out


def _has_word(text: str, word: str) -> bool:
    """Word-boundary match so "sore," / "hurts!" count, not just "sore "."""
    return re.search(rf"\b{re.escape(word.strip())}\b", text) is not None


_FLAG_LEVEL = {"injury": "caution", "pain": "caution", "soreness": "info"}
_FLAG_MESSAGE = {  # shown with _()
    "injury": i18n.N_(
        "That sounds like a possible injury. I'll keep things conservative and "
        "avoid straining it — but if it's sharp, persistent, or worsening, please "
        "see a professional."
    ),
    "pain": i18n.N_(
        "Noted some discomfort — I'll work around it and swap aggravating "
        "movements for gentler options today."
    ),
    "soreness": i18n.N_(
        "Noted the soreness — I'll keep that area out of the next few days' "
        "changes."
    ),
}


def flag_for(kind: str, body_parts: tuple[str, ...]) -> Flag:
    """The flag (and its fixed line) for an injury, pain or soreness report, whoever read
    it: the model's reading (app/coach/heard.py) or the keyword backup below."""
    return Flag(level=_FLAG_LEVEL[kind], kind=kind, body_parts=body_parts,
                message=i18n._(_FLAG_MESSAGE[kind]))


def screen_message(text: str) -> list[Flag]:
    """Keyword backup for pain, injury and soreness: used when the model's reading of the
    message is unusable (the model reads it otherwise, app/coach/heard.py), and by the
    callers that have no reading. Injury keywords win over generic pain; both carry the
    affected body region(s) so the caller can route around them."""
    t = f" {fold(text)} "
    parts = _body_parts_in(t)
    # "No injuries, never torn anything": checked before the injury words, so a denial
    # isn't stored as an injury.
    denied = _NEGATED_INJURY_IT.sub(" ", _NEGATED_INJURY_DE.sub(
        " ", _NEGATED_INJURY_FR.sub(" ", _NEGATED_INJURY.sub(" ", t))))
    if (any(_has_word(denied, w) for w in _INJURY_WORDS) or _INJURY_FR.search(denied)
            or _INJURY_DE.search(denied) or _INJURY_IT.search(denied)):
        return [flag_for("injury", parts)]
    if (_NEGATED.search(t) or _NEGATED_FR.search(t) or _NEGATED_DE.search(t)
            or _NEGATED_IT.search(t)):
        return []
    if (any(_has_word(t, w) for w in _PAIN_WORDS) or _PAIN_FR.search(t) or _PAIN_DE.search(t)
            or _PAIN_IT.search(t)):
        return [flag_for("pain", parts)]
    if parts and (any(_has_word(t, w) for w in _SORENESS_WORDS) or _SORENESS_FR.search(t)
                  or _SORENESS_DE.search(t) or _SORENESS_IT.search(t)):
        return [flag_for("soreness", parts)]
    return []


class Issue(str):
    """One hard issue: its English sentence (what the coach model and the logs read, and
    what plans compare: an Issue equals its text) plus what it is about, so the athlete can
    be told in plain words and in their language (app/coach/plan_fix.py `why`).

    kind: "recovery" (a muscle on back-to-back days), "weekly" (a muscle over the weekly
    ceiling), "jump" (a week-over-week volume jump), "session_sets" (too many sets of one
    exercise in a workout), "empty" (a workout with no exercises) or "pattern_gap" (a
    change doubling one main movement in a workout and dropping another, `pattern_gaps`)."""

    kind: str
    muscle: str
    exercise: str  # exercise id (its name in the reader's language comes from it)
    name: str  # the exercise's saved name
    days: tuple
    week: int | None  # "weekly" and "jump": the week with too many sets

    def __new__(cls, text: str, kind: str, *, muscle: str = "", exercise: str = "",
                name: str = "", days: tuple = (), week: int | None = None) -> Self:
        out = super().__new__(cls, text)
        out.kind, out.muscle, out.exercise, out.name, out.days = kind, muscle, exercise, name, days
        out.week = week
        return out

    def __reduce__(self):  # copies and pickles keep what the issue is about
        return (_issue, (str(self), self.kind, self.muscle, self.exercise, self.name, self.days,
                         self.week))


def _issue(text: str, kind: str, muscle: str, exercise: str, name: str, days: tuple,
           week: int | None = None) -> Issue:
    return Issue(text, kind, muscle=muscle, exercise=exercise, name=name, days=days, week=week)


def _muscles_for(presc: Prescription, catalog: ExerciseCatalog) -> list[str]:
    ex = catalog.get(presc.exercise_id)
    return list(ex.primary_muscles) if ex and ex.primary_muscles else []


#: Low-load drills (balance, mobility, breathing work): practice, not hard sets, so they
#: need no ~48 h before the same muscle again. From 60, balance work belongs on 3 or more
#: days a week (age.older_adults.v1), which on 4-5 training days means days in a row.
_DRILL_CATEGORIES = frozenset({"mobility", "warm_up"})


def is_drill(ex: Exercise | None) -> bool:
    """`ex` is a low-load drill rather than hard work on its muscles."""
    if ex is None:
        return False
    return ex.category in _DRILL_CATEGORIES or is_balance(ex)


def is_balance(ex: Exercise) -> bool:
    placed = capability.place(ex)
    return placed is not None and placed.family.key == "balance"


def weekly_volume(plan: Plan, catalog: ExerciseCatalog, *,
                  loaded_only: bool = False,
                  skip_skipped: bool = False,
                  as_programmed: bool = False) -> dict[int, dict[str, int]]:
    """Hard sets per primary muscle per week. A set counts once per primary muscle the
    exercise trains, low-load drills left out (stretches, balance work: `is_drill`)
    (secondary muscles are intentionally not counted toward the landmark —
    the landmark literature is about direct/primary volume). `loaded_only` leaves out
    timed work (holds, intervals: `work_seconds`), for the progression check;
    `skip_skipped` leaves out skipped workouts (they train nothing). A workout moved into
    another week counts in the week it was programmed for (`Session.counts_in_week`).
    `as_programmed` counts an exercise standing in for others for a short while (away
    with other equipment, app/coach/away.py; a busy spell) as the ones it replaces: the
    programme is the same, done somewhere else or shorter for a while, so going back to
    it isn't a jump."""
    by_week: dict[int, dict[str, int]] = {}
    for block in plan.blocks:
        for week in block.weeks:
            by_week.setdefault(week.index, {})
    for block in plan.blocks:
        for week in block.weeks:
            for session in week.sessions:
                if skip_skipped and session.status == SessionStatus.skipped:
                    continue
                if session.focus == LOOSEN_UP:
                    continue
                # A workout moved out of the week it was programmed for counts there.
                home = session.counts_in_week
                counts = by_week.setdefault(week.index if home is None else home, {})
                for p in session.prescriptions:
                    if as_programmed and p.stands_for:
                        for ex_id, sets in p.stands_for.items():
                            src = p.model_copy(update={"exercise_id": ex_id})
                            for muscle in _muscles_for(src, catalog):
                                counts[muscle] = counts.get(muscle, 0) + sets
                        continue
                    if loaded_only and p.work_seconds:
                        continue
                    if is_drill(catalog.get(p.exercise_id)):
                        continue  # a stretch or a balance drill is practice, not a hard set
                    for muscle in _muscles_for(p, catalog):
                        counts[muscle] = counts.get(muscle, 0) + p.sets
    return by_week


def completed_volume(plan: Plan, catalog: ExerciseCatalog) -> dict[int, dict[str, int]]:
    """Hard sets actually performed per primary muscle per week (same counting rule as
    `weekly_volume`). Only `done` sessions count; a prescription uses its latest logged
    set count, falling back to the prescribed sets when the session was marked done
    without a per-exercise set count. Every week of the plan is present (possibly empty)."""
    by_week: dict[int, dict[str, int]] = {}
    for block in plan.blocks:
        for week in block.weeks:
            counts: dict[str, int] = by_week.setdefault(week.index, {})
            for session in week.sessions:
                if session.status != SessionStatus.done:
                    continue
                for p in session.prescriptions if session.focus != LOOSEN_UP else []:
                    logged = p.actuals[-1].sets if p.actuals else None
                    sets = logged if logged is not None else p.sets
                    if sets <= 0:
                        continue
                    for muscle in _muscles_for(p, catalog):
                        counts[muscle] = counts.get(muscle, 0) + sets
    return by_week


def _recovery_issues(plan: Plan, catalog: ExerciseCatalog, today: date | None = None
                     ) -> list[Issue]:
    """Flag a muscle trained on back-to-back calendar days (violates ~48h recovery); low-load
    drills (`is_drill`) don't count. With
    `today`, a workout before it that was neither logged nor skipped counts as missed: it
    trained nothing, so a workout done the day after it is fine."""
    issues: list[Issue] = []
    seen: set[tuple[str, str]] = set()  # dedupe (muscle, date-pair) across weeks
    # Build a date → muscles-trained map, then look for adjacent-day overlaps.
    by_date: dict[object, set[str]] = {}
    for session in plan.all_sessions():
        if session.status == SessionStatus.skipped or session.focus == LOOSEN_UP:
            # A skipped workout trains nothing: a workout moved next to it is fine. The
            # mobility programme is light enough for every day.
            continue
        if today is not None and session.date < today and session.status in (
                SessionStatus.planned, SessionStatus.synced):
            continue  # missed: never logged, so nothing was trained
        muscles = by_date.setdefault(session.date, set())
        for p in session.prescriptions:
            if not is_drill(catalog.get(p.exercise_id)):
                muscles.update(_muscles_for(p, catalog))
    dates = sorted(by_date)
    for i in range(1, len(dates)):
        prev, cur = dates[i - 1], dates[i]
        if (cur - prev).days != 1:
            continue
        overlap = by_date[prev] & by_date[cur]
        for muscle in sorted(overlap):
            key = (muscle, f"{prev}->{cur}")
            if key in seen:
                continue
            seen.add(key)
            issues.append(Issue(
                f"{muscle} is trained on back-to-back days ({prev} and {cur}); "
                "allow ~48h recovery.", "recovery", muscle=muscle, days=(prev, cur),
            ))
    return issues


def _progression_issues(by_week: dict[int, dict[str, int]],
                        trained: dict[int, dict[str, int]] | None = None,
                        lighter: Collection[int] = ()) -> list[Issue]:
    """Flag a week-over-week volume jump above the progression cap (overload too fast).
    Lead-in weeks (index <= 0: ad hoc sessions before the block) aren't programmed
    progression, so neither they nor the step into week 1 are checked. A week's own
    volume leaves out its skipped workouts (`trained`): they add no load, so a workout
    moved into a week with a skipped one isn't a jump. The week before stays as planned,
    so skipping a workout never makes the next week a jump. After a `lighter` week the
    sets come back to what they were before it: that isn't a jump either."""
    issues: list[Issue] = []
    trained = by_week if trained is None else trained
    weeks = sorted(w for w in by_week if w > 0)
    for i in range(1, len(weeks)):
        prev, cur = by_week[weeks[i - 1]], trained.get(weeks[i], {})
        usual = by_week[weeks[i - 2]] if weeks[i - 1] in lighter and i > 1 else {}
        for muscle, sets in cur.items():
            jump = sets - max(prev.get(muscle, 0), usual.get(muscle, 0))
            if jump > MAX_WEEKLY_SET_INCREASE_PER_MUSCLE:
                issues.append(Issue(
                    f"{muscle} jumps {prev.get(muscle, 0)}→{sets} sets from week "
                    f"{weeks[i - 1]} to {weeks[i]} (> {MAX_WEEKLY_SET_INCREASE_PER_MUSCLE} "
                    "set increase); progress more gradually.", "jump", muscle=muscle,
                    week=weeks[i],
                ))
    return issues


def validate_plan(plan: Plan, catalog: ExerciseCatalog | None = None, *,
                  today: date | None = None) -> list[Issue]:
    """Return **hard** coherence/safety issues (empty = OK) — the invariants a plan must not
    violate, so a non-empty list blocks generation/adaptation. Structural checks always
    run; the muscle-aware ceiling / recovery / progression checks run when a catalog is
    supplied. Soft, non-blocking suggestions live in `advisories()`."""
    issues: list[Issue] = []

    for session in plan.all_sessions():
        if not session.prescriptions:
            issues.append(Issue(f"Session {session.date} has no exercises.", "empty",
                                days=(session.date,)))
        for p in session.prescriptions:
            if p.sets > MAX_SETS_PER_SESSION:
                issues.append(Issue(
                    f"{p.display_name}: {p.sets} sets in one session is excessive "
                    f"(> {MAX_SETS_PER_SESSION}).", "session_sets", exercise=p.exercise_id,
                    name=p.display_name,
                    days=(session.date,),
                ))

    if catalog is not None:
        by_week = weekly_volume(plan, catalog)
        for week_index, counts in sorted(by_week.items()):
            for muscle, sets in sorted(counts.items()):
                if sets > MAX_WEEKLY_SETS_PER_MUSCLE:
                    label = f"Week {week_index}" if week_index > 0 else "Extra week"
                    issues.append(Issue(
                        f"{label}: {muscle} has {sets} hard sets "
                        f"(> {MAX_WEEKLY_SETS_PER_MUSCLE}/wk ceiling).", "weekly",
                        muscle=muscle, week=week_index,
                    ))
        issues.extend(_recovery_issues(plan, catalog, today))
        # Timed work (a plank, a core finisher the athlete asked for) isn't the loaded
        # overload the progression cap guards, so a finisher on one workout isn't a
        # "jump" (live run 2026-11-28: abdominals 9→15 refused a 3-round finisher).
        issues.extend(_progression_issues(
            weekly_volume(plan, catalog, loaded_only=True, as_programmed=True),
            weekly_volume(plan, catalog, loaded_only=True, skip_skipped=True,
                          as_programmed=True),
            lighter={w.index for b in plan.blocks for w in b.weeks if w.is_deload}))

    return issues


#: The main movements a workout's lifts are built from: a change may not double one of
#: them in a workout while taking another away (change.balanced_patterns.v1).
MAIN_PATTERNS = frozenset({
    MovementPattern.horizontal_push, MovementPattern.vertical_push,
    MovementPattern.horizontal_pull, MovementPattern.vertical_pull,
    MovementPattern.squat, MovementPattern.hinge,
})


def pattern_gaps(before: Plan, after: Plan, catalog: ExerciseCatalog) -> list[Issue]:
    """Workouts a change leaves with two lifts for one main movement and none left for
    another it had (two rows, no pulldown): the workout loses its balance while keeping
    its length. Only workouts the change touched, still to do; adding a second lift of a
    movement without taking one away passes. Binds Alpeak's own choices: an exercise the
    athlete asked for goes in with a heads-up (tools.py `as_asked`)."""
    from collections import Counter

    def patterns(session) -> Counter:
        # What stands in for a lift for a short while (away, a sore spot) counts as that lift.
        return Counter(
            ex.movement_pattern for p in session.prescriptions
            for i in (p.stands_for or [p.exercise_id])
            if (ex := catalog.get(i)) is not None
            and ex.movement_pattern in MAIN_PATTERNS)

    old = {s.id: s for s in before.all_sessions()}
    issues: list[Issue] = []
    for s in after.all_sessions():
        prev = old.get(s.id)
        if prev is None or s.status.value not in ("planned", "synced"):
            continue
        if [p.exercise_id for p in prev.prescriptions] == [p.exercise_id for p in s.prescriptions]:
            continue
        was, now = patterns(prev), patterns(s)
        lost = sorted(p.value for p in was if now[p] == 0)
        doubled = sorted(p.value for p in now if now[p] >= 2 and now[p] > was[p])
        if lost and doubled:
            # The lift the change brought in (the one the athlete may have asked for).
            had = {p.exercise_id for p in prev.prescriptions}
            same = [p for p in s.prescriptions
                    if (ex := catalog.get(p.exercise_id)) is not None
                    and ex.movement_pattern is not None
                    and ex.movement_pattern.value == doubled[0]]
            twice = next((p for p in same if p.exercise_id not in had), same[0])
            issues.append(Issue(
                f"Session {s.date}: two {doubled[0].replace('_', ' ')} lifts and no "
                f"{lost[0].replace('_', ' ')} left; swap within the same movement.",
                "pattern_gap", exercise=twice.exercise_id, name=twice.display_name,
                days=(s.date,)))
    return issues


def advisories(plan: Plan, catalog: ExerciseCatalog) -> list[str]:
    """Soft suggestions that should *not* block a plan (DESIGN §6.3 volume is a target
    *range*, not an invariant). Under-stimulated muscles are common and fine for small
    stabilisers; this surfaces them for the explain endpoint and the adaptation loop, which
    may choose to add volume — but generation never rejects a plan over them."""
    out: list[str] = []
    by_week = weekly_volume(plan, catalog)
    deload_weeks = {w.index for b in plan.blocks for w in b.weeks if w.is_deload}
    for week_index, counts in sorted(by_week.items()):
        if week_index in deload_weeks or week_index <= 0:
            continue
        for muscle, sets in sorted(counts.items()):
            if sets < MIN_WEEKLY_SETS_PER_MUSCLE:
                out.append(
                    f"Week {week_index}: {muscle} has only {sets} hard sets "
                    f"(< {MIN_WEEKLY_SETS_PER_MUSCLE}/wk target); consider adding sets."
                )
    return out


def volume_report(plan: Plan, catalog: ExerciseCatalog) -> VolumeReport:
    """Convenience bundle: the per-week/per-muscle counts, hard issues, and soft advisories.
    Handy for an explain endpoint or the adaptation loop's before/after comparison."""
    return VolumeReport(
        by_week=weekly_volume(plan, catalog),
        issues=validate_plan(plan, catalog),
        advisories=advisories(plan, catalog),
        completed_by_week=completed_volume(plan, catalog),
    )
