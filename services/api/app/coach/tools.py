"""Chat tools — the tool-driven chat spine (DESIGN.md §8).

The model drives the conversation through these five tools; every side effect is
executed **server-side** by `execute_tool` and the result is fed back to the model:

* `get_plan`            — read the active plan (upcoming sessions with doses, minutes and
                          weekly hard sets per muscle)
* `find_exercises`      — catalog exercises that suit the athlete, by muscle/pattern/name
* `get_profile`         — read the full AthleteProfile (traits + declared fields + planning
                          inputs); the answer to "what do you know about me?"
* `get_training_history` — per-exercise detail behind the profile's aggregates (sessions,
                          sets, best recent set, e1RM), weekly sets per pattern, recent runs
* `get_forecast`        — the block's per-lift forecast bands vs what was lifted, causes of
                          a lift falling behind, and the block-end review (§9 forecasts)
* `propose_plan_change` — propose a typed PlanDiff (including free-form session edits:
                          set_exercises / add_exercise / adjust / remove); validated on a COPY by the safety
                          validator and returned as a *preview* (never persisted here);
                          the client commits it via POST /plans/{id}/adapt/apply, which
                          re-validates and persists behind a version check
* `explain`             — why the plan / a session / an exercise is as it is, read from
                          the decision trace; or the profile + plan report (no mutation)
* `log_session`         — record Actuals (a Plan mutation, persisted version-checked)
* `log_extra_workout`   — record a workout done outside the plan (free-text exercise
                          names resolved to the catalog) as a done ad hoc session
* `correct_logged_workout` — correct a done session's log (exercise really done, numbers,
                          skipped/added exercise), matched watch workouts too
* `record_exercise_preference` — declared exercise likes/dislikes for future picks

"The LLM proposes; the validator disposes" — the model chooses exercises and doses, the
server screens and validates them, and the model never writes the plan directly.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field, ValidationError

from app import clock, i18n
from app.coach import (
    adaptation,
    athlete_state,
    card_words,
    events,
    explain,
    live_workout,
    output_guard,
    pending_proposal,
    plan_service,
    red_flags,
    safety,
    session_edit,
    session_log,
    structured_profile,
)
from app.coach.schemas import (
    WEIGHT_KG_HELP,
    ActualIn,
    LoggedReps,
    LoggedRpe,
    LoggedSeconds,
    LoggedSets,
    LoggedWeight,
)
from app.data.exercise_db import ExerciseCatalog
from app.data.repository import PlanNotFoundError, PlanVersionConflict, Repository
from app.models import Actual, DiffOpType, Plan, TraitStatus
from app.models.plan import LOOSEN_UP

if TYPE_CHECKING:
    from app.coach import week_jobs

logger = logging.getLogger("alpeak.tools")


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: type[BaseModel]

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": compact_schema(self.schema.model_json_schema()),
        }


def compact_schema(node):
    """Pydantic's JSON schema without the boilerplate the model gains nothing from: titles,
    empty defaults, number bounds (validated on the server anyway) and `anyOf [X, null]`
    for an optional field (X alone). Every tool schema is sent with every model call;
    no word of the descriptions changes."""
    if isinstance(node, list):
        return [compact_schema(n) for n in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key == "title" and isinstance(value, str):
            continue
        if key == "default" and value in (None, "", False, []):
            continue  # not in `required` already says it may be left out
        if key in ("minimum", "maximum", "maxLength") and isinstance(value, (int, float)):
            continue  # the server validates the numbers; the model doesn't need the bounds
        out[key] = compact_schema(value) if key != "properties" else {
            name: compact_schema(prop) for name, prop in value.items()}
    options = out.get("anyOf")
    if isinstance(options, list) and len(options) == 2 and {"type": "null"} in options:
        inner = next(o for o in options if o != {"type": "null"})
        del out["anyOf"]
        out = {**inner, **out}
    return out


class GetPlanArgs(BaseModel):
    week: int | None = Field(
        default=None,
        description="optional: show this week of the block in full (default: the next two "
        "weeks in full, later sessions in short)",
    )


class ExerciseSearch(BaseModel):
    muscle: str = ""
    pattern: str = ""
    query: str = ""


class FindExercisesArgs(BaseModel):
    muscle: str = Field(
        default="", description="primary muscle, e.g. 'biceps', 'shoulders', 'triceps'"
    )
    pattern: str = Field(
        default="",
        description="movement pattern: squat | hinge | lunge | horizontal_push | "
        "vertical_push | horizontal_pull | vertical_pull | isolation | core | carry",
    )
    query: str = Field(default="", description="words in the name, e.g. 'lateral raise'")
    limit: int = Field(default=12, ge=1, le=30)
    searches: list[ExerciseSearch] = Field(
        default_factory=list, max_length=6,
        description="several searches in one call (e.g. one for biceps, one for triceps), "
        "instead of calling this tool again for each")


class GetProfileArgs(BaseModel):
    pass


class ProposePlanChangeArgs(BaseModel):
    """Propose a typed plan change. Ops address real session/prescription ids from the
    get_plan context; `action` is set_exercises | add_exercise | adjust | remove | swap |
    ease | harder | skip_session | move | add_session | warm_up | stretches | hard_efforts."""

    ops: list[adaptation.ShortLoopOp] = Field(default_factory=list)
    scope: str = "session"  # "session" | "block"
    rationale: str = Field(default="", description=(
        "one short line to the athlete ('you'): why, in their terms; no app internals"))
    reply: str = ""
    as_asked: bool = Field(default=False, description=(
        "true when the athlete named this change themselves (the day a workout moves to, "
        "the exercise, the sets); false when they left how to you ('make Thursday harder'). "
        "Their own change goes in even when it strains the week, with a heads-up; your own "
        "picks must pass the plan checks"))
    days: list[date] = Field(default_factory=list, description=(
        "the days whose workouts the athlete asked to change, as YYYY-MM-DD (today, "
        "tomorrow, a weekday they named, now or in their last messages); empty when they "
        "named none"))
    every_week: bool = Field(default=False, description=(
        "true when they asked for it every week or from now on, not only on those days"))
    asked_for: list[str] = Field(default_factory=list,
                                 description=adaptation.ASKED_FOR_HELP)


class ExplainArgs(BaseModel):
    question: str = ""
    about: str = Field(
        default="",
        description="'plan' (why the plan, a session or an exercise looks as it does) or "
        "'profile' (what you know about the athlete); empty = both",
    )
    session_id: str = Field(default="", description="optional: the session asked about")
    prescription_id: str = Field(default="", description="optional: the exercise asked about")
    exercise: str = Field(default="", description="optional: the exercise as the athlete "
                          "named it ('squats'), when you don't have its prescription_id")
    day: str = Field(default="", description="optional: the day as the athlete said it "
                     "('monday', 'tomorrow')")
    evidence: bool = Field(default=False, description="true only when the athlete asks "
                           "what the research says: adds the claims and sources")


class LogSessionArgs(BaseModel):
    session_id: str
    entries: list[ActualIn] = Field(default_factory=list)
    mark_done: bool = True
    said: str = Field(default="", description=(
        "for a workout before yesterday or one a device recorded: the athlete's words in "
        "THIS message that ask for it (or their yes to your question), copied exactly"))


class ExtraExerciseIn(BaseModel):
    name: str = Field(description="exercise name as the athlete said it, e.g. 'lat pulldowns'")
    sets: LoggedSets = None
    reps: LoggedReps = None
    weight_kg: LoggedWeight = Field(default=None, description=WEIGHT_KG_HELP)
    rpe: LoggedRpe = None
    seconds: LoggedSeconds = Field(
        default=None, description="timed work: seconds per set (a 60 s plank), not reps"
    )


class LogExtraWorkoutArgs(BaseModel):
    day: str = Field(
        default="",
        description="when it was done, as the user said it: 'yesterday', 'today', a "
        "weekday ('tuesday'). The server works out the date.",
    )
    date: str = Field(default="", description="YYYY-MM-DD, only if the user gave a date")
    exercises: list[ExtraExerciseIn] = Field(default_factory=list)


class CorrectLogArgs(BaseModel):
    day: str = Field(
        default="",
        description="the day of the workout as the athlete said it ('today', 'yesterday', "
        "'tuesday'); empty = today. The server finds the session.",
    )
    session_id: str = Field(default="", description="optional: the session's id, if you have it")
    exercise: str = Field(
        default="",
        description="the planned exercise to correct, as it appears in the session or as "
        "the athlete named it ('chest-supported row'); empty with add=true",
    )
    prescription_id: str = Field(default="", description="optional: its id, if you have it")
    done_instead: str = Field(
        default="",
        description="the exercise they actually did in its place, as they named it "
        "('row machine'); with add=true, the exercise they did on top of the plan",
    )
    sets: LoggedSets = None
    reps: LoggedReps = None
    weight_kg: LoggedWeight = Field(default=None, description=WEIGHT_KG_HELP)
    rpe: LoggedRpe = None
    seconds: LoggedSeconds = Field(default=None, description="timed work: seconds per set")
    not_done: bool = Field(default=False, description="true when they skipped this exercise")
    said: str = Field(default="", description=(
        "for a workout before yesterday or one a device recorded: the athlete's words in "
        "THIS message that ask for this change (or their yes to your question), copied "
        "exactly"))
    add: bool = Field(default=False, description="true for an exercise done on top of the plan")
    prefers_it: bool = Field(
        default=False,
        description="true when they said they like what they did better than the planned "
        "exercise ('I prefer the row machine, the chest-supported row feels unstable'): "
        "also records that preference for future plans",
    )
    reason: str = Field(default="", description="their reason, in a few words, if they gave one")


class ExercisePreferenceArgs(BaseModel):
    prefer: list[str] = Field(
        default_factory=list, description="exercises they like / want more, as they named them")
    avoid: list[str] = Field(
        default_factory=list,
        description="exercises they dislike or would rather not get (not a hard 'never')")
    reason: str = Field(default="", description="their reason, in a few words, if they gave one")


class ClearLimitationArgs(BaseModel):
    region: str = Field(
        description="the body region the athlete says is fine again, as stored: e.g. "
        "'knee', 'lower back', 'shoulder' (see known_injuries / sore regions)"
    )
    said: str = Field(default="", description=(
        "the athlete's words in THIS message saying it's fine (or their yes to your "
        "question), copied exactly"))


class PlanEventArgs(BaseModel):
    activity: str = Field(
        description="what it is, in the athlete's words: 'bouldering', 'football match', "
        "'ski trip', 'travel', 'sick'"
    )
    day: str = Field(
        default="",
        description="the day as the athlete said it: 'wednesday', 'tomorrow', 'next friday'. "
        "The server works out the date.",
    )
    date: str = Field(default="", description="YYYY-MM-DD, only if the athlete gave a date")
    end_day: str = Field(
        default="", description="last day of a stretch of days ('sunday'), else empty"
    )
    minutes: int | None = Field(default=None, description="how long, if they said")
    intensity: str = Field(default="", description="easy | moderate | hard, if they said")
    unavailable: bool = Field(
        default=False,
        description="true when they can't train at all then (travel, illness, a wedding)",
    )
    every_week: bool = Field(
        default=False, description="true for a weekly habit ('I boulder every Wednesday')"
    )
    muscles: list[str] = Field(
        default_factory=list,
        description="only if they said what it loads ('legs', 'back', 'grip'); else empty "
        "and the server uses its sport map",
    )
    peak: bool = Field(
        default=False,
        description="true when it's something they want to be at their best for: a race, a "
        "competition, a fitness test, a big hike. Their next plan then ends on that day "
        "with a lighter last week. Not for an ordinary game or session.",
    )
    max_minutes: int | None = Field(
        default=None,
        description="only when they'll have less time than usual those days and still "
        "want to train ('only 30 minutes a day next week'): the longest a workout may take. "
        "The workouts in those days get shorter to fit, the usual ones come back after.",
    )
    away_equipment: str = Field(
        default="",
        description="only when they'll be away for some days and still want to train there: "
        "what they'll have, one of nothing | dumbbells | bands | kettlebell | "
        "full_gym, or unknown when they didn't name it (\"limited equipment\", \"a hotel "
        "gym\"): the server then asks them. The workouts in those days change to fit it, "
        "and the usual ones come back after. Empty otherwise.",
    )


class CancelEventArgs(BaseModel):
    activity: str = Field(default="", description="the event's activity words")
    day: str = Field(default="", description="its day as the athlete said it")
    every_week: bool = Field(default=False, description="remove every week of a weekly one")


#: Where someone feels it, for the mobility programme (app/coach/routine_moves.py).
RoutineArea = Literal["neck", "shoulder", "upper_back", "low_back", "hip", "knee", "ankle", "hand"]


class ChangeRoutineArgs(BaseModel):
    where: list[RoutineArea] | None = Field(default=None, description=(
        "everywhere they feel stiff or sore, the ones already there included; an empty list = "
        "all over; left out = no change"))
    minutes: Literal[3, 5, 8, 10] | None = Field(default=None, description="how long each one is")
    plan_around: list[Literal["no_floor", "seated", "bones", "bendy", "balance"]] | None = Field(
        default=None, description=(
            "everything to plan around, the ones already there included: no_floor nothing down "
            "on the floor, seated does it sitting, bones osteoporosis or weak bones, bendy very "
            "flexible joints, balance loses their balance easily"))


class ChangeWalksArgs(BaseModel):
    day: str = Field(default="", description="the walk's day as the athlete said it "
                     "('today', 'yesterday', 'thursday'); empty = today")
    walked_minutes: int | None = Field(default=None, ge=1, le=600, description=(
        "they walked this long that day; the planned minutes when they only said it's done"))
    move_to: str = Field(default="", description="the day it moves to, as they said it")
    skip: bool = Field(default=False, description="leave that day's walk out")
    weekly_minutes: int | None = Field(default=None, ge=10, le=600, description=(
        "the walking minutes a week they want from now on"))


class HealthConcernArgs(BaseModel):
    kind: str = Field(description=red_flags.MODEL_KINDS)
    quote: str = Field(description="the athlete's exact words in this message that say it")


class GetTrainingHistoryArgs(BaseModel):
    exercise: str = Field(
        default="",
        description="optional: only exercises whose name contains this, e.g. 'bench' or 'deadlift'",
    )
    weeks: int = Field(default=12, ge=1, le=52, description="how many weeks back to look")


class GetForecastArgs(BaseModel):
    pass


TOOLS: list[ToolSpec] = [
    ToolSpec(
        "get_plan",
        "Read the athlete's active plan: the upcoming sessions with each exercise's id, "
        "dose (sets×reps @RIR, or sets×seconds for timed work, with any stated rest), movement pattern, muscles and equipment, each session's "
        "estimated minutes, and hard sets per muscle per week (with the validator's "
        "limits). The plan summary already lists the coming week's workouts with their "
        "minutes, session ids, exercise ids and doses: call this only for a later week "
        "or the weekly sets per muscle.",
        GetPlanArgs,
    ),
    ToolSpec(
        "find_exercises",
        "List catalog exercises that suit the athlete (their equipment, injuries and level "
        "already applied), by primary muscle, movement pattern or name words; for several "
        "kinds at once, put them all in `searches` in one call. Use the exact names it "
        "returns when you add or swap in an exercise.",
        FindExercisesArgs,
    ),
    ToolSpec(
        "get_profile",
        "Read the athlete's full AthleteProfile: every trait (key, value, source, "
        "confidence, status, evidence, recency), the declared intake fields, and the "
        "derived planning inputs. Call this whenever the user asks what you know about "
        "them (\"what's my profile?\", \"what do you know about me?\", \"what have you "
        "learned from my workouts?\") and summarize it in plain language.",
        GetProfileArgs,
    ),
    ToolSpec(
        "get_training_history",
        "Read the athlete's raw training history over the last N weeks (default 12): per "
        "exercise the sessions, sets, last time done, best recent set and its e1RM; weekly "
        "sets per movement pattern; and recent runs/rides/other activities. The profile only "
        "holds aggregates — call this for questions about a specific lift or what they "
        "actually did (\"how's my bench going?\", \"when did I last deadlift?\", \"what "
        "have I been training?\").",
        GetTrainingHistoryArgs,
    ),
    ToolSpec(
        "get_forecast",
        "Read the block's forecast for its key lifts (expected e1RM band per week and the "
        "weight to expect for the rep target, computed from the athlete's own rate of gain), "
        "where each lift stands against it now (ahead / inside / below, and for a lift below "
        "for 2+ weeks the visible cause: missed sessions, sleep, HRV, sport outside the plan), "
        "and the block-end review once the block is over. Call it for \"am I on track?\", "
        "\"what should I lift by week 4?\", \"why am I stalling?\". The numbers are the "
        "server's: quote them, never make up a forecast.",
        GetForecastArgs,
    ),
    ToolSpec(
        "propose_plan_change",
        # Field descriptions carry the details (set_exercises lists, timed work, circuits,
        # apply_to, day): each rule is said once, since every call sends all of it.
        "Propose a change to the plan; you decide what the sessions should contain. "
        "Only what the athlete asked for: when they ask for a change without saying what, "
        "or for an extra workout without a day, ask in one short line first. When they "
        "list the steps of a block, put each in with the dose they gave, even one the "
        "workout already has elsewhere. "
        "Actions: set_exercises reshapes one session (use it for any change of emphasis: "
        "\"more arms\", \"shorter\", \"no machines\", \"heavier\"); add_exercise; adjust; "
        "remove; swap (swap_to = catalog name); ease / harder (RIR by one); skip_session; "
        "move; add_session (a one-off extra workout); warm_up (the warm-up before a workout's "
        "lifts: skip, shorter, longer, moves only, or back to normal); stretches (a few "
        "stretches closing every workout still to do, or taken out); hard_efforts (a few "
        "minutes of short hard efforts at the end of some workouts still to do, or back to "
        "easy cardio). One op of those two changes every workout left. Timed work uses work_seconds, not "
        "reps. The server screens every exercise for the athlete, fills numbers you leave "
        "out and validates the whole plan; a change that passes is saved to the plan when "
        "you reply (no confirm step; the athlete can undo it). When `dropped` or "
        "`blocked_why` say what didn't pass, adjust and propose again. Put the whole change "
        "in one call: a later call this turn replaces it. Never "
        "invent ids. `rationale` is the card's one line of why, to the athlete as 'you', in "
        "their terms (\"You prefer dumbbells, so the barbell lifts become dumbbell ones.\"): "
        "never 'the athlete', quotes around names, the app's workings (catalog, ids, tools, "
        "an exercise not found) or a list of the changes (the card lists them).",
        ProposePlanChangeArgs,
    ),
    ToolSpec(
        "explain",
        "Why the plan, a session or an exercise is the way it is (\"why squats on "
        "Monday?\", \"why 3 sets?\", \"why so much rest?\", \"why this block?\"): returns "
        "the reasons the planner recorded when it built it, so answer from those, not from "
        "your own guess. Name the exercise and/or day as the athlete said them if you "
        "don't have the id. Also answers what you know about the athlete (about="
        "'profile') with the plan's safety report. Read-only.",
        ExplainArgs,
    ),
    ToolSpec(
        "log_session",
        "Record what the athlete actually did in a session (sets/reps/weight/RPE per "
        "prescription id) and optionally mark the session done. This mutates the plan "
        "(version-checked).",
        LogSessionArgs,
    ),
    ToolSpec(
        "log_extra_workout",
        "Record a workout the athlete did outside the plan (on their own, not in the app) "
        "on a past day or today: give the day as they said it ('yesterday', 'tuesday') and each exercise as they named it, with "
        "sets/reps/weight/RPE only if they said them. It's saved as a done extra session "
        "so volume, recovery and the profile count it. Don't use it for a session that's "
        "already in the plan (use log_session).",
        LogExtraWorkoutArgs,
    ),
    ToolSpec(
        "correct_logged_workout",
        "Correct what a workout already done records, including one matched from a connected app: "
        "they did another exercise in a slot (\"I did the row machine instead of the "
        "chest-supported row\": exercise + done_instead), other numbers (\"it was 4x10 at "
        "30 kg\", \"35 kg not 30\": sets/reps/weight_kg, only what they said; the rest "
        "stays as recorded), skipped one (not_done), or did one on top (add + "
        "done_instead). Give the day as they said it (default today); the server finds "
        "the session and the exercise. Saved at once, no card; one call per exercise. If "
        "they said they like the exercise they did better, set prefers_it. Watch data "
        "stays consistent: the watch's sets count once, under what was really done.",
        CorrectLogArgs,
    ),
    ToolSpec(
        "record_exercise_preference",
        "Save an exercise preference the athlete states (\"I prefer the row machine over "
        "the chest-supported row\", \"I don't like lunges\"): `prefer` is picked first in "
        "future plans and find_exercises, `avoid` stays out of automatic picks unless they "
        "ask for it. Not for a hard 'never' (that's the profile's never-list).",
        ExercisePreferenceArgs,
    ),
    ToolSpec(
        "clear_limitation",
        "Forget an injury or sore area the athlete says is better now (\"my knee is fine "
        "again\", \"the back stiffness is gone\"): it stops being protected in planning and "
        "edits. Only on their word; never on your own guess, and never when they report "
        "pain or soreness there: keep it protected and propose_plan_change instead.",
        ClearLimitationArgs,
    ),
    ToolSpec(
        "plan_event",
        "Record something coming up that the plan should work around: a sport or activity "
        "(\"bouldering Wednesday evening\", \"football match Saturday\"), or days the "
        "athlete can't train (\"travelling Friday to Sunday\", \"sick until Thursday\": "
        "unavailable=true), or days away they still train with other equipment (\"at my "
        "parents' with no equipment 23 to 28 Dec\": away_equipment). One workout done "
        "differently (time, place) is no event: change it with propose_plan_change. Give the day as they said it; the server works out the dates, "
        "and the weeks are written again around everything they said about their days, in "
        "the background (the result comes in the chat with Undo). Don't move sessions "
        "yourself for an event. "
        "Each call covers only the days the athlete names now: a day off inside a trip already "
        "saved (\"I can't train on the 19th\") is a call for that day alone, and the trip's "
        "other days stay as they were. Call it even when no workout falls on those days (the "
        "app keeps the day for later changes), and when they correct what they'll have on "
        "days already saved. Call it straight away with what they said: never ask "
        "them for dates or equipment first (the server asks when it needs to). Your reply "
        "text is replaced by the server's when this tool succeeds.",
        PlanEventArgs,
    ),
    ToolSpec(
        "cancel_event",
        "Remove a planned event the athlete says is off (\"bouldering is cancelled\"); "
        "the weeks are written again without it.",
        CancelEventArgs,
    ),
    ToolSpec(
        "change_walks",
        "The brisk walks on their plan (get_plan `walks`): record one they did, on any past "
        "day or today, move one to another day, leave one out, or set how many minutes a "
        "week they want to walk. Saved at once, no card. One thing per call.",
        ChangeWalksArgs,
    ),
    ToolSpec(
        "change_routine",
        "Their mobility programme (get_plan `mobility_programme`): every workout is a few minutes "
        "that loosen where they feel stiff or sore. Say where they feel it, change how long each "
        "one is or what to plan around. Saved at once, no card. Fixed rules pick the exercises "
        "from this, so propose_plan_change can't change them (days can move). Never say it "
        "treats or relieves pain.",
        ChangeRoutineArgs,
    ),
    ToolSpec(
        "report_health_concern",
        "The athlete's message has a health red flag (see the red flags above): chest "
        "pain or pressure, a heart problem, fainting, dizziness, numbness, a sudden severe "
        "headache, trouble breathing, pregnancy, being under 18, disordered eating, or "
        "thoughts of self-harm, in any language. Give the kind and their exact words. "
        "The app answers them with words that point to real help and pauses the plan as "
        "needed; don't call other tools or write a reply of your own.",
        HealthConcernArgs,
    ),
]


def tool_dicts(plan: Plan | None = None, *, routine: bool = False) -> list[dict]:
    """The tools the model sees: the walks' one only with walks on the plan, the
    mobility programme's only on that programme."""
    walks = plan is not None and any(
        w.walk_minutes is not None for b in plan.blocks for w in b.weeks)
    hidden = {"change_walks": not walks, "change_routine": not routine}
    return [t.to_dict() for t in TOOLS if not hidden.get(t.name)]


