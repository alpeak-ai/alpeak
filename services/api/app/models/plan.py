from __future__ import annotations

import re
from datetime import date as date_
from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import (
    Field,
    SerializationInfo,
    computed_field,
    field_serializer,
    field_validator,
    model_validator,
)

from app import i18n_content

from .common import SINGLE_USER_ID, Base, Discipline, new_id, utcnow


class SessionStatus(str, Enum):
    planned = "planned"
    synced = "synced"  # pushed to Garmin
    done = "done"
    skipped = "skipped"


class IntensityType(str, Enum):
    rpe = "rpe"
    rir = "rir"
    percent_1rm = "percent_1rm"
    bodyweight = "bodyweight"
    none = "none"


class ProgressionRule(str, Enum):
    double_progression = "double_progression"
    linear_load = "linear_load"
    rpe_autoregulated = "rpe_autoregulated"
    none = "none"


class SetDone(Base):
    """One set of a logged exercise: its own reps (seconds for timed work) and weight."""

    reps: int | None = None
    weight_kg: float | None = None
    duration_seconds: int | None = None


class Actual(Base):
    """What was actually performed (from a logged session or pulled from Garmin): `sets`
    sets, the heaviest one's reps and weight, and each set's own when they differed."""

    sets: int | None = None
    reps: int | None = None
    weight_kg: float | None = None
    rpe: float | None = None
    rest_seconds: int | None = None  # rest actually taken after this set (Garmin rest step)
    duration_seconds: int | None = None  # how long the set lasted (a timed set / interval)
    # Sets of it the athlete skipped (live workout "Skip"), and why, when they said: the
    # coach reads both (athlete_state._did), and a reason can change the workouts ahead.
    skipped_sets: int | None = None
    skip_reason: str | None = None  # SKIP_REASONS
    # Whether the athlete liked doing it (the log screen's thumbs; None: not said). Saved
    # as an exercise like/dislike too (app/coach/exercise_taste.py), so plans follow it.
    liked: bool | None = None
    performed_at: datetime | None = None
    source: str = "manual"  # "manual" | "garmin"
    # Every set in order, when they weren't all the same (None: they were).
    each_set: list[SetDone] | None = None

    def every_set(self) -> list[SetDone]:
        """The sets one by one, whether or not they were all the same."""
        same = SetDone(reps=self.reps, weight_kg=self.weight_kg,
                       duration_seconds=self.duration_seconds)
        return self.each_set or [same] * max(1, self.sets or 1)


class Why(Base):
    """One step of the decision trace (DESIGN.md §10 rule book): the rule that fired, the
    athlete facts it used, and what it means in plain coaching language. The evidence
    behind `rule` is in the rule book (`GET /rulebook/rules/{rule}`), never in `text`."""

    rule: str  # rule id, e.g. "dose.hypertrophy.v1"
    kind: str  # what it decided: selection | dose | volume | rest | load | phase | split | ...
    text: str
    facts: dict[str, str | int | float | bool] = Field(default_factory=dict)
    # Which of the rule's `why` texts it is (None: the default one, or saved before this
    # was kept). With `facts` it lets `text` be written again in the reader's language.
    variant: str | None = None

    @field_serializer("text")
    def _text_for_reader(self, text: str, info: SerializationInfo) -> str:
        return i18n_content.why_text(self) if i18n_content.for_reader(info) else text


def set_why(trail: list[Why], entry: Why) -> None:
    """Put `entry` on a trace, replacing any earlier entry of the same kind and rule."""
    trail[:] = [w for w in trail if not (w.kind == entry.kind and w.rule == entry.rule)]
    trail.append(entry)


def drop_why(trail: list[Why], *kinds: str) -> None:
    trail[:] = [w for w in trail if w.kind not in kinds]


#: Equipment whose load is logged per implement, not as the pair's total.
PER_IMPLEMENT = ("dumbbell", "kettlebell")


#: Equipment used at a spot other people queue for (a machine, a cable station, a rack or
#: bench for the barbell): where "Taken?" in the live workout makes sense. Dumbbells,
#: kettlebells and bodyweight work can almost always be done with what's free.
SHARED_STATION = ("barbell", "cable", "machine")


def needs_station(exercise_id: str) -> bool:
    """Whether `exercise_id` is done at a shared station (SHARED_STATION). Unknown ids: no."""
    from app.data.exercise_db import get_catalog  # lazy: the catalog imports these models

    ex = get_catalog().get(exercise_id)
    return ex is not None and ex.equipment in SHARED_STATION


def to_have_ready(exercise_id: str) -> list[str]:
    """The equipment to have at hand before starting `exercise_id` (Exercise.to_have_ready).
    Unknown ids: none."""
    from app.data.exercise_db import get_catalog  # lazy: the catalog imports these models

    ex = get_catalog().get(exercise_id)
    return ex.to_have_ready if ex is not None else []


