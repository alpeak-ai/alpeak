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
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from pydantic import BaseModel, Field, ValidationError

from app import i18n
from app.coach import (
    adaptation,
    athlete_state,
    card_words,
    events,
    explain,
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
from app.models import Actual, Plan, TraitStatus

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
    anyway: bool = Field(default=False, description=(
        "true only when you told the athlete why the day they asked for doesn't fit and "
        "they still want it ('keep Wednesday anyway'): one move lands on their day, later "
        "workouts make up for it"))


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
        "what they'll have, one of nothing | dumbbells | bands | hotel_gym | kettlebell | "
        "full_gym, or unknown when they didn't name it (\"limited equipment\", \"not "
        "much\"): the server then asks them. The workouts in those days change to fit it, "
        "and the usual ones come back after. Empty otherwise.",
    )


class CancelEventArgs(BaseModel):
    activity: str = Field(default="", description="the event's activity words")
    day: str = Field(default="", description="its day as the athlete said it")
    every_week: bool = Field(default=False, description="remove every week of a weekly one")


class HealthConcernArgs(BaseModel):
    kind: str = Field(description="medical, pregnancy, eating, self_harm or under_18")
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
        "`new_issues` say what didn't pass, adjust and propose again. Put the whole change "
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
        "saves the event, and returns 2-3 scored ways to fit the week around it (sets kept, "
        "48 h recovery for the muscles it loads, how much moves), best first; the best one is "
        "saved when you reply and the card offers the others. Don't move sessions yourself for an event; don't restate the options. "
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
        "Remove a planned event the athlete says is off (\"bouldering is cancelled\"). "
        "Sessions already moved for it stay where they are.",
        CancelEventArgs,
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


def tool_dicts() -> list[dict]:
    """The tools the model sees."""
    return [t.to_dict() for t in TOOLS]


@dataclass
class ToolContext:
    """Everything a tool execution may touch — all server-side, all through seams."""

    repo: Repository
    catalog: ExerciseCatalog
    memory: object  # MemoryStore
    user_id: str
    conversation_id: str
    plan_provider: Callable[[], Plan | None]  # fresh plan each call
    # The athlete's own recent words: an exercise two capability rungs up is allowed only
    # when they asked for it (DESIGN.md §5 capability model).
    athlete_words: str = ""
    # This turn's message alone: a pain report in it means the region isn't "better".
    message: str = ""
    # This turn's pain / injury / soreness flags as the model read the message (None: no
    # reading, so the keyword backup reads `message`).
    flags: tuple | None = None
    # The coach's last reply before this message (context only; it confirms nothing).
    coach_words: str = ""
    # What the server had the coach ask the athlete to confirm on its last turn
    # (UserModel.awaiting_confirmation keys): a plain "yes" answers these, nothing else.
    awaited: frozenset[str] = frozenset()
    # Side-effect tools that ran this turn (capped at MAX_WRITES_PER_TURN).
    writes: int = 0
    # A red flag the model reported this turn (red_flags.KINDS), with the athlete's words.
    health_concern: str | None = None
    # The once-per-turn checks on a proposed edit (app/coach/day_check.py) already spoke.
    day_checked: bool = False
    extra_day_asked: bool = False
    dislikes_checked: bool = False
    # plan_event saved days this turn: the week is already fitted around them in one pass.
    days_fitted: bool = False
    # The model gateway, for tools that ask a model themselves (the week writer).
    gateway: object | None = None


# Tools that write at once, during the turn (a plan change is saved when the turn ends). One turn
# may run at most MAX_WRITES_PER_TURN of them; injected or runaway turns can't rewrite a
# whole history.
SIDE_EFFECT_TOOLS = frozenset({
    "log_session", "log_extra_workout", "correct_logged_workout", "record_exercise_preference",
    "clear_limitation", "plan_event", "cancel_event",
})
MAX_WRITES_PER_TURN = 4
# Tools that change the plan: refused while a health flag pauses it.
PLAN_CHANGE_TOOLS = frozenset({"propose_plan_change", "plan_event"})

_AFFIRM = re.compile(
    r"^\W*(?:yes|yep|yeah|yup|sure|ok|okay|correct|right|exactly|confirm(?:ed)?|"
    r"go ahead|do it|please do|that's right|thats right|sounds good)\b",
    re.IGNORECASE,
)
_STOP_WORDS = frozenset({"the", "and", "with", "on", "of", "a", "an", "to", "my", "your"})
# Words that name a kind of workout, a body area or a time on their own, never one
# exercise: "push day" is not "push press", "back from holiday" is not "back squat"
#.
_GENERIC_WORDS = frozenset({
    "push", "pull", "back", "front", "upper", "lower", "body", "full", "legs", "arms",
    "core", "chest", "workout", "session", "training", "today", "yesterday", "morning",
    "evening", "week", "heavy", "light", "easy", "hard", "with", "from", "into", "this",
    "that", "done",
})


def _says(text: str, phrase: str) -> bool:
    """`phrase` appears in `text` as whole words (a plural 's' allowed)."""
    p = " ".join((phrase or "").lower().split())
    if not p:
        return False
    return re.search(rf"(?<![\w']){re.escape(p)}(?:e?s)?(?!\w)", text.lower()) is not None


def _names_any(text: str, names: list[str]) -> bool:
    """Does `text` name one of `names`: the whole name, or for a name of several words
    one of its distinctive words ("squat" for "Barbell Back Squat")?"""
    for name in names:
        n = (name or "").strip().lower()
        if not n:
            continue
        if _says(text, n):
            return True
        words = re.findall(r"[a-z]{4,}", n)
        if len(n.split()) > 1 and any(
            _says(text, w) for w in words if w not in _STOP_WORDS | _GENERIC_WORDS
        ):
            return True
    return False


def _says_any(text: str, phrases: list[str]) -> bool:
    return any(_says(text, p) for p in phrases)


