"""The first sync that brings strength history does something with it, and Today says so.

Before, history that arrived after the plan was built only fed a chat message: the
workouts ahead kept their first-guess starting weights until a workout was logged. Now,
the first time a sync reports real strength history (`feed.mentions_history_announcement`),
the starting weights of the workouts ahead are worked out again from it
(`start_loads.refresh_latest`), and when that changed any, Today shows one line about it,
once, until they close it (GET /me/history-note, POST /me/history-note/seen).

Behind the feature switch `recovery_data` (the same group as the sleep and recovery
easing: synced data doing visible work); off, nothing here runs.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app import features
from app.coach import start_loads

if TYPE_CHECKING:
    from app.data.repository import Repository

logger = logging.getLogger(__name__)

FEATURE = "recovery_data"


def after_history(repo: Repository, user_id: str, message: str | None) -> int:
    """Called after a sync's analysis message. When it is the one that reported strength
    history (first time only), re-derive the starting weights ahead and keep the note for
    Today. Returns how many workouts changed."""
    from app.coach.feed import mentions_history_announcement, strength_session_count

    if not message or not mentions_history_announcement(message):
        return 0
    if not features.is_on(FEATURE, user_id, repo):
        return 0
    user = repo.get_user_model(user_id)
    if user.history_note is not None:
        return 0
    changed = start_loads.refresh_latest(repo, user_id)
    if not changed:
        return 0
    user = repo.get_user_model(user_id)
    user.history_note = {"at": datetime.now(UTC).isoformat(),
                         "sessions": strength_session_count(repo, user_id),
                         "workouts_changed": changed}
    user.history_note_seen = False
    repo.save_user_model(user)
    logger.info("history set starting weights on %d workouts", changed)
    return changed
