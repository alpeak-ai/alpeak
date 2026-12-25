"""Deleting an account leaves nothing of the person behind (DESIGN.md §14; GDPR art. 17).

The real app on a real SQLite file. A member's data is seeded into every per-user store
(profile, facts, learnings, plans, chat and its summary, workouts and health data,
readiness, sync state), each piece carrying a unique marker. After `DELETE /me` the
database is read raw, table by table, so a table added later is covered without
touching this test:

1. the marker (their words, their email) appears in no table at all;
2. their user id survives only in the records the privacy notice says we keep: the
   account row (no email or name), plan type, consent (withdrawn) and usage counts;
3. the owner's rows are exactly as before.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.coach.feed import MAIN_CONVERSATION_ID, post_assistant_message
from app.coach.planner import generate_plan
from app.data.exercise_db import get_catalog
from app.models import (
    SINGLE_USER_ID,
    Account,
    CameFrom,
    ConversationSummary,
    ExperienceLevel,
    Feature,
    Feedback,
    FeedbackAsks,
    Invite,
    Learning,
    MailKind,
    Membership,
    Observation,
    ObservationKind,
    ProfileTrait,
    SentMail,
    SentMails,
    SyncCursor,
    Tier,
    TraitSource,
    TraitStatus,
    UsageEvent,
    UserModel,
    WaitlistEntry,
)
from app.models.readiness import ReadinessEntry
from app.models.routine import Routine
from app.tenancy import conversation_key
from tests.test_tenancy import AS_BOB, BOB, two_user_client

MARK = "zq-bobs-private-words-7731"
KEPT = {"accounts", "memberships", "consents", "usage"}  # what the notice says we keep


@pytest.fixture
def app_client(tmp_path) -> Iterator[TestClient]:
    yield from two_user_client(f"sqlite:///{tmp_path / 'coach.db'}")


def _seed(repo, user_id: str, mark: str) -> None:
    repo.save_account(Account(subject=f"iss|{user_id}", user_id=user_id,
                              email=f"{mark}@example.com", display_name=mark))
    user = UserModel(
        user_id=user_id, goals=[f"build muscle {mark}"], experience_level=ExperienceLevel.intermediate,
        days_per_week=3, session_minutes=45, equipment=["barbell", "dumbbell"], constraints_asked=True,
    )
    repo.save_user_model(user)
    repo.save_plan(generate_plan(user, get_catalog(), weeks=2))
    repo.save_trait(ProfileTrait(
        user_id=user_id, key="injury_notes", value=f"left knee {mark}",
        source=TraitSource.declared, confidence=0.9, status=TraitStatus.active,
    ))
    repo.add_learning(Learning(user_id=user_id, type="preference", key="likes", value=mark))
    post_assistant_message(repo, f"hello {mark}", user_id=user_id)
    repo.save_summary(ConversationSummary(
        conversation_id=conversation_key(user_id, MAIN_CONVERSATION_ID), summary=f"talked {mark}",
    ))
    repo.add_observation(Observation(
        user_id=user_id, kind=ObservationKind.activity, source="manual", external_id=f"w-{mark}",
        timestamp=clock.now(), day=clock.today(), payload={"note": mark},
    ))
    repo.save_readiness(ReadinessEntry(user_id=user_id, day=clock.today(), note=mark))
    repo.set_sync_cursor(SyncCursor(user_id=user_id, source="garmin", stream=f"activities-{mark}"))
    repo.save_routine(Routine(user_id=user_id, started=clock.today(), hidden=[mark]))
    repo.save_membership(Membership(user_id=user_id, tier=Tier.trial))
    repo.record_usage(UsageEvent(user_id=user_id, feature=Feature.chat, model="m", cost_usd=0.1))
    repo.add_waitlist_entry(WaitlistEntry(email=f"{mark}@example.com"))
    repo.add_feedback(Feedback(user_id=user_id, rating=4, text=f"more rowing {mark}"))
    repo.save_feedback_asks(FeedbackAsks(user_id=user_id, shown_at=[clock.now()]))
    repo.save_came_from(CameFrom(user_id=user_id, ref=f"ad-{mark}"))
    repo.save_invite(Invite(user_id=user_id, code=f"i-{mark}"))
    repo.save_sent_mails(SentMails(user_id=user_id, mails=[
        SentMail(kind=MailKind.welcome, at=clock.now())]))


def _tables(repo) -> dict[str, list[str]]:
    """Every table's rows, each flattened to one string."""
    names = [r[0] for r in repo._execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()]
    return {
        n: ["|".join("" if v is None else str(v) for v in row)
            for row in repo._execute(f"SELECT * FROM {n}").fetchall()]
        for n in names
    }


def _with(tables: dict[str, list[str]], needle: str) -> dict[str, int]:
    return {n: c for n, rows in tables.items() if (c := sum(needle in r for r in rows))}


def test_deleting_my_account_leaves_nothing_of_me(app_client):
    from app.container import get_container

    repo = get_container().repo
    _seed(repo, BOB, MARK)
    _seed(repo, SINGLE_USER_ID, "owner-words")
    before = _tables(repo)
    # The seed reached every per-user table (so the check below means something).
    assert set(_with(before, MARK)) >= {
        "accounts", "user_models", "plans", "traits", "learnings", "messages", "summaries",
        "observations", "readiness", "sync_cursors", "feedback", "came_from", "invites",
        "routines",
    }
    owner_rows = {n: [r for r in rows if BOB not in r] for n, rows in before.items()}

    assert app_client.delete("/me", headers=AS_BOB).status_code == 200
    after = _tables(repo)

    assert _with(after, MARK) == {}, "the person's own words or email survived the delete"
    assert set(_with(after, BOB)) <= KEPT, "a table still holds the deleted person's records"
    for name, rows in owner_rows.items():
        if name in {"app_config"}:
            continue
        kept = [r for r in after[name] if BOB not in r]
        assert sorted(kept) == sorted(rows), f"the owner's rows in {name} changed"