# A sentence that turns the thing down or puts it off is not a request for it.
_NEGATED = re.compile(
    r"\b(?:do not|not|no|never|stop|cancel|without|wait|hold off|later|nope|nah)\b|n['’]?t\b",
    re.IGNORECASE,
)
# "Can you send it to my watch?" asks for it; "should I sync?" asks about it.
_REQUEST = re.compile(r"\b(?:can|could|would|will) you\b|\bplease\b", re.IGNORECASE)
_QUESTION_START = re.compile(
    r"^\W*(?:should|shall|what|why|how|when|where|who|which|is|are|was|were|does|did|has|"
    r"have|will|would|can|could|may|might|do (?:i|you|we))\b",
    re.IGNORECASE,
)
# A workout the athlete says they did, skipped or wants changed.
_LOG_VERB = re.compile(
    r"\b(?:log|logged|did|done|trained|worked out|lifted|ran|skipped|missed|change|"
    r"fix|correct|update|wrong|forgot)\b",
    re.IGNORECASE,
)
#: A question the coach asked stays open for the athlete's next message only, and not
#: for longer than this.
CONFIRM_TTL = timedelta(minutes=30)


def _sentences(text: str) -> list[str]:
    return [p for p in re.split(r"(?<=[.!?;])\s+|\n+", text or "") if p.strip()]


def _is_question(sentence: str) -> bool:
    """A question about the thing, not a request for it."""
    asks = "?" in sentence or _QUESTION_START.match(sentence) is not None
    return asks and _REQUEST.search(sentence) is None


def _asks_for(text: str, names: list[str], match, *, negation: bool = True) -> bool:
    """One sentence of `text` names the thing, as a request or a statement: not a
    refusal ("don't sync"), not a question about it ("should I sync?")."""
    for sentence in _sentences(text):
        if not match(sentence, names):
            continue
        if negation and _NEGATED.search(sentence):
            continue
        if _is_question(sentence):
            continue
        return True
    return False


def _says_yes(text: str) -> bool:
    """A plain yes: "ok but don't send it", "sure?" and long answers are not one."""
    t = (text or "").strip()
    return (
        bool(_AFFIRM.match(t)) and not _NEGATED.search(t) and "?" not in t
        and re.search(r"\b(?:but|except|unless|although)\b", t, re.IGNORECASE) is None
        and len(t.split()) <= 12
    )


def open_questions(user, now: datetime | None = None) -> frozenset[str]:
    """What the coach asked the athlete to confirm on its last turn, still fresh."""
    now = now or datetime.now(UTC)
    keys = set()
    for key, asked in (user.awaiting_confirmation or {}).items():
        try:
            if now - datetime.fromisoformat(asked) <= CONFIRM_TTL:
                keys.add(key)
        except (TypeError, ValueError):
            continue
    return frozenset(keys)


def take_open_questions(repo: Repository, user_id: str) -> frozenset[str]:
    """The questions open for the message that just arrived, taken off the athlete's
    record: this message answers them or nothing does."""
    user = repo.get_user_model(user_id)
    keys = open_questions(user)
    if user.awaiting_confirmation:
        user.awaiting_confirmation = {}
        repo.save_user_model(user)
    return keys


# Words a bare "change my plan" is made of, in English, French, German and Italian. A message made only of
# these asks for a change without saying which one; any other word (a day, an exercise,
# "shorter", "more arms", "variety") says what they want.
_BARE_WORDS = """
can could would will you please pls plz i i'd id i'm im want wanna like to need change changes
changed modify update adjust switch tweak redo rework rethink mix shake up my the a an
this that it its plan plans program programme routine workouts workout training schedule
something things stuff bit little some different new else hey hi hello coach let's lets
us me give make do just again around now maybe kind of for so ok okay
changer change changez modifie modifier modifiez mets ajuste ajuster refais revois mon ma
mes le la les plan programme entraînement entraînements entrainement entrainements séance
séances seance seances peux pouvez pourrais pourriez tu vous s'il te plaît plait stp svp
je j'aimerais j'voudrais voudrais veux aimerais un une peu quelque chose autre différent
différente nouveau nouvelle bonjour salut coach
ändern ändere änderst anpassen pass passe an umbauen bau baue um mach mache neu
kannst du könntest bitte ich möchte würde will gern gerne mein meine meinen den die das dem
ein eine einen plan trainingsplan training workout workouts etwas was anderes andere
anders neues neuer hallo hi hey servus mal ein bisschen bisschen
cambia cambiare cambiami modifica modificare modificami aggiorna rifai rivedi sistema
il lo la i gli le mio mia miei mie programma piano allenamento allenamenti scheda
puoi potresti per favore perfavore vorrei voglio mi ti qualcosa altro diverso diversa
nuovo nuova un una po' po ciao ehi coach
"""
_BARE_CHANGE = frozenset(_BARE_WORDS.split())
_CHANGE_LIST = """
change changes changed modify update adjust switch tweak redo rework rethink
different changer modifie modifier modifiez ajuste ajuster refais revois différent différente
ändern ändere änderst anpassen umbauen anders anderes andere
cambia cambiare cambiami modifica modificare modificami rifai rivedi diverso diversa
"""
_CHANGE_WORDS = frozenset(_CHANGE_LIST.split())


#: The athlete asking for a particular change themselves ("move it to Friday instead").
_ASKS_AN_EDIT = re.compile(
    r"\b(?:move|shift|put|swap|replace|instead|push|pull|drop|add)\b"
    r"|\b(?:deplace|decale|mets|remplace|echange|a la place|enleve|ajoute)"
    r"|\b(?:sposta|metti|sostituisci|scambia|invece|togli|aggiungi|anticipa|posticipa)\b", re.IGNORECASE)


