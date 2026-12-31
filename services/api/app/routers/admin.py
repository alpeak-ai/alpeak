"""The admin API (DESIGN.md, cost control): the allowance numbers, and each member's
tier, role and spend. Admins only (`require_admin`, app.roles).

* GET/PUT /admin/allowance — the numbers everyone's coaching allowance uses (not Included); PUT
  stores them in the database, so they change without a redeploy.
* GET /admin/members — everyone who signed in: tier, this month's spend, last seen.
* PUT /admin/members/{user_id} — set someone's tier: Coach by hand, or Included (the full
  coach at no charge, outside the allowance).
* PUT /admin/members/{user_id}/role — make someone an admin, or a member again (never
  the last admin, nor yourself).
* PUT /admin/members/{user_id}/access — block someone (every request of theirs is refused
  at once, whatever their sign-in) or let them back in.
* DELETE /admin/members/{user_id} — delete someone's account and all their data, the same
  as they would in Settings (never yourself, nor the last admin).
* POST /admin/members/{user_id}/let-in — let a waiting person in: their trial starts now
  (app.coach.access).
* GET/PUT /admin/join — who becomes a member on first sign-in: "invite_only" (everyone
  waits for an admin) or "anyone" (up to `daily_new_members` a day and `max_members` in
  total). GET also says how many are in, let in today and waiting, and whether email is
  set up (so Admin can say when nobody gets told).
* GET/PUT /admin/welcome-note — a short personal note (English, French, German, Italian, the name it is
  signed with) at the end of the joining emails (app.coach.join_mail). Empty = none.
* GET /admin/feedback — what people answered to "How do you like Alpeak?" (app.coach.feedback),
  newest first, with who said it.
* GET /admin/use — how the app is used, as totals only (app.coach.app_use).
* GET /admin/versions — what runs where: the server's release and the newest one, the
  newest phone build and the stores' versions, and the apps people run (app.versions).
* GET/POST /admin/test-accounts, DELETE /admin/test-accounts/{email} — throwaway test
  accounts (store reviewers, testers): an address that signs in with a fixed code, no
  email, on the free trial (app.coach.throwaway). DELETE also deletes the account if it signed in.
* POST /admin/test-member — previews (never production): a throwaway new member the
  preview opens as; DELETE /admin/test-member/{user_id} erases it ("Wipe all data",
  app.coach.test_member).
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import clock, features, i18n, mail, news, problems, roles, versions
from app.auth import require_admin
from app.coach import access, allowance, app_use, came_from, red_flags, test_member, use_clock
from app.config import get_settings
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free
from app.models import (
    Access,
    AdminAction,
    AllowanceConfig,
    JoinConfig,
    JoinMode,
    MailKind,
    Problem,
    Role,
    Tier,
    utcnow,
)

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.admin)])


class AllowanceConfigIn(BaseModel):
    trial_usd: float
    coach_usd: float
    members_ceiling_usd: float
    background_share: float
    trial_days: int


class AllowanceConfigOut(AllowanceConfigIn):
    stored: bool  # False = still the env defaults
    month: str
    members_spent_usd: float  # everyone not on Included, this month


def record(c, actor: str, action: str, target: str = "", detail: str = "") -> None:
    """Keep a line on a change an admin made. `target` is a user id or
    a count; never an email address."""
    c.repo.add_admin_action(AdminAction(actor=actor, action=action, target=target,
                                        detail=detail[:120]))


class AdminActionOut(BaseModel):
    at: datetime
    action: str
    target: str
    detail: str


@router.get("/admin/audit", response_model=list[AdminActionOut])
def audit(_: str = Depends(require_admin)) -> list[AdminActionOut]:
    """The latest changes made in Admin, newest first."""
    return [AdminActionOut(at=a.at, action=a.action, target=a.target, detail=a.detail)
            for a in get_container().repo.list_admin_actions()]


@router.get("/admin/allowance", response_model=AllowanceConfigOut)
def get_allowance(_: str = Depends(require_admin)) -> AllowanceConfigOut:
    c = get_container()
    return _config_out(c)


@router.put("/admin/allowance", response_model=AllowanceConfigOut)
def put_allowance(body: AllowanceConfigIn,
                  admin: str = Depends(require_admin)) -> AllowanceConfigOut:
    c = get_container()
    try:
        cfg = AllowanceConfig(**body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    c.repo.save_allowance_config(cfg)
    record(c, admin, "allowance_changed")
    return _config_out(c)


def _config_out(c) -> AllowanceConfigOut:
    cfg = allowance.config(c.repo, c.settings)
    month = allowance.month_key(clock.now())
    spend = c.repo.month_spend_by_user(month)
    return AllowanceConfigOut(
        **cfg.model_dump(include=set(AllowanceConfigIn.model_fields)),
        stored=c.repo.get_allowance_config() is not None, month=month,
        members_spent_usd=round(sum(v for u, v in spend.items()
                                  if not allowance.is_included(c.repo, u)), 6),
    )


class SentMailOut(BaseModel):
    kind: MailKind
    at: datetime
    sent: bool = True  # False: the mail server refused it


class MemberOut(BaseModel):
    user_id: str
    email: str | None = None
    display_name: str | None = None
    tier: str  # stored tier
    effective_tier: str  # an expired trial reads "free"
    trial_ends_on: str | None
    month_spent_usd: float
    allowance_usd: float | None
    created_at: datetime
    last_seen_at: datetime
    # Last time they used the app themselves (app.coach.use_clock); syncs don't count.
    last_used_at: datetime | None = None
    blocked: bool = False
    # Health red flags on the member (app/coach/red_flags.py): "minor" stops coaching,
    # "medical" / "pregnancy" pause the plan.
    safety_flags: list[str] = []
    access: Access = Access.active  # waiting = signed in, not let in yet
    role: Role = Role.member
    is_you: bool = False  # the admin looking (Delete account is in their own Settings)
    # Every email the app sent them, newest first (app.mail): kind and when, no words.
    emails: list[SentMailOut] = []
    # What went wrong for them, newest first (app.problems).
    problems: list[Problem] = []


@router.get("/admin/members", response_model=list[MemberOut])
def members(admin: str = Depends(require_admin)) -> list[MemberOut]:
    return _members(get_container(), admin)


def _members(c, me: str | None = None) -> list[MemberOut]:
    now = clock.now()
    spend = c.repo.month_spend_by_user(allowance.month_key(now))
    seen: dict[str, MemberOut] = {}
    for acct in c.repo.list_accounts():
        if (acct.user_id in seen or acct.deleted_at
                or test_member.is_test_account(acct)):
            continue
        m = allowance.membership_for(c.repo, acct.user_id, c.settings, now)
        user = c.repo.get_user_model(acct.user_id)
        st = allowance.status(c.repo, acct.user_id, c.settings, now)
        latest = access.latest_sign_in(c.repo, acct.user_id) or acct
        seen[acct.user_id] = MemberOut(
            user_id=acct.user_id, email=latest.email, display_name=latest.display_name,
            tier=m.tier.value, effective_tier=st.tier.value,
            trial_ends_on=m.trial_ends_at.date().isoformat() if m.trial_ends_at else None,
            month_spent_usd=spend.get(acct.user_id, 0.0), allowance_usd=st.allowance_usd,
            created_at=acct.created_at, last_seen_at=latest.last_seen_at,
            last_used_at=use_clock.last_used(c.repo, acct.user_id),
            blocked=acct.blocked_at is not None,
            safety_flags=sorted(k for k in user.safety_flags if k in red_flags.HOLDS),
            access=Access.active if access.is_active(c.repo, acct.user_id) else Access.waiting,
            role=roles.role_of(acct.user_id, c.repo),
            is_you=acct.user_id == me,
            emails=[SentMailOut(kind=e.kind, at=e.at, sent=e.sent) for e in
                    mail.history(user, c.repo.get_sent_mails(acct.user_id))],
            problems=list(reversed(problems.recent(c.repo.get_problems(acct.user_id)))),
        )
    return list(seen.values())


class MemberTierIn(BaseModel):
    tier: Tier
    trial_days: int | None = None  # with tier=trial: restart a trial of this many days


@router.put("/admin/members/{user_id}", response_model=MemberOut)
def set_member_tier(user_id: str, body: MemberTierIn,
                    admin: str = Depends(require_admin)) -> MemberOut:
    c = get_container()
    if body.tier is Tier.owner:
        raise HTTPException(status_code=422, detail="no such plan")
    if not any(a.user_id == user_id for a in c.repo.list_accounts()):
        raise HTTPException(status_code=404, detail="no such member")
    m = allowance.membership_for(c.repo, user_id, c.settings)
    m.tier = body.tier
    if body.tier is Tier.trial:
        days = body.trial_days if body.trial_days is not None else allowance.config(
            c.repo, c.settings).trial_days
        m.trial_ends_at = utcnow() + timedelta(days=days)
    m.updated_at = utcnow()
    c.repo.save_membership(m)
    allowance.CEILING.clear()  # Included moves their spend out of (or into) the pools
    record(c, admin, "tier_changed", user_id, body.tier.value)
    return next(x for x in _members(c, admin) if x.user_id == user_id)


class MemberRoleIn(BaseModel):
    role: Role


@router.put("/admin/members/{user_id}/role", response_model=MemberOut)
def set_member_role(user_id: str, body: MemberRoleIn,
                    admin: str = Depends(require_admin)) -> MemberOut:
    c = get_container()
    if not any(a.user_id == user_id and a.deleted_at is None and not test_member.is_test_account(a)
               for a in c.repo.list_accounts()):
        raise HTTPException(status_code=404, detail="no such member")
    try:
        roles.set_role(c.repo, user_id, body.role, by=admin)
    except roles.RoleChangeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    record(c, admin, "role_changed", user_id, body.role.value)
    return next(x for x in _members(c, admin) if x.user_id == user_id)


class MemberAccessIn(BaseModel):
    blocked: bool


@router.put("/admin/members/{user_id}/access", response_model=MemberOut)
def set_member_access(user_id: str, body: MemberAccessIn,
                      admin: str = Depends(require_admin)) -> MemberOut:
    c = get_container()
    if user_id == admin and body.blocked:
        raise HTTPException(status_code=400, detail="you can't pause your own account")
    accounts = [a for a in c.repo.list_accounts() if a.user_id == user_id]
    if not any(a.deleted_at is None for a in accounts):
        raise HTTPException(status_code=404, detail="no such member")
    for a in accounts:  # every sign-in of this person
        a.blocked_at = (a.blocked_at or utcnow()) if body.blocked else None
        c.repo.save_account(a)
    record(c, admin, "paused" if body.blocked else "unpaused", user_id)
    return next(x for x in _members(c, admin) if x.user_id == user_id)


@router.delete("/admin/members/{user_id}")
def delete_member(user_id: str, admin: str = Depends(require_admin)) -> dict[str, str | bool]:
    """Delete a member's account, the same as they would in Settings: every piece of
    their data, their membership cancelled and their sign-in at the provider (see
    app.coach.my_data). Not yourself (Settings does that), not the last admin."""
    from app.coach import my_data

    c = get_container()
    if user_id == admin:
        raise HTTPException(status_code=400, detail="delete your own account in Settings")
    if not any(a.user_id == user_id and a.deleted_at is None and not test_member.is_test_account(a)
               for a in c.repo.list_accounts()):
        raise HTTPException(status_code=404, detail="no such member")
    try:
        sign_in_deleted = my_data.delete_account(c, user_id)
    except my_data.LastAdminDeletionError as exc:
        raise HTTPException(status_code=400, detail={"reason": "last_admin", "message": str(exc)}) from exc
    except my_data.MembershipNotCancelledError as exc:
        raise HTTPException(status_code=502, detail={
            "reason": "payments_unavailable", "message": str(exc)}) from exc
    allowance.CEILING.clear()  # their spend leaves the members' pool
    record(c, admin, "member_deleted", user_id)
    return {"status": "deleted", "sign_in_deleted": sign_in_deleted}


@router.post("/admin/members/{user_id}/let-in", response_model=MemberOut)
def let_in(user_id: str, admin: str = Depends(require_admin)) -> MemberOut:
    c = get_container()
    if not access.activate(c.repo, c.settings, user_id):
        raise HTTPException(status_code=404, detail="no such member")
    record(c, admin, "let_in", user_id)
    return next(x for x in _members(c, admin) if x.user_id == user_id)


class JoinConfigIn(BaseModel):
    mode: JoinMode
    daily_new_members: int
    # Left out (an older web app): the stored number stays.
    max_members: int | None = None
    # Left out: the stored setting stays.
    gifts: bool | None = None


class JoinConfigOut(BaseModel):
    mode: JoinMode
    daily_new_members: int
    max_members: int  # 0 = no limit
    waiting: int  # people signed in and not let in yet
    members: int = 0  # let in so far
    let_in_today: int = 0
    mail: bool = False  # "you're in" and invitation emails go out
    gifts: bool = False  # gifts on sale (app/billing/gifts.py)


def _join_out(c) -> JoinConfigOut:
    from app import mail

    cfg = access.join_config(c.repo)
    return JoinConfigOut(mode=cfg.mode, daily_new_members=cfg.daily_new_members,
                         max_members=cfg.max_members,
                         waiting=len(access.waiting_users(c.repo)),
                         members=access.member_count(c.repo),
                         let_in_today=access.let_in_today(c.repo, clock.now()),
                         mail=mail.enabled(c.settings), gifts=cfg.gifts)


@router.get("/admin/join", response_model=JoinConfigOut)
def get_join(_: str = Depends(require_admin)) -> JoinConfigOut:
    return _join_out(get_container())


@router.put("/admin/join", response_model=JoinConfigOut)
def put_join(body: JoinConfigIn, admin: str = Depends(require_admin)) -> JoinConfigOut:
    c = get_container()
    data = body.model_dump()
    if data["max_members"] is None:
        data["max_members"] = access.join_config(c.repo).max_members
    if data["gifts"] is None:
        data["gifts"] = access.join_config(c.repo).gifts
    stored = access.join_config(c.repo)
    data["welcome_note"] = stored.welcome_note  # set apart (/admin/welcome-note)
    data["welcome_note_by"] = stored.welcome_note_by
    try:
        cfg = JoinConfig(**data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    c.repo.save_join_config(cfg)
    record(c, admin, "join_changed", detail=cfg.mode.value)
    return _join_out(c)


NOTE_LANGS = ("en", "fr", "de", "it")


class WelcomeNote(BaseModel):
    """The personal note at the end of the joining emails: its words per language and
    the name it is signed with. All empty = no note."""

    en: str = Field(default="", max_length=1000)
    fr: str = Field(default="", max_length=1000)
    de: str = Field(default="", max_length=1000)
    it: str = Field(default="", max_length=1000)
    by: str = Field(default="", max_length=80)


@router.get("/admin/welcome-note", response_model=WelcomeNote)
def get_welcome_note(_: str = Depends(require_admin)) -> WelcomeNote:
    cfg = access.join_config(get_container().repo)
    return WelcomeNote(en=cfg.welcome_note.get("en", ""), fr=cfg.welcome_note.get("fr", ""),
                       de=cfg.welcome_note.get("de", ""), it=cfg.welcome_note.get("it", ""),
                       by=cfg.welcome_note_by)


@router.put("/admin/welcome-note", response_model=WelcomeNote)
def put_welcome_note(body: WelcomeNote, admin: str = Depends(require_admin)) -> WelcomeNote:
    c = get_container()
    cfg = access.join_config(c.repo)
    words = {"en": body.en.strip(), "fr": body.fr.strip(), "de": body.de.strip(),
             "it": body.it.strip()}
    cfg.welcome_note = {k: v for k, v in words.items() if v}
    cfg.welcome_note_by = body.by.strip()
    c.repo.save_join_config(cfg)
    record(c, admin, "welcome_note_changed")
    return get_welcome_note(admin)


@router.delete("/admin/members/{user_id}/safety-hold", response_model=MemberOut)
def clear_safety_hold(user_id: str, admin: str = Depends(require_admin)) -> MemberOut:
    """Lift a member's health holds after an admin has checked (a minor flag that was a
    mistake, or a pause the member can't lift in words)."""
    c = get_container()
    if not any(a.user_id == user_id and a.deleted_at is None for a in c.repo.list_accounts()):
        raise HTTPException(status_code=404, detail="no such member")
    user = c.repo.get_user_model(user_id)
    user.safety_flags = {}
    c.repo.save_user_model(user)
    for acct in c.repo.accounts_for_user(user_id):
        if acct.adults_only_since:
            acct.adults_only_since = None
            c.repo.save_account(acct)
    record(c, admin, "health_hold_lifted", user_id)
    return next(x for x in _members(c, admin) if x.user_id == user_id)