def equipment_of(exercise_id: str) -> str | None:
    """The catalog's equipment kind for `exercise_id` ("barbell", "dumbbell", …); None for
    an unknown id."""
    from app.data.exercise_db import get_catalog  # lazy: the catalog imports these models

    ex = get_catalog().get(exercise_id)
    return ex.equipment if ex is not None else None


def one_implement(exercise_id: str) -> bool:
    """Whether `exercise_id` is done with a single dumbbell or kettlebell (goblet squat,
    one-arm row): its weight reads "a 14 kg dumbbell". Unknown ids: no."""
    from app.data.exercise_db import get_catalog  # lazy: the catalog imports these models

    ex = get_catalog().get(exercise_id)
    return ex is not None and ex.one_implement and ex.equipment in PER_IMPLEMENT


def sides_take_turns(exercise_id: str) -> bool:
    """Whether `exercise_id` changes side at every rep (a walking lunge). Unknown ids: no."""
    from app.data.exercise_db import get_catalog  # lazy: the catalog imports these models

    ex = get_catalog().get(exercise_id)
    return ex is not None and ex.alternates


def can_add_weight(exercise_id: str) -> bool:
    """Whether `exercise_id` is bodyweight work people also do with a weight (Russian twist,
    pull-up). Unknown ids: no."""
    from app.data.exercise_db import get_catalog  # lazy: the catalog imports these models

    ex = get_catalog().get(exercise_id)
    return ex is not None and ex.can_add_weight


def load_per(exercise_id: str) -> str | None:
    """The implement a weight on `exercise_id` is per ("dumbbell" / "kettlebell"), or None
    when it is the whole load. Unknown ids (free-text ad hoc names) count as whole loads."""
    from app.data.exercise_db import get_catalog  # lazy: the catalog imports these models

    ex = get_catalog().get(exercise_id)
    return ex.equipment if ex is not None and ex.equipment in PER_IMPLEMENT else None


_OLD_START = re.compile(r"^Start ~([\d.]+) kg \(from your measured e1RM\)(?:; )?(.*)$", re.DOTALL)
#: What a swap used to leave in the notes, in the language it was made in.
_OLD_SWAP = re.compile(r"^(In place of|À la place de|Statt|Al posto di) ")


class ExerciseOption(Base):
    """Another exercise the athlete can do in a slot instead (DESIGN.md §5): the step below
    or above on the same ladder ("Too hard? Incline push-up")."""

    exercise_id: str
    display_name: str

    @field_serializer("display_name")
    def _name_for_reader(self, name: str, info: SerializationInfo) -> str:
        return i18n_content.exercise_name(self.exercise_id, name) if i18n_content.for_reader(info) else name