def _is_about_days(message: str | None, plan: Plan, *, writer: bool = False) -> bool:
    """Whether the message tells about days rather than asks for an edit: they can't train,
    or what they'll have while away (after being asked; with the week writer, whenever they
    say it: the writer reads it with what they said before, so "I'll have dumbbells there"
    or "I can train Friday, with bands only" redoes those days). Their own named edit still
    goes through: the user decides (AGENTS.md rule 12)."""
    from app.coach import away, days

    text = "".join(c for c in unicodedata.normalize("NFKD", (message or "").lower())
                   if not unicodedata.combining(c))
    if not text or _ASKS_AN_EDIT.search(text):
        return False
    if away.says_no_training(text):
        return True
    asked = writer or any(days.is_day_record(e) and (e.note or "") == events.KIT_ASKED
                          for e in plan.events)
    return asked and away.trains_there(text)


def says_nothing_to_change(message: str | None) -> bool:
    """The message asks for a plan change and says nothing about what ("Change my plan",
    "can you update my workouts?", "change mon programme stp")."""
    words = re.findall(r"[\w'’]+", (message or "").lower().replace("’", "'"))
    if not words or len(words) > 12:
        return False
    return any(w in _CHANGE_WORDS for w in words) and all(w in _BARE_CHANGE for w in words)


def _ask_first(ctx: ToolContext, key: str) -> None:
    """Remember that the athlete is being asked to confirm `key`. Only this, written by
    the server, makes their next "yes" count: the coach's own words can't."""
    user = ctx.repo.get_user_model(ctx.user_id)
    user.awaiting_confirmation[key] = datetime.now(UTC).isoformat()
    ctx.repo.save_user_model(user)


def athlete_confirmed(ctx: ToolContext, names: list[str], key: str, *,
                      phrases: bool = False, negation: bool = True) -> bool:
    """The athlete asked for this in their own words in THIS message, or said a plain
    yes to the question the server had the coach ask on its last turn (`key`). Earlier
    messages, the profile, a watch, a tool result or the coach's own reply never count
. With `phrases`, each name must
    appear whole (no single-word fallback)."""
    match = _says_any if phrases else _names_any
    if _asks_for(ctx.message or "", names, match, negation=negation):
        return True
    return key in ctx.awaited and _says_yes(ctx.message)


def asked_about_day(ctx: ToolContext, day_words: list[str]) -> bool:
    """The athlete says what they did on that day, or asks to change it: the day's name
    next to a word for doing or fixing a workout. "See you Monday" is neither."""
    for sentence in _sentences(ctx.message or ""):
        if (_says_any(sentence, day_words) and _LOG_VERB.search(sentence)
                and not _is_question(sentence)):
            return True
    return False


_FINE = (r"fine|ok|okay|better|good|great|healed|recovered|pain[- ]free|cleared|"
         r"back to normal|100 ?%")
_FINE_WORDS = re.compile(
    rf"\b(?:{_FINE}|all good|no (?:more )?pain|no longer (?:hurts?|sore|painful)|"
    r"(?:doesn't|does not|don't|do not) (?:hurt|bother)(?:s)?(?: me)?(?: any ?more)?|"
    r"stopped hurting|is gone|has gone)\b",
    re.IGNORECASE,
)
_NOT_FINE = re.compile(
    rf"(?:\bnot|n['’]?t|\bnever|\bhardly|\bbarely)\s+(?:\w+\s+){{0,2}}(?:{_FINE})\b"
    r"|\bstill\b|\bworse\b|\bagain\b",
    re.IGNORECASE,
)


def says_region_is_fine(ctx: ToolContext, region: str) -> bool:
    """The athlete says their `region` is fine in this message ("my knee is fine", "knee
    feels better", "my back doesn't hurt any more"), or says a plain yes to the server's
    question about it. Naming the area is not enough ("is my knee ok to squat?", "my knee
    isn't better", "I'm back from holiday")."""
    r = re.escape(" ".join(region.lower().split()))
    about = re.compile(
        rf"\b(?:my|the|your)\s+(?:\w+\s+)?{r}s?\b"
        rf"|\b{r}s?\s*(?:is|are|'s|feels?|has|have|seems?|doesn't|does not|isn't|no longer|"
        rf"now|ok|okay|fine|better|good|healed|recovered)\b",
        re.IGNORECASE,
    )
    for sentence in _sentences(ctx.message or ""):
        if (about.search(sentence) and _FINE_WORDS.search(sentence)
                and not _NOT_FINE.search(sentence) and not _is_question(sentence)):
            return True
    return f"clear:{region.strip().lower()}" in ctx.awaited and _says_yes(ctx.message)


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
        ctx.repo, ctx.user_id, as_of=date.today(), weeks=parsed.weeks, exercise=parsed.exercise,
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
            "No forecast on this plan: none of its main lifts has logged weights yet. "
            "Logging the weights makes one next plan.")}
    # The model reads the band for this week and the block's last week, not every week.
    lifts = []
    status = {s["exercise_id"]: s for s in out["status"]}
    today = date.today()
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
    return {
        "ok": True,
        "plan_id": plan.id,
        "version": plan.version,
        "title": plan.title,
        "upcoming": upcoming,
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
                                          asked=ctx.athlete_words)
    found = session_edit.find_exercises(
        ctx.catalog, screen, muscle=parsed.muscle, pattern=parsed.pattern,
        query=parsed.query, limit=parsed.limit,
    )
    if found:
        return {"ok": True, "exercises": found}
    unhurt = session_edit.Screen.for_user(
        user.model_copy(update={"injuries": [], "sore_regions": []}) if user else None,
        inputs=inputs, asked=ctx.athlete_words)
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


def _extra_without_a_day(args: dict, ctx: ToolContext) -> str | None:
    """Once per turn: an extra workout when neither the athlete nor the coach's last
    message named a day. The athlete decides when they train, so the coach asks."""
    from app.coach import day_check

    ops = args.get("ops") if isinstance(args, dict) else None
    if ctx.extra_day_asked or not ctx.message or not isinstance(ops, list) or not any(
            isinstance(op, dict) and op.get("action") == "add_session" for op in ops):
        return None
    words = f"{ctx.message} {ctx.athlete_words} {ctx.coach_words}"
    if day_check.named_days(words, date.today()) or day_check.names_a_weekday(words):
        return None
    ctx.extra_day_asked = True
    return ("not proposed: the athlete didn't say which day the extra workout goes on. "
            "Ask them in one short line which day suits them (you may suggest one), and "
            "propose it once they say.")


