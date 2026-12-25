"""Check-ins: the coach asks at checkpoints of the plan, and adapts to the answer.

The coach adapting to the athlete is the point of the app, so it doesn't wait to be told.
At most one short question a week, with taps for the likely answers, and only when there
is a reason to ask:

- **first_week**: the first week of a plan is done: how did it feel (too easy, about
  right, too hard, too long)?
- **missed**: the last two planned workouts didn't happen: do the days still work?
- **recovery**: sleep / recovery numbers or their own readiness ratings have been low for
  several days: how are they feeling?
- **behind**: a lift has sat under its forecast for two weeks with no cause in sight:
  is something in the way (sleep, stress, pain)?
- **moving**: a plan with a weekly walking target, after week 2: how is the walking going
  outside the workouts (cardio.weekly_minutes.v1)? Losing fat, eating is asked about too:
  what happens there does most of the work (goal.fat_loss_outside.v1).
- **trip**: their phone calendar shows two days or more travelling over planned workouts
  (app/coach/calendar_read.py): will they train there? A tap opens Away with the days
  filled in; a calendar can't tell what equipment they'll have, so it's never guessed.
- **setup**: up to three questions right after the first plan is built, one at a time, that
  decide what goes in the programme (app/coach/programme_jobs.py asks and acts on them).
- **end_of_plan**: the lighter last week starts: how did the plan go, what to keep or
  change? Its answers shape the next plan.

The answer is kept on the plan (`Block.check_ins`) as typed values (`ANSWER_VALUES`): a tap
maps in code (`answer_from_tap`), typed words through the message reading
(`conversation_analyzer`, `CheckInAnswer`). The coach sees the open check-in and the answer
in its context (`context_note`) and acts on it; the next plan reads it too.

A question asked and not answered stays open `OPEN_DAYS`; nothing else is asked meanwhile.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Literal

from pydantic import Field, field_validator

from app import i18n, i18n_content
from app.coach import routine_programme
from app.models import Base, CheckIn, Plan, SessionStatus, UserModel
from app.models.plan import Week

if TYPE_CHECKING:
    from app.data.exercise_db import ExerciseCatalog
    from app.data.repository import Repository

logger = logging.getLogger(__name__)

Kind = Literal["first_week", "missed", "recovery", "behind", "moving", "end_of_plan", "trip", "setup"]

#: Days between two check-ins (the end-of-plan one may come sooner: END_GAP_DAYS).
GAP_DAYS = 6
END_GAP_DAYS = 2
#: An unanswered check-in counts as open (the next message may answer it) this long.
OPEN_DAYS = 3
#: The same triggered question (missed, recovery) comes back at most this often.
REPEAT_DAYS = 10
#: Recent check-ins read for "worn out": this many, plus three.
RECOVERY_WINDOW = 4
#: A lift under its forecast band this many weeks running, with no cause in sight.
BEHIND_WEEKS = 2
#: The days of the year the holiday check-in may be asked: (month, day) from, to.
HOLIDAY_ASK = ((12, 12), (12, 22))

#: The typed values an answer can hold, by field.
ANSWER_VALUES: dict[str, tuple[str, ...]] = {
    "feeling": ("great", "fine", "run_down", "worn_out"),
    "difficulty": ("too_easy", "right", "too_hard"),
    "time_fit": ("too_long", "right", "too_short"),
    "enjoyment": ("enjoying", "neutral", "not_enjoying"),
    "progress": ("better", "same", "worse"),
    "variety": ("new_exercises", "same_exercises"),
    "schedule": ("works", "move_days", "fewer_days", "shorter", "busy_spell"),
    "cause": ("sleep", "stress", "pain", "illness", "busy", "none"),
    "moving": ("most_days", "some_days", "hardly"),
    "eating": ("going_well", "hard"),
    "holidays": ("away", "fewer", "same", "more"),
    "trip": ("training_there", "no_training", "not_away"),
}


class CheckInAnswer(Base):
    """What a reply to a check-in says, as the message reading filled it. Every field is
    optional: only what the athlete actually said."""

    feeling: str | None = Field(default=None, description=" | ".join(ANSWER_VALUES["feeling"]))
    difficulty: str | None = Field(default=None,
                                   description=" | ".join(ANSWER_VALUES["difficulty"]))
    time_fit: str | None = Field(default=None, description=" | ".join(ANSWER_VALUES["time_fit"]))
    enjoyment: str | None = Field(default=None,
                                  description=" | ".join(ANSWER_VALUES["enjoyment"]))
    progress: str | None = Field(default=None, description=" | ".join(ANSWER_VALUES["progress"]))
    variety: str | None = Field(default=None, description=" | ".join(ANSWER_VALUES["variety"]))
    schedule: str | None = Field(default=None, description=" | ".join(ANSWER_VALUES["schedule"]))
    cause: str | None = Field(default=None, description=" | ".join(ANSWER_VALUES["cause"]))
    moving: str | None = Field(default=None, description=" | ".join(ANSWER_VALUES["moving"]))
    eating: str | None = Field(default=None, description=" | ".join(ANSWER_VALUES["eating"]))
    holidays: str | None = Field(default=None,
                                 description=" | ".join(ANSWER_VALUES["holidays"]))
    trip: str | None = Field(default=None, description=" | ".join(ANSWER_VALUES["trip"]))
    own: str | None = Field(default=None, description="their answer, in their own words")

    @field_validator("*", mode="before")
    @classmethod
    def _known(cls, v, info):
        if v is None:
            return None
        if info.field_name == "own":
            return " ".join(str(v).split())[:300] or None
        v = str(v).strip().lower().replace(" ", "_").replace("-", "_")
        return v if v in ANSWER_VALUES[info.field_name] else None

    def values(self) -> dict[str, str]:
        return {k: v for k, v in self.model_dump().items() if v}


#: What the reading is told when a check-in is open (conversation_analyzer).
READING_RULES = """The coach's last message was a check-in question: "{question}"
Fill "check_in" with what the user's message answers, only the fields it really answers,
each from its own list (anything else: leave it out):
- feeling: great | fine | run_down | worn_out (how they feel overall)
- difficulty: too_easy | right | too_hard (the workouts)
- time_fit: too_long | right | too_short (the workouts against their time)
- enjoyment: enjoying | neutral | not_enjoying (the plan)
- progress: better | same | worse (their own sense of progress)
- variety: new_exercises | same_exercises (what they want next)
- schedule: works | move_days | fewer_days | shorter | busy_spell (their training days)
- cause: sleep | stress | pain | illness | busy | none (what's in the way)
- moving: most_days | some_days | hardly (walking and moving outside the workouts)
- eating: going_well | hard (eating a little less)
- holidays: away | fewer | same | more (the holidays: away somewhere, less time to train,
  as usual, more time than usual)
- trip: training_there | no_training | not_away (the days away their calendar shows:
  training while there, no training at all, not away after all)
- own: their answer in their own words, only when the question is about none of these
Likes, dislikes, pain, events and life changes still go in "heard" as usual.
"""


@dataclass(frozen=True)
class Tap:
    label: str  # English source; shown and matched in the reader's language
    field: str
    value: str
    # "send" answers in the chat; "open_away" opens the Away sheet for the days in facts.
    action: str = "send"


TAPS: dict[str, tuple[Tap, ...]] = {
    "first_week": (Tap(i18n.N_("Too easy"), "difficulty", "too_easy"),
                   Tap(i18n.N_("About right"), "difficulty", "right"),
                   Tap(i18n.N_("Too hard"), "difficulty", "too_hard"),
                   Tap(i18n.N_("Took too long"), "time_fit", "too_long")),
    "missed": (Tap(i18n.N_("Move my days"), "schedule", "move_days"),
               Tap(i18n.N_("Shorter workouts"), "schedule", "shorter"),
               Tap(i18n.N_("Fewer days a week"), "schedule", "fewer_days"),
               Tap(i18n.N_("Just a busy spell"), "schedule", "busy_spell")),
    "recovery": (Tap(i18n.N_("Fine, keep going"), "feeling", "fine"),
                 Tap(i18n.N_("A bit run down"), "feeling", "run_down"),
                 Tap(i18n.N_("Wiped out"), "feeling", "worn_out")),
    "behind": (Tap(i18n.N_("Sleeping badly"), "cause", "sleep"),
               Tap(i18n.N_("Stressed"), "cause", "stress"),
               Tap(i18n.N_("Something hurts"), "cause", "pain"),
               Tap(i18n.N_("All good"), "cause", "none")),
    "moving": (Tap(i18n.N_("Walking most days"), "moving", "most_days"),
               Tap(i18n.N_("A few walks"), "moving", "some_days"),
               Tap(i18n.N_("Hardly at all"), "moving", "hardly"),
               Tap(i18n.N_("Eating is the hard part"), "eating", "hard")),
    "holidays": (Tap(i18n.N_("Away, training there"), "holidays", "away", action="open_away"),
                 Tap(i18n.N_("Less time than usual"), "holidays", "fewer"),
                 Tap(i18n.N_("Same as usual"), "holidays", "same"),
                 Tap(i18n.N_("More time than usual"), "holidays", "more")),
    "trip": (Tap(i18n.N_("Yes, I'll train there"), "trip", "training_there", action="open_away"),
             Tap(i18n.N_("No training while away"), "trip", "no_training"),
             Tap(i18n.N_("I'm not going"), "trip", "not_away")),
    "end_of_plan": (Tap(i18n.N_("Loved it"), "enjoyment", "enjoying"),
                    Tap(i18n.N_("Too hard"), "difficulty", "too_hard"),
                    Tap(i18n.N_("Too easy"), "difficulty", "too_easy"),
                    Tap(i18n.N_("Want new exercises"), "variety", "new_exercises")),
}


def question_for(kind: str, facts: dict[str, str | int]) -> str:
    """The check-in's words, in the reader's language."""
    if kind == "first_week":
        return i18n._("First week done. How did it feel?")
    if kind == "missed":
        return i18n.ngettext(
            "I haven't seen your last workout. Are your training days still working for you?",
            "I haven't seen your last {count} workouts. Are your training days still working "
            "for you?", int(facts.get("count", 2)), count=int(facts.get("count", 2)))
    if kind == "recovery":
        if facts.get("signal") == "ratings":
            return i18n._("You've rated your energy or sleep low a few days running. "
                          "How are you feeling?")
        return i18n._("Your sleep and recovery numbers have been low for a few days. "
                      "How are you feeling?")
    if kind == "behind":
        return i18n._("Your {lift} hasn't moved for two weeks. Is anything getting in the way?",
                      lift=str(facts.get("lift", "")))
    if kind == "holidays":
        return i18n._("The holidays are coming up. What do they look like for your training?")
    if kind == "trip":
        return i18n._("Your calendar shows you away from {start} to {end}. Will you train "
                      "while you're there?", start=i18n_content.short_date(date.fromisoformat(str(facts["from"]))),
                      end=i18n_content.short_date(date.fromisoformat(str(facts["until"]))))
    if kind == "moving" and facts.get("about") == "walking":
        return i18n._("Two weeks in. How is the walking going between your workouts?")
    if kind == "moving":
        return i18n._("Two weeks in. Outside your workouts, how are the walking and eating "
                      "going? That's where most of the weight loss happens.")
    return i18n._("This is the last week of your plan, and it's a lighter one. How did the "
                  "plan go? Anything you liked, didn't like, or want different next time?")


def taps(kind: str, facts: dict[str, str | int] | None = None) -> list[dict[str, str]]:
    out = []
    for t in TAPS.get(kind, ()):
        if t.field == "eating" and (facts or {}).get("about") == "walking":
            continue
        chip = {"label": i18n._(t.label), "action": t.action}
        if t.action == "open_away" and facts:
            chip["from"], chip["until"] = str(facts.get("from", "")), str(facts.get("until", ""))
        out.append(chip)
    return out


def answer_from_tap(check_in: CheckIn, message: str) -> dict[str, str] | None:
    """The typed answer when `message` is one of the check-in's taps (in the reader's
    language or English), else None."""
    said = " ".join(message.lower().split()).rstrip(".!")
    for t in TAPS.get(check_in.kind, ()):
        if said in {t.label.lower(), i18n._(t.label).lower()}:
            return {t.field: t.value}
    return None


# ------------------------------------------------------------------ the open check-in

def _block(plan: Plan | None):
    return plan.blocks[0] if plan is not None and plan.blocks else None


def latest(plan: Plan | None) -> CheckIn | None:
    block = _block(plan)
    return block.check_ins[-1] if block is not None and block.check_ins else None


def open_check_in(plan: Plan | None, today: date) -> CheckIn | None:
    """The check-in the athlete's next message may answer: asked in the last OPEN_DAYS
    and not answered yet."""
    c = latest(plan)
    if c is None or c.answered_on is not None:
        return None
    return c if 0 <= (today - c.asked_on).days <= OPEN_DAYS else None


def record(repo: Repository, plan: Plan, check_in_id: str, answer: dict[str, str],
           message: str, today: date) -> Plan:
    """Keep the athlete's answer on the check-in (merged with an earlier part of it)."""
    from app.coach import plan_service

    clean = CheckInAnswer.model_validate(answer).values()
    if "own" in clean and latest(plan).kind != "setup":  # type: ignore[union-attr]
        del clean["own"]

    def _put(p: Plan) -> None:
        block = _block(p)
        if block is None:
            return
        for c in block.check_ins:
            if c.id == check_in_id:
                c.answer = {**c.answer, **clean}
                c.said = (c.said + " / " if c.said else "") + " ".join(message.split())[:300]
                c.said = c.said[-600:]
                c.answered_on = today

    return plan_service.update_plan(repo, plan.id, _put)


