"""Announcements of new features to the members who were already here.

A feature behind a switch comes with its announcement (AGENTS.md rule 16), and an admin
chooses to send it when releasing the feature (Admin > Releases): nothing goes out by itself.

* **What one is.** Registered here (`ANNOUNCEMENTS`), in the code that ships the feature,
  so its words are translated like every other sentence: a title, one sentence, and what
  "try it" does (open a screen, or start a message to the coach for them to send).
* **Who gets it.** Members who joined before it was sent (newer members met the feature
  as part of the app; the one user of a server without sign-in was always here), who have
  the feature (its switch, and apps new enough for it: app.features) and for whom it makes
  sense (`applies`). Someone who updates later gets it then.
* **In the app**, once: a card the next time they open Today, for `SHOW_FOR` after it was
  sent. Closed or tried, it never comes back; several waiting = the newest one, and
  closing it marks them all seen.
* **As a phone notification** only when the admin ticks it, and only through app/push.py:
  their "New features" switch, the weekly and daily caps (after the coach's own news),
  quiet hours, and nothing if they opened the app since (they saw the card).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app import clock, i18n
from app.data.repository import Repository
from app.models import Account, NewsSent, NewsState, utcnow
from app.models.account import Access

logger = logging.getLogger("alpeak.news")

#: How long after it was sent the card still shows to someone who hadn't opened the app.
SHOW_FOR = timedelta(days=30)


@dataclass(frozen=True)
class Announcement:
    id: str
    title: str  # N_: a few words ("Stretching in your workouts")
    body: str  # N_: one sentence, also the phone notification's text
    action: str  # N_: the button ("Add stretching")
    # Where "try it" (and a tapped notification) takes them: an app path.
    route: str = "/today"
    # Or a message to the coach, left in the box for them to send (route "/coach").
    starter: str = ""
    switch: str | None = None  # a feature switch they must have (app.features)
    applies: Callable[[Repository, str], bool] | None = None
    note: str = ""  # N_: one line for admins (who it reaches, what to know)


def _uses_the_phone_app(repo: Repository, user_id: str) -> bool:
    """Has the phone app (a phone that gets notifications, or joined from the app) and
    hasn't let it read the calendar yet (app/coach/calendar_read.py)."""
    user = repo.get_user_model(user_id)
    if user.calendar_blocks:
        return False
    if user.push_devices:
        return True
    came = repo.get_came_from(user_id)
    return came is not None and came.platform in ("ios", "android")


def _gets_morning_notes(repo: Repository, user_id: str) -> bool:
    """Has a phone that gets notifications, and takes the coach's (app/coach/morning.py)."""
    user = repo.get_user_model(user_id)
    return bool(user.push_devices) and user.push_questions


def _plan_has_sync(repo: Repository, user_id: str) -> bool:
    """Their membership includes saving workouts to their phone's health store."""
    from app import entitlements
    from app.container import get_container

    return entitlements.has(repo, user_id, get_container().settings,
                            entitlements.Entitlement.sync)


def _shares_recovery(user_id: str) -> bool:
    """Something connected brings in their sleep and recovery."""
    from app.container import get_container
    from app.integrations.registry import integrations_of

    return any("recovery" in p.capabilities for p in integrations_of(get_container()).sources(user_id))


def _can_connect(provider_id: str, user_id: str) -> bool:
    """This server offers them the provider (Garmin is only on the hosted service)."""
    from app.container import get_container
    from app.integrations.registry import integrations_of

    p = integrations_of(get_container()).get(provider_id)
    return p is not None and getattr(p, "available_to", lambda _u: True)(user_id)


def _connected(provider_id: str, user_id: str) -> bool:
    """They connected this account."""
    from app.container import get_container
    from app.integrations.registry import integrations_of

    return any(p.name == provider_id for p in integrations_of(get_container()).sources(user_id))


def _payments_on() -> bool:
    from app import billing
    from app.container import get_container

    return billing.enabled(get_container().settings)