class Prescription(Base):
    """A prescribed exercise within a session."""

    id: str = Field(default_factory=new_id)
    exercise_id: str
    display_name: str
    sets: int = 3
    rep_low: int | None = None
    rep_high: int | None = None
    # Timed work: each set (each interval of a circuit) lasts this many seconds and ends on
    # time instead of on reps (a 60 s plank, 1 min of leg raises). Per side when `switch_sides`.
    # None with no rep range is a default-length hold (HOLD_SECONDS).
    work_seconds: int | None = None
    intensity_type: IntensityType = IntensityType.rir
    intensity_value: float | None = None  # e.g. RIR 2, or 75 (%1RM)
    tempo: str | None = None  # e.g. "3-1-1"
    # Rest between sets. For a superset / circuit it is the rest after each full round
    # (inside a round, `rest_after_seconds` of each exercise but the last is the gap).
    rest_seconds: int | None = None
    # Rest after this exercise's last set, before the next exercise starts (setup +
    # recovery). Inside a superset / circuit: the gap before the next exercise of the round
    # (0 = straight into it). None = last exercise of the session.
    rest_after_seconds: int | None = None
    # A rest the coach stated for this exercise ("30 s pause"), kept when rests are
    # re-derived. Solo exercise: rest between its sets. In a circuit: the rest after this
    # exercise before the next one of the round; on the circuit's last exercise, the rest
    # between rounds.
    rest_override_seconds: int | None = None
    progression: ProgressionRule = ProgressionRule.double_progression
    # Same tag on adjacent exercises ⇒ done back to back as one round: a superset (two) or
    # a circuit (three or more); `sets` is the number of rounds.
    superset_group: str | None = None
    per_side: bool = False
    notes: str | None = None
    actuals: list[Actual] = Field(default_factory=list)
    # A log correction after the fact (DESIGN.md §7): the athlete did another exercise in
    # this slot ("the row machine instead of the chest-supported row"). The slot now names
    # what was done; these keep what was planned, so the Garmin sets recorded under the
    # planned name still match it and deleting the log puts the plan back.
    planned_exercise_id: str | None = None
    planned_display_name: str | None = None
    # Garmin-pulled records a correction replaced with the athlete's numbers: kept, not
    # lost, so deleting the manual log restores them.
    replaced_actuals: list[Actual] = Field(default_factory=list)
    # An exercise added to the session when it was logged (not in the plan): deleting the
    # manual log removes it.
    added_in_log: bool = False
    # A short-term change of the programme (away with other equipment, app/coach/away.py;
    # a busy spell): the exercises this one stands in for while it lasts (exercise id ->
    # sets). The weekly checks count it as those, so going back to the full programme
    # isn't a jump.
    stands_for: dict[str, int] = Field(default_factory=dict)
    # The day a progress review last changed this exercise's sets here: the next review only
    # reads what was logged after it (adaptation.propose_medium_loop).
    reviewed_on: date_ | None = None

    @field_serializer("display_name")
    def _name_for_reader(self, name: str, info: SerializationInfo) -> str:
        return i18n_content.exercise_name(self.exercise_id, name) if i18n_content.for_reader(info) else name

    @field_serializer("planned_display_name")
    def _planned_name_for_reader(self, name: str | None, info: SerializationInfo) -> str | None:
        if name is None or not i18n_content.for_reader(info):
            return name
        return i18n_content.exercise_name(self.planned_exercise_id, name)
    # Why the planner chose this exercise and dose (decision trace, DESIGN.md §10).
    why: list[Why] = Field(default_factory=list)
    # The weight to start at (kg; per implement when `load_per` is set), when the coach knows
    # one, and where it comes from: "measured" (the athlete's history), "declared" (the usual
    # weight × reps they gave on "I know my weights") or "last_workout" (sets they logged in
    # this plan). See app/coach/start_loads.py.
    start_kg: float | None = None
    start_from: str | None = None
    # The weight to try when there is no starting weight: what they lifted last time in this
    # plan, else a first guess for this athlete (their body weight, sex, level, age); kept fresh by `start_loads.stamp_guesses`
    # whenever the plan is built, read or saved. Read it through `guess_kg`.
    first_guess_kg: float | None = None
    # A bodyweight exercise on a capability ladder (DESIGN.md §5): the step easier and the
    # step harder the athlete can switch to in the workout, when there is one they can do
    # with their kit.
    easier: ExerciseOption | None = None
    harder: ExerciseOption | None = None

    @model_validator(mode="before")
    @classmethod
    def _start_from_notes(cls, data: Any) -> Any:
        """Plans stored before `start_kg` existed said it in the notes ("Start ~40 kg (from
        your measured e1RM)"): read it into the field, and drop the jargon."""
        if isinstance(data, dict) and data.get("start_kg") is None:
            m = _OLD_START.match(str(data.get("notes") or ""))
            if m:
                rest = m.group(2)
                data = {**data, "start_kg": float(m.group(1)), "start_from": "measured",
                        "notes": rest or None}
        return data

    @field_validator("notes")
    @classmethod
    def _no_swap_in_notes(cls, notes: str | None) -> str | None:
        """Plans stored while a swap still wrote "In place of ..." here: leave it out (the
        trace has it)."""
        return None if notes and _OLD_SWAP.match(notes) else notes

    @model_validator(mode="after")
    def _sides(self) -> Prescription:
        """`per_side` is the exercise's own (the daily routine sets it for its moves): it
        follows any change of exercise, and plans stored before the catalog knew one is
        one-sided (a dumbbell side bend) say so too."""
        from app.data.exercise_db import get_catalog  # lazy: the catalog imports these models

        ex = get_catalog().get(self.exercise_id)
        if ex is not None and not ex.routine_only:
            object.__setattr__(self, "per_side", ex.unilateral)  # a plain one would come back here
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def switch_sides(self) -> bool:
        """A set done for time on one side, then as long on the other: the live workout counts
        down each. Not when the sides take turns (a walking lunge): that time is for both."""
        return self.per_side and is_timed(self) and not sides_take_turns(self.exercise_id)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def cue(self) -> str:
        """What to lift, in plain words, so no exercise shows with nothing to go on: the
        starting weight, a cue for choosing one, "Bodyweight", or a hold (app/models/effort)."""
        from app.models.effort import cue

        return cue(self)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def effort(self) -> str | None:
        """The effort target in plain words: "2–3 reps in reserve" (never "RIR 2")."""
        from app.models.effort import effort_words

        return effort_words(self)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def keep_moving(self) -> bool:
        """Short hard efforts on cardio: the time between sets is easy moving, not a rest
        (cardio.intervals_fat_loss.v1), so the app says "easy", never "rest"."""
        from app.models.effort import keeps_moving

        return keeps_moving(self)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def steady_cardio(self) -> bool:
        """Easy steady cardio (a brisk walk, the bike at an easy pace): moving more, not a
        set to do. After lifting, the app offers it once the workout is done instead of
        as an exercise in the live workout (cardio.weekly_minutes.v1)."""
        from app.models.effort import hard_effort, is_cardio

        return is_timed(self) and is_cardio(self) and not hard_effort(self)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def needs_weight(self) -> bool:
        """A weighted lift with no starting weight yet (its cue says how to pick one)."""
        from app.models.effort import needs_weight

        return needs_weight(self)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def guess_kg(self) -> float | None:
        """A first guess at the weight when nothing is known yet (load.first_guess.v2), worked
        out for the athlete: shown as a guess to start from, never as a measurement; None
        once there is a starting weight. Not worked out for anyone yet: the rule's defaults."""
        from app.coach.start_loads import first_guess

        if self.start_kg is not None:
            return None
        return self.first_guess_kg if self.first_guess_kg is not None else first_guess(self)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def load_per(self) -> str | None:
        """What a logged or forecast weight on this exercise counts: "dumbbell" or
        "kettlebell" = the weight of ONE implement (2 x 20 kg dumbbells -> 20 kg), never the
        pair's total; None = the whole load (barbell, machine, cable, bodyweight). Every
        weight in the app is compared only within its own exercise, so the convention just
        has to be the same each time; Garmin keeps whatever number is typed on the watch."""
        return load_per(self.exercise_id)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def one_implement(self) -> bool:
        """Done with ONE dumbbell or kettlebell (goblet squat, one-arm row): the weight is
        said as "a 14 kg dumbbell", since "per dumbbell" reads as holding two."""
        return one_implement(self.exercise_id)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def can_add_weight(self) -> bool:
        """Bodyweight work also done with a weight, and a weighted exercise done for time (a
        kettlebell swing in a circuit): the screens offer "Add weight", and the weight stays
        optional (never asked for, never guessed)."""
        from app.models.effort import is_bodyweight, is_cardio

        return can_add_weight(self.exercise_id) or (
            is_timed(self) and not is_bodyweight(self) and not is_cardio(self))

    @computed_field  # type: ignore[prop-decorator]
    @property
    def needs_station(self) -> bool:
        """Done at a spot others may be using (machine, cable, barbell rack or bench): the
        live workout offers "Taken?" on these only."""
        return needs_station(self.exercise_id)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def equipment(self) -> list[str]:
        """What to have at hand before starting it ("dumbbell", "bench"): the live workout
        says it for both exercises before two done back to back."""
        return to_have_ready(self.exercise_id)


