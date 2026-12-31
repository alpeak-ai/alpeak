from __future__ import annotations

import json
from datetime import date as date_
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, field_serializer

from app.coach.onboarding import Answer as OnboardingAnswer
from app.coach.onboarding import Question as OnboardingQuestion
from app.coach.onboarding import Recap as OnboardingRecap
from app.coach.quick_replies import QuickReply
from app.knowledge.chat_context import ChatCitation
from app.models import ChatMessage, Plan, PlanningInputs, ProfileTrait, Session
from app.models.structured_profile import StructuredProfile

#: The longest message the coach takes (about 1,000 tokens):
#: an unbounded message was paid for on every model call of the turn.
MESSAGE_MAX_CHARS = 4000
#: A 1540 px JPEG is well under 1 MB; base64 adds a third.
PHOTO_MAX_CHARS = 3_000_000
CONVERSATION_ID_MAX_CHARS = 64


class LiveExerciseIn(BaseModel):
    """One exercise of the workout in progress: a planned one by its prescription id, or one
    the athlete `added` on top (the app's own key, with what it takes to do it)."""

    prescription_id: str = Field(max_length=200)
    #: The exercise really done, when it's an added one or done in place of the planned one.
    exercise_id: str | None = Field(default=None, max_length=200)
    added: bool = False
    sets: int = Field(ge=0, le=100)
    done: int = Field(default=0, ge=0, le=100)
    skipped: int = Field(default=0, ge=0, le=100)
    rep_low: int | None = Field(default=None, ge=0, le=1000)
    rep_high: int | None = Field(default=None, ge=0, le=1000)
    work_seconds: int | None = Field(default=None, ge=0, le=6 * 3600)
    rest_seconds: int | None = Field(default=None, ge=0, le=3600)
    per_side: bool = False


class LiveWorkoutIn(BaseModel):
    session_id: str = Field(max_length=200)
    exercises: list[LiveExerciseIn] = Field(default_factory=list, max_length=100)


class ChatRequest(BaseModel):
    # What the athlete typed, or the label of the chip they tapped (shown in the thread).
    message: str = Field(default="", max_length=MESSAGE_MAX_CHARS)
    conversation_id: str | None = Field(default=None, max_length=CONVERSATION_ID_MAX_CHARS)
    # A tap on an onboarding question or the recap card (app/coach/onboarding.py): applied
    # without a model call, so it works with no model key.
    onboarding: OnboardingAnswer | None = None
    # A photo sent with the message (app/coach/photo_log.py), as a data URL. The phone
    # shrinks it to 1540 px first; it is read once and never kept.
    photo: str | None = Field(default=None, max_length=PHOTO_MAX_CHARS,
                              pattern=r"^data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$")
    # The workout they're in the middle of, if any (app/coach/live_workout.py).
    live: LiveWorkoutIn | None = None


class UsageOut(BaseModel):
    model: str = ""
    feature: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    offline: bool = False
    truncated: bool = False  # the model hit max_tokens → reply may be cut off


class ToolCallOut(BaseModel):
    """One tool the coach ran this turn, in order: what it called and whether it worked.
    The coaching eval suite (tests/evals) grades tool use from it; the UI ignores it."""

    name: str
    ok: bool = True
    error: str | None = None
    #: propose_plan_change: what the server left out and why (`dropped` / `new_issues`),
    #: so a turn that ends with no card can be read from the eval report.
    detail: str | None = None