@dataclass
class ToolContext:
    """Everything a tool execution may touch — all server-side, all through seams."""

    repo: Repository
    catalog: ExerciseCatalog
    memory: object  # MemoryStore
    user_id: str
    conversation_id: str
    plan_provider: Callable[[], Plan | None]  # fresh plan each call
    # This turn's message: the words a history or protection change must quote (`said`).
    message: str = ""
    # This turn's pain / injury / soreness flags as the model read the message (None: no
    # reading, so the keyword backup reads `message`).
    flags: tuple | None = None
    # Side-effect tools that ran this turn (capped at MAX_WRITES_PER_TURN).
    writes: int = 0
    # A red flag the model reported this turn (red_flags.KINDS), with the athlete's words.
    health_concern: str | None = None
    # The once-per-turn checks on a proposed edit (app/coach/day_check.py) already spoke.
    day_checked: bool = False
    dislikes_checked: bool = False
    # The weeks being written from this message (app/coach/week_jobs.py): one job a turn.
    week_job: week_jobs.Job | None = None
    # The workout they're in the middle of (app/coach/live_workout.py).
    live: live_workout.Live | None = None
    # The model gateway, for tools that ask a model themselves (the week writer).
    gateway: object | None = None


# Tools that write at once, during the turn (a plan change is saved when the turn ends). One turn
# may run at most MAX_WRITES_PER_TURN of them; injected or runaway turns can't rewrite a
# whole history.
SIDE_EFFECT_TOOLS = frozenset({
    "log_session", "log_extra_workout", "correct_logged_workout", "record_exercise_preference",
    "clear_limitation", "plan_event", "cancel_event", "change_walks",
    "change_routine",
})
MAX_WRITES_PER_TURN = 4
# Tools that change the plan: refused while a health flag pauses it.
PLAN_CHANGE_TOOLS = frozenset({"propose_plan_change", "plan_event", "change_walks", "change_routine"})