class TestMemberOut(BaseModel):
    user_id: str
    ends_at: datetime


@router.post("/admin/test-member", response_model=TestMemberOut)
def start_test_member(admin: str = Depends(require_admin)) -> TestMemberOut:
    """A new, empty member to try the app as: send its id as X-Test-Member."""
    c = get_container()
    test_member.check_allowed(c.settings)
    account = test_member.start(c)
    record(c, admin, "test_member_started", account.user_id)
    return TestMemberOut(user_id=account.user_id, ends_at=test_member.ends_at(account))


@router.delete("/admin/test-member/{user_id}", status_code=204)
def end_test_member(user_id: str, admin: str = Depends(require_admin)) -> None:
    """Erase the test member and everything it made (only a test member: 404 else)."""
    c = get_container()
    test_member.check_allowed(c.settings)
    if not test_member.end(c, user_id):
        raise HTTPException(status_code=404, detail="No such test member")
    record(c, admin, "test_member_ended", user_id)


class FeedbackOut(BaseModel):
    id: str
    feature: str | None  # about one new feature (app.news.topic); None = Alpeak
    feature_title: str | None
    created_at: datetime
    rating: int | None
    text: str
    where: str
    locale: str | None
    email: str | None
    display_name: str | None


@router.get("/admin/feedback", response_model=list[FeedbackOut])
def all_feedback(_: str = Depends(require_admin)) -> list[FeedbackOut]:
    c = get_container()
    who = {a.user_id: a for a in c.repo.list_accounts() if a.deleted_at is None}
    topics = news.topics()
    out = []
    for f in c.repo.list_feedback()[:500]:
        a = who.get(f.user_id)
        about = topics.get(f.feature) if f.feature else None
        out.append(FeedbackOut(
            feature=f.feature, feature_title=i18n._(about.title) if about else f.feature,
            id=f.id, created_at=f.created_at, rating=f.rating, text=f.text, where=f.where.value,
            locale=f.locale, email=a.email if a else None,
            display_name=a.display_name if a else None,
        ))
    return out