_KIND_WORDS = {
    "first_week": "how the first week felt",
    "missed": "missed workouts: whether their training days still work",
    "recovery": "low recovery: how they're feeling",
    "behind": "a lift stuck under its forecast: what's in the way",
    "moving": "how the walking (and, losing fat, the eating) is going outside the workouts",
    "end_of_plan": "how the plan went, now that its lighter last week has started",
    "holidays": "what the holidays look like for their training",
    "trip": "days away their phone calendar shows: whether they'll train there",
}


def context_note(plan: Plan | None, today: date,
                 catalog: ExerciseCatalog | None = None) -> str:
    """For the coach's context: the check-in it asked lately and what the athlete said,
    and how to use it."""
    c = latest(plan)
    if c is None or (today - c.asked_on).days > OPEN_DAYS + 1:
        return ""
    if c.kind == "setup":
        return (f'You asked, to write their programme: "{c.question}" If this message answers '
                "it, thank them in a few words: the app writes the programme with it, so don't "
                "change the plan for it yourself.")
    lines = [(f"CHECK-IN: on {c.asked_on.isoformat()} you asked about "
             f"{_KIND_WORDS.get(c.kind, c.kind)}: \"{c.question}\"")]
    if c.answer:
        said = ", ".join(f"{k}={v}" for k, v in c.answer.items())
        lines.append(f"Their answer so far: {said}.")
    else:
        lines.append("Not answered yet: this message may be the answer.")
    if lasting(plan, today) is not None:
        lines.append("The app is writing their weeks ahead again from this answer and posts them "
                     "when done: say what you take from it in a line, and don't change the plan "
                     "for it with your tools.")
        return "\n".join(lines)
    offer = to_offer(plan, catalog, today) if catalog is not None else None
    if offer is not None:
        lines.append(
            "The app puts this change on a card under your reply: \"" + offer[2] + "\" Say "
            "it in a line and that they can apply it below; don't propose the same change "
            "with your tools.")
    lines.append(
        "Use it: in a line, say what you take from it and what you'll change; act on it with "
        "your tools when a change to the plan follows (lighter or harder, shorter workouts, "
        "other days, a swap). Don't ask the same question again.")
    if c.kind == "moving" and c.facts.get("about") == "walking":
        lines.append(
            "Walking between workouts is part of this plan (its weekly target is in the "
            "plan's Why?), so no plan change follows from this. Walking most days: say what "
            "it does for their goal. A few walks or hardly any: one small next step that fits "
            "their days (a 10-minute walk after a meal, getting off a stop early). Don't "
            "bring up weight or eating.")
    elif c.kind == "moving":
        lines.append(
            "Losing fat: what happens outside the workouts does most of the work, so no plan "
            "change follows from this. Walking most days: say that's what moves the needle. "
            "A few walks or hardly any: one small next step that fits their days (a 10-minute "
            "walk after a meal, getting off a stop early). Eating is hard: one simple idea at a time "
            "(protein and vegetables at each meal, a smaller plate, fewer sugary drinks), never "
            "calorie targets or a diet; if eating feels out of control or distressing, suggest "
            "their doctor or a dietitian.")
    if c.kind == "holidays":
        lines.append(
            "The holidays: away somewhere: ask which days and what equipment they'll have "
            "there, then record it with plan_event (away_equipment), or unavailable=true if "
            "they won't train at all. Less or more time: the change is on the card. Same as "
            "usual: nothing changes, say so in a few words. Never mention food or eating.")
    if c.kind == "trip":
        lines.append(
            f"The days away are {c.facts.get('from')} to {c.facts.get('until')}. Training "
            "there: the app opens Away for those days, where they pick their equipment; say "
            "so in a line and don't guess what they'll have. No training at all: record it "
            "with plan_event, unavailable=true, for exactly those days. Not going: nothing "
            "changes, say so in a few words. Never name or guess what the trip is.")
    if c.kind == "end_of_plan":
        lines.append(
            "Then, if they haven't said, ask once what's coming up in the next weeks (a trip, "
            "an event, a busier schedule): the next plan is built from their answers when "
            "this one ends.")
    return "\n".join(lines)


