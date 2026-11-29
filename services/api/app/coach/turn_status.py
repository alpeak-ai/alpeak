"""What the coach is doing right now, in a few calm words, while a chat turn runs.

A typed message can take several seconds (a few model rounds, each with tools). The chat
screen polls `GET /chat/progress` while it waits and shows the line here under the
typing dots: "Reading your plan…", "Looking for exercises that fit…", "Drafting the
change…". Each line is the athlete's words for the step that is really running; none
names a tool, a model or anything else inside the app.

Process local, like the turn limiter (app.coach.turn_limits): the API runs as one
process, and a line only lives for the length of one turn.
"""

from __future__ import annotations

import threading

from app.i18n import N_, _

#: Before the first model round, and while the message is read.
READING = N_("Reading your message")
#: A model round with nothing else to say: the first one, then once tools have answered.
THINKING = N_("Thinking it over")
WRITING = N_("Putting your answer together")

#: The step each tool is, in the athlete's words. A tool not listed shows THINKING.
TOOL_STEPS: dict[str, str] = {
    "get_plan": N_("Reading your plan"),
    "find_exercises": N_("Looking for exercises that fit"),
    "get_profile": N_("Checking your equipment and preferences"),
    "get_training_history": N_("Looking at your recent training"),
    "get_forecast": N_("Checking how your lifts are going"),
    "propose_plan_change": N_("Drafting the change"),
    "explain": N_("Looking up why your plan is set up this way"),
    "log_session": N_("Logging your workout"),
    "log_extra_workout": N_("Logging your workout"),
    "correct_logged_workout": N_("Fixing your log"),
    "record_exercise_preference": N_("Noting your preference"),
    "clear_limitation": N_("Updating your notes"),
    "plan_event": N_("Fitting your plan around it"),
    "cancel_event": N_("Updating your plan"),
    "sync_to_garmin": N_("Updating your watch"),
    "search_knowledge": N_("Checking the research"),
}

_lock = threading.Lock()
_now: dict[str, str] = {}


def set_step(user_id: str, line: str) -> None:
    with _lock:
        _now[user_id] = line


def set_tool(user_id: str, tool: str) -> None:
    set_step(user_id, TOOL_STEPS.get(tool, THINKING))


def current(user_id: str) -> str | None:
    """The line in the reader's language (kept in English, translated when read)."""
    with _lock:
        line = _now.get(user_id)
    return _(line) if line else None


def clear(user_id: str) -> None:
    with _lock:
        _now.pop(user_id, None)