class ShareOut(BaseModel):
    did: int
    of: int


class UseTotalOut(BaseModel):
    name: str
    last_7_days: int
    last_30_days: int


class CameFromOut(BaseModel):
    ref: str | None
    platform: str
    joined: int
    with_plan: int
    paying: int
    # Visits before joining (came_from.STEPS).
    opened: int = 0
    answered: int = 0
    saw_week: int = 0


class JoinedWeekOut(BaseModel):
    week: date  # its Monday
    joined: int
    # With a workout in weeks 1, 2, 4, 8 and 12 after joining; None: not over yet.
    trained: list[int | None]
    lately: int  # with a workout in the last 7 days


class UseOut(BaseModel):
    members: int
    joined_7d: int
    joined_30d: int
    with_plan: int
    active_7d: int
    active_30d: int
    workouts_7d: int
    workouts_30d: int
    first_week_workout: ShareOut
    training_after_4_weeks: ShareOut
    second_programme: ShareOut
    back_after_break: ShareOut
    by_joining_week: list[JoinedWeekOut]
    totals: list[UseTotalOut]
    came_from: list[CameFromOut] = []


@router.get("/admin/use", response_model=UseOut)
def use(_: str = Depends(require_admin)) -> UseOut:
    repo = get_container().repo
    n = app_use.numbers(repo)
    return UseOut(
        members=n.members, joined_7d=n.joined_7d, joined_30d=n.joined_30d,
        with_plan=n.with_plan, active_7d=n.active_7d, active_30d=n.active_30d,
        workouts_7d=n.workouts_7d, workouts_30d=n.workouts_30d,
        first_week_workout=ShareOut(did=n.first_week_workout.did, of=n.first_week_workout.of),
        training_after_4_weeks=ShareOut(did=n.training_after_4_weeks.did,
                                        of=n.training_after_4_weeks.of),
        second_programme=ShareOut(did=n.second_programme.did, of=n.second_programme.of),
        back_after_break=ShareOut(did=n.back_after_break.did, of=n.back_after_break.of),
        by_joining_week=[JoinedWeekOut(week=w.week, joined=w.joined, trained=w.trained,
                                       lately=w.lately)
                         for w in n.by_joining_week],
        totals=[UseTotalOut(name=name, last_7_days=w, last_30_days=m)
                for name, w, m in app_use.totals(repo)],
        came_from=[CameFromOut(**asdict(t)) for t in came_from.totals(repo)],
    )


