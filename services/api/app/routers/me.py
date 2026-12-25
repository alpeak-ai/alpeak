"""A person's own data (DESIGN.md §14; GDPR access, portability, erasure).

* GET /me/export — everything stored about the signed-in person, as one JSON download.
* GET /me/consent — has the person agreed to the current privacy notice?
* POST /me/consent — agree to it (`version` must be the current one).
* DELETE /me/consent — take that OK back: the app stops using the person's data (it
  stays until they delete it) and asks again next time.
* GET /me/settings, PUT /me/settings — the language they read the app in, emails from
  the coach, and the two phone notification switches (app/push.py).
* POST /me/push/devices — this phone may get notifications (its token from Apple or
  Google, and its time zone for quiet hours); POST /me/push/devices/remove forgets it.
* POST /me/push/visibility — the app went off or back on screen (the coach's "your new
  week is ready" when they left while it worked).
* GET /me/plan — what their coaching includes now (trial, Coach, Free) and what they
  pay for (subscription state, one-month pass), whether this server takes payments, and
  the prices on sale (none when the provider can't be reached right now).
* POST /me/came-from — where a new member came from: the `?ref=` code of the link they
  followed (if any) and the app they joined in; kept once, in their first days only
  (app.coach.came_from). Always 204, so the app never has to care.
* POST /me/start-over — Settings → Start over: all training data goes (plans, workouts,
  health data, profile, chat); the account, membership and consent stay (409 while the
  coach is still answering). The next open is a new member's setup.
* DELETE /me — delete the account and its data (see app.coach.my_data for what stays and
  why). Not for the server's only admin (400: another admin first).
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app import clock, entitlements, i18n
from app.auth import get_user_id
from app.coach import came_from, consent, my_data
from app.container import get_container
from app.entitlements import Entitlement as E
from app.entitlements import free

# Free unless a route says otherwise (app.entitlements).
router = APIRouter(dependencies=[free(E.account)])


@router.get("/me/export")
def export(user_id: str = Depends(get_user_id)) -> Response:
    body = json.dumps(my_data.export_user_data(get_container(), user_id), indent=2)
    return Response(
        content=body, media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="my-training-data.json"'},
    )


@router.delete("/me")
def delete_me(user_id: str = Depends(get_user_id)) -> dict[str, str | bool]:
    try:
        sign_in_deleted = my_data.delete_account(get_container(), user_id)
    except my_data.LastAdminDeletionError as exc:
        raise HTTPException(status_code=400, detail={"reason": "last_admin", "message": str(exc)}) from exc
    except my_data.MembershipNotCancelledError as exc:
        raise HTTPException(status_code=502, detail={
            "reason": "payments_unavailable", "message": str(exc)}) from exc
    return {"status": "deleted", "sign_in_deleted": sign_in_deleted}


class CameFromIn(BaseModel):
    ref: str | None = Field(default=None, max_length=64)
    platform: str = Field(default="web", max_length=16)


@router.post("/me/came-from", status_code=204)
def came_from_(body: CameFromIn, user_id: str = Depends(get_user_id)) -> Response:
    came_from.record(get_container().repo, user_id, body.ref, body.platform)
    return Response(status_code=204)


@router.post("/me/start-over")
def start_over(user_id: str = Depends(get_user_id)) -> dict[str, str]:
    try:
        my_data.start_fresh(get_container(), user_id)
    except my_data.CoachBusyError as exc:
        raise HTTPException(status_code=409, detail={"reason": "coach_busy", "message": str(exc)}) from exc
    return {"status": "started_over"}


class ConsentOut(BaseModel):
    required: bool  # True = ask before anything else
    version: str  # the current privacy notice
    accepted_at: str | None = None
    # The version they last agreed to, when it isn't the current one: the app then shows
    # only what changed since (None: never agreed, or took their OK back).
    agreed_version: str | None = None


class ConsentIn(BaseModel):
    version: str
    # "I'm 18 or older" ticked on the consent screen.
    adult: bool = False


def _consent_out(user_id: str) -> ConsentOut:
    repo = get_container().repo
    c = repo.get_consent(user_id)
    ok = consent.has_consented(repo, user_id)
    return ConsentOut(
        required=not ok, version=consent.CURRENT_VERSION,
        accepted_at=c.accepted_at.isoformat() if ok and c else None,
        agreed_version=(c.version if c and not ok and c.version != consent.WITHDRAWN
                        else None),
    )


@router.get("/me/consent", response_model=ConsentOut)
def get_consent(user_id: str = Depends(get_user_id)) -> ConsentOut:
    return _consent_out(user_id)


@router.post("/me/consent", response_model=ConsentOut)
def give_consent(body: ConsentIn, user_id: str = Depends(get_user_id)) -> ConsentOut:
    try:
        consent.accept(get_container().repo, user_id, body.version, adult=body.adult)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _consent_out(user_id)


@router.delete("/me/consent", response_model=ConsentOut)
def withdraw_consent(user_id: str = Depends(get_user_id)) -> ConsentOut:
    consent.withdraw(get_container().repo, user_id)
    return _consent_out(user_id)


class SettingsOut(BaseModel):
    # The language they read the app in; None = not chosen yet (app.i18n).
    locale: str | None = None
    supported: list[str]
    # Emails from the coach (app/coach/comeback_mail.py), and whether this server sends
    # email at all (no setting to show when it doesn't).
    coach_emails: bool = True
    sends_email: bool = False
    # Phone notifications (app/push.py): changes to their week, questions from the coach,
    # new features an admin announces (app.news), and whether this server sends any (no
    # switches to show when it doesn't).
    push_week: bool = True
    push_questions: bool = True
    push_news: bool = True
    sends_push: bool = False
    # The email they signed in with (Settings shows it by Sign out); None without sign-in.
    email: str | None = None


class SettingsIn(BaseModel):
    """Only the fields sent change (an older app sends just the language)."""

    locale: str | None = None
    coach_emails: bool | None = None
    push_week: bool | None = None
    push_questions: bool | None = None
    push_news: bool | None = None


def _sends_email() -> bool:
    from app import mail

    return mail.enabled(get_container().settings)


def _settings_out(user) -> SettingsOut:
    from app import push
    from app.coach.join_mail import _email_of

    return SettingsOut(email=_email_of(get_container().repo, user.user_id),
                       locale=i18n.normalize(user.locale), supported=list(i18n.SUPPORTED),
                       coach_emails=user.coach_emails, sends_email=_sends_email(),
                       push_week=user.push_week, push_questions=user.push_questions,
                       push_news=user.push_news, sends_push=push.enabled(get_container().settings))


@router.get("/me/settings", response_model=SettingsOut)
def get_settings_(user_id: str = Depends(get_user_id)) -> SettingsOut:
    return _settings_out(get_container().repo.get_user_model(user_id))


@router.put("/me/settings", response_model=SettingsOut)
def save_settings(body: SettingsIn, user_id: str = Depends(get_user_id)) -> SettingsOut:
    locale = i18n.normalize(body.locale)
    if body.locale is not None and locale is None:
        raise HTTPException(status_code=422, detail=i18n._("That language isn't available yet."))
    repo = get_container().repo
    user = repo.get_user_model(user_id)
    if "locale" in body.model_fields_set:
        user.locale = locale
    if body.coach_emails is not None:
        user.coach_emails = body.coach_emails
    if body.push_week is not None:
        user.push_week = body.push_week
    if body.push_questions is not None:
        user.push_questions = body.push_questions
    if body.push_news is not None:
        user.push_news = body.push_news
    repo.save_user_model(user)
    return _settings_out(user)


class PushDeviceIn(BaseModel):
    token: str
    platform: str  # "ios" | "android"
    time_zone: str = ""


class PushTokenIn(BaseModel):
    token: str


class VisibilityIn(BaseModel):
    visible: bool


@router.post("/me/push/devices", status_code=204)
def add_push_device(body: PushDeviceIn, user_id: str = Depends(get_user_id)) -> Response:
    from app import push

    repo = get_container().repo
    user = repo.get_user_model(user_id)
    try:
        push.add_device(user, body.token, body.platform, body.time_zone)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    repo.save_user_model(user)
    return Response(status_code=204)


@router.post("/me/push/devices/remove", status_code=204)
def remove_push_device(body: PushTokenIn, user_id: str = Depends(get_user_id)) -> Response:
    from app import push

    repo = get_container().repo
    user = repo.get_user_model(user_id)
    if push.remove_device(user, body.token):
        repo.save_user_model(user)
    return Response(status_code=204)


@router.post("/me/push/visibility", status_code=204)
def app_visibility(body: VisibilityIn, user_id: str = Depends(get_user_id)) -> Response:
    from app import push

    push.app_visible(user_id, body.visible)
    return Response(status_code=204)


class SubscriptionOut(BaseModel):
    state: str  # active | past_due | paused | cancelled
    current_period_end: str | None = None
    # Paused because the app went unused for a month; starts again when they're back.
    # Where it was bought: "" on the website, "app_store" / "play_store" in the phone app
    # (only that store's settings can change or cancel it).
    store: str = ""


class PriceOut(BaseModel):
    amount_minor: int  # 900 = 9.00
    currency: str


class OfferOut(BaseModel):
    amount_off_minor: int  # off the monthly price, each month
    months: int
    join_by: str  # the last day to join (ISO date)


class PlanOut(BaseModel):
    """What the person's coaching includes and why, for the Plan screen in Settings."""

    payments: bool  # False: this server takes no payments (self-hosted, or not set up)
    tier: str  # included | trial | coach | free (what applies now)
    trial_ends_on: str | None = None
    # On Free after a trial: the day it ended (the app says so for a few days).
    trial_ended_on: str | None = None
    subscription: SubscriptionOut | None = None
    pass_ends_on: str | None = None
    # A subscription bought in the phone app that pays now (next to any website one).
    store_subscription: SubscriptionOut | None = None
    # The id the phone app buys under (RevenueCat's App User ID), so a store purchase
    # reaches this person; "" while the app sells nothing.
    store_user_id: str = ""
    prices: dict[str, PriceOut] = {}  # "monthly", "months_3", "months_6", "months_12"
    # Admins where a Stripe sandbox is set up: checkout can be a test payment.
    test_payments: bool = False
    # The New Year offer, while this person gets it (app.billing.new_year).
    offer: OfferOut | None = None
    # The website subscription or fixed offer is a test payment (sandbox), not a real one.
    test_purchase: bool = False
    # GET /billing/manage can open the provider's page for the website subscription
    # (False for none, or one bought through a provider this server no longer has).
    can_manage: bool = False
    # What they may use now (app.entitlements): free ones always, membership ones on a
    # trial, paying or Included.
    entitlements: list[str] = []
    # Free months from inviting friends that haven't started yet (app.billing.invites), and
    # whether the next payment on the website is one of them.
    free_months: int = 0
    next_payment_free: bool = False
    # The coach builds their next plan when this one ends (app.coach.next_plan): not on Free,
    # nor while their training is on hold.
    next_plan: bool = False


