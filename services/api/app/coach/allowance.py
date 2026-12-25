"""Coaching allowance per user (DESIGN.md, cost control).

Every model call is metered per user (`UsageEvent.user_id`, the gateway's `_meter`). This
module turns that meter into a monthly allowance:

* **Numbers** (`config()`): an admin sets them in the app (admin API, stored); until
  then the env defaults (`ALLOWANCE_*`, `MEMBERS_MONTHLY_CEILING_USD`, `TRIAL_DAYS`).
* **Tiers** (`Membership`): Included is never capped here (`LLM_MONTHLY_BUDGET_USD` still
  applies, see app.coach.budget); an admin gives it, and an admin's own membership
  starts on it. Every other account starts on a trial of
  `TRIAL_DAYS` that lasts until their first programme is over (`cover_first_programme`),
  then falls to Free unless it is on Coach. Trial and Coach get a monthly
  allowance in USD; Free gets none: plan and logging work without the model.
* **Soft landing**: background work (profile learning, knowledge synthesis, summaries)
  stops at `ALLOWANCE_BACKGROUND_SHARE` of the allowance, so what is left goes to the
  athlete's own chat. At 100% every model call for that user is refused.
* **Ceiling**: all users not on Included together stop at `MEMBERS_MONTHLY_CEILING_USD` a month,
  however the spend is spread. Trial accounts together may use only
  `TRIAL_CEILING_SHARE` of it, so a handful of throwaway trials can't pause the coach for
  members on Coach.
* **Reservations**: the gateway calls `reserve()` before every call with the most the call
  can cost (its input plus `max_tokens` of output at the model's price). The check and the
  hold happen under one lock, and every check counts the calls still in flight, so parallel
  requests can't all pass on the same balance and overshoot the allowance or the ceiling
. The hold is released once the call is metered.

`reserve()` raises `AllowanceReachedError`, a kind of `LLMNotConfiguredError`, so every
caller's "no model" path already handles it, and background jobs ask `allows()` first so
they skip quietly instead of failing.

What a person sees is `status()`: a share of the month used and plain words, never dollars.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from app import clock, i18n
from app.config import Settings
from app.data.repository import Repository
from app.llm.gateway import AllowanceReachedError
from app.models import AllowanceConfig, Feature, Membership, Plan, Tier, UsageEvent

# Work the athlete did not ask for this minute: it pauses first.
BACKGROUND_FEATURES = frozenset({
    Feature.synthesis,
    Feature.profile_suggestion,
    Feature.crystallization,
    Feature.summarization,
})

# Always allowed, still metered: the short reading of a typed message, so someone whose
# allowance is used up (or on Free) who writes that they are in danger still gets the
# crisis reply (app/routers/chat.py `_health_answer`). Only that path calls it then.
ALWAYS_ALLOWED = frozenset({Feature.conversation_analysis})

# A trial runs this many days past the last workout of the first programme, so the next one
# has started when they decide, but never longer than TRIAL_MAX_DAYS after they got in.
TRIAL_AFTER_PROGRAMME_DAYS = 4
TRIAL_MAX_DAYS = 60

# How long the all-members total may be reused before it is summed again (seconds).
_CEILING_TTL = 60.0


def month_key(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m")


def next_month_start(now: datetime) -> date:
    d = now.astimezone(UTC).date().replace(day=1)
    return (d + timedelta(days=32)).replace(day=1)


def config(repo: Repository, settings: Settings) -> AllowanceConfig:
    """The allowance numbers: what an admin stored, else the env defaults."""
    stored = repo.get_allowance_config()
    if stored is not None:
        return stored
    return AllowanceConfig(
        trial_usd=settings.allowance_trial_usd, coach_usd=settings.allowance_coach_usd,
        members_ceiling_usd=settings.members_monthly_ceiling_usd,
        background_share=settings.allowance_background_share, trial_days=settings.trial_days,
    )


def membership_for(repo: Repository, user_id: str, settings: Settings,
                   now: datetime | None = None) -> Membership:
    """The user's stored membership; a member seen for the first time starts their trial
    (an admin, who runs the server, starts on Included). Someone not let in yet
    (app.coach.access) has none: Free, nothing stored, so their trial starts only on
    activation."""
    from app.coach import access

    now = now or clock.now()
    m = repo.get_membership(user_id)
    if m is None and not access.is_active(repo, user_id):
        return Membership(user_id=user_id, tier=Tier.free, updated_at=now)
    if m is None:
        m = repo.save_membership(first_membership(repo, settings, user_id, now))
    if m.tier is Tier.owner:
        m = m.model_copy(update={"tier": Tier.included})
    return m


def first_membership(repo: Repository, settings: Settings, user_id: str,
                     now: datetime) -> Membership:
    """A new membership: Included for an admin, else a trial of `trial_days`."""
    from app import roles

    if roles.is_admin(user_id, repo):
        return Membership(user_id=user_id, tier=Tier.included, updated_at=now)
    return Membership(
        user_id=user_id, tier=Tier.trial,
        trial_ends_at=now + timedelta(days=config(repo, settings).trial_days),
        updated_at=now,
    )


def cover_first_programme(repo: Repository, user_id: str, plans: list[Plan],
                          now: datetime | None = None) -> None:
    """Move the end of a running trial past the last workout of the first of `plans` (oldest
    first). Only ever later: nobody's trial gets shorter than the one they joined with. Run
    daily, so it follows workouts that move. Someone with prepaid months keeps the date
    those months were set to start on (app.billing.gifts)."""
    now = now or clock.now()
    m = repo.get_membership(user_id)
    if (m is None or m.trial_ends_at is None or effective_tier(m, now) is not Tier.trial
            or repo.list_passes(user_id)):
        return
    days = [s.date for s in plans[0].all_sessions() if not s.ad_hoc] if plans else []
    let_in = [_aware(a.activated_at or a.created_at) for a in repo.accounts_for_user(user_id)]
    if not days or not let_in:
        return
    ends = _aware(m.trial_ends_at)
    over = datetime.combine(max(days) + timedelta(days=TRIAL_AFTER_PROGRAMME_DAYS),
                            ends.timetz())
    new = min(over, min(let_in) + timedelta(days=TRIAL_MAX_DAYS))
    if new > ends:
        repo.save_membership(m.model_copy(update={"trial_ends_at": new, "updated_at": now}))


def is_included(repo: Repository, user_id: str, settings: Settings | None = None) -> bool:
    """Is `user_id` on Included (outside the allowance, the ceiling, the away pause and
    the per-person rate limits)? Reads only what is stored: nobody starts a membership
    here. Neither is a first week written before signing in: those have a daily cap of their
    own (`guest_weeks_per_day`)."""
    from app.coach.consent import GUEST

    if user_id == GUEST:
        return True
    m = repo.get_membership(user_id)
    return m is not None and m.tier in (Tier.included, Tier.owner)


def effective_tier(m: Membership, now: datetime) -> Tier:
    """A trial past its end date counts as Free."""
    if m.tier is Tier.trial and m.trial_ends_at is not None and _aware(m.trial_ends_at) <= now:
        return Tier.free
    return m.tier


def monthly_allowance_usd(tier: Tier, cfg: AllowanceConfig) -> float | None:
    """USD a month for `tier`; None = not capped by the allowance (Included)."""
    return {
        Tier.included: None,
        Tier.owner: None,
        Tier.trial: cfg.trial_usd,
        Tier.coach: cfg.coach_usd,
        Tier.free: 0.0,
    }[tier]


def _on_trial(repo: Repository, user_id: str, now: datetime) -> bool:
    """Does `user_id`'s spend count toward the trials' share of the ceiling? A user with
    no membership yet is one about to start a trial."""
    from app import billing

    m = repo.get_membership(user_id)
    return m is None or (effective_tier(m, now) is Tier.trial
                         and not billing.pays(repo, user_id, now))


def paid_tier(repo: Repository, user_id: str, m: Membership, now: datetime) -> Tier:
    """`effective_tier`, lifted to Coach while the person pays for it (app.billing): a
    subscription that is on, or a one-month pass that runs."""
    from app import billing

    tier = effective_tier(m, now)
    if tier in (Tier.trial, Tier.free) and billing.pays(repo, user_id, now):
        return Tier.coach
    return tier


class _CeilingCache:
    """The month's spend of all users not on Included (and of those on a trial), summed at
    most once a minute."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._key: tuple[int, str] | None = None
        self._at = 0.0
        self._total = 0.0
        self._trials = 0.0

    def totals(self, repo: Repository, month: str) -> tuple[float, float]:
        """(all members, members on a trial) for `month`, in USD."""
        key = (id(repo), month)
        with self._lock:
            if self._key == key and time.monotonic() - self._at < _CEILING_TTL:
                return self._total, self._trials
        now = clock.now()
        spend = {uid: v for uid, v in repo.month_spend_by_user(month).items()
                 if not is_included(repo, uid)}
        total = round(sum(spend.values()), 6)
        trials = round(sum(v for uid, v in spend.items() if _on_trial(repo, uid, now)), 6)
        with self._lock:
            self._key, self._at = key, time.monotonic()
            self._total, self._trials = total, trials
        return total, trials

    def total(self, repo: Repository, month: str) -> float:
        return self.totals(repo, month)[0]

    def add(self, repo: Repository, month: str, cost: float, trial: bool = False) -> None:
        """Count a call just made, so the cached total doesn't lag behind by a minute."""
        with self._lock:
            if self._key == (id(repo), month):
                self._total += cost
                if trial:
                    self._trials += cost

    def clear(self) -> None:
        with self._lock:
            self._key = None