# ------------------------------------------------------------------ when to ask

def _training_weeks(plan: Plan) -> list[Week]:
    block = _block(plan)
    return [w for w in block.weeks if w.index >= 1] if block is not None else []


def _week_span(w: Week) -> tuple[date, date] | None:
    days = [s.date for s in w.sessions if not s.ad_hoc]
    if not days:
        return None
    monday = min(days) - timedelta(days=min(days).weekday())
    return monday, monday + timedelta(days=6)


def _asked(plan: Plan, kind: str, *, within: int | None = None, today: date,
           facts: dict | None = None) -> bool:
    block = _block(plan)
    for c in block.check_ins if block is not None else []:
        if c.kind != kind or (facts and any(c.facts.get(k) != v for k, v in facts.items())):
            continue
        if within is None or (today - c.asked_on).days < within:
            return True
    return False


def last_week(plan: Plan) -> tuple[date, date] | None:
    """The plan's lighter last week (its last one without a lighter one): Monday to Sunday."""
    weeks = _training_weeks(plan)
    if not weeks:
        return None
    return _week_span(next((w for w in reversed(weeks) if w.is_deload), weeks[-1]))


def _end_of_plan(plan: Plan, today: date) -> dict | None:
    span = last_week(plan)
    if _asked(plan, "end_of_plan", today=today):
        return None
    if span is None or not span[0] <= today <= span[1]:
        return None
    return {}