def _offer(repo, user_id: str, now) -> OfferOut | None:
    from app.billing import new_year

    o = new_year.offer_for(repo, user_id, now)
    return None if o is None else OfferOut(amount_off_minor=o.amount_off_minor,
                                           months=o.months, join_by=o.join_by.isoformat())


def _trial_ended_on(repo, user_id: str, tier, now) -> str | None:
    """The day a trial ended, for someone on Free because of it."""
    from app.models.membership import Tier

    m = repo.get_membership(user_id)
    if tier is not Tier.free or m is None or m.tier is not Tier.trial or m.trial_ends_at is None:
        return None
    ends = m.trial_ends_at if m.trial_ends_at.tzinfo else m.trial_ends_at.replace(tzinfo=now.tzinfo)
    return ends.date().isoformat() if ends <= now else None


@router.get("/me/plan", response_model=PlanOut)
def my_plan(user_id: str = Depends(get_user_id)) -> PlanOut:
    from datetime import UTC

    from app import billing, roles
    from app.billing import invites, revenuecat
    from app.coach import allowance, red_flags

    c = get_container()
    now = clock.now()
    st = allowance.status(c.repo, user_id, c.settings, now)
    sub = c.repo.get_subscription(user_id)
    pass_end = billing.pass_ends_at(c.repo, user_id, now)
    store = billing.store_subscription(c.repo, user_id, now)
    invite = c.repo.get_invite(user_id)
    return PlanOut(
        free_months=invites.waiting(invite, now),
        next_payment_free=invites.next_payment_free(invite, now),
        payments=billing.enabled(c.settings), tier=st.tier.value,
        trial_ends_on=st.trial_ends_on.isoformat() if st.trial_ends_on else None,
        trial_ended_on=_trial_ended_on(c.repo, user_id, st.tier, now),
        subscription=None if sub is None else SubscriptionOut(
            state=sub.state.value,
            current_period_end=(sub.current_period_end.isoformat()
                                if sub.current_period_end else None)),
        pass_ends_on=pass_end.date().isoformat() if pass_end else None,
        store_user_id=user_id if revenuecat.enabled(c.settings) else "",
        store_subscription=None if store is None else SubscriptionOut(
            state=store.state.value, store=store.provider,
            current_period_end=(store.current_period_end.isoformat()
                                if store.current_period_end else None)),
        prices={k: PriceOut(amount_minor=p.amount_minor, currency=p.currency)
                for k, p in billing.prices(c.settings, now).items()},
        test_payments=billing.test_enabled(c.settings) and roles.is_admin(user_id, c.repo),
        offer=_offer(c.repo, user_id, billing.now()) if billing.enabled(c.settings) else None,
        can_manage=sub is not None and billing.enabled(c.settings)
        and billing.provider_for(c.settings, sub.provider) is not None,
        entitlements=entitlements.granted(c.repo, user_id, c.settings),
        next_plan=entitlements.has(c.repo, user_id, c.settings, entitlements.Entitlement.new_programme)
        and red_flags.plan_pause(c.repo.get_user_model(user_id)) is None,
        test_purchase=(sub is not None and sub.provider in billing.TEST_PROVIDERS) or any(
            p.provider in billing.TEST_PROVIDERS and p.ends_at.replace(tzinfo=p.ends_at.tzinfo or UTC) > now
            for p in c.repo.list_passes(user_id)),
    )
