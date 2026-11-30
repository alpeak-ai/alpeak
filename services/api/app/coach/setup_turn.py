"""A typed message during setup: heard once, kept, and answered honestly (DESIGN.md §7).

The first outside tester's setup (2026-11-29) showed four ways a typed answer went wrong:

- **Two model calls per message.** The chat reader and the setup intake both read every
  typed setup message, and the reader stored its guesses as profile facts that Quick
  questions then asked about again. Now the intake call returns the "heard" items too
  (app/coach/heard.py), and setup keeps only what the athlete said in so many words.
- **"Noted" and then the same question.** The model's reply was written before code
  checked its reading, so an answer the app couldn't use was still acknowledged. Now the
  app checks first: an answer it couldn't match gets a short "which of these is closest?",
  and the question still open comes back in other words, never word for word.
- **Answers to another question.** Kit named at the injuries question, a sport, a
  condition: applied or kept, and the open question asked again.
- **Promises the plan can't keep.** "I'll make sure your workouts are accessible" for a
  wheelchair user, then standing exercises. The coach may only say what the code does;
  for what the plan can't do yet, the app says so itself, plainly.
"""

from __future__ import annotations

import re

from app import i18n
from app.coach import onboarding, plan_brief
from app.coach.intake import IntakeTurn, answers_injuries, apply_updates, unread_steps
from app.data.repository import Repository
from app.models import CoachNote, UserModel
from app.models.structured_profile import EQUIPMENT_PRESET_KEY, preset_for

#: The open question again, in other words: a question asked twice in a row word for word
#: reads as if the app didn't hear the answer.
REASK: dict[str, str] = {
    "goal": i18n.N_("What would you most like training to do for you?"),
    "experience": i18n.N_("Have you done any strength work before, even a little?"),
    "activity": i18n.N_("On a normal week, how much do you move outside of workouts?"),
    "age": i18n.N_("Which age range are you in?"),
    "sex": i18n.N_("Should I plan for male or female? You can skip this one."),
    "body": i18n.N_("Want to add your height and weight? You can skip this."),
    "days_per_week": i18n.N_("How many workouts a week would fit your life?"),
    "training_days": i18n.N_("Which days of the week work for you?"),
    "session_minutes": i18n.N_("How much time do you have for each workout?"),
    "equipment": i18n.N_("What can you train with?"),
    "injuries": i18n.N_("Is there anything that hurts, or an injury I should plan around?"),
}

#: Said when the athlete's answer to the open question couldn't be matched to its taps.
CLARIFY = i18n.N_("I couldn't match that to one of the answers, so pick the closest one.")

#: Short, plain words for what a typed message filled, for an acknowledgement in code.
_KEPT: dict[str, str] = {
    "goal": i18n.N_("your goal"), "experience": i18n.N_("your experience"), "activity": i18n.N_("how active you are"),
    "age": i18n.N_("your age"), "sex": i18n.N_("who to plan for"), "body": i18n.N_("your height and weight"),
    "days_per_week": i18n.N_("how many days"), "training_days": i18n.N_("your days"),
    "session_minutes": i18n.N_("your workout length"), "equipment": i18n.N_("your equipment"),
    "injuries": i18n.N_("what to work around"),
}

# Training seated: the plan keeps every workout seated (population.trains_seated.v1),
# and the app says so itself. Words for it, read in code from what they typed.
_SEATED = re.compile(
    r"\b(?:wheel\s?chair|wheelchair\s+user|paraplegi\w*|tetraplegi\w*|quadriplegi\w*|"
    r"can(?:no|['’])t\s+stand|unable\s+to\s+stand|(?:train|exercise|work\s?out)\w*\s+seated|"
    r"seated\s+only|fauteuil\s+roulant|en\s+fauteuil|paraplég\w*|tétraplég\w*|"
    r"(?:ne\s+peux|n['’]arrive)\s+pas\s+(?:à\s+)?(?:me\s+)?(?:tenir\s+)?debout|assise?\s+uniquement)\b",
    re.IGNORECASE,
)
SEATED_LINE = i18n.N_(
    "Thanks for telling me. I'll keep every workout seated: upper-body and core work from "
    "your chair, and seated cardio. Tell me any exercise that doesn't work for you and "
    "I'll find you another."
)  # shown with _()
SEATED_NOTE = plan_brief.SEATED_NOTE


def apply_turn(repo: Repository, user: UserModel, turn: IntakeTurn, message: str) -> list[str]:
    """Apply what the model read from a typed setup message, after code checks it.
    Returns the onboarding steps it filled. Mutates `user`; the caller saves it."""
    before = set(user.equipment)
    filled = apply_updates(user, turn.updates, message)
    if turn.updates.training_days:
        onboarding.save_training_days(repo, user, turn.updates.training_days)
    # Injuries count as answered only by an explicit answer: injuries they described, or
    # the model reading that they said there is nothing to work around. Never by keywords.
    if answers_injuries(turn.updates):
        user.constraints_asked = True
        filled.append("injuries")
    if "body" in filled and user.body_mass_kg is not None:
        onboarding.save_body_mass(repo, user)
    if set(user.equipment) != before:
        # Kit they typed ("bands and 3kg dumbbells") is their kit now: the preset they
        # tapped earlier no longer says what they have, so Profile shows the kinds.
        repo.save_trait(onboarding._declared(user.user_id, EQUIPMENT_PRESET_KEY,
                                             preset_for(user.equipment)))
    onboarding.mark_typed(user, filled)
    return filled


def seated(message: str) -> bool:
    """They said they train seated (a wheelchair, can't stand)."""
    return bool(_SEATED.search(message or ""))


def keep_seated(user: UserModel) -> bool:
    """Keep "Trains seated" as a coach note (shown on Profile, read every coach turn); the
    plan brief reads it at every build. False when it was already kept."""
    if any(n.kind == "condition" and n.text == SEATED_NOTE for n in user.coach_notes):
        return False
    user.coach_notes = [*user.coach_notes, CoachNote(kind="condition", text=SEATED_NOTE)]
    return True


def kept_line(filled: list[str], asked: str | None) -> str:
    """"Got it, I've noted your equipment." for answers to questions other than the one
    asked (said in code when the model's own line was dropped)."""
    other = [i18n._(_KEPT[k]) for k in filled if k != asked and k in _KEPT]
    if not other:
        return ""
    return i18n._("Got it, I've noted {what}.", what=onboarding._join(list(dict.fromkeys(other))))


def lead(model_reply: str, *, asked: str | None, still_open: bool, unread: list[str],
         filled: list[str], honest: list[str]) -> str:
    """What the app says before the next question: the honest lines first, then either a
    short "pick the closest" (their answer to the open question couldn't be used: the
    model's acknowledgement of it would be false) or the model's line, else a plain
    acknowledgement of what was kept."""
    parts = list(honest)
    if still_open and asked in unread:
        parts.append(i18n._(CLARIFY))
    elif model_reply.strip():
        parts.append(model_reply.strip())
    elif line := kept_line(filled, asked):
        parts.append(line)
    return "\n\n".join(p for p in parts if p)


def question_text(step_key: str, default: str, *, again: bool, last_reply: str) -> str:
    """The open question's words: its own, or, asked again right after a typed answer,
    other words (switching back if the other words were the last ones used)."""
    other = i18n._(REASK[step_key]) if step_key in REASK else None
    default = i18n._(default)
    if not again or not other:
        return default
    return default if last_reply.rstrip().endswith(other) else other


def unread(turn: IntakeTurn, filled: list[str]) -> list[str]:
    return unread_steps(turn.updates, filled)
