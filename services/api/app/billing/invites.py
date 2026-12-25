"""Invite a friend: once the friend has trained on `TRAINING_DAYS` different days, both get
a free month.

* **The link** (`for_user`): one per person, `PUBLIC_URL/?ref=i-…`. It rides on the code
  the web app already sends once for a new account (app.coach.came_from), so there is no
  code to type and nobody new to keep track of.
* **Earning** (`count_friends`, daily): a friend counts once, when their account is new
  (not someone back after deleting theirs), isn't a test account, and has a workout done on
  enough different days since joining. The friend always gets their month; the person who
  invited them gets at most `MAX_A_YEAR` in any 365 days.
* **Giving** (`give`, daily, one month at a time). A month never runs while something else
  already covers the person, and never while they are being charged:
  - paying monthly on the website: their next payment is free (a Stripe coupon). Only when
    the subscription has no other price cut, so the New Year price or an earlier free month
    is used up first;
  - paying monthly in the phone app: the store moves the next payment a month later
    (app.billing.revenuecat);
  - anyone else: a month of membership like a fixed offer, stored when what covers them now
    (trial, fixed offer, a cancelled month) is about to end. Until then the month waits, so
    a trial can still grow (app.coach.allowance) and someone who starts to pay meanwhile
    gets it off a payment;
  - on Included there is nothing to give: it waits.
  What can't be given today (the provider is down, a payment is late) is tried again the
  next day. A free payment lost because the subscription ended first is given again.
* **The switch**: the feature `invite_friends`, on for whoever sends the link, and only
  where payments are on (a free month means nothing on a server that charges nobody).
  Months already earned are still given after it's switched off.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta

from app import billing, clock, features, i18n, mail
from app.config import Settings
from app.data.repository import Repository
from app.models import CoachPass, FreeMonth, Invite, MailKind, SessionStatus, SubscriptionState
from app.models.membership import Tier

logger = logging.getLogger("alpeak.invites")

FEATURE = "invite_friends"
PREFIX = "i-"  # tells an invite from an ad's code (app.coach.came_from)
TRAINING_DAYS = 3
MAX_A_YEAR = 2
PROVIDER = "invite"  # the passes' provider: not a purchase
# A month is stored as a pass this long before it starts, so it follows without a gap (this
# runs once a day).
GIVE_AHEAD = timedelta(days=2)
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def offered(repo: Repository, settings: Settings, user_id: str) -> bool:
    return billing.enabled(settings) and features.is_on(FEATURE, user_id, repo)


def for_user(repo: Repository, user_id: str) -> Invite:
    """Their invite, made the first time it's needed."""
    found = repo.get_invite(user_id)
    if found is not None:
        return found
    code = PREFIX + "".join(secrets.choice(ALPHABET) for _ in range(10))
    return repo.save_invite(Invite(user_id=user_id, code=code))


def link(settings: Settings, invite: Invite) -> str:
    return f"{settings.public_url.rstrip('/')}/?ref={invite.code}"


def sender(repo: Repository, settings: Settings, ref: str | None) -> Invite | None:
    """Whose link `ref` is, while they can invite."""
    if not ref or not ref.startswith(PREFIX):
        return None
    invite = repo.get_invite_by_code(ref)
    return invite if invite and offered(repo, settings, invite.user_id) else None


def first_name(repo: Repository, user_id: str) -> str:
    """What the friend reads; "" when we only know an address, or nothing."""
    from app.coach import access

    account = access.latest_sign_in(repo, user_id)
    words = ((account.display_name if account else "") or "").split()
    return words[0][:40] if words and "@" not in words[0] else ""


def earned_this_year(invite: Invite, now: datetime) -> int:
    return sum(m.earned == "invited" and now - _aware(m.earned_at) < timedelta(days=365)
               for m in invite.months)


def waiting(invite: Invite | None, now: datetime) -> int:
    """Free months still to come: not given yet, or given and not started."""
    return sum(m.starts_at is None or _aware(m.starts_at) > now
               for m in invite.months) if invite else 0


def next_payment_free(invite: Invite | None, now: datetime) -> bool:
    return invite is not None and any(
        m.given == "payment" and m.starts_at is not None and _aware(m.starts_at) > now
        for m in invite.months)


def _joined_at(repo: Repository, user_id: str) -> datetime | None:
    """When a friend who counts joined; None for a test account, someone who was here before
    (their account was deleted and they came back), or who took their agreement back."""
    from app.coach import consent, throwaway

    accounts = repo.accounts_for_user(user_id)
    if (not accounts or any(a.deleted_at is not None for a in accounts)
            or throwaway.is_review_account(repo, user_id)
            or not consent.has_consented(repo, user_id)):
        return None
    return min(_aware(a.created_at) for a in accounts)


def days_left(repo: Repository, user_id: str, now: datetime) -> int | None:
    """How many more training days until this friend's month (0: reached); None when they
    don't count."""
    joined = _joined_at(repo, user_id)
    if joined is None:
        return None
    trained = {s.date for p in repo.list_plans(user_id) for s in p.all_sessions()
               if s.status == SessionStatus.done and joined.date() <= s.date <= now.date()}
    return max(0, TRAINING_DAYS - len(trained))