class TestAccountIn(BaseModel):
    label: str = Field(default="", max_length=40)


class TestAccountOut(BaseModel):
    email: str
    code: str  # "" when the server's sign-in key changed and it can't be read any more
    label: str = ""
    created_at: datetime
    signed_in: bool = False


def _test_account_out(c, a, code: str) -> TestAccountOut:
    signed_in = any((x.email or "").lower() == a.email and x.deleted_at is None for x in c.repo.list_accounts())
    return TestAccountOut(email=a.email, code=code, label=a.label, created_at=a.created_at,
                          signed_in=signed_in)


@router.get("/admin/test-accounts", response_model=list[TestAccountOut])
def test_accounts(_: str = Depends(require_admin)) -> list[TestAccountOut]:
    from app.coach import throwaway
    from app.config import get_settings

    c = get_container()
    return [_test_account_out(c, a, code) for a, code in throwaway.listed(c.repo, get_settings())]


@router.post("/admin/test-accounts", response_model=TestAccountOut)
def make_test_account(body: TestAccountIn, admin: str = Depends(require_admin)) -> TestAccountOut:
    from app.coach import throwaway
    from app.config import get_settings

    c = get_container()
    try:
        a, code = throwaway.make(c.repo, get_settings(), body.label)
    except ValueError:
        raise HTTPException(status_code=409, detail="too many test accounts") from None
    record(c, admin, "test_account_made")
    return _test_account_out(c, a, code)