def _walks_on_their_plan(repo: Repository, user_id: str) -> bool:
    """Their programme has walks, or gets them from its next week (app/coach/walks.py)."""
    from app import entitlements
    from app.coach import walks
    from app.container import get_container

    plans = repo.list_plans(user_id)
    return bool(plans) and (bool(plans[-1].walk_sessions()) or (
        walks.to_come(plans[-1], clock.today())
        and entitlements.has(repo, user_id, get_container().settings,
                             entitlements.Entitlement.adapting)))


ANNOUNCEMENTS: tuple[Announcement, ...] = (
    Announcement(
        "stretching",
        i18n.N_("Stretching in your workouts"),
        i18n.N_("Your workouts can now end with a few stretches for what you trained, about 5 minutes."),
        i18n.N_("Add stretching"),
        route="/coach",
        starter=i18n.N_("I'd like a few stretches at the end of my workouts."),
        note=i18n.N_("Already on for people aged 60 and over and after having a baby. The button leaves a message in their chat for them to send."),
    ),
    Announcement(
        "hard_efforts",
        i18n.N_("Hard efforts in your workouts"),
        i18n.N_("Some workouts can now end with a few minutes of short hard efforts: intervals, or a circuit you can do anywhere."),
        i18n.N_("Add hard efforts"),
        route="/coach",
        starter=i18n.N_("I'd like some short hard efforts at the end of my workouts."),
        note=i18n.N_("Already in programmes to get fitter or lose fat. Asking adds them to the workouts left."),
    ),
    Announcement(
        "calendar",
        i18n.N_("Workouts that fit your calendar"),
        i18n.N_("Your coach can now move workouts around the busy evenings, trips and other sports in your phone's calendar."),
        i18n.N_("Open Settings"),
        route="/settings",
        switch="calendar_feed",
        applies=lambda repo, user_id: _uses_the_phone_app(repo, user_id),
        note=i18n.N_("Reaches members who use the phone app and haven't allowed calendar access yet. Send it once the app version that reads the calendar is in the stores."),
    ),
    Announcement(
        "garmin",
        i18n.N_("Connect your Garmin"),
        i18n.N_("Your workouts, sleep and recovery come in from your watch, and your workouts go to it."),
        i18n.N_("Open Settings"),
        route="/settings",
        applies=lambda repo, user_id: _can_connect("garmin", user_id),
    ),
    Announcement(
        "life_stretches",
        i18n.N_("Sick, or a busy few weeks?"),
        i18n.N_("Say so on your Plan page, in the menu at the top. Your workouts wait until you're better, or get shorter and fewer while you're busy."),
        i18n.N_("Open my plan"),
        route="/plan",
        switch="life_stretches",
    ),
    Announcement(
        "welcome_back",
        i18n.N_("Time off? Your plan waits for you"),
        i18n.N_("After a week or more away, pick your plan up where you stopped. The first workout back is a short, easier one."),
        i18n.N_("Got it"),
        switch="welcome_back",
    ),
    Announcement(
        "good_days",
        i18n.N_("A little more on good days"),
        i18n.N_("When your health data shows you slept and recovered well, that day's workout gets one more set on its first exercise. You'll see it on your workout when it happens."),
        i18n.N_("Got it"),
        switch="good_days",
        applies=lambda repo, user_id: _shares_recovery(user_id),
        note=i18n.N_("Reaches members whose sleep and recovery come in from a health app or a watch."),
    ),
    Announcement(
        "photo_log",
        i18n.N_("Log a workout from a photo"),
        i18n.N_("Send a photo of your gym notes or the machine's screen in the chat: your coach logs the workout for you."),
        i18n.N_("Send a photo"),
        route="/coach",
        switch="photo_log",
    ),
    Announcement(
        "morning_nudge",
        i18n.N_("A morning reminder on workout days"),
        i18n.N_("A notification in the morning tells you which workout is planned. You can turn it off in Settings."),
        i18n.N_("Got it"),
        switch="morning_nudge",
        applies=_gets_morning_notes,
        note=i18n.N_("Reaches members who get notifications from their coach."),
    ),
    Announcement(
        "health_save",
        i18n.N_("Your workouts in your health app too"),
        i18n.N_("Workouts you do with Alpeak can now be saved to Apple Health or Health Connect. To turn it on, go to Settings, then Connected apps."),
        i18n.N_("Open Settings"),
        route="/settings",
        switch="health_save",
        applies=_plan_has_sync,
        note=i18n.N_("Reaches members whose membership includes it."),
    ),
    Announcement(
        "lock_screen_rest",
        i18n.N_("Your rest timer on the lock screen"),
        i18n.N_("Between sets, the rest counts down on your lock screen, with your next set right under it."),
        i18n.N_("Got it"),
        switch="lock_screen_rest",
    ),
    Announcement(
        "workout_banner",
        i18n.N_("Look around during your workout"),
        i18n.N_("Tap the down arrow in your workout to check your plan or ask your coach something. Your workout keeps going at the top of the screen."),
        i18n.N_("Got it"),
        switch="workout_banner",
    ),
    Announcement(
        "garmin_watch",
        i18n.N_("Alpeak on your Garmin watch"),
        i18n.N_("Do your workouts from your watch, even without your phone. Get the Alpeak app for your watch in the Connect IQ Store."),
        i18n.N_("Got it"),
        switch="garmin_watch",
        applies=lambda repo, user_id: _connected("garmin", user_id),
        note=i18n.N_("Reaches members who connected Garmin and use the Android app. Send it once the watch app is in the Connect IQ Store."),
    ),
    Announcement(
        "new_look",
        i18n.N_("Alpeak has a new look"),
        i18n.N_("Your plan is now a mountain you climb, workout by workout. And exercises are in 3D: turn them with a finger."),
        i18n.N_("See how far you are"),
        route="/plan",
        switch="new_look",
    ),
    Announcement(
        "progress_moment",
        i18n.N_("See how far you've come"),
        i18n.N_("About once a month, after a workout, Alpeak now shows how much stronger you got and what comes next in your plan."),
        i18n.N_("Got it"),
        switch="progress_moment",
    ),
    Announcement(
        "rate_sets",
        i18n.N_("Set too easy or too hard? Say so"),
        i18n.N_("Tap it while you rest: your next sets adjust right away, and so do your next workouts."),
        i18n.N_("Got it"),
        switch="rate_sets",
    ),
    Announcement(
        "add_weight",
        i18n.N_("Weighted pull-ups, push-ups, twists"),
        i18n.N_("You can now add a weight to bodyweight exercises, and your next workout remembers it."),
        i18n.N_("Got it"),
        switch="add_weight",
    ),
    Announcement(
        "walks",
        i18n.N_("Walks in your week"),
        i18n.N_("Brisk walks now have their place between your workouts. Tick them off, or let your phone's health data do it."),
        i18n.N_("See my week"),
        route="/plan",
        switch="walks",
        applies=lambda repo, user_id: _walks_on_their_plan(repo, user_id),
        note=i18n.N_("Reaches members whose goal comes with walking, like health, fitness or losing weight. Programmes already running get their walks from the next week."),
    ),
    Announcement(
        "mobility_routine",
        i18n.N_("Feeling stiff? There's a programme for that"),
        i18n.N_("A few gentle minutes on the days you choose, for wherever you feel stiff. Pick “Improve mobility” as your goal when you set up a plan."),
        i18n.N_("Got it"),
        route="/today",
        switch="mobility_routine",
    ),
    Announcement(
        "travel_gyms",
        i18n.N_("Going away? Find a gym there"),
        i18n.N_("Add your trip on your Plan page and pick “A full gym”: you'll see gyms near where you're staying, with our pick for you, and your workouts stay full gym workouts."),
        i18n.N_("Open my plan"),
        route="/plan",
        switch="travel_gyms",
        note=i18n.N_("Send it once the server has its Google Maps key: without one there is no list, only a link to Google Maps."),
    ),
    Announcement(
        "invite_friends",
        i18n.N_("Invite a friend, both get a free month"),
        i18n.N_("Send a friend your link. Once they've trained on 3 different days, you both get a free month."),
        i18n.N_("Open Settings"),
        route="/settings",
        switch="invite_friends",
        applies=lambda repo, user_id: _payments_on(),
        note=i18n.N_("Only where payments are on."),
    ),
    Announcement(
        "next_plan_preview",
        i18n.N_("See what's in your next plan"),
        i18n.N_("In the last week of your plan, Alpeak now shows you what comes next: new exercises, and the weights you're heading for."),
        i18n.N_("Got it"),
        switch="next_plan_preview",
    ),
    Announcement(
        "pause_workout",
        i18n.N_("Pause your workout"),
        i18n.N_("Interrupted mid-workout? Pause it, and your rest picks up right where it stopped."),
        i18n.N_("Got it"),
        switch="pause_workout",
    ),
    Announcement(
        "pair_equipment",
        i18n.N_("Two exercises back to back? Get set first"),
        i18n.N_("Your workout now shows the equipment and weights for both while you rest, so you can go straight from one to the other."),
        i18n.N_("Got it"),
        switch="pair_equipment",
    ),
)