class ChatReason(BaseModel):
    """A rule from the plan's decision trace that the coach's answer used (the `explain`
    tool read it): the reply's "Why?" chip opens its evidence, GET /rulebook/rules/{rule}."""

    rule: str
    title: str
    basis: str


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    flags: list[str] = Field(default_factory=list)
    plan_id: str | None = None
    created_plan: bool = False
    usage: UsageOut = Field(default_factory=UsageOut)
    # A tool-driven plan proposal (propose_plan_change), validated on a copy but NOT yet
    # persisted — the client previews it and POSTs /plans/{id}/adapt/apply to commit
    # (version-checked). None when the turn proposed no plan change.
    plan_diff: AdaptPreviewOut | None = None
    # Curated Knowledge Pack entries the reply cites, numbered as the [n] markers in
    # `reply` (DESIGN.md §8 Knowledge). Empty when nothing was cited.
    citations: list[ChatCitation] = Field(default_factory=list)
    # Suggested replies to this message (app/coach/quick_replies.py): card actions for a
    # proposal plus the model's own suggestions. Empty ⇒ the client shows its static
    # check-in chips.
    quick_replies: list[QuickReply] = Field(default_factory=list)
    # The tools the coach ran this turn (tool-driven turns only; empty during intake).
    tool_calls: list[ToolCallOut] = Field(default_factory=list)
    # Rules from the plan's decision trace the reply rests on (explain tool), for the
    # reply's "Why?" chips. Empty when the coach explained nothing from the trace.
    reasons: list[ChatReason] = Field(default_factory=list)
    # Onboarding: the one question this reply asks, with its own tap answers, or the recap
    # card once everything is answered (app/coach/onboarding.py). None once a plan exists.
    question: OnboardingQuestion | None = None
    recap: OnboardingRecap | None = None
    # What this turn stored, oldest first (the athlete's message, then the replies), with
    # ids and the public conversation id: the client swaps its own copies for these.
    messages: list[ChatMessage] = Field(default_factory=list)


class OnboardingStateOut(BaseModel):
    """GET /onboarding: the question to ask now, or the recap card; both None once a plan
    exists."""

    question: OnboardingQuestion | None = None
    recap: OnboardingRecap | None = None
    has_plan: bool = False
    # Questions answered so far, of `total` (Today's "Finish setting up: 3 of 7 answered").
    answered: int = 0
    total: int = 9
    # Show the first-open welcome (Connect a health app / Skip for now).
    welcome: bool = False
    # Show the first-run tour of the tabs (a plan exists, not shown around yet).
    tour: bool = False
    # Every setup question on one card, with what is answered so far (no plan yet).
    form: list[OnboardingQuestion] = Field(default_factory=list)


class WelcomeIn(BaseModel):
    """POST /onboarding/welcome: what the athlete picked on the welcome screen."""

    choice: Literal["connect", "skip"]


class BudgetOut(BaseModel):
    monthly_budget_usd: float = 0.0  # LLM_MONTHLY_BUDGET_USD; 0 = no cap
    month: str = ""  # UTC month this status is for, "2026-11"
    spent_usd: float = 0.0
    remaining_usd: float = 0.0
    reached: bool = False


class AllowanceOut(BaseModel):
    """This month's coaching allowance as the athlete sees it: a share and plain words,
    never dollars (app.coach.allowance)."""

    tier: str = "included"  # "included" | "trial" | "coach" | "free"
    state: str = "ok"  # "ok" | "low" | "reached" | "not_included"
    percent_used: int = 0
    resets_on: str = ""  # ISO date the allowance renews
    trial_ends_on: str | None = None  # ISO date, while on the trial
    message: str = ""  # what to tell the athlete when not "ok"


class ChatStatusOut(BaseModel):
    """Is the coach available right now? (DESIGN.md §2.9/§8: no key or budget cap ⇒
    the chat surface shows an explicit offline / budget-reached state.)"""

    available: bool
    reason: str  # "ok" | "no_llm_key" | "budget_reached" | "not_included"
    llm_offline: bool  # keyless ⇒ no LLM: chat disabled (503 no_llm_key)
    budget: BudgetOut = Field(default_factory=BudgetOut)
    allowance: AllowanceOut = Field(default_factory=AllowanceOut)


class UsageSummaryOut(BaseModel):
    total_usd: float = 0.0
    event_count: int = 0
    by_feature: dict[str, float] = Field(default_factory=dict)
    by_model: dict[str, float] = Field(default_factory=dict)
    tokens_in: int = 0
    tokens_out: int = 0
    month: str = ""  # UTC month the month_usd figure covers
    month_usd: float = 0.0  # spend in the current month (drives the budget cap)


#: The load convention, stated wherever a weight is entered (UI, coach tools).
WEIGHT_KG_HELP = (
    "kg. Dumbbell / kettlebell lifts: the weight of ONE dumbbell or kettlebell, not the "
    "pair's total (2 x 20 kg dumbbells -> 20). Barbell: bar plus plates. Machine/cable: "
    "the stack setting."
)