class WarmUpStyle(Base):
    """What shapes a session's warm-up beyond its lifts, set by the planner from who the
    athlete is, and by the coach from what they say."""

    #: Total minutes; None: the rule's default for them.
    minutes: int | None = None
    #: The easy cardio to start with (catalog id); None: marching on the spot.
    cardio_id: str | None = None
    #: No cardio part (they get to the gym moving, or they keep skipping it).
    moves_only: bool = False
    older: bool = False
    low_impact: bool = False
    seated: bool = False
    after_birth: bool = False
    #: A short workout: the short warm-up, which the person's age doesn't lengthen.
    short: bool = False
    #: Minutes added for the day (a rough check-in, a cold start).
    extra_minutes: int = 0
    #: Shortened to the low end of its range (the athlete asked, or keeps skipping it).
    shortened: bool = False
    #: No warm-up for this workout (the athlete said so).
    skip: bool = False
    #: Whether heavy lifts get warm-up sets ("none": a short workout with no time left for
    #: them). "heavy" is kept for plans saved when lighter moderate lifts got one too.
    lighter: Literal["all", "heavy", "none"] = "all"


class WarmUpStep(Base):
    exercise_id: str
    name: str
    seconds: int
    per_side: bool = False
    kind: Literal["cardio", "move"] = "move"

    @field_serializer("name")
    def _name_for_reader(self, name: str, info: SerializationInfo) -> str:
        return i18n_content.exercise_name(self.exercise_id, name) if i18n_content.for_reader(info) else name


class WarmUp(Base):
    minutes: int
    steps: list[WarmUpStep] = Field(default_factory=list)
    why: list[Why] = Field(default_factory=list)


class LighterSet(Base):
    kg: float
    reps: int
    #: The rest after it: short before the next lighter set, longer before the first
    #: working set.
    rest_seconds: int = 0


class ChangeItem(Base):
    """One thing a plan change did to a workout, kept as facts so it reads in the reader's
    language (`SessionChange.lines`)."""

    # moved | skipped | unskipped | adjusted | swapped | added | removed | warm_up
    kind: str
    exercise_id: str | None = None
    name: str | None = None
    new_exercise_id: str | None = None
    new_name: str | None = None
    sets: tuple[int, int] | None = None  # (before, after)
    reps: tuple[str, str] | None = None  # ("8-10", "6-8")
    effort: Literal["easier", "harder"] | None = None
    day_from: date_ | None = None