CEILING = _CeilingCache()


class _Reservations:
    """Upper-bound costs of the model calls in flight, per user and per pool. Process
    local: the API runs as one process, and a hold lives only as long as one call."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_user: dict[str, float] = {}
        self._members = 0.0
        self._trials = 0.0

    def of(self, user_id: str) -> float:
        with self._lock:
            return self._by_user.get(user_id, 0.0)

    def pools(self) -> tuple[float, float]:
        with self._lock:
            return self._members, self._trials

    def hold(self, user_id: str, usd: float, member: bool, trial: bool) -> Callable[[], None]:
        with self._lock:
            self._by_user[user_id] = self._by_user.get(user_id, 0.0) + usd
            if member:
                self._members += usd
            if trial:
                self._trials += usd
        released = False

        def release() -> None:
            nonlocal released
            with self._lock:
                if released:
                    return
                released = True
                left = self._by_user.get(user_id, 0.0) - usd
                if left > 1e-12:
                    self._by_user[user_id] = left
                else:
                    self._by_user.pop(user_id, None)
                if member:
                    self._members = max(0.0, self._members - usd)
                if trial:
                    self._trials = max(0.0, self._trials - usd)

        return release

    def clear(self) -> None:
        with self._lock:
            self._by_user.clear()
            self._members = self._trials = 0.0


RESERVED = _Reservations()
# One check-and-hold at a time, so two calls can't both pass on the same balance.
_GUARD_LOCK = threading.Lock()


def record_spend(repo: Repository, event: UsageEvent) -> None:
    """Count a metered call in the cached pool totals (the container calls this after
    storing the usage row)."""
    if is_included(repo, event.user_id):
        return
    when = event.created_at or clock.now()
    CEILING.add(repo, month_key(when), event.cost_usd,
                trial=_on_trial(repo, event.user_id, when))


def _spent(repo: Repository, user_id: str, month: str) -> float:
    total = 0.0
    for e in repo.list_usage(user_id):
        if e.created_at is not None and month_key(e.created_at) == month:
            total += e.cost_usd
    return round(total, 6)


@dataclass
class AllowanceStatus:
    tier: Tier  # effective tier (an expired trial reads as free)
    month: str
    allowance_usd: float | None  # None = not capped (Included)
    spent_usd: float
    ceiling_reached: bool
    trial_ends_on: date | None
    resets_on: date
    background_share: float
    # The upper-bound cost of this user's model calls still in flight (counted as spent).
    reserved_usd: float = 0.0
    # What this user's pools have spent (in flight included) and their caps (0 = none):
    # all members together, and members on a trial together.
    members_spent_usd: float = 0.0
    members_cap_usd: float = 0.0
    trials_spent_usd: float = 0.0
    trials_cap_usd: float = 0.0

    @property
    def used_usd(self) -> float:
        return self.spent_usd + self.reserved_usd

    @property
    def fraction(self) -> float:
        """Share of the month's allowance used, 0..1 (0 when not capped)."""
        if self.allowance_usd is None:
            return 0.0
        if self.allowance_usd <= 0:
            return 1.0
        return min(1.0, self.used_usd / self.allowance_usd)

    @property
    def reached(self) -> bool:
        if self.allowance_usd is None:
            return False
        return self.ceiling_reached or self.used_usd >= self.allowance_usd

    @property
    def state(self) -> str:
        """"ok" | "low" (background paused, chat still on) | "reached" | "not_included" (Free)."""
        if self.allowance_usd is None:
            return "ok"
        if self.tier is Tier.free:
            return "not_included"
        if self.reached:
            return "reached"
        return "low" if self.fraction >= self.background_share else "ok"

    def allows(self, feature: Feature | None, cost_usd: float = 0.0) -> bool:
        """May a call for `feature` that costs at most `cost_usd` run? None means
        background work. The call must fit in what is left of the allowance and of each
        pool, so a call that would push past one is refused before it starts."""
        if self.allowance_usd is None or feature in ALWAYS_ALLOWED:
            return True
        if self.reached:
            return False
        background = feature is None or feature in BACKGROUND_FEATURES
        if background and self.fraction >= self.background_share:
            return False
        if cost_usd <= 0:
            return True
        if self.used_usd + cost_usd > self.allowance_usd:
            return False
        for spent, cap in ((self.members_spent_usd, self.members_cap_usd),
                           (self.trials_spent_usd, self.trials_cap_usd)):
            if cap > 0 and spent + cost_usd > cap:
                return False
        return True

    def message(self) -> str:
        """What the athlete reads when the coach is paused or nearly so. No dollars."""
        resets = _day(self.resets_on)
        if self.state == "not_included":
            return i18n._("Your coach is part of a membership. Your plan and workout "
                          "logging keep working.")
        if self.state == "reached":
            return i18n._(_USED_UP, resets=resets)
        if self.state == "low":
            return i18n._("You've used most of this month's coaching. It renews on {resets}.",
                          resets=resets)
        return ""