def _asked_for_unbalanced(result: adaptation.DiffResult, ctx: ToolContext) -> list:
    """The `pattern_gap` issues a refused change has only because of an exercise the
    athlete named in this message (their choice), when nothing else refused it."""
    from app.coach.safety import Issue

    issues = list(result.new_issues or [])
    gaps = [i for i in issues if isinstance(i, Issue) and i.kind == "pattern_gap"]
    if result.applied or not gaps or len(gaps) != len(issues):
        return []

    def names(i: Issue) -> list[str]:
        ex = ctx.catalog.get(i.exercise)
        return [n for n in (i.name, ex.name if ex is not None else "") if n]

    named = [i for i in gaps
             if athlete_confirmed(ctx, names(i), f"balance:{i.exercise}", phrases=True)]
    return named if len(named) == len(gaps) else []


def _tool_propose_plan_change(args: dict, ctx: ToolContext) -> dict:
    """Resolve the model's ops into a typed PlanDiff, validate on a copy (no persist),
    and return the preview + expected_version for the version-checked apply."""
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    from app.coach import session_edit

    if says_nothing_to_change(ctx.message):
        # "Change my plan" names no change: a card built from it is a guess at what they
        # want (coach eval change_my_plan: a full rework, with exercises they never do).
        return {"ok": False, "needs_detail": True, "detail": (
            "not proposed: the athlete asked for a change without saying what. Ask them in "
            "one short line what they'd like different (for example the exercises, the "
            "days, how long or how hard the workouts are) and propose nothing until they "
            "say. Don't guess and don't list a new plan.")}
    if (note := _extra_without_a_day(args, ctx)) is not None:
        return {"ok": False, "needs_detail": True, "detail": note}
    if ctx.days_fitted and not _ASKS_AN_EDIT.search(ctx.message or ""):
        # The days were saved and the week fitted around them this turn: an edit on top,
        # that they didn't ask for, would undo that fit (live run: a hotel-gym trip came
        # back as two workout moves nobody asked for).
        return {"ok": False, "detail": (
            "not proposed: the week is already fitted around the days plan_event saved "
            "this turn. Reply to the athlete now; change nothing else they didn't ask for.")}
    if _is_about_days(ctx.message, plan, writer=_writer_on(ctx)):
        # Days they can't train, or the equipment for days away they were asked about:
        # those are day records, and the week is fitted around them in one pass (an edit
        # made here moved a workout onto the very day they couldn't train).
        return {"ok": False, "detail": (
            "not proposed: the athlete is telling you about their days (days they can't "
            "train, or what they'll have while away). Call plan_event with only the days "
            "they named instead; it fits the week around them.")}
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
        replaced=replaced, state=state, asked=ctx.athlete_words,
    )
    diff.ops, revised = pending_proposal.fold(
        diff.ops, extras, replaced, ctx.catalog, user.goals[0] if user.goals else None
    )
    diff.ops, reshape_revised = pending_proposal.fold_reshapes(
        diff.ops, reshaped, plan, base, ctx.catalog
    )
    revised += reshape_revised
    diff.scope = parsed.scope or diff.scope
    from app.models import DiffOpType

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
    _fold_named_into_block(base, diff, ctx.message, ctx.catalog,
                           user.goals[0] if user.goals else None)
    from app.coach import day_check

    if ctx.message and (kept := day_check.keep_to_named(
            ctx.message, diff, base, context or {}, earlier=ctx.athlete_words)) is not None:
        notes.append(kept)
    if (told := _edit_checks(ctx, diff, base, context or {}, user, inputs,
                             injuries)) is not None:
        return told
    diff.ops = _without_moves_in_place(diff.ops, base, notes)
    # Apply to a copy + full validator run — the single verdict (DESIGN §4). NOT persisted.
    # A past workout never logged was missed: it trained nothing (safety._recovery_issues).
    result = adaptation.validate_and_apply(plan, diff, ctx.catalog, today=date.today())
    # The athlete heard why their day doesn't fit and still wants it: their call, like
    # "Do it anyway" in the app (app/coach/session_move.py).
    insisted = (_anyway_move(plan, diff, result, ctx.catalog)
                if parsed.anyway and diff.ops and not result.applied and not result.conflict
                else None)
    if insisted is not None:
        diff, result = insisted.diff, adaptation.validate_and_apply(
            plan, insisted.diff, ctx.catalog, today=date.today(), accepted=insisted.accepted)
    # Two lifts for one movement and none for another (change.balanced_patterns.v1) binds
    # the coach's own picks; an exercise the athlete asked for by name is their call: it
    # goes in, and the reply says what the workout lost.
    unbalanced = _asked_for_unbalanced(result, ctx) if diff.ops else []
    if unbalanced:
        result = adaptation.validate_and_apply(plan, diff, ctx.catalog, today=date.today(),
                                               accepted=[*(insisted.accepted if insisted else []),
                                                         *unbalanced])
    # Refused as asked: the closest version that passes, never the checks' words
    # ("move today's workout to tomorrow" came back as a blocked card).
    fix = None
    if diff.ops and not result.applied and not result.conflict:
        from app.coach import plan_fix

        fix = plan_fix.find(plan, diff, result, ctx.catalog, today=date.today())
        if fix is not None:
            refused_issues = list(result.new_issues or [])
            diff, result = fix.diff, fix.result
    moved_up = None
    if diff.ops and result.applied:
        # A workout done before its week: the ones after it move up (app/coach/move_up.py).
        from app.coach import move_up

        if (moved_up := move_up.extend(plan, diff, ctx.catalog, today=date.today())):
            diff, result = moved_up.diff, moved_up.result
    from app.coach import session_length

    # Read from the plan with the change applied: the same estimate the workout shows.
    lengths, over_time = session_length.check(
        plan, result.plan if result.applied else adaptation.apply_diff(plan, diff, ctx.catalog),
        diff, session_length.window_minutes(user, inputs), ctx.catalog,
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
        out["ops"], lengths, card_summary.upcoming_workouts(plan, date.today()))
    if insisted is not None and result.applied:
        out["accepted"] = insisted.accepted
        out["note"] += (" The athlete chose this day after hearing why it doesn't fit, so "
                        "it is on their day; don't warn again." + (
                            " Later workouts make up for it (`made_up`): say so in one "
                            "short sentence." if insisted.note else ""))
        if insisted.note:
            out["made_up"] = insisted.note
    if unbalanced and result.applied:
        out["unbalanced"] = [str(i) for i in unbalanced]
        out["note"] += (" The athlete asked for this exercise, so it is in, but the workout "
                        "now has two exercises for one movement and none for another "
                        "(`unbalanced`): say so in one short plain sentence, as a heads-up, "
                        "not a warning they must answer.")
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
        out["note"] += (f" {fix.note} Tell the athlete in one or two plain sentences what is "
                        "different from what they asked and why (`adjusted` says it in their "
                        "language); never quote the plan checks, their numbers or ISO dates."
                        + (" If they then still want the day they asked for, propose that "
                           "move again with anyway=true." if fix.kind == "other_day" else ""))
    elif diff.ops and not result.applied and not result.conflict:
        from app.coach import plan_fix

        # Nothing passes: the model looks for another way; the athlete never sees this card.
        out["blocked_why"] = plan_fix.blocked_words(result.new_issues or [])
        out["note"] = (
            "This change fails the plan checks as asked (new_issues), and the app found no "
            "version that passes, so the athlete will NOT see this card. Find another way "
            "that still gives them what they want (another day, also moving the next "
            "workout, fewer sets, a different exercise) and call propose_plan_change again. "
            "If nothing fits, say plainly why (`blocked_why` says it in their language) and "
            "offer two concrete options. Never quote the checks, their numbers or ISO dates."
        )
    if diff.ops and (left := _named_but_untouched(base, diff, ctx.message)):
        # The athlete named it in this message, and the change leaves it as it was
        # (live 2026-11-28: "…1 min plank" came back without the plank, because the
        # workout already had a 40 s one). For the model to check, not the athlete.
        out["named_but_unchanged"] = left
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


