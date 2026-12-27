"""The week writer in the background: the athlete is answered at once ("On it") and the
weeks are written after (app/coach/week_writer.py: up to three answers, half a minute or more).

When the weeks are saved, the coach posts in their chat what their week now looks like,
with the change card (Undo on it); the app shows a "Plan updated" notice when they come
back. When the writer can't write them, nothing is saved and the coach says so there.

One job at a time per person, in the order they were asked (a second note waits for the
first: each is written from the plan the one before saved). A job lives in this copy of
the API only: a deploy that stops it mid-way leaves the week as it was (the athlete saw
"On it" and no follow-up; saying it again writes it).
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from app import i18n
from app.coach import change_commit, event_service, reply_guard, week_writer
from app.coach.feed import MAIN_CONVERSATION_ID
from app.data.repository import PlanVersionConflict
from app.models import ChatMessage, ChatRole, PlannedEvent
from app.tenancy import acting_as, conversation_key

logger = logging.getLogger("alpeak.week_jobs")

#: Said at once, in place of the card (the coach posts the result when it's done).
ON_IT = i18n.N_("On it: I'm reworking your weeks around that. I'll post here when it's done.")
GAVE_UP = i18n.N_("I couldn't rework your week around that, so nothing has changed. Tell me "
                  "again whenever you like.")
ASK_KIT = i18n.N_("What will you have there?")

_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)
_running: list[threading.Thread] = []
_pending: defaultdict[str, int] = defaultdict(int)
_guard = threading.Lock()


@dataclass
class Job:
    user_id: str
    plan_id: str
    said: str
    locale: str | None = None
    through: date | None = None
    add: list[PlannedEvent] = field(default_factory=list)
    drop: set[str] = field(default_factory=set)
    dialogue: list[dict] | None = None
    # Written because their phone calendar changed (app/coach/calendar_read.py), not because
    # they said something: the answer is reviewed once more, a week that stays as it was
    # says nothing, and a saved change also comes as a notification.
    calendar: bool = False


def start(container, job, work: Callable | None = None) -> threading.Thread:
    """Write the weeks for `job` in the background (after any job of theirs still
    running); `work(container, job)` for another kind of job. Returns the thread (tests wait on it with `wait`)."""
    t = threading.Thread(target=_run, args=(container, job, work or _write), name="week-writer", daemon=True)
    with _guard:
        _running[:] = [x for x in _running if x.is_alive()]
        _running.append(t)
        _pending[job.user_id] += 1
    t.start()
    return t


def wait(timeout: float = 30.0) -> None:
    """Every job started so far has ended (tests, shutdown)."""
    with _guard:
        threads = list(_running)
    for t in threads:
        t.join(timeout)


def busy(user_id: str) -> bool:
    """A job of theirs is writing their weeks, or waiting to."""
    with _guard:
        return _pending[user_id] > 0


#: How long a job waits for the chat turn that started it to end (its "On it" is posted
#: first, so the result always comes after it).
TURN_WAIT_S = 90.0


def _run(c, job, work: Callable) -> None:
    with _locks[job.user_id], acting_as(job.user_id), i18n.use(job.locale):
        deadline = time.monotonic() + TURN_WAIT_S
        while c.turns.in_turn(job.user_id) and time.monotonic() < deadline:
            time.sleep(0.2)
        try:
            work(c, job)
        except Exception:  # the job must end in a message, never in silence
            logger.exception("week writer job crashed")
            post(c, job.user_id, i18n._(GAVE_UP))
        finally:
            with _guard:
                _pending[job.user_id] -= 1


def _write(c, job: Job) -> None:
    from app.llm.gateway import LLMNotConfiguredError, LLMUnusableError

    for _attempt in range(2):  # the plan moved under it (they logged meanwhile): once more
        plan = c.repo.get_plan(job.plan_id)
        if plan is None:
            return
        try:
            w = week_writer.write(c.repo, c.catalog, c.gateway, plan, job.said,
                                  through=job.through, add=job.add, drop=job.drop,
                                  dialogue=job.dialogue, review=job.calendar)
        except (week_writer.WriterGaveUp, LLMUnusableError, LLMNotConfiguredError) as exc:
            logger.warning("week writer gave up, week left as it was: %s", exc)
            if not job.calendar:  # nobody asked: a calendar change that fails says nothing
                post(c, job.user_id, i18n._(GAVE_UP))
            return
        except PlanVersionConflict:
            continue
        event_service.keep_weekly(c.repo, job.user_id, plan, w.plan, job.add, job.drop)
        preview = event_service.preview_out(w)
        saved = change_commit.commit(c.repo, c.catalog, job.user_id, preview,
                                     before=w.before) if preview.ops else None
        if preview.ops and saved is None:
            continue  # it no longer saves on the plan as it is now: written again
        if job.calendar and saved is None:
            return  # the calendar changed nothing in their weeks: nothing to say
        # The writer's summary goes out as written: its dates as the reader writes them.
        text = reply_guard.plain_dates(w.summary) if w.summary else i18n._(
            "Your week works as it is.")
        replies = None
        if w.ask_equipment:
            text += "\n\n" + i18n._(ASK_KIT)
            from app.coach import away
            # About the trip on the card: gone with it if they undo it.
            replies = [{"label": away.kit_label(k), "action": "send", "card": saved is not None}
                       for k in away.KIT_CHOICES]
        card = saved.model_dump(mode="json") if saved is not None else None
        post(c, job.user_id, text, card=card, quick_replies=replies)
        if job.calendar:
            _notify(c, job.user_id)
        return
    if not job.calendar:
        post(c, job.user_id, i18n._(GAVE_UP))


#: The notification when the weeks were written around their calendar.
CALENDAR_DONE = i18n.N_("Your coach adjusted your week around your calendar.")


def _notify(c, user_id: str) -> None:
    from app import push

    try:
        push.queue(c.settings, c.repo, user_id, push.WEEK, i18n._(CALENDAR_DONE),
                   route="/coach")
    except Exception:  # the chat already has it
        logger.exception("couldn't queue the calendar notification")


def post(c, user_id: str, text: str, *, card: dict | None = None,
          quick_replies: list[dict[str, object]] | None = None) -> None:
    c.repo.append_message(ChatMessage(
        conversation_id=conversation_key(user_id, MAIN_CONVERSATION_ID),
        role=ChatRole.assistant, content=text, card=card, quick_replies=quick_replies))