def status(repo: Repository, user_id: str, settings: Settings,
           now: datetime | None = None) -> AllowanceStatus:
    now = now or clock.now()
    month = month_key(now)
    m = membership_for(repo, user_id, settings, now)
    tier = paid_tier(repo, user_id, m, now)
    cfg = config(repo, settings)
    cap = monthly_allowance_usd(tier, cfg)
    trial_ends_on = (_aware(m.trial_ends_at).date()
                     if tier is Tier.trial and m.trial_ends_at else None)
    if cap is None:  # Included: outside the allowance and the pools
        return AllowanceStatus(
            tier=tier, month=month, allowance_usd=None, spent_usd=0.0,
            ceiling_reached=False, trial_ends_on=trial_ends_on,
            resets_on=next_month_start(now), background_share=cfg.background_share,
        )
    ceiling = max(0.0, cfg.members_ceiling_usd)
    share = settings.trial_ceiling_share
    trials_cap = ceiling * share if ceiling > 0 and 0 < share < 1 else 0.0
    on_trial = tier is Tier.trial
    members_spent, trials_spent = CEILING.totals(repo, month)
    held_members, held_trials = RESERVED.pools()
    members_spent += held_members
    trials_spent += held_trials
    ceiling_reached = (ceiling > 0 and members_spent >= ceiling) or (
        on_trial and trials_cap > 0 and trials_spent >= trials_cap)
    return AllowanceStatus(
        tier=tier, month=month, allowance_usd=cap,
        spent_usd=_spent(repo, user_id, month),
        ceiling_reached=ceiling_reached,
        trial_ends_on=trial_ends_on,
        resets_on=next_month_start(now),
        background_share=cfg.background_share,
        reserved_usd=RESERVED.of(user_id),
        members_spent_usd=members_spent, members_cap_usd=ceiling,
        trials_spent_usd=trials_spent if on_trial else 0.0,
        trials_cap_usd=trials_cap if on_trial else 0.0,
    )