def _anyway_move(plan: Plan, diff, refused, catalog):
    """One move the athlete insists on after a warning, with the later workouts making up
    for it (`session_move.Move`), or None: more than one move, other changes in it, or a
    refusal that isn't only the rhythm of the week."""
    from app.coach import session_move
    from app.models import DiffOpType

    issues = list(refused.new_issues or [])
    if (len(diff.ops) != 1 or diff.ops[0].op != DiffOpType.move_session
            or not diff.ops[0].session_id or not diff.ops[0].new_date or not issues
            or any(getattr(i, "kind", None) not in session_move.OVERRIDABLE for i in issues)):
        return None
    try:
        return session_move.plan_move(plan, diff.ops[0].session_id, diff.ops[0].new_date,
                                      catalog, today=date.today(), anyway=True)
    except (session_move.MoveRefused, LookupError):
        return None


def _without_moves_in_place(ops: list, base: Plan, notes: list[str]) -> list:
    """A move to the day the workout is already on changes nothing: drop it, so the athlete
    never gets a card that says "move Friday 11 Dec to Friday 11 Dec" (nightly eval,
    2026-12-08). With nothing else in the change, the model is told nothing was proposed."""
    from app.models import DiffOpType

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
                 injuries: tuple[str, ...]) -> dict | None:
    """Once per turn each: an edit to another day than the one the athlete named, or one
    that keeps an exercise they'd rather not do, goes back to the model to propose again
    (app/coach/day_check.py). Nothing is shown to the athlete."""
    from app.coach import day_check

    if not ctx.message or not diff.ops:
        return None
    if not ctx.day_checked and (
            note := day_check.wrong_day(ctx.message, diff, base, context,
                                        earlier=ctx.athlete_words)) is not None:
        ctx.day_checked = True
        return {"ok": False, "wrong_day": True, "detail": note}
    if not ctx.dislikes_checked:
        screen = session_edit.Screen.for_user(user, injuries=injuries, inputs=inputs)
        note = day_check.disliked_kept(ctx.message, diff, screen.constraints.avoid_names,
                                       list(user.preferred_exercises or []))
        if note is not None:
            ctx.dislikes_checked = True
            return {"ok": False, "disliked_kept": True, "detail": note}
    return None


def _protected(user) -> list[str]:
    """Durable injuries + areas sore right now, limited to regions the screens know."""
    return athlete_state.protected_regions(
        user, date.today(), known=set(adaptation._REGION_MUSCLES)
    )


def _adds_load(op) -> bool:
    """Ops that put work on a day: a new or moved session, a reshaped one, more sets, less
    in reserve."""
    from app.models import DiffOpType

    if op.op in (DiffOpType.add_session, DiffOpType.move_session, DiffOpType.set_exercises):
        return True
    if op.op == DiffOpType.adjust_sets:
        return (op.sets_delta or 0) > 0
    if op.op == DiffOpType.adjust_intensity:
        return (op.intensity_delta or 0) < 0
    return op.op == DiffOpType.swap_exercise


def _dose(p) -> str:
    """"3×40s" or "3×8-12": what the athlete would see for a prescription."""
    if p.work_seconds:
        return f"{p.sets}×{p.work_seconds}s"
    reps = (f"{p.rep_low}-{p.rep_high}" if p.rep_low and p.rep_high and p.rep_low != p.rep_high
            else str(p.rep_low or p.rep_high or ""))
    return f"{p.sets}×{reps}".rstrip("×")