# What one logged exercise can be, wherever it is entered (the log screen, the coach's
# tools). Numbers outside these are typos or made up, and they would feed start loads,
# forecasts and the profile.
MAX_LOG_SETS = 100
MAX_LOG_REPS = 1000
MAX_LOG_WEIGHT_KG = 1000.0
MAX_LOG_SECONDS = 6 * 3600
LoggedSets = Annotated[int | None, Field(ge=0, le=MAX_LOG_SETS)]
LoggedReps = Annotated[int | None, Field(ge=0, le=MAX_LOG_REPS)]
LoggedWeight = Annotated[float | None, Field(ge=0, le=MAX_LOG_WEIGHT_KG)]
LoggedRpe = Annotated[float | None, Field(ge=0, le=10)]
LoggedSeconds = Annotated[int | None, Field(ge=0, le=MAX_LOG_SECONDS)]


# Why a set was skipped in the live workout (one tap): the equipment was taken, it hurt, too
# hard, not for them, out of time.
SkipReason = Literal["equipment", "pain", "too_hard", "not_for_me", "no_time"]


class ActualIn(BaseModel):
    """One performed-set record the user (or a connected watch) reports for a prescription."""

    prescription_id: str = Field(max_length=200)
    sets: LoggedSets = None
    reps: LoggedReps = None
    weight_kg: LoggedWeight = Field(default=None, description=WEIGHT_KG_HELP)
    rpe: LoggedRpe = None
    duration_seconds: LoggedSeconds = None  # timed set: how long it lasted
    skipped_sets: LoggedSets = None  # sets of it skipped (sets=0: the whole exercise)
    skip_reason: SkipReason | None = None
    source: str = "manual"  # "manual" | "garmin"


class SetDoneIn(BaseModel):
    """One set of an exercise, when its sets weren't all the same."""

    reps: LoggedReps = None
    weight_kg: LoggedWeight = None
    duration_seconds: LoggedSeconds = None


class LoggedActualIn(ActualIn):
    """One exercise as the app logs it: also the exercise really done in the slot, when it
    wasn't the planned one ("did the barbell version instead"). The slot takes its name
    (session_log.name_done). The coach corrects that with correct_logged_workout instead."""

    exercise_id: str | None = Field(default=None, max_length=200)
    #: Liked doing it, or not (None: not said). Joins the exercises they like or avoid
    #: (app/coach/exercise_taste.py).
    liked: bool | None = None
    #: Done on top of the plan (the live workout's "Add an exercise"): `prescription_id` is
    #: the app's own key for it and `exercise_id` the exercise; it joins the workout.
    added: bool = False
    #: Each set's own numbers, in order, when they differed; `reps` and `weight_kg` are then
    #: the heaviest one's.
    each_set: list[SetDoneIn] | None = Field(default=None, max_length=MAX_LOG_SETS)


class LogSessionRequest(BaseModel):
    # A workout has a handful of exercises; 100 leaves room for any real one.
    entries: list[LoggedActualIn] = Field(default_factory=list, max_length=100)
    mark_done: bool = True
    #: From the live workout: the warm-up was done or skipped.
    warm_up: Literal["done", "skipped"] | None = None
    #: From the live workout: when it started, with the device's UTC offset
    #: ("2026-12-10T18:05:00+01:00"). Teaches the coach when they usually train
    #: (app/coach/training_time.py); a log typed in later sends none.
    started_at: datetime | None = None


class DeleteLogOut(BaseModel):
    """Outcome of deleting a manual log: `removed` when the session itself left the plan
    (a workout logged after the fact); otherwise `session` is what remains."""

    plan_version: int
    removed: bool
    session: Session | None = None
    observations_removed: int = 0


class SessionStatusRequest(BaseModel):
    status: str  # planned | synced | done | skipped


class PlanReportOut(BaseModel):
    """Coherence/safety view of a plan: per-week per-muscle hard-set counts, hard issues
    (empty = coherent), and soft advisories."""

    plan_id: str
    version: int
    by_week: dict[int, dict[str, int]] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)
    advisories: list[str] = Field(default_factory=list)
    # Hard sets actually performed (done sessions only), same week → muscle shape as by_week.
    completed_by_week: dict[int, dict[str, int]] = Field(default_factory=dict)


class AdaptPreviewRequest(BaseModel):
    """Ask for an adaptation proposal. `message` drives the short loop (a chat edit like
    'my knee hurts, swap the squats'); omit it for the medium loop (read Actuals)."""

    message: str | None = Field(default=None, max_length=MESSAGE_MAX_CHARS)