def _plain(text: str) -> str:
    return " ".join((text or "").casefold().replace("’", "'").split())


def in_their_words(ctx: ToolContext, said: str) -> bool:
    """`said` is in the athlete's message this turn, word for word. The coach reads what
    they mean; the server only checks that they said it: a profile note, an earlier
    message, a tool result or the coach's own guess never counts (M8)."""
    q = _plain(said).strip(" .,!?;:\"'")
    return len(q) >= 2 and q in _plain(ctx.message)


#: For a tool that changes history or protection: the athlete's own words that ask for it.
SAID_HELP = ("the athlete's words in THIS message that ask for it (or their yes to your "
             "question), copied exactly")


#: No model can write the weeks now (keyless install, allowance used up): nothing changes.
WEEK_NOT_NOW = ("not saved: the week can't be reworked right now. Tell the athlete in one "
                "line that nothing changed and to try again a bit later.")
TOOL_FAILED = ("that tool failed on the server; don't retry it this turn, try another way "
               "or tell the athlete it didn't work")


def execute_tool(name: str, args: dict, ctx: ToolContext) -> dict:
    """Execute one tool call server-side. Never raises — errors come back as
    {"ok": False, ...} so the model can react (and the loop can't 500)."""
    try:
        handler = _HANDLERS[name]
    except KeyError:
        return {"ok": False, "detail": f"unknown tool {name!r}"}
    writes = name in SIDE_EFFECT_TOOLS
    if name in PLAN_CHANGE_TOOLS and (
            paused := red_flags.plan_pause(ctx.repo.get_user_model(ctx.user_id))):
        return {"ok": False, "paused": True, "detail": (
            "not done: the plan is on hold for a health reason. Don't propose changes; "
            f"tell the athlete in your own words: {paused}")}
    if writes and ctx.writes >= MAX_WRITES_PER_TURN:
        return {"ok": False, "limit": True, "detail": (
            f"not done: at most {MAX_WRITES_PER_TURN} changes per message. Tell the athlete "
            "what you saved, and ask whether they want the rest done too.")}
    try:
        out = handler(args, ctx)
        if writes and out.get("ok"):
            ctx.writes += 1
        return out
    except PlanNotFoundError:
        return {"ok": False, "detail": "plan not found"}
    except ValidationError as exc:
        # The model's input didn't fit the tool: say where, never echo values or internals.
        where = sorted({".".join(str(p) for p in e.get("loc", ())) or "input"
                        for e in exc.errors()})[:5]
        return {"ok": False, "detail": f"invalid input at: {', '.join(where)}"}
    except ValueError as exc:
        # The app's own refusals ("Plan failed validation: …") are meant for the model.
        logger.warning("chat tool %s refused: %s", name, type(exc).__name__)
        return {"ok": False, "detail": str(exc)[:300]}
    except Exception:
        # A tool failure is a tool result, not a 500. The exception goes to the server
        # log only: its text can carry internals the model would repeat to the athlete
        #.
        logger.exception("chat tool %s failed", name)
        return {"ok": False, "detail": TOOL_FAILED}


# --------------------------------------------------------------------- handlers
def _tool_get_profile(args: dict, ctx: ToolContext) -> dict:
    """The full profile on demand (DESIGN.md §5): all persisted traits with governance
    fields, the declared intake fields, and the planning-inputs calibration bridge. This
    is what the coach answers from when the user asks \"what's my profile?\" — the prompt
    prefix is only a bounded summary of this."""
    from app.coach.profile import ProfileService

    user = ctx.repo.get_user_model(ctx.user_id)
    profile = ProfileService(ctx.repo).get_profile(ctx.user_id)
    traits = sorted(profile.traits, key=lambda t: t.confidence, reverse=True)[:40]
    return {
        "ok": True,
        "declared": {
            "goals": user.goals,
            "experience_level": user.experience_level.value if user.experience_level else None,
            "days_per_week": user.days_per_week,
            "session_minutes": user.session_minutes,
            "equipment": user.equipment,
            "injuries": user.injuries,
            "dislikes": user.dislikes,
        },
        "traits": [
            {
                "key": t.key,
                "value": t.value,
                "source": t.source.value,
                "confidence": round(t.confidence, 3),
                "status": t.status.value,
                "evidence": t.evidence,
                "first_seen": t.first_seen.isoformat(),
                "last_seen": t.last_seen.isoformat(),
            }
            for t in traits
        ],
        "planning_inputs": (
            profile.planning_inputs.model_dump() if profile.planning_inputs else None
        ),
        # The fixed categories: equipment and exercise tiers (preferred / available /
        # never), comfort zone, coaching style, what's not known yet.
        "structured": structured_profile.project(user, profile.traits).model_dump(mode="json"),
    }


def _tool_get_training_history(args: dict, ctx: ToolContext) -> dict:
    """Per-exercise detail behind the profile's aggregates (app/coach/training_history.py)."""
    from app.coach.training_history import training_history_for

    parsed = GetTrainingHistoryArgs.model_validate(args)
    return training_history_for(
        ctx.repo, ctx.user_id, as_of=clock.today(), weeks=parsed.weeks, exercise=parsed.exercise,
    )