def _fold_named_into_block(plan: Plan, diff, message: str, catalog: ExerciseCatalog,
                           goal: str | None) -> None:
    """A timed step the athlete listed in their circuit that the workout already has
    elsewhere moves into the circuit, at the circuit's dose (live runs 2026-11-28: "…1 min
    plank, 3 rounds" twice came back with the workout's 40 s plank left where it was, even
    after the model was told). Only when every new step shares one dose, so the
    athlete's dose for it is known, and only for timed work."""
    from app.coach import rest, session_edit
    from app.models import DiffOpType

    said = session_edit._ref_words(message or "")
    if not said:
        return
    sessions = {s.id: s for s in plan.all_sessions()}
    for op in diff.ops:
        session = sessions.get(op.session_id or "")
        if op.op != DiffOpType.set_exercises or session is None or not op.new_prescriptions:
            continue
        old = {p.id for p in session.prescriptions}
        added = [p for p in op.new_prescriptions if p.id not in old]
        timed = [p for p in added if p.work_seconds and p.superset_group]
        letters = {p.superset_group for p in timed}
        if len(timed) < 2 or len(letters) != 1:
            continue
        doses = {(p.work_seconds, p.sets) for p in timed}
        if len(doses) != 1:
            continue
        (work, sets), (letter,) = next(iter(doses)), letters
        names = {p.display_name.lower() for p in added}
        moved: list[str] = []
        ps = list(op.new_prescriptions)
        for p in session.prescriptions:
            words = session_edit._ref_words(p.display_name)
            now = next((x for x in ps if x.id == p.id), None)
            if (now is None or not p.work_seconds or not words or not words <= said
                    or p.display_name.lower() in names or now.superset_group == letter
                    or now.work_seconds != p.work_seconds or now.sets != p.sets):
                continue
            ps.remove(now)
            last = max(i for i, x in enumerate(ps) if x.superset_group == letter)
            ps.insert(last + 1, now.model_copy(update={
                "superset_group": letter, "work_seconds": work, "sets": sets,
                "rest_override_seconds": timed[-1].rest_override_seconds,
            }))
            moved.append(p.display_name)
        if not moved:
            continue
        reshaped = session.model_copy(update={"prescriptions": ps})
        rest.assign_rests(reshaped, catalog, goal)
        op.new_prescriptions = reshaped.prescriptions
        note = f"moved {', '.join(moved)} into it ({sets}×{work}s)"
        op.rationale = f"{op.rationale}; {note}" if op.rationale else note


def _named_but_untouched(plan: Plan, diff, message: str) -> list[str]:
    """Exercises the athlete named in `message` that sit in a workout this change adds a
    timed block to, and that the change leaves as they were. Each line says where it
    stays, so the model can include it when the ask was for it to be part of the change."""
    from app.coach import session_edit
    from app.models import DiffOpType

    said = session_edit._ref_words(message or "")
    if not said:
        return []
    sessions = {s.id: s for s in plan.all_sessions()}
    out: list[str] = []
    for op in diff.ops:
        # Only a timed block (a finisher, a circuit): the ask lists its steps, and one
        # already in the workout is easy to leave out. Other adds rarely re-list.
        if op.op != DiffOpType.set_exercises or not any(
                p.work_seconds for p in op.new_prescriptions or []):
            continue
        session = sessions.get(op.session_id or "")
        if session is None:
            continue
        old = {p.id: p for p in session.prescriptions}
        after = {p.id: p for p in op.new_prescriptions or []}
        added = [p for p in op.new_prescriptions or [] if p.id not in old]
        if not any(p.work_seconds for p in added):
            continue  # no new timed block: an edit of what was there
        block = {p.superset_group for p in added if p.work_seconds and p.superset_group}
        added_names = {p.display_name.lower() for p in added}
        for p in session.prescriptions:
            words = session_edit._ref_words(p.display_name)
            if not words or not words <= said or p.display_name.lower() in added_names:
                continue
            now = after.get(p.id)
            if now is None or (
                    (now.superset_group and now.superset_group in block)
                    or _dose(now) != _dose(p)):
                continue  # taken out, moved into the block or re-dosed: addressed
            dose = _dose(p)
            line = (f"{p.display_name}: the athlete named it in this message, and it stays "
                    f"as it was ({dose}"
                    + (f", in superset {p.superset_group}" if p.superset_group else "")
                    + "). If they asked for it as part of this change, add it with the "
                    "dose they gave.")
            if line not in out:
                out.append(line)
    return out


