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

#: Before the first model round, and while the message is read.
READING = "Reading your message"
#: A model round with nothing else to say: the first one, then once tools have answered.
THINKING = "Thinking it over"
WRITING = "Putting your answer together"

#: The step each tool is, in the athlete's words. A tool not listed shows THINKING.
TOOL_STEPS: dict[str, str] = {
    "get_plan": "Reading your plan",
    "find_exercises": "Looking for exercises that fit",
    "get_profile": "Checking your equipment and preferences",
    "get_training_history": "Looking at your recent training",
    "get_forecast": "Checking how your lifts are going",
    "propose_plan_change": "Drafting the change",
    "explain": "Looking up why your plan is set up this way",
    "log_session": "Logging your workout",
    "log_extra_workout": "Logging your workout",
    "correct_logged_workout": "Fixing your log",
    "record_exercise_preference": "Noting your preference",
    "clear_limitation": "Updating your notes",
    "plan_event": "Fitting your plan around it",
    "cancel_event": "Updating your plan",
    "sync_to_garmin": "Updating your watch",
    "search_knowledge": "Checking the research",
}

_lock = threading.Lock()
_now: dict[str, str] = {}


def set_step(user_id: str, line: str) -> None:
    with _lock:
        _now[user_id] = line


def set_tool(user_id: str, tool: str) -> None:
    set_step(user_id, TOOL_STEPS.get(tool, THINKING))


def current(user_id: str) -> str | None:
    with _lock:
        return _now.get(user_id)


def clear(user_id: str) -> None:
    with _lock:
        _now.pop(user_id, None)
