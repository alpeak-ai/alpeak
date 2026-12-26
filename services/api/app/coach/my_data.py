"""A person's own data: download all of it, or delete the account (DESIGN.md §14
step 9; GDPR access, portability and erasure).

* `export_user_data` gathers everything stored about one user into one JSON-ready dict:
  account, profile, plans, every coach conversation, workouts and health data, readiness
  check-ins, sync state and the coach's monthly use.
* `delete_account` erases it. What stays, and why:
  - the sign-in mapping, without email or name, marked deleted: so signing in again
    opens a fresh, empty account under the same user and the trial isn't restarted;
  - the membership (tier, trial end date), for the same reason;
  - a record that consent was withdrawn (signing in again asks again);
  - usage rows (feature, model, tokens, cost; no content): this month's allowance
    can't be reset by deleting and coming back;
  - a keyed fingerprint (HMAC with ACCOUNT_HASH_KEY) of the email, never the email, so
    coming back with the same verified email continues the same user. It is cleared
    when they come back.
  The server's last admin can't delete their account (another admin first).
* `start_fresh` (Settings → Start over) erases the same training data but keeps the
  account: sign-in, role, membership and payments, consent, usage, the feedback they
  sent us, and their app settings (language, coach emails). They then set up again as a
  brand-new member.
* Work already running when the account is deleted (a chat turn, a sync in the background,
  the scheduler's daily work) could write rows back after the wipe. Each of those ends
  through `sweep_after_work`, which wipes again when the account was deleted meanwhile
; `DeletedAccountSweep` does it for every API request and its background
  tasks.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from app import i18n, problems
from app.coach import access, consent
from app.coach.feed import MAIN_CONVERSATION_ID
from app.data.dedupe import is_deleted
from app.data.observation import ObservationQuery
from app.models import UserModel, utcnow
from app.tenancy import conversation_key, public_conversation_id

FORMAT_VERSION = 1
# How long after a delete running work is still swept up (a sync job takes minutes).
SWEEP_WINDOW_SECONDS = 3600

logger = logging.getLogger("alpeak.my_data")
_deleted_lock = threading.Lock()
_recently_deleted: dict[str, float] = {}  # user_id -> monotonic time of the delete


def _mark_deleted(user_id: str) -> None:
    now = time.monotonic()
    with _deleted_lock:
        for uid, at in list(_recently_deleted.items()):
            if now - at > SWEEP_WINDOW_SECONDS:
                del _recently_deleted[uid]
        _recently_deleted[user_id] = now


def sweep_after_work(c, user_id: str | None) -> bool:
    """Work for `user_id` just ended: if their account was deleted while it ran, wipe
    again what it wrote. True when it wiped."""
    if not user_id:
        return False
    with _deleted_lock:
        at = _recently_deleted.get(user_id)
    if at is None or time.monotonic() - at > SWEEP_WINDOW_SECONDS:
        return False
    accounts = c.repo.accounts_for_user(user_id)
    if not accounts or any(a.deleted_at is None for a in accounts):
        return False  # signed in again since: theirs again
    c.repo.wipe_user_data(user_id)
    logger.info("wiped what running work wrote after an account delete")
    return True


class DeletedAccountSweep:
    """ASGI middleware: when a request ends (its background tasks included), sweep up
    after a delete that happened while it ran. The user comes from the auth dependency
    (`request.state.user_id`)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            user_id = (scope.get("state") or {}).get("user_id")
            if user_id and _recently_deleted:
                from starlette.concurrency import run_in_threadpool

                from app.container import get_container

                try:
                    await run_in_threadpool(sweep_after_work, get_container(), user_id)
                except Exception:
                    logger.exception("sweeping up after an account delete failed")


def _dump(items) -> list[dict[str, Any]]:
    return [i.model_dump(mode="json") for i in items]


def credited(observations, credits: dict[str, str]) -> list[dict[str, Any]]:
    """Each record as JSON; a provider whose terms ask for credit wherever its data goes
    gets it next to each of its records: "Garmin Forerunner 965", or "Garmin"."""
    out = []
    for o in observations:
        row = o.model_dump(mode="json")
        if credit := credits.get(o.source):
            device = (o.payload or {}).get("device")
            row["attribution"] = f"{credit} {device}" if device and not str(device).startswith(credit) else (
                str(device) if device else credit)
        out.append(row)
    return out