def _state_advisories(diff, plan: Plan, catalog: ExerciseCatalog,
                      state: athlete_state.AthleteState) -> list[str]:
    """Not blocking (the athlete decides): a changed or added session in the next two days
    while recovery reads stretched, or on muscles trained outside the plan the day before
    or after. The coach says so in a line and offers the easier option."""
    from app.coach.session_edit import day_label
    from app.models import DiffOpType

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
    `dropped` / `new_issues`, the parts the model needs to correct itself, so it gets the
    change in plain lines instead; the card still gets the full ops."""
    if name == "plan_event" and out.get("ok"):
        return {
            "ok": True, "event": out.get("described"), "fits": out.get("fits"),
            "note": out.get("note"),
            "options": [
                ("RECOMMENDED: " if o.get("recommended") else "") + o.get("label", "")
                + " (" + "; ".join(o.get("summary") or []) + ")"
                for o in out.get("options") or []
            ],
            "card": "the recommended way is saved when you reply; the card offers the others. "
            "Don't restate them" if out.get("options")
            else "none",
        }
    if name != "propose_plan_change" or not out.get("ok"):
        return out
    from app.coach import session_length

    slim = {k: v for k, v in out.items()
            if k not in ("ops", "plan_id", "version", "loop", "session_length", "over_time",
                         "summary")}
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
            "workout. Reply in one or two short sentences: why, then, if it runs over, ask "
            "if the longer workouts are OK. Don't list days, exercises or minutes per workout."
        )
        if over := out.get("over_time"):
            longest = max(over, key=lambda e: e["minutes"])
            slim["over_time"] = (
                f"RUNS OVER TIME: up to about {longest['minutes']} min, over the athlete's usual "
                f"{longest['window_minutes']}. Say so in one sentence with that number (never say "
                "it fits) and ask if they're OK with the longer workouts."
            )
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
    if target is not None and _needs_confirmed_correction(target, date.today()):
        # A workout older than yesterday, or one the watch recorded, is history that
        # start loads, forecasts and the profile are built on: logged only when the
        # athlete asked for it in this message (like correct_logged_workout).
        day = athlete_state.session_day(target)
        days = [day.strftime("%A"), day.isoformat(), day.strftime("%d %b").lstrip("0")]
        named = [p.display_name for p in target.prescriptions
                 if p.id in {e.prescription_id for e in parsed.entries}]
        key = f"log:{target.id}"
        if not (asked_about_day(ctx, days)
                or athlete_confirmed(ctx, named, key, negation=False)):
            _ask_first(ctx, key)
            return {"ok": False, "needs_confirmation": True, "detail": (
                f"not logged: the athlete didn't ask to log {day.strftime('%A %d %b')}'s "
                "workout in this message. Ask them in one line to confirm what they did "
                "that day; log it only once they say yes.")}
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
    from datetime import date

    from app.coach import ad_hoc

    parsed = LogExtraWorkoutArgs.model_validate(args)
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    try:
        day, fixed = ad_hoc.resolve_op_day(parsed.day, parsed.date, date.today(), past=True)
    except ad_hoc.AdHocError as exc:
        return {"ok": False, "detail": str(exc)}
    built: dict = {}

    def _mut(p: Plan) -> None:
        session, actuals, unresolved = ad_hoc.logged_session(
            p, ctx.catalog, day, [e.model_dump() for e in parsed.exercises],
            today=date.today(),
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
    if not says_region_is_fine(ctx, parsed.region):
        _ask_first(ctx, f"clear:{parsed.region.strip().lower()}")
        # Only the athlete can say a protected area is fine, in this message: not a
        # profile note, a pasted text from earlier or the coach's own guess (M8).
        return {"ok": False, "needs_confirmation": True, "detail": (
            f"not cleared: the athlete didn't say their {parsed.region} is fine in this "
            f"message. Ask them in one line whether their {parsed.region} is fine now; clear "
            "it only once they say so.")}
    cleared = athlete_state.clear_limitations(ctx.repo, ctx.user_id, [parsed.region])
    user = ctx.repo.get_user_model(ctx.user_id)
    if not cleared:
        return {"ok": False, "detail": f"nothing stored for {parsed.region!r}",
                "known_injuries": user.injuries, "sore_regions": list(user.sore_regions)}
    return {"ok": True, "cleared": cleared, "known_injuries": user.injuries}


def _tool_plan_event(args: dict, ctx: ToolContext) -> dict:
    """Save a planned event and return the rescheduler's options (DESIGN.md §9)."""
    from app.coach import away, event_service, events

    parsed = PlanEventArgs.model_validate(args)
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    today = date.today()
    if _writer_on(ctx):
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
    # Equipment is never assumed: a kit the athlete didn't name is asked for, with the
    # workouts fitted to body weight meanwhile.
    said = f"{ctx.athlete_words} {ctx.message}"
    inherited = False
    if not parsed.every_week:
        parsed, inherited = _stretch_as_said(parsed, ctx, plan, today)
    kit = parsed.away_equipment.strip()
    kit_unknown = bool(kit) and not parsed.unavailable and not inherited and (
        kit.lower() == "unknown"
        or not away.kit_named(kit, said))
    try:
        event = events.make_event(
            activity=parsed.activity, day=parsed.day, iso=parsed.date,
            end_day=parsed.end_day, minutes=parsed.minutes, intensity=parsed.intensity,
            unavailable=parsed.unavailable, muscles=parsed.muscles, peak=parsed.peak,
            equipment=(away.equipment_for(parsed.away_equipment.split(",")) if inherited
                       else away.equipment_for("nothing" if kit_unknown else parsed.away_equipment)
                       if parsed.away_equipment and not parsed.unavailable else None),
            note=events.KIT_ASKED if kit_unknown and not parsed.unavailable else None,
            max_minutes=(parsed.max_minutes if not parsed.unavailable
                         and not parsed.away_equipment else None),
            said=ctx.message, today=today,
        )
    except events.EventError as exc:
        return {"ok": False, "detail": str(exc)}
    try:
        rec = event_service.record(ctx.repo, ctx.catalog, plan.id, event,
                                   every_week=parsed.every_week, today=today)
    except PlanVersionConflict:
        return {"ok": False, "conflict": True,
                "detail": "plan changed concurrently — try again"}
    preview = event_service.preview_out(rec.plan, rec.reschedule)
    ctx.days_fitted = True
    return {
        "ok": True,
        **preview.model_dump(mode="json"),
        "accepted": list(preview.accepted),
        "described": events.describe(rec.added[0] if rec.added else event),
        "shown": events.shown(rec.added[0] if rec.added else event),
        "weeks": len(rec.added),
        "fits": rec.reschedule.fits,
        "updated": bool(rec.replaced) and not rec.kept,
        "kept": [events.shown(k) for k in rec.kept],
        "kit_unknown": kit_unknown and away.is_away(rec.added[0] if rec.added else event),
    }