def allows(repo: Repository, user_id: str, settings: Settings, feature: Feature | None = None,
           now: datetime | None = None) -> bool:
    """May `user_id` spend on `feature` now (None = background work)? Also False with no
    model key, so background jobs need one check."""
    if settings.llm_offline:
        return False
    return status(repo, user_id, settings, now).allows(feature)


def guard(repo: Repository, settings: Settings, user_id: str, feature: Feature) -> None:
    """Raise `AllowanceReachedError` when `user_id` may not spend on `feature` now."""
    reserve(repo, settings, user_id, feature, 0.0)()


def reserve(repo: Repository, settings: Settings, user_id: str, feature: Feature,
            cost_usd: float) -> Callable[[], None]:
    """Hold `cost_usd` (the most the coming call can cost) against `user_id`'s allowance
    and pools, or raise `AllowanceReachedError` when it doesn't fit. Returns the release,
    to call once the call is metered or failed (calling it twice is harmless)."""
    from app.coach.consent import GUEST

    if user_id == GUEST:
        return _nothing
    with _GUARD_LOCK:
        st = status(repo, user_id, settings)
        if not st.allows(feature, cost_usd):
            raise AllowanceReachedError(_refusal(st))
        if st.allowance_usd is None or cost_usd <= 0:
            return _nothing
        return RESERVED.hold(user_id, cost_usd, member=True, trial=st.tier is Tier.trial)