def export_user_data(c, user_id: str) -> dict[str, Any]:
    from app.integrations.registry import integrations_of

    repo = c.repo
    mine = [a for a in repo.list_accounts() if a.user_id == user_id]
    # The live sign-in, if any (an earlier, deleted one may remain after coming back).
    account = access.latest_sign_in(repo, user_id) or (mine[0] if mine else None)
    membership = repo.get_membership(user_id)
    main = conversation_key(user_id, MAIN_CONVERSATION_ID)
    keys = repo.list_conversations(user_id)
    # The main conversation first, then any other one.
    keys = [main, *sorted(k for k in keys if k != main)]

    def conversation(key: str) -> dict[str, Any]:
        summary = repo.get_summary(key)
        return {
            "id": public_conversation_id(user_id, key),
            "messages": _dump(repo.get_messages(key)),
            "summary": summary.model_dump(mode="json") if summary else None,
        }

    chats = [conversation(k) for k in keys]
    return {
        "format": "ai-gym-coach export",
        "format_version": FORMAT_VERSION,
        "exported_at": utcnow().isoformat(),
        "account": None if account is None else {
            "email": account.email, "name": account.display_name,
            "created_at": account.created_at.isoformat(),
        },
        "consent": None if (cn := repo.get_consent(user_id)) is None else cn.model_dump(
            mode="json", exclude={"user_id"}),
        "membership": None if membership is None else membership.model_dump(
            mode="json", exclude={"user_id"}),
        "subscription": None if (s := repo.get_subscription(user_id)) is None else s.model_dump(
            mode="json", exclude={"user_id"}),
        "store_subscriptions": [s.model_dump(mode="json", exclude={"user_id"})
                                for s in repo.list_store_subscriptions(user_id)],
        "passes": [p.model_dump(mode="json", exclude={"user_id"})
                   for p in repo.list_passes(user_id)],
        "last_used_at": None if (lu := repo.get_last_use(user_id)) is None else lu.at.isoformat(),
        "apps": [a.model_dump(mode="json", exclude={"user_id"})
                 for a in repo.list_app_clients() if a.user_id == user_id],
        "profile": repo.get_user_model(user_id).model_dump(mode="json"),
        "profile_facts": _dump(repo.list_traits(user_id)),
        "coach_notes": _dump(repo.list_learnings(user_id)),
        "plans": _dump(repo.list_plans(user_id)),
        "chat": chats[0],
        "other_conversations": [c for c in chats[1:] if c["messages"] or c["summary"]],
        "workouts_and_health": credited([o for o in repo.query_observations(ObservationQuery(user_id=user_id))
                                         if not is_deleted(o)],
                                        integrations_of(c).attributions()),
        "readiness": _dump(repo.list_readiness(user_id, limit=100_000)),
        "mobility_routine": (r.model_dump(mode="json", exclude={"user_id"})
                             if (r := repo.get_routine(user_id)) else None),
        "sync_state": _dump(repo.list_sync_cursors(user_id)),
        "coach_use": _dump(repo.list_usage(user_id)),
        "feedback": [f.model_dump(mode="json", exclude={"user_id"})
                     for f in repo.list_feedback(user_id)],
        "came_from": (cf.model_dump(mode="json", exclude={"user_id"})
                      if (cf := repo.get_came_from(user_id)) else None),
        "invite": (i.model_dump(mode="json", exclude={"user_id"})
                   if (i := repo.get_invite(user_id)) else None),
        "emails_sent": (sm.model_dump(mode="json")["mails"]
                        if (sm := repo.get_sent_mails(user_id)) else []),
        "problems": [p.model_dump(mode="json")
                     for p in problems.recent(repo.get_problems(user_id))],
    }


class LastAdminDeletionError(ValueError):
    """The account is the server's only admin: deleting it would leave nobody to run the
    server (app.roles). Another admin first."""


class MembershipNotCancelledError(RuntimeError):
    """The payment provider couldn't be reached to cancel the membership, so the account
    stays: nobody is charged for an account that no longer exists (app.billing)."""


def _identity_provider():
    """The sign-in provider when it can delete sign-ins (account sign-in on), else None."""
    from app.auth import get_auth_provider
    from app.auth_oidc import OidcAuthProvider

    p = get_auth_provider()
    return p if isinstance(p, OidcAuthProvider) else None


def _forget_identity(c, account) -> None:
    """Delete the sign-in at the provider; keep only a fingerprint of the email."""
    p = _identity_provider()
    if p is None or account.identity_deleted or not p.owns(account.subject):
        return
    if account.email and account.email_fingerprint is None:
        account.email_fingerprint = p.fingerprint(account.email)
    if p.admin_token:  # else not set up: the sign-in stays at the provider
        account.identity_deleted = p.delete_identity(account.subject)
    c.repo.save_account(account)


def retry_identity_deletions(c) -> int:
    """Daily: delete sign-ins a past account delete couldn't reach. Returns how many are
    still pending."""
    pending = 0
    for account in c.repo.list_accounts():
        if account.deleted_at is not None and not account.identity_deleted:
            _forget_identity(c, account)
            pending += not account.identity_deleted
    return pending