def _tool_get_forecast(args: dict, ctx: ToolContext) -> dict:
    """Forecast vs actual on the block's key lifts (app/coach/forecast.py)."""
    from app.coach import forecast

    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    out = forecast.report(plan, ctx.repo, ctx.catalog)
    if not out["forecasts"]:
        return {"ok": True, "forecasts": [], "detail": (
            "No forecast on this plan: none of its main exercises has logged weights yet. "
            "Logging the weights makes one next plan.")}
    # The model reads the band for this week and the block's last week, not every week.
    lifts = []
    status = {s["exercise_id"]: s for s in out["status"]}
    today = clock.today()
    current = _current_week(plan, today)
    for f in out["forecasts"]:
        weeks = f["weeks"]
        pick = [w for w in weeks if w["index"] == current] + weeks[-1:]
        lifts.append({
            "lift": f["display_name"], "reps": f["reps"],
            "rate_pct_per_week": f["rate_pct_per_week"], "basis": f["basis"],
            "baseline_e1rm": f["baseline_e1rm"],
            "weeks": [{"week": w["index"], "deload": w["deload"],
                       "e1rm": f"{w['low']:g}-{w['high']:g} (mid {w['mid']:g})",
                       "weight": f"{w['weight_mid']:g} kg × {f['reps']} "
                                 f"(likely {w['weight_low']:g}-{w['weight_high']:g})"}
                      for w in {w["index"]: w for w in pick}.values()],
            "why": [w["text"] for w in f["why"]],
            "now": status.get(f["exercise_id"], {}),
        })
    res: dict = {"ok": True, "current_week": current, "lifts": lifts}
    if out["review"] is not None:
        res["block_review"] = out["review"]
    return res


def _current_week(plan: Plan, today: date) -> int | None:
    from datetime import timedelta

    monday = today - timedelta(days=today.weekday())
    for w in plan.blocks[0].weeks if plan.blocks else []:
        days = [s.date for s in w.sessions]
        if w.index > 0 and days and min(days) - timedelta(days=min(days).weekday()) == monday:
            return w.index
    return None


# get_plan shows this many days ahead in full; later sessions come in short (the full
# plan as JSON ran past the tool-result budget and reached the model cut off mid-way).
PLAN_DETAIL_DAYS = 14


def _tool_get_plan(args: dict, ctx: ToolContext) -> dict:
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    parsed = GetPlanArgs.model_validate(args or {})
    user = ctx.repo.get_user_model(ctx.user_id)
    injuries = _protected(user)
    # Extra sessions of a proposal still on screen show up (marked `pending`) so the coach
    # can revise them; they are not in the plan until the athlete applies it.
    extras = pending_proposal.extra_sessions(user, plan)
    reshaped = pending_proposal.reshapes(user, plan)
    base = pending_proposal.overlay(plan, extras, reshaped)
    upcoming = adaptation.short_loop_context(
        base, ctx.catalog, equipment=user.equipment or None, injuries=injuries,
    )
    if upcoming is None:
        return {"ok": True, "plan_id": plan.id, "version": plan.version,
                "title": plan.title, "upcoming": None}
    pending_ids = {op.new_session.id for op in extras if op.new_session}
    pending_ids |= {op.session_id for op in reshaped if op.session_id}
    today = date.fromisoformat(upcoming["today"])
    horizon = today.toordinal() + PLAN_DETAIL_DAYS
    detail: list[dict] = []
    later: list[dict] = []
    for s in upcoming["sessions"]:
        if s["session_id"] in pending_ids:
            s["pending"] = "proposed, not applied yet"
        full = (
            s["week"] == parsed.week if parsed.week is not None
            else date.fromisoformat(s["date"]).toordinal() < horizon or len(detail) < 3
        )
        if full:
            s["prescriptions"] = [
                {
                    "prescription_id": p["prescription_id"],
                    "exercise": p["exercise"],
                    "dose": p["dose"],
                    **({"superset": p["superset"]} if p.get("superset") else {}),
                    "pattern": p.get("movement_pattern"),
                    "muscles": p.get("primary_muscles", []),
                    "equipment": p.get("equipment"),
                }
                for p in s["prescriptions"]
            ]
            if not s.get("deload"):
                s.pop("deload", None)
            if not s.get("ad_hoc"):
                s.pop("ad_hoc", None)
            detail.append(s)
        else:
            later.append({
                "session_id": s["session_id"], "date": s["date"], "week": s["week"],
                "focus": s["focus"],
                "exercises": ", ".join(p["exercise"] for p in s["prescriptions"]),
            })
    upcoming["sessions"] = detail
    if later:
        upcoming["later_sessions"] = later
        upcoming["later_note"] = "call get_plan with `week` to see a later week in full"
    shown_weeks = {s["week"] for s in detail}
    volume = safety.weekly_volume(base, ctx.catalog)
    upcoming["hard_sets_per_muscle_by_week"] = {
        str(w): dict(sorted(volume[w].items())) for w in sorted(shown_weeks) if w in volume
    }
    upcoming["limits"] = {
        "max_sets_per_exercise": safety.MAX_SETS_PER_SESSION,
        "max_hard_sets_per_muscle_per_week": safety.MAX_WEEKLY_SETS_PER_MUSCLE,
        "max_weekly_set_increase_per_muscle": safety.MAX_WEEKLY_SET_INCREASE_PER_MUSCLE,
        "recovery": "the same muscle not on back-to-back days",
    }
    from app.coach import session_length
    from app.coach.profile import ProfileService

    window = session_length.window_minutes(
        user, ProfileService(ctx.repo).get_planning_inputs(ctx.user_id)
    )
    if window:
        upcoming["athlete_session_minutes"] = window
        upcoming["minutes_note"] = (
            "each session's `minutes` is its full length (sets and rests), the number the "
            "athlete sees on the workout; propose_plan_change returns it after a change"
        )
    from app.coach import routine_service, walks

    on_foot = walks.for_coach(plan, today)
    routine = routine_service.for_coach(ctx.repo, ctx.catalog, user, today)
    return {
        "ok": True,
        "plan_id": plan.id,
        "version": plan.version,
        "title": plan.title,
        "upcoming": upcoming,
        **({"walks": on_foot} if on_foot else {}),
        **({"mobility_programme": routine} if routine else {}),
    }


