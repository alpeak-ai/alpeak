from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any, Literal

from pydantic import ConfigDict, Field

from app.i18n import N_

from .body import ActivityLevel, LifeStage
from .common import SINGLE_USER_ID, Base, new_id, utcnow
from .goal import GOAL_TEXT, GoalKind
from .plan import ShownWorkout


class ExperienceLevel(str, Enum):
    beginner = "beginner"
    returning = "returning"  # coming back from a break (the current use case)
    intermediate = "intermediate"
    advanced = "advanced"


class LearningType(str, Enum):
    preference = "preference"
    tolerance = "tolerance"
    recovery = "recovery"
    injury = "injury"
    constraint = "constraint"
    pr = "pr"


class LearningStatus(str, Enum):
    candidate = "candidate"  # observed, not yet corroborated
    active = "active"  # corroborated → may influence planning
    retired = "retired"  # contradicted / stale


class Learning(Base):
    """A crystallized durable fact about the user (semantic memory).

    Promotion rule (anti-whipsaw): only `active` learnings influence planning, and a
    learning is promoted to `active` once corroborated (seen enough, over enough time,
    consistent with Actuals). Contradictions lower confidence or retire it.
    """

    id: str = Field(default_factory=new_id)
    user_id: str = SINGLE_USER_ID
    type: LearningType
    key: str
    value: str
    confidence: float = 0.3  # 0..1
    provenance: str | None = None  # e.g. source message/session id
    status: LearningStatus = LearningStatus.candidate
    first_seen: datetime = Field(default_factory=utcnow)
    last_seen: datetime = Field(default_factory=utcnow)


#: Onboarding's age ranges: key -> (label, lowest age, highest age).
# Alpeak coaches adults only: consent asks for it, intake never stores
# a younger age, and a message saying so gets a fixed reply (app/coach/red_flags.py).
MIN_AGE = 18

AGE_BANDS: dict[str, tuple[str, int, int]] = {
    "under_30": (N_("Under 30"), 0, 29),
    "30_44": (N_("30 to 44"), 30, 44),
    "45_59": (N_("45 to 59"), 45, 59),
    "60_69": (N_("60 to 69"), 60, 69),
    "70_plus": (N_("70+"), 70, 200),
}


def age_band_of(age: int) -> str:
    return next(k for k, (_, low, high) in AGE_BANDS.items() if low <= age <= high)


class CoachNote(Base):
    """Something the athlete said that shapes their training but has no profile field:
    "the deadlift matters most", "Fridays I'm always wiped", "ski season starts in
    February", "I want to fix my posture" (app/coach/coach_notes.py). Shown on Profile as a
    plain fact, read in every coach turn, removable by the athlete."""

    id: str = Field(default_factory=lambda: new_id()[:12])
    #: heard kind: goal_detail | priority | schedule_note | event | life_context |
    #: other_activity; or condition (written in code, app/coach/setup_turn.py)
    kind: str
    text: str  # the plain fact shown to the athlete ("Deadlift matters most")
    quote: str = ""  # their words it came from (checked against what they typed)
    exercise: str | None = None
    weekday: str | None = None
    when: str | None = None
    effort: str | None = None  # a schedule note: "lighter" | "harder"
    # A goal detail: posture | mobility | stretching_days | core | balance | cardio | hiit
    # | steady_cardio.
    focus: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class PushDevice(Base):
    """A phone that gets notifications (app/push.py)."""

    token: str
    platform: str  # "ios" | "android"
    # The phone's time zone (IANA, e.g. "Europe/Zurich"): quiet hours are theirs.
    time_zone: str = ""
    added_at: datetime = Field(default_factory=utcnow)


#: What a calendar event means for training, and how hard a sport in it is.
BlockKind = Literal["busy", "travel", "sport"]
SportEffort = Literal["easy", "moderate", "hard"]