def _moving(plan: Plan, today: date) -> dict | None:
    """After week N (cardio.weekly_minutes.v1), how the walking outside the workouts goes, on
    a plan that asks for more of it than they do now; losing fat, the eating too."""
    from app import rulebook
    from app.coach import planner, rest

    block = _block(plan)
    if block is None or _asked(plan, "moving", today=today):
        return None
    fat_loss = rest.goal_focus(block.goal) == rest.FAT_LOSS
    walk = planner.walking_target(plan)
    if not fat_loss and (walk is None or walk[0] >= walk[1]):
        return None
    after = int(rulebook.get().rule("cardio.weekly_minutes.v1")["check_in_after_week"])
    weeks = _training_weeks(plan)
    if len(weeks) <= after:
        return None
    span = _week_span(weeks[after - 1])
    if span is None or not span[1] < today <= span[1] + timedelta(days=4):
        return None
    return {} if fat_loss else {"about": "walking"}


def _first_week(plan: Plan, today: date) -> dict | None:
    weeks = _training_weeks(plan)
    if len(weeks) < 3 or _asked(plan, "first_week", today=today):
        return None
    span = _week_span(weeks[0])
    if span is None or not span[1] < today <= span[1] + timedelta(days=4):
        return None
    block = _block(plan)
    first = [s for w in block.weeks if w.index <= 1 for s in w.sessions] if block else []
    return {} if any(s.status == SessionStatus.done for s in first) else None