def _refusal(st: AllowanceStatus) -> str:
    """What the athlete reads when a call is refused. A call that doesn't fit in what is
    left counts as used up, even if a sliver remains."""
    if st.message() and st.state != "low":
        return st.message()
    resets = _day(st.resets_on)
    return i18n._(_USED_UP, resets=resets)


def _nothing() -> None:
    return None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


_USED_UP = i18n.N_("You've used this month's coaching. Your coach is back on {resets}. Your "
                   "plan, workout logging and sync keep working.")
_MONTHS = (i18n.N_("January"), i18n.N_("February"), i18n.N_("March"), i18n.N_("April"),
           i18n.N_("May"), i18n.N_("June"), i18n.N_("July"), i18n.N_("August"),
           i18n.N_("September"), i18n.N_("October"), i18n.N_("November"), i18n.N_("December"))


def _day(d: date) -> str:
    """'3 December', in the reader's language: the day as each language writes it ("1er"
    in French, "1°" in Italian, "1." in German)."""
    lang = i18n.current()
    day = str(d.day)
    if lang == "de":
        day += "."
    elif d.day == 1 and lang in ("fr", "it"):
        day += "er" if lang == "fr" else "°"
    return f"{day} {i18n._(_MONTHS[d.month - 1])}"


def day_month(d: date) -> str:
    """'3 December', in the reader's language (for other modules' sentences)."""
    return _day(d)