def _stretch_as_said(parsed: PlanEventArgs, ctx: ToolContext, plan: Plan,
                     today: date) -> tuple[PlanEventArgs, bool]:
    """The athlete's own words decide what kind of days these are, not the model's
    reading: "can't train" is days off; talk of the equipment they'll have is days away
    still training. A follow-up that names neither (the trip's end date, what they'll
    have there) keeps what they said before about the trip starting that day, and its
    end when it gives none. Also returns whether the equipment came from before."""
    from app.coach import ad_hoc, away, days, events

    if away.says_no_training(ctx.message):
        parsed = parsed.model_copy(update={"unavailable": True, "away_equipment": ""})
    elif away.trains_there(ctx.message):
        parsed = parsed.model_copy(update={
            "unavailable": False, "away_equipment": parsed.away_equipment or "unknown"})
    try:
        start, _ = ad_hoc.resolve_op_day(parsed.day or None, parsed.date or None, today)
    except ad_hoc.AdHocError:
        return parsed, False
    before = next((e for e in plan.events if days.is_day_record(e) and e.date == start), None)
    if before is None:
        return parsed, False
    inherited = False
    names_kind = bool(away.says_no_training(ctx.message) or away.trains_there(ctx.message)
                      or parsed.away_equipment.strip() or parsed.max_minutes)
    if not names_kind:
        parsed = parsed.model_copy(update={
            "unavailable": before.unavailable,
            "away_equipment": ",".join(before.equipment) if before.equipment is not None
            and not before.unavailable else "",
            "max_minutes": before.max_minutes})
        inherited = not before.unavailable and (before.note or "") != events.KIT_ASKED
    said_end = events.stretch_end_in(ctx.message, start)
    same_kind = (bool(parsed.unavailable) == before.unavailable
                 and bool(parsed.max_minutes) == bool(before.max_minutes))
    if same_kind:
        # More about the same stretch (what they'll have, why): it keeps its end. The
        # answer to "What will you have there?" is about the whole trip, whatever end the
        # model read into it (live run: "a pair of light dumbbells" split the trip).
        answers_kit = (before.note or "") == events.KIT_ASKED
        if (before.end_date and said_end is None
                and (not parsed.end_day or answers_kit)):
            parsed = parsed.model_copy(update={"end_day": before.end_date.isoformat()})
    elif (said_end is None and before.end_date and parsed.end_day
          and events.end_of(parsed.end_day, start) == before.end_date):
        # Other days inside it ("I can't train on the Saturday, I fly"): only the days
        # named, not the whole stretch the model copied the end from.
        parsed = parsed.model_copy(update={"end_day": ""})
    return parsed, inherited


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
    posts the week it wrote (or that nothing changed) when it's done."""
    from app.coach import week_jobs
    from app.container import get_container

    del today
    week_jobs.start(get_container(), week_jobs.Job(
        user_id=ctx.user_id, plan_id=plan.id, said=ctx.message, locale=i18n.current(),
        through=through, add=list(add or []), drop=set(drop or ())))
    ctx.days_fitted = True
    return {"ok": True, "queued": True, "writer": True,
            "detail": "the weeks are being written in the background; the reply says so"}


def _tool_cancel_event(args: dict, ctx: ToolContext) -> dict:
    from app.coach import ad_hoc, event_service, events

    parsed = CancelEventArgs.model_validate(args)
    plan = ctx.plan_provider()
    if plan is None:
        return {"ok": False, "detail": "no active plan yet"}
    day = None
    if parsed.day:
        try:
            day = ad_hoc.resolve_day(parsed.day, date.today())
        except ad_hoc.AdHocError as exc:
            return {"ok": False, "detail": str(exc)}
    hit = events.find_event(plan, activity=parsed.activity, day=day)
    if _writer_on(ctx) and (hit is None or not hit.series) and any(
            not e.series for e in plan.events):
        return _write_weeks(ctx, plan, date.today())
    if _writer_on(ctx) and hit is not None and hit.series:
        # A weekly sport (every week, or the one week named) comes off with the weeks
        # written again.
        gone = ({e.id for e in plan.events if e.series == hit.series} if parsed.every_week
                else {hit.id})
        return _write_weeks(ctx, plan, date.today(), hit.date, drop=gone)
    if hit is None:
        listed = "; ".join(events.describe(e) for e in events.upcoming(plan, date.today(), 60))
        return {"ok": False, "detail": "no such planned event"
                + (f" (planned: {listed})" if listed else " (none planned)")}
    plan, gone = event_service.remove(ctx.repo, plan.id, hit.id, series=parsed.every_week,
                                      catalog=ctx.catalog)
    return {"ok": True, "removed": [events.describe(e) for e in gone]}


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
    today = date.today()
    hints = [h for h in (parsed.prescription_id, parsed.exercise) if h]
    try:
        session = log_correction.find_session(
            plan, parsed.session_id, parsed.day, "", today, hints, ctx.catalog)
    except log_correction.CorrectionError as exc:
        return {"ok": False, "detail": str(exc)}

    matched = next((p for p in session.prescriptions if p.id == parsed.prescription_id),
                   None) or session_edit.match_prescription(session.prescriptions, hints,
                                                            ctx.catalog)
    named = [*hints, parsed.done_instead, matched.display_name if matched else ""]
    on = athlete_state.session_day(session)
    days = [on.strftime("%A"), on.isoformat(), on.strftime("%d %b").lstrip("0")]
    key = f"correct:{session.id}"
    if _needs_confirmed_correction(session, today) and not (
            asked_about_day(ctx, days)
            or athlete_confirmed(ctx, named, key, negation=False)):
        _ask_first(ctx, key)
        # An older or watch-recorded workout is real history (start loads, forecasts and
        # the profile are built on it): changed only when the athlete said so (M8).
        day_name = athlete_state.session_day(session).strftime("%A %d %b")
        return {"ok": False, "needs_confirmation": True, "detail": (
            f"not changed: the athlete didn't ask for this change to {day_name}'s workout in "
            "their own words. Ask them in one line to confirm exactly what to change; "
            "correct it only once they say yes.")}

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
        upcoming = log_correction.upcoming_with(plan, saved["avoided"], date.today())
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
}


def _tool_report_health_concern(args: dict, ctx: ToolContext) -> dict:
    """The model read a red flag the keywords missed. Taken only with the athlete's own
    words from this message (a profile note or a tool result can't raise one)."""
    parsed = HealthConcernArgs.model_validate(args)
    kind = red_flags.parse_kind(parsed.kind)
    if kind is None:
        return {"ok": False, "detail": "kind must be one of medical, pregnancy, eating, "
                "self_harm, under_18"}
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