def _missed(plan: Plan, today: date) -> dict | None:
    if _asked(plan, "missed", within=REPEAT_DAYS, today=today):
        return None
    past = sorted((s for s in plan.all_sessions() if not s.ad_hoc and s.date < today),
                  key=lambda s: s.date)
    if len(past) < 2:
        return None
    missed: list = []
    for s in reversed(past):
        if s.status in (SessionStatus.done, SessionStatus.skipped):
            break
        missed.append(s)
    if len(missed) < 2 or (today - missed[0].date).days > 3:
        return None
    return {"count": len(missed)}


def _recovery(repo: Repository, user: UserModel, today: date) -> dict | None:
    from app.coach import athlete_state, plan_length
    from app.data.dedupe import effective_observations
    from app.data.observation import ObservationQuery
    from app.models import ObservationKind

    if plan_length.worn_out(repo.list_readiness(user.user_id, limit=RECOVERY_WINDOW + 3),
                            today):
        return {"signal": "ratings"}
    observations = effective_observations(repo, ObservationQuery(
        user_id=user.user_id, start_day=today - timedelta(days=35), end_day=today))
    health = [o for o in observations if o.kind == ObservationKind.health]
    if not health:
        return None
    from app.coach import recovery_ease

    # The data already eases each rough day's workout on its own: ask only when it lasts
    # (a week of mostly low days), not after three.
    need, window = recovery_ease.low_streak_days()
    low = 0
    for back in range(window):
        day = today - timedelta(days=back)
        rec = athlete_state.recovery_on(repo, user, health, day)
        # Device numbers only: soreness and today's ratings are asked about elsewhere.
        if any(not r.startswith(("sore", "rated")) for r in rec.reasons):
            low += 1
    return {"signal": "device"} if low >= need else None