@router.delete("/admin/test-accounts/{email}")
def delete_test_account(email: str, admin: str = Depends(require_admin)) -> dict[str, str]:
    """Stop the address signing in, and delete its account and data if it signed in."""
    from app.coach import my_data, throwaway

    c = get_container()
    email = email.strip().lower()
    if not throwaway.is_throwaway(c.repo, email):
        raise HTTPException(status_code=404, detail="no such test account")
    for user_id in {a.user_id for a in c.repo.list_accounts()
                    if (a.email or "").lower() == email and a.deleted_at is None}:
        if user_id != admin:
            my_data.delete_account(c, user_id)
    throwaway.remove(c.repo, email)
    allowance.CEILING.clear()
    record(c, admin, "test_account_deleted")
    return {"status": "deleted"}


class AppGroupOut(BaseModel):
    platform: str  # web / ios / android
    app_version: str | None  # the store app's own version (phone app only)
    bundle_version: str  # the screens it runs
    people: int
    last_seen: datetime
    state: str  # current / updating / store / blocked / unknown (app.versions.app_state)


class ComingOut(BaseModel):
    version: str
    state: str  # draft / waiting / review / queued / approved / publishing / rejected (app.stores)
    since: datetime | None  # when it was sent, where the store says


class TestTrackOut(BaseModel):
    track: str  # testflight / internal / closed / open
    version: str