class CalendarBlock(Base):
    """One event from the phone's calendar as a plain block: local times and a kind, never
    its title (app/coach/calendar_read.py): anything else sent is refused."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    start: datetime
    end: datetime
    kind: BlockKind = "busy"
    all_day: bool = False


class PhoneBlock(CalendarBlock):
    """A block as the phone sends it: for a sport, also which one and how hard (stored on
    `UserModel.calendar_sports`: the stored block takes no new field)."""

    sport: str = Field(default="", max_length=30)
    effort: SportEffort | None = None


class PendingPush(Base):
    """A notification waiting for its hour (app/push.py)."""

    kind: str  # "week" | "question" | "news" | "morning" (app/push.py)
    text: str
    # Where a tap takes them in the app ("/today", "/coach").
    route: str = "/"
    queued_at: datetime = Field(default_factory=utcnow)
    not_before: datetime = Field(default_factory=utcnow)


#: What someone can want to feel in daily life (app/coach/everyday.py).
EVERYDAY_AREAS = ("stairs", "carrying", "floor", "energy", "sleep", "back", "mood", "keeping_up")


class EverydayRating(Base):
    day: date
    score: int = Field(ge=1, le=5)  # 1 bad .. 5 great


class EverydayArea(Base):
    """One thing they want training to change in their daily life, rated now and again."""

    area: str  # EVERYDAY_AREAS
    ratings: list[EverydayRating] = Field(default_factory=list)


class UserModel(Base):
    """Structured profile (semantic memory, the stable part). Learnings are stored
    separately and layered on top."""

    user_id: str = SINGLE_USER_ID
    goals: list[str] = Field(default_factory=list)
    experience_level: ExperienceLevel | None = None
    # The setup answer behind it ("new", "some", ...): "Not yet" and "Some, under a year"
    # are both beginner, and the recap must say what they answered.
    experience_choice: str | None = None
    # The kind of programme the coach read a goal in their own words as ("run my first 5K"
    # -> fitness); None = the goal's own words say it (a tap, or an older account).
    goal_kind: GoalKind | None = None
    days_per_week: int | None = None
    # How a week of 4+ days is split, when they said (setup): "auto" (the coach's pick),
    # "upper_lower" or "ppl" (push/pull/legs). None = never asked; planned as "auto".
    split_choice: str | None = None
    session_minutes: int | None = None
    plan_weeks: int | None = None
    equipment: list[str] = Field(default_factory=list)
    # The heaviest dumbbells they have, in kg, when they said it ("3kg dumbbells"): kept
    # so the plan and the recap can say what their kit really is.
    dumbbell_max_kg: float | None = None
    constraints_asked: bool = False  # True once we've asked about injuries/dislikes
    dislikes: list[str] = Field(default_factory=list)
    injuries: list[str] = Field(default_factory=list)
    preferred_exercises: list[str] = Field(default_factory=list)
    age: int | None = None
    # Onboarding's age answer when a range was tapped rather than an age typed
    # (`AGE_BANDS` key); `age_group()` reads either.
    age_band: str | None = None
    sex: str | None = None  # "male" | "female"; None = not said (or "prefer not to say")
    # Where they are starting from (app/models/body.py; all optional, each value checked
    # by its validator there): how active they are day to day, height and body weight, and
    # a life stage the plan is built around (back after having a baby).
    activity_level: ActivityLevel | None = None
    height_cm: float | None = None
    body_mass_kg: float | None = None  # also saved as the declared body_mass_kg trait
    life_stage: LifeStage | None = None
    lifetime_history: str | None = None
    # Transient dialogue state so the orchestrator knows what it last asked/offered
    # (survives LLM rephrasing of replies, which would otherwise erase in-message markers).
    pending_stage: str | None = None  # None | "proposed"
    # Onboarding (app/coach/onboarding.py): the steps the athlete answered in so many words
    # (a tap, or a typed answer the model read) — "Any days" leaves no value behind, and
    # injuries count as answered only this way — and the step asked again from the recap
    # card, which is the current question until it is answered.
    onboarding_answered: list[str] = Field(default_factory=list)
    onboarding_asking: str | None = None
    # The first week they saw before signing in, until their programme is built from it
    # (app/coach/first_week.py).
    first_week: list[ShownWorkout] = Field(default_factory=list)
    # The language they read the app in ("en", "fr"; app.i18n.SUPPORTED). None = not
    # chosen yet: requests then follow the app's Accept-Language, background work English.
    locale: str | None = None
    # Emails from the coach (app/coach/comeback_mail.py); off in Settings.
    coach_emails: bool = True
    # When the "your next workout is ready" email last went out: once per time away.
    comeback_mail_at: datetime | None = None
    # When the "how is it going?" email a few days after joining went out: once
    # (app/coach/first_days_mail.py).
    first_days_mail_at: datetime | None = None
    # Phone notifications (app/push.py): the phones that may get them, the two switches
    # in Settings, the ones waiting for their hour, and when the last ones went out (the
    # weekly cap).
    push_devices: list[PushDevice] = Field(default_factory=list)
    push_week: bool = True
    push_questions: bool = True
    # The third switch: a note when an admin announces a new feature (app.news).
    push_news: bool = True
    push_outbox: list[PendingPush] = Field(default_factory=list)
    push_sent: list[datetime] = Field(default_factory=list)
    # The day they chose to start their first programme on (setup: "When do you want to
    # start?"); None = as soon as their days allow. app/coach/start_day.py.
    start_on: date | None = None
    # When the coach's note for the eve of that first workout went out (once).
    first_workout_note_at: datetime | None = None
    # Workouts the coach already moved once after a miss (app/coach/missed_week.py): one
    # missed again isn't moved again (the "missed" check-in asks about the days instead).
    missed_moved: list[str] = Field(default_factory=list)
    # Workouts a rough check-in already eased (app/coach/readiness_ease.py): editing the
    # check-in later never eases the same workout twice.
    readiness_eased: list[str] = Field(default_factory=list)
    # Workouts a good day made a little harder (app/coach/recovery_ease.py): once each.
    readiness_pushed: list[str] = Field(default_factory=list)
    # The first sync that brought strength history, once it set starting weights from it
    # (app/coach/history_note.py): Today says so once, until they close it.
    history_note: dict[str, Any] | None = None
    history_note_seen: bool = False
    # What they want to feel in daily life, with their ratings (app/coach/everyday.py).
    everyday: list[EverydayArea] = Field(default_factory=list)
    # Their phone calendar as plain blocks, the next three weeks (app/coach/calendar_read.py);
    # empty when they haven't turned it on or stopped it.
    calendar_blocks: list[CalendarBlock] = Field(default_factory=list)
    # The sport in a "sport" block, by the block's start: "hard run".
    calendar_sports: dict[str, str] = Field(default_factory=dict)
    # Calendar clashes the coach already acted on ("busy:2026-12-19"): never twice.
    calendar_handled: list[str] = Field(default_factory=list)
    # The first-open welcome (DESIGN.md §7): what the athlete picked ("connect" | "skip");
    # None = not shown yet. Remembered here so it doesn't come back on another device.
    welcome_choice: str | None = None
    # The first-run tour of the tabs (shown once a plan exists): True once finished or
    # skipped, on any device. Replaying it from Settings doesn't change it.
    tour_seen: bool = False
    # Announcements of new features (app.news) already shown or opened: never again.
    news_seen: list[str] = Field(default_factory=list)
    # Connected history during onboarding (app/coach/onboarding.py): None = nothing read
    # yet; "offered" = the one confirm message is the pending question; "changing" = they
    # tapped "Change something" and pick what to re-ask; "done" = settled. What was offered
    # (step -> value read from the data) and the answers the data contradicts (step -> the
    # data's value), each asked once.
    onboarding_history: str | None = None
    onboarding_from_data: dict[str, Any] = Field(default_factory=dict)
    onboarding_conflicts: dict[str, int] = Field(default_factory=dict)
    # The last plan-change proposal the coach showed in chat and the athlete hasn't applied
    # (the tool's preview: plan_id, expected_version, ops, created_at). A follow-up such as
    # "one-arm chin-ups are too hard" revises *this* proposal: its extra sessions aren't in
    # the plan until Apply, so without it they have no ids the coach could address.
    pending_proposal: dict | None = None
    # Body regions the athlete said are sore / stiff / achy (region -> ISO day they said it).
    # Short-lived, unlike `injuries`: protected for a few days, then dropped
    # (app/coach/athlete_state.py SORENESS_DAYS).
    sore_regions: dict[str, str] = Field(default_factory=dict)
    # New exercises the athlete turned down on a block-start card (DESIGN.md §10 novelty
    # budget): {"exercise_id", "family", "on"}. A vetoed exercise is never offered as new
    # again; three in one family is a revealed dislike of new exercises there.
    novelty_vetoes: list[dict[str, str]] = Field(default_factory=list)
    # Health red flags the athlete raised (kind -> ISO day; app/coach/red_flags.py, security
    # review M3): "minor" stops coaching, "medical" / "pregnancy" pause the plan until
    # cleared, "eating" / "self_harm" / "distress" stay in the coach's prompt for a while.
    safety_flags: dict[str, str] = Field(default_factory=dict)
    # What the athlete said that shapes training but has no field (app/coach/coach_notes.py).
    coach_notes: list[CoachNote] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=utcnow)

    def age_group(self) -> str | None:
        """The age range the planner reads (`AGE_BANDS` key), from the typed age or the
        tapped range; None when unknown."""
        if self.age is not None:
            return age_band_of(self.age)
        return self.age_band if self.age_band in AGE_BANDS else None

    def training_goal(self) -> str | None:
        """The goal the planner builds for, in words `app.coach.rest.goal_kind` reads: the
        kind read from what they typed, else their goal as stored. What they see is
        `goals`, in their own words."""
        if self.goals and self.goal_kind is not None:
            return GOAL_TEXT[self.goal_kind]
        return self.goals[0] if self.goals else None

    def intake_complete(self) -> bool:
        """Minimum slots needed before the Planner can draft a first plan.

        We ask about goal, experience, frequency and equipment before proposing
        anything — a plan hinges on all of these.
        """
        return bool(
            self.goals
            and self.experience_level
            and self.days_per_week
            and self.equipment
        )