def available(a: Announcement) -> bool:
    """Its feature switch exists on this server."""
    if not a.switch:
        return True
    from app import features

    return features.get(a.switch) is not None


def get(news_id: str) -> Announcement | None:
    return next((a for a in ANNOUNCEMENTS if a.id == news_id and available(a)), None)


def state(repo: Repository) -> NewsState:
    return repo.get_news_state() or NewsState()


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


#: The one user of a server without sign-in (app.tenancy.runs_own_server) has no account
#: to date them: they were always here.
_ALWAYS = datetime(2000, 1, 1, tzinfo=UTC)


def _own_server_user(repo: Repository) -> dict[str, datetime]:
    from app.models import SINGLE_USER_ID
    from app.tenancy import runs_own_server

    if runs_own_server(SINGLE_USER_ID) and not repo.accounts_for_user(SINGLE_USER_ID) \
            and SINGLE_USER_ID in repo.list_user_ids():
        return {SINGLE_USER_ID: _ALWAYS}
    return {}


def _members(repo: Repository) -> dict[str, datetime]:
    return {**_own_server_user(repo), **_joined(repo.list_accounts())}


def _joined(accounts: list[Account]) -> dict[str, datetime]:
    """Each live member's first day (let in, else signed up)."""
    out: dict[str, datetime] = {}
    for a in accounts:
        if a.deleted_at is not None or a.blocked_at is not None or a.access != Access.active:
            continue
        at = _aware(a.activated_at or a.created_at)
        if a.user_id not in out or at < out[a.user_id]:
            out[a.user_id] = at
    return out