class SessionChange(Base):
    """What the last change of this workout did (app/coach/change_log.py): the app says
    every change it makes, on the card that made it."""

    items: list[ChangeItem] = Field(default_factory=list)
    at: datetime = Field(default_factory=utcnow)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def lines(self) -> list[str]:
        """One plain line per exercise / move, in the current language."""
        from app.coach import change_log

        return change_log.lines(self.items)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def tag(self) -> str:
        """lighter | harder | moved | skipped | changed: the one word the workout row shows."""
        from app.coach import change_log

        return change_log.tag(self.items)


#: The focus of a workout of the mobility programme (app/coach/routine_programme.py).
LOOSEN_UP = "loosen_up"


class Session(Base):
    id: str = Field(default_factory=new_id)
    date: date_
    focus: str = "full_body"
    status: SessionStatus = SessionStatus.planned
    prescriptions: list[Prescription] = Field(default_factory=list)
    garmin_workout_id: int | None = None
    # A one-off session outside the planned schedule: an extra workout the athlete asked
    # the coach for, or one done on their own and logged after the fact (DESIGN.md §7).
    ad_hoc: bool = False
    # Why the session looks the way it does: day type, exercise count, supersets.
    why: list[Why] = Field(default_factory=list)
    # The provider activity (e.g. Garmin activity id) this session was matched to, so a
    # re-pull of the same activity never marks a second session done (DESIGN.md §9).
    activity_id: str | None = None
    # Provider activities the athlete said weren't this workout ("Mark as not done"): no
    # sync counts them as a plan workout again.
    not_activity_ids: list[str] = Field(default_factory=list)
    # Said once, on the next workout after the first logged one: "Weights set from your
    # last workout" (app/coach/start_loads.py).
    load_note: str | None = None
    # The plan week this workout was programmed for, when it was moved into another week
    # ("do next Monday's today"): its sets keep counting in that week's weekly totals, so
    # moving a workout neither makes its old week look like a sudden drop nor its new
    # week like a jump. None: the week it sits in.
    counts_in_week: int | None = None
    # Who the warm-up is for and what the athlete said about it (app/models/warm_up.py).
    # None: the usual warm-up.
    warm_up_style: WarmUpStyle | None = None
    #: The live workout's warm-up: done (True) or skipped (False); None when not known.
    #: Its lighter sets are never logged.
    warm_up_done: bool | None = None
    #: What the last plan change did to this workout (None: as built): the card that made
    #: the change lists it, and the Plan reads a moved day or a trip from it.
    change: SessionChange | None = None
    # The programme's own day and exercises, kept the first time the week writer
    # (app/coach/week_writer.py) places this workout: it always writes from these.
    base_date: date_ | None = None
    base_prescriptions: list[Prescription] | None = None
    #: How long it takes when its sets and rests don't say: a mobility workout keeps its own
    #: pace (app/coach/routine_programme.py).
    own_minutes: int | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def warm_up(self) -> WarmUp | None:
        """The general warm-up before the first lift (warmup.general.v1), worked out from
        the day's lifts; None when there is none today."""
        from app.models import warm_up

        return warm_up.general(self)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def lighter_sets(self) -> dict[str, list[LighterSet]]:
        """Lighter sets before the lifts that get them, by prescription id
        (warmup.lighter_sets.v1); worked out from the working weights each time."""
        from app.models import warm_up

        return warm_up.lighter_sets(self)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def warm_up_seconds(self) -> int:
        """How much of `estimated_minutes` the warm-up and lighter sets take."""
        from app.models import warm_up

        return warm_up.seconds(self)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def estimated_minutes(self) -> int:
        """The warm-up, working sets and every prescribed rest, rounded up to the minute."""
        if self.own_minutes:
            return self.own_minutes
        return -(-session_seconds(self) // 60)


# Time under load per set when a prescription has no explicit duration: ~4 s per rep, and
# a static hold (no rep range) is a 40 s set. Unilateral work counts both sides.
SECONDS_PER_REP = 4
HOLD_SECONDS = 40


def is_timed(p: Prescription) -> bool:
    """A set that ends on time (explicit work_seconds, or a hold with no rep range)."""
    return p.work_seconds is not None or (p.rep_low is None and p.rep_high is None)


def set_seconds(p: Prescription) -> int:
    if p.work_seconds is not None:
        work = p.work_seconds
    elif p.rep_low is None and p.rep_high is None:
        work = HOLD_SECONDS
    else:
        lo = p.rep_low or p.rep_high or 0
        hi = p.rep_high or lo
        work = SECONDS_PER_REP * ((lo + hi + 1) // 2)
    return work * (2 if (p.switch_sides if is_timed(p) else p.per_side) else 1)


def groups(prescriptions: list[Prescription]) -> list[list[Prescription]]:
    """A session's blocks in order: a single exercise, or a superset / circuit (adjacent
    exercises with the same `superset_group`, done back to back each round)."""
    out: list[list[Prescription]] = []
    for p in prescriptions:
        if out and p.superset_group and out[-1][-1].superset_group == p.superset_group:
            out[-1].append(p)
        else:
            out.append([p])
    return out


def session_seconds(session: Session, prescriptions: list[Prescription] | None = None) -> int:
    """The whole workout's time: the warm-up (app/models/warm_up.py) and the work
    (`estimate_session_seconds`); with `prescriptions`, as it would be with those."""
    from app.models import warm_up

    work = session.prescriptions if prescriptions is None else prescriptions
    return estimate_session_seconds(work) + warm_up.seconds(session, prescriptions)


def estimate_session_seconds(prescriptions: list[Prescription]) -> int:
    """Total session time from the prescription: every working set, the rest between sets
    (between rounds for a superset / circuit, plus the gaps inside each round) and the
    rest between exercises."""
    total = 0
    for group in groups(prescriptions):
        last = group[-1]
        if len(group) > 1:
            rounds = max(p.sets for p in group)
            inside = sum(set_seconds(p) for p in group)
            inside += sum(p.rest_after_seconds or 0 for p in group[:-1])
            total += rounds * inside
            total += (rounds - 1) * (last.rest_seconds or group[0].rest_seconds or 0)
        else:
            total += last.sets * set_seconds(last) + (last.sets - 1) * (last.rest_seconds or 0)
        total += last.rest_after_seconds or 0
    return total


class Week(Base):
    # 1-based within the block. A week holding only ad hoc sessions before the block
    # starts is a lead-in week: index 0 for the week just before week 1, -1 before that.
    index: int
    is_deload: bool = False
    note: str | None = None
    sessions: list[Session] = Field(default_factory=list)
    # Short stretching sessions on rest days (app/coach/mobility.py, mobility.stretches.v1):
    # apart from the workouts, so they never count as training days, weekly sets or
    # adherence, and moving one moves nothing else.
    mobility: list[Session] = Field(default_factory=list)
    # Brisk walks between the workouts (app/coach/walks.py, cardio.walks.v1), kept apart the
    # same way, and the minutes of walking this week aims for (None: no walks in this plan).
    walks: list[Session] = Field(default_factory=list)
    walk_minutes: int | None = None
    # The athlete asked for these minutes: last week's walking doesn't change them.
    walk_minutes_asked: bool = False


class NoveltyStatus(str, Enum):
    pending = "pending"  # shown on the block-start card, not answered yet
    kept = "kept"
    vetoed = "vetoed"  # swapped back at the athlete's request


class NewExercise(Base):
    """An exercise new to the athlete this block (DESIGN.md §10 novelty budget): why it came
    in (`need`), what it replaced, and whether the athlete kept or vetoed it."""

    exercise_id: str
    display_name: str
    # stalled | stale (an accessory run long enough) | gap (nothing they know fits the slot)
    # | undertrained | stretch | swap (offered after a veto)
    need: str
    text: str
    replaces_id: str | None = None
    replaces_name: str | None = None
    # Counts against the block's budget (a chosen change), unlike a gap the plan must fill.
    budgeted: bool = False
    status: NoveltyStatus = NoveltyStatus.pending

    @field_serializer("display_name")
    def _name_for_reader(self, name: str, info: SerializationInfo) -> str:
        return i18n_content.exercise_name(self.exercise_id, name) if i18n_content.for_reader(info) else name

    @field_serializer("replaces_name")
    def _replaced_for_reader(self, name: str | None, info: SerializationInfo) -> str | None:
        if name is None or not i18n_content.for_reader(info):
            return name
        return i18n_content.exercise_name(self.replaces_id, name)


class ForecastWeek(Base):
    """One week of a lift forecast: the expected e1RM band, and the same band as the weight
    to expect for the forecast's rep target ("26 kg × 10, likely 24-28")."""

    index: int  # the block week (Week.index)
    deload: bool = False  # a deload week holds: no gain expected, not a test of the band
    low: float
    mid: float
    high: float
    weight_low: float
    weight_mid: float
    weight_high: float


class LiftForecast(Base):
    """A block's forecast for one key lift (DESIGN.md §9 forecasts): deterministic, from the
    athlete's own rate of gain on the lift (else a prior by training age), adjusted for
    adherence and the block's volume change. Only lifts with logged weights get one."""

    exercise_id: str
    display_name: str
    pattern: str | None = None
    reps: int  # the rep target the weights are given for (bottom of the range)
    rir: float = 0.0  # ... with this many reps in reserve (the prescription's target)
    basis: str  # own | prior | blend: where the weekly rate came from
    rate_pct_per_week: float  # expected e1RM gain per training week, % of baseline
    baseline_e1rm: float  # the logged e1RM before the block (week 1 starts lower after a break)
    last_logged: date_ | None = None
    points: int = 0  # weeks of history behind the athlete's own rate
    weeks: list[ForecastWeek] = Field(default_factory=list)
    why: list[Why] = Field(default_factory=list)

    @field_serializer("display_name")
    def _name_for_reader(self, name: str, info: SerializationInfo) -> str:
        return i18n_content.exercise_name(self.exercise_id, name) if i18n_content.for_reader(info) else name


class ShownWorkout(Base):
    """A workout of the first week someone saw before signing in (app/coach/first_week.py)."""

    weekday: int = Field(ge=0, le=6)  # 0 = Monday
    exercises: list[str] = Field(min_length=1, max_length=12)  # exercise ids, in order


class SetupQuestion(Base):
    """A question that would make the programme fit better, with the answers to tap."""

    ask: str
    answers: list[str] = Field(default_factory=list)


class CheckIn(Base):
    """A question the coach asked on its own at a checkpoint of the plan (app/coach/
    check_ins.py): after the first week, when workouts are missed, when recovery or a lift
    drifts, and when the lighter last week starts. `answer` is what the athlete said, as
    typed values the plan can act on (check_ins.ANSWER_VALUES)."""

    id: str = Field(default_factory=new_id)
    kind: str  # first_week | missed | recovery | behind | moving | end_of_plan | setup
    asked_on: date_
    question: str
    #: What the question was about: the lift, how many workouts were missed.
    facts: dict[str, str | int] = Field(default_factory=dict)
    answer: dict[str, str] = Field(default_factory=dict)
    #: The athlete's own words (start of them), when they typed rather than tapped.
    said: str | None = None
    answered_on: date_ | None = None
    #: The change the answer called for has been put on a card (offered once).
    offered: bool = False
    #: A setup question (app/coach/programme_jobs.py): its answers to tap, and the ones to
    #: ask after it.
    choices: list[str] = Field(default_factory=list)
    then: list[SetupQuestion] = Field(default_factory=list)


class Block(Base):
    """A mesocycle: a goal-coherent span of weeks with a progression model."""

    id: str = Field(default_factory=new_id)
    name: str
    goal: str
    progression: ProgressionRule = ProgressionRule.double_progression
    weeks: list[Week] = Field(default_factory=list)
    # Block-level decisions: goal band, schedule, progression, deload, ramp, novelty.
    why: list[Why] = Field(default_factory=list)
    # The exercises new to the athlete this block, for the block-start card (keep / veto).
    novelty: list[NewExercise] = Field(default_factory=list)
    # Expected progress on 3-5 key lifts, made when the block is built (app/coach/forecast.py).
    forecasts: list[LiftForecast] = Field(default_factory=list)
    # The block-end review (predicted vs happened) has been posted to the coach chat.
    forecast_reviewed: bool = False
    # What they typed when they set up, with their answers to the coach's questions: the
    # programme is written from it (app/coach/programme_writer.py).
    asked: str = ""
    # The questions the coach asked at checkpoints of this plan, oldest first.
    check_ins: list[CheckIn] = Field(default_factory=list)
    # The plan's end was acted on: the next plan built, or the athlete asked if they want
    # it (app/coach/next_plan.py). Once.
    ended_noted: bool = False
    # The length the plan-length rules chose, without a lead-in or ramp-up week
    # (app/coach/plan_length.py); the next plan's length starts from it. None: built before.
    base_weeks: int | None = None


class EventIntensity(str, Enum):
    easy = "easy"
    moderate = "moderate"
    hard = "hard"


class DayNote(Base):
    """Something the athlete said about their days ("I can't train Friday"), in their
    words, with the day they said it: what the week writer writes the weeks from."""

    said: str
    on: date_


class PlannedEvent(Base):
    """A commitment ahead that the plan works around (DESIGN.md §9 planned events): a
    sport ("bouldering Wednesday", 90 min, hard), or a stretch the athlete can't train
    (`unavailable`: travel, illness, a wedding). `muscles` are the ones it loads (the same
    sport map `athlete_state` reads Garmin activities with); the written weeks keep lifting
    for them 48 h away. `series` ties together the weekly copies of a recurring event
    (one id per "every Wednesday"); the recurring pattern itself is a declared schedule
    trait the planner builds the next block around (`recurring_events`)."""

    id: str = Field(default_factory=new_id)
    date: date_
    # Last day of a multi-day event (travel Friday to Sunday); None = one day.
    end_date: date_ | None = None
    activity: str = "event"
    minutes: int | None = None
    intensity: EventIntensity = EventIntensity.moderate
    muscles: list[str] = Field(default_factory=list)
    unavailable: bool = False
    series: str | None = None
    note: str | None = None
    # Something the athlete wants to be at their best for (a race, a competition, a test):
    # the next plan ends on it, with a lighter last week (block.length.event.v1).
    peak: bool = False
    # Away, still training (app/coach/away.py): the equipment they will have there
    # (`["body only"]` for none). None = not an away stretch.
    equipment: list[str] | None = None
    # Short on time those days (app/coach/days.py): the longest a workout may take, in
    # minutes. None = their usual time.
    max_minutes: int | None = None
    created_at: datetime = Field(default_factory=utcnow)

    def days(self) -> list[date_]:
        from datetime import timedelta

        last = max(self.end_date or self.date, self.date)
        return [self.date + timedelta(days=i) for i in range((last - self.date).days + 1)]

    def covers(self, day: date_) -> bool:
        return self.date <= day <= max(self.end_date or self.date, self.date)


class KeepStretch(Base):
    """A busy stretch where the plan keeps what they've built (app/coach/life_stretch.py):
    a few short workouts a week until they go back to full training."""

    since: date_
    #: Workouts a week it keeps (maintenance.keep_built.v1).
    per_week: int = 2
    #: The workouts it shortened (session ids): their programme version
    #: (`Session.base_prescriptions`) comes back with full training.
    kept: list[str] = Field(default_factory=list)
    #: The workouts it made rest days (session ids): they come back with full training.
    dropped: list[str] = Field(default_factory=list)


class Plan(Base):
    """The source of truth. Versioned + diffable: chat edits and auto-adaptations are
    applied as diffs that bump `version`; the calendar and Garmin sync render from this."""

    id: str = Field(default_factory=new_id)
    user_id: str = SINGLE_USER_ID
    title: str
    discipline: Discipline = Discipline.strength
    blocks: list[Block] = Field(default_factory=list)
    # Commitments ahead the plan works around (DESIGN.md §9 planned events).
    events: list[PlannedEvent] = Field(default_factory=list)
    # What the athlete said about their days, oldest first (app/coach/week_writer.py).
    day_notes: list[DayNote] = Field(default_factory=list)
    version: int = 1
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    # The athlete was told once that their logged sets now set the next weights.
    load_note_told: bool = False
    # Weekdays (0 = Monday) the athlete said they're tired on: a session on one has a set
    # fewer per lift, kept when sessions move (app/coach/lighter_day.py).
    lighter_weekdays: list[int] = Field(default_factory=list)
    # "I'm sick" since this day (app/coach/life_stretch.py): nothing is moved or asked
    # until they're better. None: not sick.
    sick_since: date_ | None = None
    # A busy stretch keeping what they've built (app/coach/life_stretch.py). None: full
    # training.
    keep: KeepStretch | None = None

    @model_validator(mode="before")
    @classmethod
    def _originals_to_base(cls, data: Any) -> Any:
        """Plans saved earlier kept a trip's or a busy stretch's workouts as they were
        (`originals`): those become the workouts' programme version, the one copy kept."""
        if not isinstance(data, dict):
            return data
        kept: dict[str, list] = {}
        keep = data.get("keep")
        for e in [*(data.get("events") or []), keep]:
            if isinstance(e, dict) and isinstance(e.get("originals"), dict):
                for sid, rx in e.pop("originals").items():
                    kept.setdefault(sid, rx)
                    if e is keep:
                        e.setdefault("kept", []).append(sid)
        if not kept:
            return data
        for b in data.get("blocks") or []:
            for w in (b.get("weeks") or []) if isinstance(b, dict) else []:
                for x in (w.get("sessions") or []) if isinstance(w, dict) else []:
                    if isinstance(x, dict) and x.get("id") in kept \
                            and x.get("base_prescriptions") is None:
                        x["base_prescriptions"] = kept[x["id"]]
                        x.setdefault("base_date", x.get("date"))
        return data

    def all_sessions(self) -> list[Session]:
        """The workouts (not the mobility sessions: `mobility_sessions`)."""
        return [s for b in self.blocks for w in b.weeks for s in w.sessions]

    def mobility_sessions(self) -> list[Session]:
        return [s for b in self.blocks for w in b.weeks for s in w.mobility]

    def walk_sessions(self) -> list[Session]:
        return [s for b in self.blocks for w in b.weeks for s in w.walks]

    def find_session(self, session_id: str) -> Session | None:
        """A workout, a mobility session or a walk, by id."""
        return next((s for s in [*self.all_sessions(), *self.mobility_sessions(),
                                 *self.walk_sessions()]
                     if s.id == session_id), None)

    def start_date(self) -> date_ | None:
        """Date of the first planned (non ad hoc) session: when the block itself starts."""
        dates = [s.date for s in self.all_sessions() if not s.ad_hoc]
        return min(dates) if dates else None