def _behind(repo: Repository, catalog: ExerciseCatalog, plan: Plan, today: date
            ) -> dict | None:
    from app.coach import forecast

    block = _block(plan)
    if block is None or not block.forecasts:
        return None
    observations = forecast.history_for(repo, plan.user_id, plan)
    for s in forecast.check(plan, block.forecasts, observations, catalog, as_of=today):
        if s.status == "below" and s.weeks_below >= BEHIND_WEEKS and not s.causes \
                and not _asked(plan, "behind", today=today, facts={"lift": s.lift}):
            return {"lift": s.lift}
    return None


def holiday_window(today: date) -> tuple[date, date] | None:
    """The holiday days this year's holiday check-in is about (21 December to 3 January),
    when today is in the days it is asked (HOLIDAY_ASK)."""
    (m1, d1), (m2, d2) = HOLIDAY_ASK
    if not (date(today.year, m1, d1) <= today <= date(today.year, m2, d2)):
        return None
    return date(today.year, 12, 21), date(today.year + 1, 1, 3)


def _holidays(plan: Plan, today: date) -> dict | None:
    """Asked once a year, in mid-December, when the plan has workouts in the holidays."""
    window = holiday_window(today)
    block = _block(plan)
    if window is None or any(c.kind == "holidays" and c.asked_on.year == today.year
                             for c in (block.check_ins if block else [])):
        return None
    start, end = window
    if not any(max(start, today) <= s.date <= end for s in _ahead(plan, today)):
        return None
    return {"from": max(start, today).isoformat(), "until": end.isoformat()}


def _trip(repo: Repository, user: UserModel, plan: Plan, today: date) -> dict | None:
    """The next trip in their phone calendar (two days or more travelling) with planned
    workouts in it, not asked about yet and not already on the plan as days away."""
    from app import features
    from app.coach import calendar_read

    if not user.calendar_blocks or not features.is_on(calendar_read.FEATURE, user.user_id, repo):
        return None
    block = _block(plan)
    asked = {str(c.facts.get("from")) for c in (block.check_ins if block else [])
             if c.kind == "trip"}
    for t in calendar_read.trips(calendar_read.keep(user.calendar_blocks, today)):
        if t.end < today or t.start.isoformat() in asked:
            continue
        if any(e.date <= t.end and (e.end_date or e.date) >= t.start
               and (e.unavailable or e.equipment is not None) for e in plan.events):
            continue
        if any(t.start <= s.date <= t.end for s in _ahead(plan, today)):
            return {"from": max(t.start, today).isoformat(), "until": t.end.isoformat()}
    return None


def due(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
        today: date, *, only: str | None = None) -> tuple[str, dict] | None:
    """The check-in to ask today, if any: (kind, facts)."""
    block = _block(plan)
    if block is None:
        return None
    last = latest(plan)
    if last is not None and last.answered_on is None and (today - last.asked_on).days <= OPEN_DAYS:
        return None  # still waiting on the last one
    gap = (today - last.asked_on).days if last is not None else None
    # Days away come up on a date: asked when seen, whatever was asked lately.
    if (facts := _trip(repo, user, plan, today)) is not None:
        return "trip", facts
    if only is not None or routine_programme.is_one(plan):
        return None  # the mobility programme asks how it feels after every workout
    end = _end_of_plan(plan, today)
    if end is not None and (gap is None or gap >= END_GAP_DAYS):
        return "end_of_plan", end
    if gap is not None and gap < GAP_DAYS:
        return None
    if (facts := _missed(plan, today)) is not None:
        return "missed", facts
    if (facts := _recovery(repo, user, today)) is not None \
            and not _asked(plan, "recovery", within=REPEAT_DAYS, today=today):
        return "recovery", facts
    if (facts := _behind(repo, catalog, plan, today)) is not None:
        return "behind", facts
    if (facts := _holidays(plan, today)) is not None:
        return "holidays", facts
    if (facts := _first_week(plan, today)) is not None:
        return "first_week", facts
    if (facts := _moving(plan, today)) is not None:
        return "moving", facts
    return None