def _reaches(repo: Repository, a: Announcement, user_id: str, joined: datetime | None,
             sent_at: datetime) -> bool:
    """Was this member here before it was sent, and does it make sense for them?"""
    if joined is None or joined >= sent_at:
        return False
    if a.switch:
        from app import features

        f = features.get(a.switch)
        if f is None or not features.is_on(f.id, user_id, repo) \
                or not features.apps_have_it(f, repo, user_id):
            return False
    return a.applies is None or a.applies(repo, user_id)


def pending(repo: Repository, user_id: str, now: datetime | None = None) -> list[Announcement]:
    """What this member hasn't seen yet, newest first."""
    now = now or clock.now()
    st = state(repo)
    live = [(a, st.sent[a.id]) for a in ANNOUNCEMENTS
            if a.id in st.sent and st.sent[a.id].withdrawn_at is None
            and now - _aware(st.sent[a.id].at) < SHOW_FOR]
    if not live:
        return []
    seen = set(repo.get_user_model(user_id).news_seen)
    live = [(a, s) for a, s in live if a.id not in seen]
    if not live:
        return []
    joined = _joined(repo.accounts_for_user(user_id)).get(user_id) \
        or _own_server_user(repo).get(user_id)
    out = [(a, s) for a, s in live if _reaches(repo, a, user_id, joined, _aware(s.at))]
    return [a for a, _ in sorted(out, key=lambda x: _aware(x[1].at), reverse=True)]


def topic(a: Announcement) -> str:
    """What feedback about it is filed under: the feature, else the announcement."""
    return a.switch or a.id