def _earn(repo: Repository, user_id: str, month: FreeMonth) -> bool:
    invite = for_user(repo, user_id)
    if any(m.id == month.id for m in invite.months):
        return False
    invite.months.append(month)
    repo.save_invite(invite)
    return True


def count_friends(repo: Repository, settings: Settings, now: datetime | None = None) -> int:
    """Everyone who joined through an invite and has now trained enough: both months are
    earned, and each person is told once. Returns how many friends counted."""
    now = now or clock.now()
    counted = 0
    for came in repo.list_came_from():
        if came.invite_counted_at is not None:
            continue
        invite = sender(repo, settings, came.ref)
        if invite is None or invite.user_id == came.user_id \
                or days_left(repo, came.user_id, now) != 0:
            continue
        # Says nothing about who: the inviter's record doesn't name the friend.
        key = hashlib.sha256(came.user_id.encode()).hexdigest()[:16]
        if earned_this_year(invite, now) < MAX_A_YEAR and _earn(
                repo, invite.user_id, FreeMonth(id=f"invited-{key}", earned="invited", earned_at=now)):
            _tell(repo, settings, invite.user_id, "invited")
        if _earn(repo, came.user_id, FreeMonth(id=f"joined-{key}", earned="joined", earned_at=now)):
            _tell(repo, settings, came.user_id, "joined")
        came.invite_counted_at = now
        repo.save_came_from(came)
        counted += 1
    return counted


def run_daily(repo: Repository, settings: Settings, now: datetime | None = None) -> None:
    now = now or clock.now()
    count_friends(repo, settings, now)
    for invite in repo.list_invites():
        try:
            give(repo, settings, invite, now)
        except RuntimeError as exc:  # the provider refused or is down: tomorrow again
            logger.warning("a free month could not be given today: %s", exc)


def give(repo: Repository, settings: Settings, invite: Invite, now: datetime | None = None) -> None:
    """Give the oldest free month still waiting, if this is the moment for it."""
    from app.billing import revenuecat

    now = now or clock.now()
    user_id = invite.user_id
    sub = repo.get_subscription(user_id)
    if sub is not None and sub.state is SubscriptionState.cancelled and sub.current_period_end:
        for m in invite.months:  # the free payment never came
            if m.given == "payment" and m.starts_at and _aware(m.starts_at) >= _aware(sub.current_period_end):
                m.given = m.starts_at = None
                repo.save_invite(invite)
    month = next((m for m in invite.months if m.given is None), None)
    member = repo.get_membership(user_id)
    if month is None or member is None or member.tier in (Tier.included, Tier.owner, Tier.coach):
        return
    if sub is not None and sub.state is not SubscriptionState.cancelled:
        p = billing.provider_for(settings, sub.provider)
        if sub.state is SubscriptionState.active and sub.current_period_end and p is not None \
                and p.free_payment(sub, month.id):
            _given(repo, invite, month, "payment", sub.current_period_end)
        return
    store = billing.store_subscription(repo, user_id, now)
    if store is not None and store.state is not SubscriptionState.cancelled:
        if store.state is SubscriptionState.active and store.current_period_end \
                and revenuecat.add_month(settings, store):
            _given(repo, invite, month, "store", store.current_period_end)
        return
    ends = [now, member.trial_ends_at if member.tier is Tier.trial else None,
            sub.current_period_end if sub else None, store.current_period_end if store else None,
            *(p.ends_at for p in repo.list_passes(user_id))]
    start = max(_aware(e) for e in ends if e is not None)
    if start - now > GIVE_AHEAD:
        return
    repo.save_pass(CoachPass(id=f"{PROVIDER}:{user_id}:{month.id}", user_id=user_id,
                             provider=PROVIDER, order_id=month.id, starts_at=start,
                             ends_at=billing.add_months(start, 1), created_at=now))
    _given(repo, invite, month, "pass", start)


def _given(repo: Repository, invite: Invite, month: FreeMonth, how, starts_at: datetime) -> None:
    month.given, month.starts_at = how, starts_at
    repo.save_invite(invite)


def _tell(repo: Repository, settings: Settings, user_id: str, earned: str) -> None:
    from app.coach.join_mail import _email_of

    to = _email_of(repo, user_id)
    user = repo.get_user_model(user_id)
    if not to or not mail.enabled(settings) or not user.coach_emails:
        return
    with i18n.use(user.locale):
        subject = i18n._("You've earned a free month")
        body = "\n\n".join([
            i18n._("A friend you invited has now trained on 3 different days. You both get a "
                   "free month of Alpeak.") if earned == "invited" else
            i18n._("You've trained on 3 different days since a friend invited you. You both "
                   "get a free month of Alpeak."),
            i18n._("It starts by itself: when your free trial or the months you paid for end, "
                   "or in place of a monthly payment."),
            i18n._("You're getting this email because of an invite to Alpeak."),
        ])
        try:
            mail.send(settings, to, subject, body, kind=MailKind.free_month, repo=repo)
        except mail.MailError as exc:
            logger.warning("a free month email could not be sent: %s", exc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