def ask(repo: Repository, catalog: ExerciseCatalog, user: UserModel, plan: Plan,
        today: date, *, only: str | None = None) -> CheckIn | None:
    """Post today's check-in to the coach chat (with its taps) and keep it on the plan.
    None when nothing is due."""
    from app.coach import plan_service, red_flags
    from app.coach.feed import post_assistant_message

    if red_flags.plan_pause(user) is not None:
        return None  # the plan is on hold for a health reason: no coaching questions
    picked = due(repo, catalog, user, plan, today, only=only)
    if picked is None or (only is not None and picked[0] != only):
        return None
    kind, facts = picked
    with i18n.use(user.locale):
        text = question_for(kind, facts)
        chips = taps(kind, facts)
    posted = post_assistant_message(repo, text, user_id=user.user_id, quick_replies=chips)
    if posted is None:
        return None
    check_in = CheckIn(kind=kind, asked_on=today, question=text, facts=facts)

    def _put(p: Plan) -> None:
        block = _block(p)
        if block is not None:
            block.check_ins.append(check_in)

    plan_service.update_plan(repo, plan.id, _put)
    logger.info("check-in %s asked for plan %s", kind, plan.id)
    return check_in


# ------------------------------------------------------------------ acting on the answer

_FINISHERS = frozenset({"cardio", "mobility", "balance"})
#: Days the short-term answers (worn out, run down, poor sleep) change.
EASE_DAYS = 7


def _ahead(plan: Plan, today: date, *, days: int | None = None):
    """Sessions still to do (planned, today on), outside the lighter week; within `days`."""
    block = _block(plan)
    if block is None:
        return []
    return [s for w in block.weeks if not w.is_deload for s in w.sessions
            if s.status == SessionStatus.planned and not s.ad_hoc and s.date >= today
            and (days is None or (s.date - today).days < days)]


def adapt(plan: Plan, catalog: ExerciseCatalog, answer: dict[str, str], today: date
          ) -> tuple[list, str]:
    """The change to the rest of the plan an answer calls for, right away: (ops, why in
    plain words): the passing ones (tired, busy, the holidays). Nothing ([], "") for one that
    lasts (`lasting`) or asks for no change in code (a schedule the coach works out with
    them, likes and dislikes for the next plan)."""
    from app.models import DiffOp, DiffOpType, IntensityType

    def lifts(session):
        return [p for p in session.prescriptions
                if (ex := catalog.get(p.exercise_id)) is None or ex.category not in _FINISHERS]

    def fewer_sets(sessions) -> list:
        return [DiffOp(op=DiffOpType.adjust_sets, session_id=s.id, prescription_id=p.id,
                       sets_delta=-1)
                for s in sessions for p in lifts(s) if p.sets > 2]

    def effort(sessions, delta: float) -> list:
        return [DiffOp(op=DiffOpType.adjust_intensity, session_id=s.id, prescription_id=p.id,
                       intensity_delta=delta)
                for s in sessions for p in lifts(s)
                if p.intensity_type == IntensityType.rir and p.intensity_value is not None
                and (delta > 0 or p.intensity_value >= 2)]

    soon = _ahead(plan, today, days=EASE_DAYS)
    if answer.get("feeling") == "worn_out":
        ops = fewer_sets(soon) + effort(soon, 1)
        return ops, i18n._("A lighter week to recover: for the next 7 days, one set fewer on "
                           "each exercise, and you stop each set one rep earlier.") if ops else ""
    if answer.get("feeling") == "run_down" or answer.get("cause") in ("sleep", "stress",
                                                                       "illness"):
        ops = [op for s in soon for op in fewer_sets([s])[:1]]
        return ops, i18n._("Easing off while you recover: one set fewer on the first "
                           "exercise of each workout for the next 7 days.") if ops else ""
    if answer.get("schedule") == "busy_spell":
        return _busy_spell(plan, catalog, today)
    if answer.get("holidays") == "fewer":
        ops, _ = _busy_spell(plan, catalog, today, sessions=_holiday_sessions(plan, today))
        return ops, i18n._("Less time over the holidays: just the main exercises, a couple of sets "
                           "each at your usual weights, until 3 January. Your full workouts "
                           "pick up again after.") if ops else ""
    if answer.get("holidays") == "more":
        ops = [DiffOp(op=DiffOpType.adjust_sets, session_id=s.id,
                      prescription_id=s.prescriptions[0].id, sets_delta=1)
               for s in _holiday_sessions(plan, today)
               if s.prescriptions and s.prescriptions[0].sets < 5]
        return ops, i18n._("More time over the holidays: one more set on the first exercise "
                           "of each workout until 3 January.") if ops else ""
    return [], ""