def topics() -> dict[str, Announcement]:
    return {topic(a): a for a in ANNOUNCEMENTS}


def whats_new(repo: Repository, user_id: str) -> list[tuple[Announcement, bool]]:
    """Settings > What's new: the features this member has, newest first, each with whether
    it is still being tested. The ones in testing (for admins and testers) come first."""
    from app import features

    sent = {k: s for k, s in state(repo).sent.items() if s.withdrawn_at is None}
    seen = set(repo.get_user_model(user_id).news_seen)
    joined = _members(repo).get(user_id)
    switches = features.switches(repo)
    testing, out = [], []
    for a in ANNOUNCEMENTS:
        f = features.get(a.switch) if a.switch else None
        if f and features.everyone_mode(f, switches) != "on":
            if features.is_on(f.id, user_id, repo) and features.apps_have_it(f, repo, user_id):
                testing.append((a, True))
        # Seen = it reached them once, also when `applies` no longer holds (they set it up).
        elif a.id in sent and (_reaches(repo, a, user_id, joined, _aware(sent[a.id].at)) or a.id in seen):
            out.append((a, False))
    out.sort(key=lambda x: _aware(sent[x[0].id].at), reverse=True)
    return testing[::-1] + out


def mark_seen(repo: Repository, user_id: str, ids: list[str]) -> None:
    known = {a.id for a in ANNOUNCEMENTS}
    user = repo.get_user_model(user_id)
    new = [i for i in ids if i in known and i not in user.news_seen]
    if new:
        user.news_seen = [*user.news_seen, *new]
        repo.save_user_model(user)


def push_route(a: Announcement) -> str:
    """A tapped notification opens the app here; the app then does what "try it" does."""
    return f"/news/{a.id}"


def send(repo: Repository, a: Announcement, *, push: bool, settings=None,
         now: datetime | None = None) -> tuple[NewsSent, int]:
    """Announce `a` to the members already here. Returns what was stored and how many
    phone notifications were queued. Sent once: a second call raises ValueError."""
    now = now or clock.now()
    st = state(repo)
    if a.id in st.sent:
        raise ValueError("already sent")
    sent = NewsSent(at=now, push=push)
    st.sent[a.id] = sent
    st.updated_at = utcnow()
    repo.save_news_state(st)
    queued = 0
    if push and settings is not None:
        from app import push as push_mod

        for user_id, joined in _members(repo).items():
            if not _reaches(repo, a, user_id, joined, now):
                continue
            try:
                locale = repo.get_user_model(user_id).locale
                with i18n.use(locale):
                    text = i18n._(a.body)
                if push_mod.queue(settings, repo, user_id, push_mod.NEWS, text,
                                  route=push_route(a), now=now):
                    queued += 1
            except Exception:  # one member's record never stops the others
                logger.exception("couldn't queue the %s announcement for a member", a.id)
    return sent, queued


def withdraw(repo: Repository, news_id: str) -> NewsSent:
    """Stop showing it, and drop its notifications still waiting for their hour."""
    st = state(repo)
    sent = st.sent.get(news_id)
    if sent is None:
        raise KeyError(news_id)
    if sent.withdrawn_at is None:
        sent.withdrawn_at = utcnow()
        st.updated_at = utcnow()
        repo.save_news_state(st)
    route = f"/news/{news_id}"
    for user_id in repo.list_user_ids():
        user = repo.get_user_model(user_id)
        if any(p.route == route for p in user.push_outbox):
            user.push_outbox = [p for p in user.push_outbox if p.route != route]
            repo.save_user_model(user)
    return sent


def reach(repo: Repository, a: Announcement, sent: NewsSent | None,
          now: datetime | None = None) -> tuple[int, int]:
    """(members it reaches, of whom have seen it). Before it is sent: as if sent now."""
    at = _aware(sent.at) if sent else (now or clock.now())
    total = seen = 0
    for user_id, joined in _members(repo).items():
        if not _reaches(repo, a, user_id, joined, at):
            continue
        total += 1
        if sent and a.id in repo.get_user_model(user_id).news_seen:
            seen += 1
    return total, seen