class StoreOut(BaseModel):
    live: str | None  # the version people can get
    next: ComingOut | None  # the one on its way there
    tests: list[TestTrackOut]  # the newest build on each test track
    sees_review: bool  # False: no key, so `next` isn't known


class WhereOut(BaseModel):
    platform: str  # web / ios / android
    since: str | None  # the first version with it; None = not there, or not in a release yet
    build: str | None  # the store app it needs there; None = any
    state: str  # none / next / live, or where that store app stands (features.where)
    holds: bool  # releasing a feature now would leave people there without it


class ReleaseOut(BaseModel):
    version: str
    at: datetime
    changes: list[str]  # the merged pull requests' titles
    where: list[WhereOut]


class VersionsOut(BaseModel):
    server: str  # the release this server runs
    latest_release: str | None  # the newest release on GitHub (None: not read)
    latest_release_at: datetime | None
    releases: list[ReleaseOut]  # the newest ones, newest first
    phone_build: str | None  # the newest app-v tag: sent to TestFlight + Play internal testing
    ios: StoreOut | None  # None: the store wasn't read
    android: StoreOut | None
    unread: dict[str, str]  # ios / android: the store's own reason when it wasn't read
    live_update: str | None  # the screens the phone apps are offered as a live update
    oldest_app: str | None  # older store apps must update from the store
    looked_up: bool  # False: this server doesn't read GitHub / the stores (tests, previews)
    apps: list[AppGroupOut]
    active_days: int


@router.get("/admin/versions", response_model=VersionsOut)
def versions_overview(_: str = Depends(require_admin)) -> VersionsOut:
    from app.version import app_version

    s = get_settings()
    server = app_version()
    facts = versions.outside_facts(s)
    releases = facts.get("releases") or []
    release = releases[0] if releases else {}
    manifest = facts.get("live_update")
    return VersionsOut(
        server=server,
        latest_release=release.get("version"),
        latest_release_at=release.get("at"),
        releases=[ReleaseOut(**r, where=[WhereOut(**w) for w in features.where(
            features.Works(*[r["version"]] * 3), facts)]) for r in releases],
        phone_build=versions.newest(facts.get("phone_builds") or []),
        ios=facts.get("ios"),
        android=facts.get("android"),
        unread={p: why for p in ("ios", "android") if (why := versions.problems.get(f"store:{p}"))},
        live_update=(manifest or {}).get("version"),
        oldest_app=(manifest or {}).get("oldestApp") or None,
        looked_up=s.is_production,
        apps=[AppGroupOut(**g) for g in versions.app_groups(
            get_container().repo.list_app_clients(), server, manifest)],
        active_days=versions.ACTIVE_DAYS,
    )