def _holiday_sessions(plan: Plan, today: date):
    """The workouts still to do in this year's holidays (21 December to 3 January)."""
    year = today.year if today.month == 12 else today.year - 1
    start, end = date(year, 12, 21), date(year + 1, 1, 3)
    return [s for s in _ahead(plan, today) if max(start, today) <= s.date <= end]


def _busy_spell(plan: Plan, catalog: ExerciseCatalog, today: date,
                sessions: list | None = None) -> tuple[list, str]:
    """A busy spell (maintenance.busy_weeks.v1): for the next few days each workout keeps
    its multi-joint lifts at their weights, a couple of sets each, and drops the smaller
    exercises and finishers. Heavy enough to keep strength, short enough to fit; the plan
    carries on as built after it."""
    from app import rulebook
    from app.models import DiffOp, DiffOpType

    then = rulebook.get().rule("maintenance.busy_weeks.v1").then
    days, keep_sets = int(then["days"]), int(then["keep_sets"])
    ops = []
    for s in (_ahead(plan, today, days=days) if sessions is None else sessions):
        kept = []
        for p in s.prescriptions:
            ex = catalog.get(p.exercise_id)
            if ex is None or ex.category in _FINISHERS or ex.mechanic != "compound":
                continue
            kept.append(p.model_copy(update={"sets": min(p.sets, keep_sets)}))
        if not kept and s.prescriptions:
            first = s.prescriptions[0]
            kept = [first.model_copy(update={"sets": min(first.sets, keep_sets)})]
        same = len(kept) == len(s.prescriptions) and all(
            k.sets == p.sets for k, p in zip(kept, s.prescriptions, strict=True))
        if kept and not same:
            # For the weekly checks the shorter workout still stands for the full one, so
            # the full workouts coming back aren't a jump.
            from app.coach.days import stand_for
            kept = stand_for(s.prescriptions, kept)
            ops.append(DiffOp(op=DiffOpType.set_exercises, session_id=s.id,
                              new_prescriptions=kept))
    if not ops:
        return [], ""
    return ops, i18n.ngettext(
        "Busy spell: for the next week, just the main exercises, {sets} sets each at your usual "
        "weights. That's enough to keep your strength, then your full workouts pick up again.",
        "Busy spell: for the next {n} weeks, just the main exercises, {sets} sets each at your usual "
        "weights. That's enough to keep your strength, then your full workouts pick up again.",
        max(1, days // 7), sets=keep_sets)


#: Answers that ask for something lasting: the weeks ahead are written again from them
#: (app/coach/programme_jobs.py).
LASTING: dict[str, frozenset[str]] = {
    "difficulty": frozenset({"too_easy", "too_hard"}),
    "time_fit": frozenset({"too_long", "too_short"}),
    "enjoyment": frozenset({"not_enjoying"}),
    "variety": frozenset({"new_exercises", "same_exercises"}),
    "schedule": frozenset({"fewer_days", "shorter"}),
}


def lasting(plan: Plan | None, today: date) -> CheckIn | None:
    """The latest check-in, when today's answer to it asks for something lasting and hasn't
    been acted on. What they say as a plan ends is for the next one."""
    c = latest(plan)
    if c is None or c.offered or c.answered_on != today or c.kind == "end_of_plan":
        return None
    return c if any(c.answer.get(k) in v for k, v in LASTING.items()) else None


def to_offer(plan: Plan | None, catalog: ExerciseCatalog, today: date
             ) -> tuple[CheckIn, list, str] | None:
    """The latest check-in's answer, given today, whose change hasn't been offered yet:
    (check-in, ops, why). None when there is nothing to offer."""
    c = latest(plan)
    if plan is None or c is None or c.offered or c.answered_on != today or not c.answer:
        return None
    ops, why = adapt(plan, catalog, c.answer, today)
    return (c, ops, why) if ops else None


def mark_offered(repo: Repository, plan: Plan, check_in_id: str) -> Plan:
    from app.coach import plan_service

    def _put(p: Plan) -> None:
        block = _block(p)
        for c in block.check_ins if block is not None else []:
            if c.id == check_in_id:
                c.offered = True

    return plan_service.update_plan(repo, plan.id, _put)