class ChatProgressOut(BaseModel):
    """GET /chat/progress: the step the coach is on ("Reading your plan"), or None, and
    the reply as far as it is written (app/coach/draft.py), or None."""

    status: str | None = None
    draft: str | None = None
    #: Their weeks are being written in the background (app/coach/week_jobs.py): the coach
    #: posts the week in the chat when it's done.
    writing_week: bool = False


class AdaptPreviewOut(BaseModel):
    """A PlanDiff: what changes, why, and whether it passes the validator. A coach change
    in chat comes back saved (`applied`); a preview from /adapt/preview is committed with
    POST /apply (bumping the plan version)."""

    plan_id: str
    loop: str  # "short" | "medium"
    scope: str  # "session" | "block"
    rationale: str
    ops: list[dict] = Field(default_factory=list)
    applicable: bool = True  # False when it would introduce a safety issue
    rejected_reason: str | None = None  # for the coach model and logs, never shown
    new_issues: list[str] = Field(default_factory=list)  # likewise
    #: The change as asked failed the checks and this is the closest version that passes:
    #: what is different and why, in the reader's language (app/coach/plan_fix.py).
    adjusted: str = ""
    #: Not applicable: why, in plain words and the reader's language. The only words of a
    #: refusal the athlete ever sees.
    blocked_why: str = ""

    @field_serializer("new_issues")
    def _issues_shown(self, issues: list[str]) -> list[str]:
        """The plan checks' issues in the reader's language (English as written)."""
        from app.coach.reply_guard import shown_issue

        return [shown_issue(i) for i in issues]

    # Version the preview was computed against; the client passes it back on apply so the
    # server can refuse (409) if a concurrent writer moved the plan in between.
    expected_version: int | None = None
    # Weeks written around what the athlete said about their days (app/coach/week_writer.py):
    # the day they're about, and each workout they change ({session_id, date, focus, lines,
    # tag}), as the card lists them.
    event: dict | None = None
    changes: list[dict] = Field(default_factory=list)
    note: str | None = None
    # Sessions the change makes run past the athlete's usual workout length, with the
    # estimate the workout shows and what to drop to fit (app/coach/session_length.py).
    over_time: list[dict] = Field(default_factory=list)
    # A change to several workouts: the few lines the card leads with (what, where, time),
    # each workout's rows one tap away (app/coach/card_summary.py). Empty for one workout.
    summary: list[str] = Field(default_factory=list)
    #: Saved in the plan already (a coach change is made, not offered: no Apply step since
    #: 2026-12-05). `expected_version` is then the plan's version after it, and
    #: POST /plans/{id}/undo puts the plan back while nothing else changed it.
    applied: bool = False
    #: The plan checks' issues the athlete's own change strains, told as a heads-up
    #: (tools.py `as_asked`): the save accepts these and nothing else. Server-side only.
    accepted: list[str] = Field(default_factory=list, exclude=True)


#: A long plan with every exercise of every workout in one review.
MAX_APPLY_OPS = 600


class AdaptApplyRequest(BaseModel):
    """Commit a previously previewed diff. The ops are passed back verbatim so apply is a
    pure function of the client-approved change (no hidden server state between calls).
    `expected_version` (from the preview) makes the persist a compare-and-set."""

    # Bounded like everything a member can send: a card never holds
    # more than a block's worth of changes.
    loop: str = Field(default="short", max_length=20)
    scope: str = Field(default="session", max_length=20)
    rationale: str = Field(default="", max_length=2000)
    ops: list[dict] = Field(default_factory=list, max_length=MAX_APPLY_OPS)
    expected_version: int | None = None


class LearningOut(BaseModel):
    """One crystallized durable fact for the 'what the coach knows about me' screen."""

    id: str
    type: str
    key: str
    value: str
    confidence: float
    status: str
    first_seen: str
    last_seen: str


class SyncStageOut(BaseModel):
    key: str
    label: str
    status: str  # pending | running | done | warning | error | skipped
    detail: str = ""
    done: int = 0
    total: int = 0


class SyncActivityOut(BaseModel):
    name: str | None = None
    sport: str | None = None
    kind: str = "other"
    day: str
    minutes: int | None = None
    source: str = ""
    device: str | None = None  # the device that recorded it, when the provider says