def _tool_find_exercises(args: dict, ctx: ToolContext) -> dict:
    from app.coach import session_edit

    parsed = FindExercisesArgs.model_validate(args or {})
    if parsed.searches:
        # Several searches in one call: one tool round instead of one per search (each
        # round sends the whole conversation to the model again).
        searches = list(parsed.searches)
        if parsed.muscle or parsed.pattern or parsed.query:
            searches.insert(0, ExerciseSearch(muscle=parsed.muscle, pattern=parsed.pattern,
                                              query=parsed.query))
        each = max(4, min(parsed.limit, 16 // len(searches)))
        return {"ok": True, "results": [
            {"search": {k: v for k, v in q.model_dump().items() if v},
             **{k: v for k, v in _tool_find_exercises(
                 {**q.model_dump(), "limit": each}, ctx).items() if k != "ok"}}
            for q in searches
        ]}
    user = ctx.repo.get_user_model(ctx.user_id)
    from app.coach.profile import ProfileService

    inputs = ProfileService(ctx.repo).get_planning_inputs(ctx.user_id)
    injuries = tuple(_protected(user))
    screen = session_edit.Screen.for_user(user, injuries=injuries, inputs=inputs,
                                          asked=[parsed.query] if parsed.query else [])
    found = session_edit.find_exercises(
        ctx.catalog, screen, muscle=parsed.muscle, pattern=parsed.pattern,
        query=parsed.query, limit=parsed.limit,
    )
    if found:
        return {"ok": True, "exercises": found}
    unhurt = session_edit.Screen.for_user(
        user.model_copy(update={"injuries": [], "sore_regions": []}) if user else None,
        inputs=inputs, asked=[parsed.query] if parsed.query else [])
    if injuries and session_edit.find_exercises(
            ctx.catalog, unhurt, muscle=parsed.muscle, pattern=parsed.pattern,
            query=parsed.query, limit=1):
        # Everything that matched loads the protected area: another search for the same
        # kind of exercise finds nothing either. Live 2026-12-01: "my shoulder pinches when
        # I press" got 16 searches for a shoulder-friendly press and no answer.
        where = ", ".join(injuries)
        return {"ok": True, "exercises": [], "detail": (
            f"nothing: every exercise of that kind loads the {where} the athlete needs to "
            f"protect right now, so searching again for that kind finds nothing either. "
            f"Don't search for it again. Propose taking the exercise that hurts out, or "
            f"swapping it for work on another area (search by that area's muscle), and say "
            f"why in a line; or, if you need to know how bad it is first, ask one short "
            f"question.")}
    return {"ok": True, "exercises": [],
            "detail": "nothing in the catalog fits those filters for this athlete; loosen them"}


def _near(a: str, b: str, most: int = 2) -> bool:
    """`a` is `b` with at most `most` characters changed, added or dropped."""
    if abs(len(a) - len(b)) > most:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > most:
            return False
        prev = cur
    return prev[-1] <= most


def _repair_ids(ops: list, plan: Plan) -> None:
    """A session or prescription id the model copied with a character or two wrong (live
    evals 2026-12-03: "...288516dfd8b5" for "...288516afd8b5") is the one real id it is
    that close to, when only one is: a 36-character id is never mistyped into another
    one that close."""
    sessions = {x.id for x in plan.all_sessions()}
    prescs = {p.id for x in plan.all_sessions() for p in x.prescriptions}

    def fix(value, known: set[str]):
        if not isinstance(value, str) or len(value) < 20 or value in known:
            return value
        close = [k for k in known if _near(value.lower(), k.lower())]
        return close[0] if len(close) == 1 else value

    for op in ops:
        if hasattr(op, "session_id"):
            op.session_id = fix(op.session_id, sessions)
        if hasattr(op, "prescription_id"):
            op.prescription_id = fix(op.prescription_id, prescs)
        for spec in getattr(op, "exercises", None) or []:
            if hasattr(spec, "prescription_id"):
                spec.prescription_id = fix(spec.prescription_id, prescs)


_EXERCISE_OPS = frozenset({DiffOpType.swap_exercise, DiffOpType.adjust_sets,
                           DiffOpType.adjust_intensity, DiffOpType.set_exercises,
                           DiffOpType.set_warm_up})


def _tool_propose_plan_change(args: dict, ctx: ToolContext) -> dict:
    """Resolve the model's ops into a typed PlanDiff, validate on a copy (no persist),
    and return the preview + expected_version for the version-checked apply."""
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    from app.coach import session_edit

    if ctx.week_job is not None:
        # The weeks are being written from this message (app/coach/week_jobs.py): an edit
        # on top would be undone by them.
        return {"ok": False, "detail": (
            "not proposed: the weeks are being written again from this message. Reply to "
            "the athlete now; change nothing else this turn.")}
    parsed = ProposePlanChangeArgs.model_validate(args)
    user = ctx.repo.get_user_model(ctx.user_id)
    injuries = tuple(_protected(user))
    state = athlete_state.build(ctx.repo, ctx.catalog, user, plan)
    # Resolve against the plan *plus* the extra sessions of the proposal still on screen,
    # so "swap the chin-ups on Thursday" can address a session that's only proposed.
    extras = pending_proposal.extra_sessions(user, plan)
    # …and the sessions it reshaped, so "too long, drop something else" is worked out on
    # the session with what the card added.
    reshaped = pending_proposal.reshapes(user, plan)
    base = pending_proposal.overlay(plan, extras, reshaped)
    _repair_ids(parsed.ops, base)
    replaced: set[str] = set()
    routine = {s.id for s in plan.all_sessions() if s.focus == LOOSEN_UP}
    context = adaptation.short_loop_context(
        base, ctx.catalog, equipment=user.equipment or None, injuries=list(injuries)
    )
    proposal = adaptation.ShortLoopProposal(
        is_edit=True, ops=parsed.ops, reply=parsed.reply or parsed.rationale
    )
    from app.coach.profile import ProfileService

    inputs = ProfileService(ctx.repo).get_planning_inputs(ctx.user_id)
    notes: list[str] = []
    diff = adaptation._resolve_short_loop(
        base, ctx.catalog, proposal, context or {"sessions": []},
        injuries=injuries, equipment=user.equipment or None,
        user=user, inputs=inputs, notes=notes,
        replaceable={op.new_session.id for op in extras if op.new_session},
        replaced=replaced, state=state, asked=parsed.asked_for,
    )
    if any(op.session_id in routine and op.op in _EXERCISE_OPS for op in diff.ops):
        return {"ok": False, "detail": (
            "not proposed: the exercises of the mobility programme follow where they feel it and "
            "how it goes. Use change_routine; only days can be changed here.")}
    diff.ops, revised = pending_proposal.fold(
        diff.ops, extras, replaced, ctx.catalog, user.training_goal()
    )
    diff.ops, reshape_revised = pending_proposal.fold_reshapes(
        diff.ops, reshaped, plan, base, ctx.catalog
    )
    revised += reshape_revised
    diff.scope = parsed.scope or diff.scope
    if any(op.op in (DiffOpType.add_session, DiffOpType.move_session) for op in diff.ops):
        # Dates are the server's: the card and the reply must not repeat a model's
        # miscounted weekday. The server-written reply says what changes and the card
        # lists it, so the card carries no rationale line of its own.
        diff.rationale = ""
    elif parsed.rationale:
        # Model-written words on the card are screened like the reply.
        # …and read as the athlete's line: "you", no app internals (card_words).
        diff.rationale = card_words.reason(output_guard.clean(parsed.rationale))
    for op in diff.ops:
        op.rationale = output_guard.clean(op.rationale)
    from app.coach import day_check

    named = {d for d in parsed.days if d >= clock.today()}
    if (kept := day_check.keep_to_named(diff, base, named, every_week=parsed.every_week)
            ) is not None:
        notes.append(kept)
    if (told := _edit_checks(ctx, diff, base, context or {}, user, inputs,
                             injuries, named)) is not None:
        return told
    diff.ops = _without_moves_in_place(diff.ops, base, notes)
    # Apply to a copy + full validator run — the single verdict (DESIGN §4). NOT persisted.
    # A past workout never logged was missed: it trained nothing (safety._recovery_issues).
    result = adaptation.validate_and_apply(plan, diff, ctx.catalog, today=clock.today())
    # What the athlete asked for as it is goes in when all it strains is the rhythm of the
    # week or the balance of a workout: a heads-up, never a refusal (app/coach/session_move.py
    # does the same for a move picked in the app). The coach's own picks still bind.
    heads_up, accepted = "", []
    if parsed.as_asked and diff.ops and not result.applied and not result.conflict:
        issues = list(result.new_issues or [])
        if issues and all(getattr(i, "kind", None) in _THEIR_CALL for i in issues):
            moved = _their_move(plan, diff, result, ctx.catalog)
            accepted = moved.accepted if moved is not None else [str(i) for i in issues]
            if moved is not None:
                diff = moved.diff
            result = adaptation.validate_and_apply(plan, diff, ctx.catalog,
                                                   today=clock.today(), accepted=accepted)
            if result.applied:
                from app.coach import plan_fix

                heads_up = (moved.note if moved is not None else plan_fix.sentence(
                    i18n._("Heads-up: this means {why}. Go by how you feel.", why=plan_fix.why(issues))))
    # Refused as asked: the closest version that passes, never the checks' words
    # ("move today's workout to tomorrow" came back as a blocked card).
    fix = None
    if diff.ops and not result.applied and not result.conflict:
        from app.coach import plan_fix

        fix = plan_fix.find(plan, diff, result, ctx.catalog, today=clock.today())
        if fix is not None:
            refused_issues = list(result.new_issues or [])
            diff, result = fix.diff, fix.result
    moved_up = None
    if diff.ops and result.applied:
        # A workout done before its week: the ones after it move up (app/coach/move_up.py).
        from app.coach import move_up

        if (moved_up := move_up.extend(plan, diff, ctx.catalog, today=clock.today())):
            diff, result = moved_up.diff, moved_up.result
    from app.coach import session_length

    # Read from the plan with the change applied: the same estimate the workout shows.
    lengths, over_time = session_length.check(
        plan, result.plan if result.applied else adaptation.apply_diff(plan, diff, ctx.catalog),
        diff, session_length.window_minutes(user, inputs), ctx.catalog, ctx.live,
    ) if diff.ops else ([], [])
    advisories = _state_advisories(diff, base, ctx.catalog, state)
    out = {
        "ok": True,
        "plan_id": plan.id,
        "version": plan.version,
        "expected_version": plan.version,
        "loop": "short",
        "scope": diff.scope,
        "rationale": diff.rationale,
        "ops": [session_edit.card_op(op, plan, base) for op in diff.ops],
        "applicable": result.applied,
        "rejected_reason": result.rejected_reason,
        "new_issues": result.new_issues or [],
        "dropped": [n for n in notes if not n.startswith(session_edit.STRETCH_PREFIX)],
        # Picks above the athlete's capability rung that were kept: say so in the reply.
        "stretches": [n.removeprefix(session_edit.STRETCH_PREFIX)
                      for n in notes if n.startswith(session_edit.STRETCH_PREFIX)],
        "advisories": advisories,
        "session_length": lengths,
        "over_time": over_time,
        "summary": [],
        "revised": revised,
        "note": (
            "This change is saved to the plan when you reply (no confirm step; the athlete "
            "sees it on a card with Undo). Say what you changed in one or two short "
            "sentences, as done; don't list what the card shows, and never ask them to "
            "apply or confirm it."
            + (" It replaces your earlier version of this change." if revised else "")
            if diff.ops else "no valid change — see `dropped` for why"
        ),
    }
    if result.applied and diff.ops:
        _remember_stretches(parsed.ops, ctx)
    from app.coach import card_summary

    out["summary"] = card_summary.lines(
        out["ops"], lengths, card_summary.upcoming_workouts(plan, clock.today()))
    if accepted and result.applied:
        out["accepted"] = accepted
    if heads_up:
        out["heads_up"] = heads_up
        out["note"] += (" The athlete asked for this as it is, so it is in; `heads_up` says, in "
                        "their language, what else moved and what it strains: say it in one "
                        "short plain sentence, as a heads-up, not a question.")
    if moved_up is not None:
        out["note"] += (f" The workouts after it each move up a training day so no week is "
                        f"left short ({moved_up.moved} moved): say so in one short sentence "
                        f"(`moved_up`), without listing them.")
        out["moved_up"] = moved_up.note
    if fix is not None:
        # What is different from the ask, in the athlete's language (`adjusted`), and for
        # the model: the reply says it in a sentence, the checks' own words never.
        out["adjusted"] = fix.words
        out["refused_as_asked"] = refused_issues
        out["note"] += (f" {fix.note} "
                        + ("If they named the sets or the workouts, tell them"
                           if fix.kind == "fewer_sets" else "Tell the athlete")
                        + " in one or two plain sentences what is "
                        "different from what they asked and why (`adjusted` says it in their "
                        "language); if they left how to you, just say what you changed. Never "
                        "quote the plan checks, their numbers or ISO dates."
                        + (" If they then name the day they want themselves, propose that "
                           "move again with as_asked=true." if fix.kind == "other_day" else ""))
    elif diff.ops and not result.applied and not result.conflict:
        from app.coach import plan_fix

        # Nothing passes: the model looks for another way; the athlete never sees this card.
        out["blocked_why"] = plan_fix.blocked_words(result.new_issues or [])
        out["note"] = (
            "This change fails the plan checks as asked (`blocked_why`), and the app found no "
            "version that passes, so the athlete will NOT see this card. Find another way "
            "that still gives them what they want (another day, also moving the next "
            "workout, fewer sets, a different exercise) and call propose_plan_change again. "
            "If nothing fits, say plainly why (`blocked_why` says it in their language) and "
            "offer two concrete options. Never quote the checks, their numbers or ISO dates."
        )
    if diff.ops and result.applied:
        pending_proposal.remember(user, out)
        ctx.repo.save_user_model(user)
    elif revised and not diff.ops:
        # Every pending extra session was dropped: nothing left to apply.
        pending_proposal.clear(user)
        ctx.repo.save_user_model(user)
    return out


def _remember_stretches(ops: list, ctx: ToolContext) -> None:
    """Stretches or hard efforts turned on or off for the workouts left carry over to the
    next programme (coach notes: app/coach/stretch_edit.py, app/coach/hard_edit.py)."""
    from app.coach import hard_edit, stretch_edit

    fresh = ctx.repo.get_user_model(ctx.user_id)
    changed = False
    for op in ops:
        action = (op.action or "").strip().lower()
        if action in ("stretches", "stretch", "stretching") and (
                c := stretch_edit.change_of(op.stretches)) is not None:
            changed = stretch_edit.remember(fresh, c) or changed
        elif action in ("hard_efforts", "hard_effort", "hiit", "intervals") and (
                c := hard_edit.change_of(op.hard_efforts)) is not None:
            changed = hard_edit.remember(fresh, c) or changed
    if changed:
        ctx.repo.save_user_model(fresh)


#: What an athlete's own change may strain, with a heads-up (`as_asked`): the rhythm of the
#: week (app/coach/session_move.py) and the balance of a workout. Every other check stands.
_THEIR_CALL = frozenset({"recovery", "weekly", "jump", "pattern_gap"})


def _their_move(plan: Plan, diff, refused, catalog):
    """A change that is one move the athlete asked for, with the later workouts making up
    for it (`session_move.Move`), or None for any other change."""
    from app.coach import session_move
    if (len(diff.ops) != 1 or diff.ops[0].op != DiffOpType.move_session
            or not diff.ops[0].session_id or not diff.ops[0].new_date
            or any(getattr(i, "kind", None) not in session_move.OVERRIDABLE
                   for i in refused.new_issues or [])):
        return None
    try:
        return session_move.plan_move(plan, diff.ops[0].session_id, diff.ops[0].new_date,
                                      catalog, today=clock.today(), asked=True)
    except (session_move.MoveRefused, LookupError):
        return None


def _without_moves_in_place(ops: list, base: Plan, notes: list[str]) -> list:
    """A move to the day the workout is already on changes nothing: drop it, so the athlete
    never gets a card that says "move Friday 11 Dec to Friday 11 Dec" (nightly eval,
    2026-12-08). With nothing else in the change, the model is told nothing was proposed."""
    days = {s.id: s.date for s in base.all_sessions()}
    kept = []
    for op in ops:
        if (op.op == DiffOpType.move_session and op.new_date
                and days.get(op.session_id) == op.new_date):
            notes.append(f"move of the {op.new_date.isoformat()} workout dropped: it is "
                         "already on that day")
            continue
        kept.append(op)
    return kept


def _edit_checks(ctx: ToolContext, diff, base: Plan, context: dict, user, inputs,
                 injuries: tuple[str, ...], named: set) -> dict | None:
    """Once per turn each: an edit to another day than the one the athlete named, or one
    that keeps an exercise they'd rather not do, goes back to the model to propose again
    (app/coach/day_check.py). Nothing is shown to the athlete."""
    from app.coach import day_check

    if not diff.ops:
        return None
    if not ctx.day_checked and (
            note := day_check.wrong_day(diff, base, context, named)) is not None:
        ctx.day_checked = True
        return {"ok": False, "wrong_day": True, "detail": note}
    if not ctx.dislikes_checked:
        screen = session_edit.Screen.for_user(user, injuries=injuries, inputs=inputs)
        note = day_check.disliked_kept(diff, screen.constraints.avoid_names,
                                       list(user.preferred_exercises or []))
        if note is not None:
            ctx.dislikes_checked = True
            return {"ok": False, "disliked_kept": True, "detail": note}
    return None


def _protected(user) -> list[str]:
    """Durable injuries + areas sore right now, limited to regions the screens know."""
    return athlete_state.protected_regions(
        user, clock.today(), known=set(adaptation._REGION_MUSCLES)
    )


def _adds_load(op) -> bool:
    """Ops that put work on a day: a new or moved session, a reshaped one, more sets, less
    in reserve."""
    if op.op in (DiffOpType.add_session, DiffOpType.move_session, DiffOpType.set_exercises):
        return True
    if op.op == DiffOpType.adjust_sets:
        return (op.sets_delta or 0) > 0
    if op.op == DiffOpType.adjust_intensity:
        return (op.intensity_delta or 0) < 0
    return op.op == DiffOpType.swap_exercise


def _state_advisories(diff, plan: Plan, catalog: ExerciseCatalog,
                      state: athlete_state.AthleteState) -> list[str]:
    """Not blocking (the athlete decides): a changed or added session in the next two days
    while recovery reads stretched, or on muscles trained outside the plan the day before
    or after. The coach says so in a line and offers the easier option."""
    from app.coach.session_edit import day_label
    out: list[str] = []
    sessions = {s.id: s for s in plan.all_sessions()}
    for op in diff.ops:
        if not _adds_load(op):
            continue
        if op.op == DiffOpType.add_session and op.new_session is not None:
            day = op.new_session.date
            prescriptions = op.new_session.prescriptions
        else:
            session = sessions.get(op.session_id or "")
            if session is None:
                continue
            day = op.new_date if op.op == DiffOpType.move_session and op.new_date else session.date
            prescriptions = op.new_prescriptions or session.prescriptions
        label = day_label(day)
        muscles = {m for p in prescriptions if (ex := catalog.get(p.exercise_id))
                   for m in (ex.primary_muscles or [])}
        for ev in events.loading_near(plan, day):
            overlap = sorted(muscles & set(ev.muscles))
            if overlap:
                out.append(
                    f"{label} trains {', '.join(overlap)}, also loaded by {ev.activity} on "
                    f"{events.when(ev)} (planned): keep 48 h between them if you can"
                )
        if not 0 <= (day - state.today).days <= 2:
            continue
        if state.stretched:
            out.append(
                f"{label}: recovery reads stretched today ({'; '.join(state.recovery.reasons)})"
                " — consider fewer sets or +1-2 RIR"
            )
        for e in state.off_plan_near(day, 1):
            overlap = sorted(muscles & e.muscles)
            if overlap:
                out.append(
                    f"{label} trains {', '.join(overlap)}, also loaded by "
                    f"{e.title} on {e.day.strftime('%A')} (outside the plan)"
                )
    return list(dict.fromkeys(out))


def for_model(name: str, out: dict) -> dict:
    """What the model reads back from a tool call. A proposal's full ops (every
    prescription of every reshaped session) would blow the tool-result budget and cut off
    `dropped` / `blocked_why`, the parts the model needs to correct itself, so it gets the
    change in plain lines instead; the card still gets the full ops."""
    if name != "propose_plan_change" or not out.get("ok"):
        return out
    from app.coach import session_length

    slim = {k: v for k, v in out.items()
            # The checks' own words stay out: the model reads them in plain words
            # (`blocked_why`, `adjusted`), so the athlete never does.
            if k not in ("ops", "plan_id", "version", "loop", "session_length", "over_time",
                         "summary", "new_issues", "refused_as_asked")}
    slim.update(session_length.for_model(out.get("session_length") or [],
                                         out.get("over_time") or []))
    lines = []
    for op in out.get("ops") or []:
        text = op.get("rationale") or op.get("op")
        if op.get("op") == "add_session":
            session = op.get("new_session") or {}
            text += ": " + ", ".join(
                p.get("display_name", "") for p in session.get("prescriptions", [])
            )
        lines.append(text)
    slim["changes"] = lines
    if summary := out.get("summary"):
        # A change to several workouts: the card leads with these lines and lists each
        # workout, so the reply doesn't repeat them (live 2026-11-30: reply, card reason and
        # card all said the same thing, then listed the minutes day by day).
        slim["card_shows"] = summary
        slim["reply_length"] = (
            "The card shows what changes, in which workouts and the time, and lists every "
            "workout. Reply in one or two short sentences: why. Don't list days, exercises "
            "or minutes per workout.")
    return slim


def _tool_explain(args: dict, ctx: ToolContext) -> dict:
    """Why the plan is the way it is, from its decision trace (`app/coach/explain.py`), and
    what the coach actually knows: the persisted AthleteProfile traits (built continuously
    from synced workouts, chat, and logged sessions — always partial), the declared intake
    fields, and the plan's safety report."""
    parsed = ExplainArgs.model_validate(args)
    plan = ctx.plan_provider()
    about = parsed.about.strip().lower()
    targeted = any((parsed.session_id, parsed.prescription_id, parsed.exercise, parsed.day))
    out: dict = {"ok": True, "question": parsed.question}
    if plan is not None and about != "profile":
        out["plan"] = explain.answer(
            plan, session_id=parsed.session_id or None,
            prescription_id=parsed.prescription_id or None,
            exercise=parsed.exercise or None, day=parsed.day or None,
            with_evidence=parsed.evidence,
        )
    if about == "plan" and plan is not None:
        return out
    if targeted and plan is not None and about != "profile":
        return out
    out["answer"] = _profile_answer(ctx, plan)
    return out


def _profile_answer(ctx: ToolContext, plan: Plan | None) -> str:
    user = ctx.repo.get_user_model(ctx.user_id)
    parts: list[str] = []
    traits = [
        t for t in ctx.repo.list_traits(ctx.user_id)
        if t.status not in (TraitStatus.rejected, TraitStatus.superseded)
    ]
    if traits:
        parts.append("Profile traits:")
        for t in sorted(traits, key=lambda t: t.confidence, reverse=True)[:20]:
            value = ", ".join(str(v) for v in t.value) if isinstance(t.value, list) else t.value
            parts.append(f"- {t.key}: {value} ({t.source.value}, {t.confidence:.0%})")
    if user.goals:
        parts.append(f"Goals: {', '.join(user.goals)}")
    if user.experience_level:
        parts.append(f"Experience: {user.experience_level.value}")
    if user.injuries:
        parts.append(f"Known limitations: {', '.join(user.injuries)}")
    if plan is not None:
        parts.append(f"Active plan: {plan.title} (v{plan.version}).")
        report = safety.volume_report(plan, ctx.catalog)
        parts.append(f"Hard safety issues: {report.issues or 'none'}.")
        if report.advisories:
            parts.append(f"Advisories: {'; '.join(report.advisories[:5])}.")
    return "\n".join(parts) or "Nothing recorded yet."


def _tool_log_session(args: dict, ctx: ToolContext) -> dict:
    parsed = LogSessionArgs.model_validate(args)
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    target = next((s for s in plan.all_sessions() if s.id == parsed.session_id), None)
    if target is not None and _needs_confirmed_correction(target, clock.today()):
        # A workout older than yesterday, or one the watch recorded, is history that
        # start loads, forecasts and the profile are built on: logged only when the
        # athlete asked for it in this message (like correct_logged_workout).
        day = athlete_state.session_day(target)
        if not in_their_words(ctx, parsed.said):
            return {"ok": False, "needs_confirmation": True, "detail": (
                f"not logged: the athlete didn't ask to log {day.strftime('%A %d %b')}'s "
                "workout in this message. Ask them in one line to confirm what they did "
                "that day; log it only once they say yes, with their words as `said`.")}
    entries = {
        e.prescription_id: Actual(
            sets=e.sets, reps=e.reps, weight_kg=e.weight_kg, rpe=e.rpe,
            duration_seconds=e.duration_seconds, source="manual",
        )
        for e in parsed.entries
    }
    session = None

    def _mut(p: Plan) -> None:
        nonlocal session
        session = session_log.log_session(p, parsed.session_id, entries, mark_done=parsed.mark_done)

    try:
        plan = plan_service.update_plan(ctx.repo, plan.id, _mut)
    except PlanVersionConflict:
        return {"ok": False, "conflict": True,
                "detail": "plan changed concurrently — re-read the plan and retry"}
    except session_log.LogError as exc:
        return {"ok": False, "detail": str(exc)}
    _record_profile_evidence(ctx, session, entries)
    return {
        "ok": True,
        "plan_id": plan.id,
        "version": plan.version,
        # The decision trace stays out of the model's context (it reads the plan text).
        "session": session.model_dump(exclude=_NO_TRACE) if session is not None else None,
    }


_NO_TRACE: dict = {"why": True, "prescriptions": {"__all__": {"why"}}}


def _record_profile_evidence(ctx: ToolContext, session, entries: dict[str, Actual]) -> None:
    """A logged workout is profile evidence: store the sets as manual observations and
    rebuild the persisted profile (DESIGN.md §5 — every input updates it). Best-effort:
    the log itself has already landed."""
    try:
        from app.data.observation import session_log_to_observations

        obs = session_log_to_observations(ctx.user_id, session, entries)
        if obs:
            ctx.repo.add_observations(obs)
        from app.coach.profile import ProfileService

        ProfileService(ctx.repo).build_profile(ctx.user_id)
        # The logged sets set the next workouts' starting weights (start_loads).
        from app.coach import start_loads

        start_loads.refresh_latest(ctx.repo, ctx.user_id, tell=True)
    except Exception:
        logger.exception("profile update after logging a workout failed")


def _tool_log_extra_workout(args: dict, ctx: ToolContext) -> dict:
    """A workout done outside the plan → a done ad hoc session with the reported sets."""

    from app.coach import ad_hoc

    parsed = LogExtraWorkoutArgs.model_validate(args)
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    try:
        day, fixed = ad_hoc.resolve_op_day(parsed.day, parsed.date, clock.today(), past=True)
    except ad_hoc.AdHocError as exc:
        return {"ok": False, "detail": str(exc)}
    built: dict = {}

    def _mut(p: Plan) -> None:
        session, actuals, unresolved = ad_hoc.logged_session(
            p, ctx.catalog, day, [e.model_dump() for e in parsed.exercises],
            today=clock.today(),
        )
        when = session_log.performed_at_for(session)  # the day it happened, not now
        for presc in session.prescriptions:
            actuals[presc.id].performed_at = when
            presc.actuals.append(actuals[presc.id])
        ad_hoc.place_session(p, session)
        session_log.bump(p)
        built.update(session=session, actuals=actuals, unresolved=unresolved)

    try:
        plan = plan_service.update_plan(ctx.repo, plan.id, _mut)
    except ad_hoc.AdHocError as exc:
        return {"ok": False, "detail": str(exc)}
    except PlanVersionConflict:
        return {"ok": False, "conflict": True,
                "detail": "plan changed concurrently — re-read the plan and retry"}
    session = built["session"]
    _record_profile_evidence(ctx, session, built["actuals"])
    unresolved = built["unresolved"]
    return {
        "ok": True,
        "plan_id": plan.id,
        "version": plan.version,
        "session_id": session.id,
        "date": session.date.isoformat(),
        "weekday": session.date.strftime("%A"),
        "logged": [
            {"exercise": p.display_name, "sets": p.actuals[-1].sets, "reps": p.actuals[-1].reps,
             "weight_kg": p.actuals[-1].weight_kg}
            for p in session.prescriptions
        ],
        "unrecognised": [
            {"name": n, "did_you_mean": ad_hoc.suggestions(ctx.catalog, n)} for n in unresolved
        ],
        "date_note": fixed,
        "note": "saved. Sets the athlete didn't give count as "
        f"{ad_hoc.ASSUMED_SETS} for weekly volume.",
    }


def _reported_pain_in(message: str, region: str, flags: tuple | None = None) -> str | None:
    """'pain' / 'an injury' / 'soreness' when this message reports it for `region` (or
    names no region at all), else None. `flags` is the model's reading of the message;
    without one, the keyword backup reads it."""
    from app.coach import safety

    region = region.strip().lower()
    for flag in (flags if flags is not None else safety.screen_message(message or "")):
        if flag.kind not in ("pain", "injury", "soreness"):
            continue
        if not flag.body_parts or any(
            region in part or part in region for part in flag.body_parts
        ):
            return {"injury": "an injury", "soreness": "soreness"}.get(flag.kind, "pain")
    return None


def _tool_clear_limitation(args: dict, ctx: ToolContext) -> dict:
    """The athlete says an injury or sore area is fine: stop protecting it."""
    parsed = ClearLimitationArgs.model_validate(args)
    hurting = _reported_pain_in(ctx.message, parsed.region, ctx.flags)
    if hurting:
        # Live evals: "my knee hurts on lunges" -> the coach cleared the knee limitation
        # ("lunges are back in play") and proposed nothing.
        return {"ok": False, "detail": (
            f"not cleared: the athlete just reported {hurting} in the {parsed.region}, so it "
            "stays protected. Propose a change that spares it instead (propose_plan_change: "
            "swap or remove the exercises that load it)."
        )}
    if not in_their_words(ctx, parsed.said):
        # Only the athlete can say a protected area is fine, in this message: not a
        # profile note, a pasted text from earlier or the coach's own guess (M8).
        return {"ok": False, "needs_confirmation": True, "detail": (
            f"not cleared: the athlete didn't say their {parsed.region} is fine in this "
            f"message. Ask them in one line whether their {parsed.region} is fine now; clear "
            "it only once they say so, with their words as `said`.")}
    from app.coach import programme_jobs
    from app.container import get_container

    before = list(ctx.repo.get_user_model(ctx.user_id).injuries)
    cleared = athlete_state.clear_limitations(ctx.repo, ctx.user_id, [parsed.region])
    user = ctx.repo.get_user_model(ctx.user_id)
    if not cleared:
        return {"ok": False, "detail": f"nothing stored for {parsed.region!r}",
                "known_injuries": user.injuries, "sore_regions": list(user.sore_regions)}
    out = {"ok": True, "cleared": cleared, "known_injuries": user.injuries}
    if programme_jobs.injuries_changed(get_container(), ctx.user_id, before):
        out["weeks_ahead"] = (
            "being written again without this injury, in the background; the result comes here "
            "when it's done. Say so in one line, and don't change those weeks yourself. This "
            "week's workouts stay as they are unless they ask.")
    return out


def _tool_plan_event(args: dict, ctx: ToolContext) -> dict:
    """What the athlete said about their days goes to the week writer, which writes the
    weeks again in the background (DESIGN.md §9)."""
    from app.coach import events

    parsed = PlanEventArgs.model_validate(args)
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    today = clock.today()
    if not _writer_on(ctx):
        return {"ok": False, "detail": WEEK_NOT_NOW}
    copies: list = []
    if parsed.every_week and not parsed.unavailable and not parsed.away_equipment \
            and not parsed.max_minutes:
        # A weekly sport goes on with every week it touches written around it.
        try:
            copies = events.weekly_copies(plan, events.make_event(
                activity=parsed.activity, day=parsed.day, iso=parsed.date,
                minutes=parsed.minutes, intensity=parsed.intensity,
                muscles=parsed.muscles, peak=parsed.peak, today=today))
        except events.EventError as exc:
            return {"ok": False, "detail": str(exc)}
    return _write_weeks(ctx, plan, today, _iso_day(parsed.end_day) or _iso_day(parsed.date),
                        add=copies)


def _tool_change_walks(args: dict, ctx: ToolContext) -> dict:
    """The walks on the plan (app/coach/walks.py): done, moved, left out, or more or less of
    them a week."""
    from app.coach import ad_hoc, walks
    from app.models import SessionStatus

    parsed = ChangeWalksArgs.model_validate(args)
    plan = ctx.plan_provider()
    today = clock.today()
    if plan is None or walks.for_coach(plan, today) is None:
        return {"ok": False, "detail": "no walks on this plan"}
    try:
        day = ad_hoc.resolve_day(parsed.day or "today", today,
                                 past=parsed.walked_minutes is not None)
        to = ad_hoc.resolve_day(parsed.move_to, today) if parsed.move_to else None
    except ad_hoc.AdHocError as exc:
        return {"ok": False, "detail": str(exc)}
    if parsed.walked_minutes is not None and day > today:
        return {"ok": False, "detail": "that day is still ahead"}
    if to is not None and to < today:
        return {"ok": False, "detail": "a walk moves to today or a later day"}
    problem = ""

    def _mut(p: Plan) -> None:
        nonlocal problem
        problem = ""
        if parsed.weekly_minutes is not None:
            if not walks.ask_for(p, parsed.weekly_minutes, ctx.catalog, today):
                problem = "no week ahead has walks"
        elif parsed.walked_minutes is not None:
            if walks.add_done(p, day, parsed.walked_minutes, ctx.catalog) is None:
                problem = "that day is outside the plan"
        elif to is not None or parsed.skip:
            walk = next((s for s in p.walk_sessions()
                         if s.date == day and s.status == SessionStatus.planned), None)
            if walk is None:
                problem = "no walk planned that day; get_plan `walks` lists them"
            elif to is not None:
                walks.move(p, walk, to)
            else:
                walk.status = SessionStatus.skipped
        else:
            problem = "say what to do: walked_minutes, move_to, skip or weekly_minutes"
        if not problem:
            session_log.bump(p)

    try:
        plan = plan_service.update_plan(ctx.repo, plan.id, _mut)
    except PlanVersionConflict:
        return {"ok": False, "conflict": True,
                "detail": "plan changed concurrently — re-read the plan and retry"}
    if problem:
        return {"ok": False, "detail": problem}
    return {"ok": True, "plan_id": plan.id, "version": plan.version,
            "walks": walks.for_coach(plan, today)}


def _tool_change_routine(args: dict, ctx: ToolContext) -> dict:
    """What the mobility programme goes by (app/coach/routine_service.py), changed from the
    chat."""
    from app.coach import routine_service
    from app.models.routine import Limit

    if not routine_service.on(ctx.repo, ctx.user_id):
        return {"ok": False, "detail": "not on the mobility programme"}
    parsed = ChangeRoutineArgs.model_validate(args)
    today, user = clock.today(), ctx.repo.get_user_model(ctx.user_id)
    routine_service.settings(
        ctx.repo, ctx.catalog, user, today, minutes=parsed.minutes,
        limits=None if parsed.plan_around is None else [Limit(x) for x in parsed.plan_around])
    if parsed.where is not None:
        routine_service.say(ctx.repo, ctx.catalog, user, today, parsed.where)
    return {"ok": True, "mobility_programme": routine_service.for_coach(
        ctx.repo, ctx.catalog, user, today)}


def _iso_day(text: str) -> date | None:
    try:
        return date.fromisoformat((text or "")[:10])
    except ValueError:
        return None


def _writer_on(ctx: ToolContext) -> bool:
    from app.coach import week_writer
    return week_writer.available(ctx.repo, ctx.gateway, ctx.user_id)


def _write_weeks(ctx: ToolContext, plan: Plan, today: date, through: date | None = None, *,
                 add: list | None = None, drop: set[str] | None = None) -> dict:
    """The weeks written again from the programme and every note about their days, with
    this message as the newest (switch week_writer, app/coach/week_writer.py), in the
    background (app/coach/week_jobs.py): the reply says "On it" at once, and the coach
    posts the week it wrote (or that nothing changed) when it's done. A message that names
    several days can take several calls: the writer reads the whole message, so they share
    one job (it starts writing once the turn is over)."""
    from app.coach import week_jobs
    from app.container import get_container

    del today
    job = ctx.week_job
    if job is not None:
        job.add += add or []
        job.drop |= drop or set()
        job.through = max(filter(None, (job.through, through)), default=None)
    else:
        ctx.week_job = week_jobs.Job(
            user_id=ctx.user_id, plan_id=plan.id, said=ctx.message, locale=i18n.current(),
            through=through, add=list(add or []), drop=set(drop or ()))
        week_jobs.start(get_container(), ctx.week_job)
    return {"ok": True, "queued": True, "writer": True,
            "detail": "the weeks are being written in the background; the reply says so"}


def _tool_cancel_event(args: dict, ctx: ToolContext) -> dict:
    from app.coach import ad_hoc, events

    parsed = CancelEventArgs.model_validate(args)
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    day = None
    if parsed.day:
        try:
            day = ad_hoc.resolve_day(parsed.day, clock.today())
        except ad_hoc.AdHocError as exc:
            return {"ok": False, "detail": str(exc)}
    hit = events.find_event(plan, activity=parsed.activity, day=day)
    if hit is None and all(e.series for e in plan.events):
        listed = "; ".join(events.describe(e) for e in events.upcoming(plan, clock.today(), 60))
        return {"ok": False, "detail": "no such planned event"
                + (f" (planned: {listed})" if listed else " (none planned)")}
    if not _writer_on(ctx):
        return {"ok": False, "detail": WEEK_NOT_NOW}
    if hit is not None and hit.series:
        # A weekly sport (every week, or the one week named) comes off with the weeks
        # written again.
        gone = ({e.id for e in plan.events if e.series == hit.series} if parsed.every_week
                else {hit.id})
        return _write_weeks(ctx, plan, clock.today(), hit.date, drop=gone)
    return _write_weeks(ctx, plan, clock.today())


def _needs_confirmed_correction(session, today: date) -> bool:
    """A workout older than yesterday, or one matched from a watch."""
    return (session.activity_id is not None
            or athlete_state.session_day(session) < today - timedelta(days=1))


def _tool_correct_logged_workout(args: dict, ctx: ToolContext) -> dict:
    """A done session's log corrected: the exercise really done, other numbers, a skipped
    or an added exercise (app/coach/log_correction.py)."""
    from app.coach import ad_hoc, log_correction

    parsed = CorrectLogArgs.model_validate(args)
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    today = clock.today()
    hints = [h for h in (parsed.prescription_id, parsed.exercise) if h]
    try:
        session = log_correction.find_session(
            plan, parsed.session_id, parsed.day, "", today, hints, ctx.catalog)
    except log_correction.CorrectionError as exc:
        return {"ok": False, "detail": str(exc)}

    if _needs_confirmed_correction(session, today) and not in_their_words(ctx, parsed.said):
        # An older or watch-recorded workout is real history (start loads, forecasts and
        # the profile are built on it): changed only when the athlete said so (M8).
        day_name = athlete_state.session_day(session).strftime("%A %d %b")
        return {"ok": False, "needs_confirmation": True, "detail": (
            f"not changed: the athlete didn't ask for this change to {day_name}'s workout in "
            "their own words. Ask them in one line to confirm exactly what to change; "
            "correct it only once they say yes, with their words as `said`.")}

    instead = None
    if parsed.done_instead.strip():
        instead = ad_hoc.resolve_exercise(ctx.catalog, parsed.done_instead)
        if instead is None:
            return {"ok": False, "detail": f"no catalog exercise matches {parsed.done_instead!r}",
                    "did_you_mean": ad_hoc.suggestions(ctx.catalog, parsed.done_instead)}
    presc = None
    if not parsed.add:
        presc = session_edit.match_prescription(session.prescriptions, hints, ctx.catalog)
        if presc is None:
            return {"ok": False, "detail": "which exercise? the session has: " + ", ".join(
                f"{p.display_name} ({p.id})" for p in session.prescriptions)}
    given = log_correction.actual_from(parsed.sets, parsed.reps, parsed.weight_kg,
                                       parsed.rpe, parsed.seconds)
    planned_name = presc.planned_display_name or presc.display_name if presc else None
    done: dict = {}

    def _mut(p: Plan) -> None:
        s = session_log.find_session(p, session.id)
        existing = next((x.actuals for x in s.prescriptions if presc and x.id == presc.id), []) \
            if s is not None else []
        out = session_log.correct_logged_exercise(
            p, session.id, presc.id if presc else None, done_instead=instead,
            actuals=log_correction.merged_numbers(list(existing), given),
            not_done=parsed.not_done, today=today,
        )
        done["presc"] = out

    try:
        plan = plan_service.update_plan(ctx.repo, plan.id, _mut)
    except session_log.LogError as exc:
        return {"ok": False, "detail": str(exc)}
    except PlanVersionConflict:
        return {"ok": False, "conflict": True,
                "detail": "plan changed concurrently — re-read the plan and retry"}
    fixed = done["presc"]
    fresh = session_log.find_session(plan, session.id) or session
    log_correction.refresh_evidence(ctx.repo, ctx.user_id, fresh, [fixed.id])

    out: dict = {
        "ok": True,
        "session_id": session.id,
        "day": athlete_state.session_day(fresh).strftime("%A %d %b"),
        "exercise": fixed.display_name,
        "logged": athlete_state._did(fixed.actuals) if fixed.actuals else "not done",
        "note": "saved; deleting the session's log undoes it",
    }
    if fixed.planned_display_name:
        out["instead_of"] = fixed.planned_display_name
    if parsed.prefers_it and instead is not None and planned_name and not parsed.add:
        log_correction.record_preference(
            ctx.repo, ctx.catalog, ctx.user_id, prefer=[instead.name], avoid=[planned_name],
            reason=parsed.reason)
        out["preference"] = f"{instead.name} preferred over {planned_name} from now on"
        upcoming = log_correction.upcoming_with(plan, [planned_name], today)
        if upcoming:
            out["upcoming_with_planned"] = upcoming
            out["next"] = ("the next sessions still have " + planned_name + ": call "
                           "propose_plan_change now (swap, apply_to='rest_of_block') to change "
                           "them too; don't ask in words first")
    return out


def _tool_record_exercise_preference(args: dict, ctx: ToolContext) -> dict:
    from app.coach import log_correction

    parsed = ExercisePreferenceArgs.model_validate(args)
    if not parsed.prefer and not parsed.avoid:
        return {"ok": False, "detail": "give the exercises they prefer and/or avoid"}
    saved = log_correction.record_preference(
        ctx.repo, ctx.catalog, ctx.user_id, prefer=parsed.prefer, avoid=parsed.avoid,
        reason=parsed.reason)
    out: dict = {"ok": True, **saved, "note": "saved to their profile; future plans use it"}
    plan = ctx.plan_provider()
    if plan is not None and saved["avoided"]:
        upcoming = log_correction.upcoming_with(plan, saved["avoided"], clock.today())
        if upcoming:
            out["upcoming_with_avoided"] = upcoming
            # Make the change: asking "want me to swap it?" in words left the athlete
            # with nothing done (live evals, 2026-12-03).
            out["next"] = ("upcoming sessions still have it: call propose_plan_change now "
                           "(swap, apply_to='rest_of_block') to change them too; "
                           "don't ask in words first")
    return out


_HANDLERS = {
    "get_plan": _tool_get_plan,
    "get_profile": _tool_get_profile,
    "get_training_history": _tool_get_training_history,
    "get_forecast": _tool_get_forecast,
    "find_exercises": _tool_find_exercises,
    "propose_plan_change": _tool_propose_plan_change,
    "explain": _tool_explain,
    "log_session": _tool_log_session,
    "log_extra_workout": _tool_log_extra_workout,
    "correct_logged_workout": _tool_correct_logged_workout,
    "record_exercise_preference": _tool_record_exercise_preference,
    "clear_limitation": _tool_clear_limitation,
    "plan_event": _tool_plan_event,
    "cancel_event": _tool_cancel_event,
    "change_walks": _tool_change_walks,
    "change_routine": _tool_change_routine,
}


def _tool_report_health_concern(args: dict, ctx: ToolContext) -> dict:
    """The model read a red flag the keywords missed. Taken only with the athlete's own
    words from this message (a profile note or a tool result can't raise one)."""
    parsed = HealthConcernArgs.model_validate(args)
    kind = red_flags.parse_kind(parsed.kind)
    if kind is None:
        return {"ok": False, "detail": f"kind must be one of {red_flags.MODEL_KINDS}"}
    if not red_flags.quoted(ctx.message, parsed.quote):
        return {"ok": False, "detail": "quote must be the athlete's own words from this message"}
    if not red_flags.quoted(ctx.message, parsed.quote, kind):
        what = ("nothing in their words is about their age" if kind == "minor" else
                "pain in a joint or muscle is for you to coach: take the load off it with "
                "a change to the plan, and say to see a physio or doctor if it lasts")
        return {"ok": False, "detail": (
            f"not recorded: {what}. Answer their message as their coach, and don't "
            "mention this check")}
    ctx.health_concern = kind
    return {"ok": True, "detail": "recorded; the app answers the athlete"}


_HANDLERS["report_health_concern"] = _tool_report_health_concern