def delete_account(c, user_id: str) -> bool:
    """Erase the user's data and their sign-in at the provider. True when the sign-in is
    gone too (False: not set up, or retried daily)."""
    from app import roles

    if roles.admins(c.repo) == [user_id]:
        raise LastAdminDeletionError(i18n._(
            "You're the only one who runs this server. Make someone else an admin in "
            "Admin first, then you can delete your account."))
    # Nobody is charged for an account that no longer exists (app.billing).
    from app import billing

    try:
        billing.forget(c.repo, c.settings, user_id)
    except RuntimeError as exc:  # a provider error (StripeError): nothing was deleted yet
        logger.warning("an account delete stopped: the membership couldn't be cancelled (%s)",
                       type(exc).__name__)
        raise MembershipNotCancelledError(i18n._(
            "We couldn't cancel your membership just now, so your account wasn't deleted. "
            "Please try again in a few minutes.")) from exc
    _mark_deleted(user_id)
    # The adults-only hold outlives the data (kept on the account row).
    minor_since = c.repo.get_user_model(user_id).safety_flags.get("minor")
    c.repo.wipe_user_data(user_id)
    consent.withdraw(c.repo, user_id)
    # Back as someone new if they sign in again: a member, like anyone.
    c.repo.delete_role(user_id)
    from app import features

    features.forget(c.repo, user_id)  # their own feature switches (Admin)
    # Synthesized knowledge is derived from this user's data: drop it too.
    c.curation.forget_athlete(user_id)
    c.knowledge.reindex()
    sign_in_gone = False
    for account in c.repo.list_accounts():
        if account.user_id == user_id and account.deleted_at is None:
            account.deleted_at = utcnow()
            account.identity_deleted = False
            account.adults_only_since = minor_since or account.adults_only_since
            _forget_identity(c, account)
            if account.email:  # signed up on the landing page with the same address
                from app.routers.waitlist import forget_remote

                c.repo.delete_waitlist_entry(account.email)
                forget_remote(account.email)  # and where it waits before it gets here
            account.email = None
            account.display_name = None
            c.repo.save_account(account)
            sign_in_gone = account.identity_deleted
    return sign_in_gone


class CoachBusyError(Exception):
    """Start over while a chat turn is still running."""


# What survives Start over on the user record: their app settings, and the adults-only
# hold (a minor stays unable to be coached, as after an account delete).
_KEPT_ON_START_OVER = ("locale", "coach_emails")


def start_fresh(c, user_id: str) -> None:
    """Settings → Start over: every piece of training data goes (plans, logged workouts,
    health data, profile traits, what the coach learned and noted, the chat and its
    summaries, check-ins, connected apps), and nothing derived from it stays in the
    coach's knowledge. The account itself stays (see the module docstring), so the
    next open is the setup of a brand-new member.

    Refused (CoachBusyError) while the coach is still working on one of their messages:
    that turn would write what it read back after the wipe."""
    from app.coach import turn_status
    from app.integrations.registry import integrations_of

    if turn_status.current(user_id) is not None:
        raise CoachBusyError(i18n._("Your coach is still answering. Try again in a moment."))
    # Connected apps are disconnected after the wipe: a source that stayed connected
    # would bring the deleted history straight back on its next sync.
    disconnects = [fn for p in integrations_of(c).providers.values()
                   if p.is_connected(user_id) and (fn := getattr(p, "disconnect", None)) is not None]
    old = c.repo.get_user_model(user_id)
    kept = {k: getattr(old, k) for k in _KEPT_ON_START_OVER}
    minor_since = old.safety_flags.get("minor")
    c.repo.wipe_user_data(user_id, keep_account=True)
    c.curation.forget_athlete(user_id)
    c.knowledge.reindex()
    fresh = UserModel(user_id=user_id, **kept)
    if minor_since:
        fresh.safety_flags = {"minor": minor_since}
    c.repo.save_user_model(fresh)
    for disconnect in disconnects:
        disconnect(user_id)


def replay_deletions(c, *, apply: bool = False) -> list[str]:
    """After a restore from a backup: the accounts that are back although their owner
    deleted them since the backup was taken.

    Deleting an account deletes the sign-in at the provider too, and that is not undone
    by restoring our database. So an account here that is not marked deleted, while its
    sign-in at the provider is gone, was deleted after the backup. Returns their user
    ids; with `apply` their data is erased again. Nothing is assumed when the provider
    can't be asked: only a clear "no such user" counts."""
    p = _identity_provider()
    if p is None or not p.admin_token:
        raise RuntimeError(
            "replaying deletions needs account sign-in and OIDC_ADMIN_TOKEN to be set")
    gone: list[str] = []
    for account in c.repo.list_accounts():
        if account.deleted_at is not None:
            continue
        if not p.owns(account.subject) or p.identity_exists(account.subject) is not False:
            continue
        if account.user_id not in gone:
            gone.append(account.user_id)
    if apply:
        for user_id in gone:
            delete_account(c, user_id)
    logger.info("replay of deletions: %d account(s) %s", len(gone),
                "erased again" if apply else "found")
    return gone