class SyncJobOut(BaseModel):
    """A sync run the UI follows live: stages in order, the current one's
    progress, warnings that did not stop it, and how it ended."""

    id: str
    kind: str  # sync | import | push
    trigger: str  # manual | scheduled
    state: str  # running | succeeded | partial | failed
    stages: list[SyncStageOut]
    summary: str = ""
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)
    started_at: str
    finished_at: str | None = None
    session_id: str | None = None  # a single-workout push
    target: str = ""  # where workouts go, by the app's name ("Garmin Connect™")
    # The workouts it brought in, newest first: name, sport, kind, day, minutes, source.
    activities: list[SyncActivityOut] = Field(default_factory=list)


class CoachNoteOut(BaseModel):
    """One coach note as Profile shows it: the plain fact, and its id to remove it."""

    id: str
    text: str


class ProfileOut(BaseModel):
    """The assembled AthleteProfile as the profile screen sees it (DESIGN.md §5, §13):
    every persisted trait with governance fields, plus the derived planning inputs."""

    user_id: str
    updated_at: str
    traits: list[ProfileTrait] = Field(default_factory=list)
    planning_inputs: PlanningInputs | None = None
    # Keys of the traits the athlete should be asked Yes/No about: only unconfirmed,
    # user-steerable preferences (session length, frequency, equipment, goals…).
    # Hard facts and data inferences are kept silently (§5, §13).
    to_confirm: list[str] = Field(default_factory=list)
    # key → the plain Yes/No question for each `to_confirm` trait ("Would you rather train
    # with dumbbells?"), never a field name next to a raw value (app/coach/confirm_questions).
    questions: dict[str, str] = Field(default_factory=dict)
    # key → category (about / preferences / history / strength / training / recovery /
    # other) so every client groups traits the same way the coach reasons about them.
    categories: dict[str, str] = Field(default_factory=dict)
    # The fixed categories (goals, schedule, equipment, exercises, capabilities, body,
    # recovery, history, coaching style) projected from the traits + declared intake: what
    # the coach and the You tab read. Each field names its source and the trait key a
    # correction is written to (DESIGN.md §5 structured profile).
    structured: StructuredProfile | None = None
    # Keys of the traits no category shows (the profile's "Other details"), so the screen
    # never repeats a fact it already shows.
    other_facts: list[str] = Field(default_factory=list)
    # What the athlete said to keep in mind that no field holds ("Deadlift matters most",
    # "Usually tired on Fridays"): plain facts, removable (app/coach/coach_notes.py).
    coach_notes: list[CoachNoteOut] = Field(default_factory=list)
    # The vocabularies the You tab's pickers offer, served so the screen and the coach
    # never drift: equipment kinds, gym presets, coaching-style meanings, capability ladders.
    options: ProfileOptions | None = None


class LadderOut(BaseModel):
    """One capability ladder (app/coach/capability.py), for the You tab's rung check."""

    key: str
    label: str
    #: The everyday name shown to the athlete ("Pull-ups", not "vertical pull").
    title: str = ""
    rung_names: list[str]
    reps_based: bool


class ProfileOptions(BaseModel):
    equipment_kinds: list[str] = Field(default_factory=list)
    equipment_presets: dict[str, list[str]] = Field(default_factory=dict)
    style_meaning: dict[str, dict[str, str]] = Field(default_factory=dict)
    ladders: list[LadderOut] = Field(default_factory=list)


class ExerciseSuggestion(BaseModel):
    id: str
    name: str
    equipment: str | None = None


class ExerciseHowTo(BaseModel):
    """How to do one exercise: a few short steps, one key cue, the most common mistake and
    where to feel it working."""

    id: str
    name: str
    steps: list[str] = Field(default_factory=list)
    cue: str | None = None
    mistake: str | None = None
    feel: str | None = None
    #: Which way the palms face, where the hands could go more than one way.
    grip: str | None = None


# What a person can store by hand is small by nature (a goal, a list of days, a few
# exercises): the caps keep one account from filling the database.
TRAIT_KEY_MAX_CHARS = 80
TRAIT_VALUE_MAX_CHARS = 4000
MAX_TRAITS_PER_USER = 500


def _small_value(value: Any) -> Any:
    try:
        size = len(json.dumps(value, default=str))
    except (TypeError, ValueError) as exc:
        raise ValueError("value must be plain data") from exc
    if size > TRAIT_VALUE_MAX_CHARS:
        raise ValueError(f"value is too long (at most {TRAIT_VALUE_MAX_CHARS} characters)")
    return value


class TraitUpsertRequest(BaseModel):
    """Declare a brand-new trait from the profile screen (manual/declared wins, §2.6)."""

    key: str = Field(max_length=TRAIT_KEY_MAX_CHARS)
    value: Annotated[Any, AfterValidator(_small_value)]


class TraitCorrectRequest(BaseModel):
    """Correct a trait's value by hand — saved as `declared` so later inference never
    overrides it (manual entries win, DESIGN.md §2.6)."""

    value: Annotated[Any, AfterValidator(_small_value)]


class TraitRejectRequest(BaseModel):
    """Reject (delete) a trait — suppressed permanently across rebuilds (§5)."""

    reason: str = Field(default="", max_length=500)


class PlannedEventIn(BaseModel):
    """A commitment ahead (DESIGN.md §9 planned events): a sport the plan works around,
    or days the athlete can't train (`unavailable`)."""

    # Sizes are bounded (a 900 KB note was stored inside the plan).
    activity: str = Field(default="", max_length=80)
    date: date_
    end_date: date_ | None = None
    minutes: int | None = Field(default=None, ge=0, le=24 * 60)
    intensity: str = Field(default="moderate", max_length=20)  # easy | moderate | hard
    unavailable: bool = False
    # Muscle words it loads ("legs", "back", "grip"); empty = the sport map's.
    muscles: list[Annotated[str, Field(max_length=40)]] = Field(
        default_factory=list, max_length=12)
    every_week: bool = False
    note: str | None = Field(default=None, max_length=500)
    # Something to be at their best for (a race, a competition): the next plan ends on it.
    peak: bool = False
    # Away, still training (app/coach/away.py): what they'll have there, as kit names
    # (away.KITS; older phones send a single one). The workouts in those days change to
    # fit it.
    kit: Annotated[str, Field(max_length=40)] | list[Literal[
        "nothing", "dumbbells", "bands", "bench", "machines", "cables", "full_gym"]] | None = None
    # Short on time those days (app/coach/days.py): the longest a workout may take.
    max_minutes: int | None = Field(default=None, ge=10, le=240)


class PlannedEventOut(BaseModel):
    """The plan as it is now: the week writer takes the event in the background and the
    coach posts the week it wrote in the chat when it's done (app/coach/week_jobs.py)."""

    plan: Plan


class RescheduleRequest(BaseModel):
    """Move a session to a new date."""

    new_date: date_


class MoveOut(BaseModel):
    """A workout moved to the day the athlete picked: the stored plan, and what else moved
    with it in plain words ("" when nothing else did)."""

    plan: Plan
    note: str = ""
    #: Set when other workouts moved too: POST /plans/{id}/undo?version= puts it all back.
    undo_version: int | None = None


# ChatResponse.plan_diff references AdaptPreviewOut defined above the request models;
# resolve the forward reference now that all names exist.
AdaptPreviewOut.model_rebuild()
ChatResponse.model_rebuild()


class IntegrationOut(BaseModel):
    """One data / workout provider on the Integrations page (DESIGN.md §9, §13)."""

    id: str
    name: str
    capabilities: list[str]
    state: str  # connected | not_connected | needs_attention | coming_soon
    connect_method: str  # phone_app | garmin_consent | none
    summary: str = ""
    last_sync_at: str | None = None
    last_sync_ok: bool | None = None
    last_sync_detail: str = ""
    can_disconnect: bool = False
    can_send_workouts: bool = False
    # Syncs on its own (data in, plan changes out); off = only when the athlete taps Sync.
    auto_sync: bool = True
    account: str = ""
    # The provider's own app by its full name ("Garmin Connect™"), when it names one.
    app_name: str = ""
    # That app's icon, an address on this server; empty = none.
    app_icon: str = ""
    # The brand to credit next to its data ("Garmin"); empty = none asked.
    attribution: str = ""
    # Phone health stores: the one platform the app shows it on ("ios" | "android").
    platform: str | None = None


class IntegrationsOut(BaseModel):
    providers: list[IntegrationOut]
    # The connected provider the plan's workouts go to, if any (its id).
    workout_target: str | None = None
    any_connected: bool = False
    # Syncing is part of a membership (app.entitlements): on Free, connections stay listed
    # (and can be disconnected) but nothing syncs.
    membership_needed: bool = False
