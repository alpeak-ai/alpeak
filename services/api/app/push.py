"""Phone notifications: rare, and only when the coach changed this person's week or asks
them one question.

A notification is news about their own training, never a nudge. So:

* **What goes out.** The coach made a workout lighter after a synced ride or run
  (app/coach/sport_ease.py), moved a missed workout (app/coach/missed_week.py), built the
  next plan (app/coach/next_plan.py), asks a check-in question (app/coach/check_ins.py:
  first week, end of plan), or finished working on their message after they left the app
  (`reply_ready`). And a new feature, only when an admin chooses to announce it with a
  notification (app/news.py). No streaks, reminders to log or offers.
* **Three switches** in Settings: changes to their week (`week`), questions from the
  coach (`question`) and new features (`news`). The phone's own permission comes first.
* **The morning nudge** (`morning`, app/coach/morning.py, behind its feature switch): on
  a workout day, at `WEEK_AT`, the day's workout by name. Under "Questions from your
  coach"; outside the week's share, never on top of other news sent or waiting that
  day, and only that day.
* **At most `WEEKLY_CAP` a week and `DAILY_CAP` a day**: past it, the news waits in the
  app (it is always in the chat and on Today). A reply they are waiting for doesn't count.
  News of a feature goes last: it never takes the day's place from the coach's news.
* **Never in their quiet hours** (`QUIET_FROM`-`QUIET_UNTIL`, the phone's time zone).
  Changes go out from `WEEK_AT`, questions at `QUESTION_AT` (the hour that drew the most
  response in Bidargaddi et al. 2018, JMIR mHealth 6(11):e10123), or right away when
  that hour has passed and it isn't late.
* **Already seen = not sent**: if they opened the app after the change, nothing goes out.
  News that waited too long (`STALE_AFTER`) is dropped, not sent late.
* **Nothing private on a lock screen**: a workout's name and day; never sleep, recovery,
  pain or body weight (the callers only pass such text).

Sent straight to Apple (APNs) and Google (Firebase Cloud Messaging), with no service in
between; a platform without its keys (app.config) gets nothing, so a self-hosted server
without them simply sends none. Best-effort: a failed send changes nothing else, and a
phone Apple or Google say is gone is forgotten.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from datetime import time as dtime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
import jwt

from app.models import PendingPush, PushDevice, UserModel

if TYPE_CHECKING:
    from app.config import Settings
    from app.data.repository import Repository

logger = logging.getLogger(__name__)

WEEK = "week"
QUESTION = "question"
NEWS = "news"
MORNING = "morning"
KINDS = (WEEK, QUESTION, NEWS, MORNING)

WEEKLY_CAP = 2
DAILY_CAP = 1
QUIET_FROM = dtime(21, 0)
QUIET_UNTIL = dtime(8, 0)
WEEK_AT = dtime(8, 0)
QUESTION_AT = dtime(12, 30)
#: Opened the app this close before the news (a Sync tap shows it on screen) = seen.
SEEN_GRACE = timedelta(minutes=15)
STALE_AFTER = timedelta(hours=36)
#: Phones kept per person (a new one pushes the oldest out).
MAX_DEVICES = 5
#: Two pieces of news waiting for the same notification are joined up to this length.
MAX_TEXT = 220

PLATFORMS = ("ios", "android")
APNS_HOST = "https://api.push.apple.com"
APNS_SANDBOX_HOST = "https://api.sandbox.push.apple.com"
FCM_HOST = "https://fcm.googleapis.com"
FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_TIMEOUT = 10.0


# ------------------------------------------------------------------ configuration


def apns_ready(settings: Settings) -> bool:
    return bool(settings.apns_key and settings.apns_key_id and settings.apns_team_id
                and settings.apns_topic)


def fcm_account(settings: Settings) -> dict | None:
    """The Firebase service account (project_id, client_email, private_key), or None."""
    raw = settings.fcm_service_account.strip()
    if not raw:
        return None
    try:
        account = json.loads(raw)
    except ValueError:
        logger.warning("FCM_SERVICE_ACCOUNT is not valid JSON: Android notifications are off")
        return None
    if not all(account.get(k) for k in ("project_id", "client_email", "private_key")):
        logger.warning("FCM_SERVICE_ACCOUNT lacks project_id, client_email or private_key")
        return None
    return account


def platform_ready(settings: Settings, platform: str) -> bool:
    if platform == "ios":
        return apns_ready(settings)
    if platform == "android":
        return fcm_account(settings) is not None
    return False


def enabled(settings: Settings) -> bool:
    """Does this server send notifications to any phone?"""
    return apns_ready(settings) or fcm_account(settings) is not None


# ------------------------------------------------------------------ phones


def add_device(user: UserModel, token: str, platform: str, time_zone: str = "",
               now: datetime | None = None) -> None:
    """Remember a phone (the newest last); the same token again only updates it."""
    if platform not in PLATFORMS:
        raise ValueError(f"unknown platform {platform!r}")
    token = token.strip()
    if not token or len(token) > 4096:
        raise ValueError("bad token")
    zone = time_zone if _valid_zone(time_zone) else ""
    kept = [d for d in user.push_devices if d.token != token]
    kept.append(PushDevice(token=token, platform=platform, time_zone=zone,
                           added_at=now or datetime.now(UTC)))
    user.push_devices = kept[-MAX_DEVICES:]


def remove_device(user: UserModel, token: str) -> bool:
    before = len(user.push_devices)
    user.push_devices = [d for d in user.push_devices if d.token != token.strip()]
    return len(user.push_devices) != before


def _valid_zone(name: str) -> bool:
    if not name:
        return False
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def zone_of(user: UserModel, fallback: str) -> ZoneInfo:
    """The time zone of their newest phone, else the server's (Settings.tz)."""
    for d in reversed(user.push_devices):
        if _valid_zone(d.time_zone):
            return ZoneInfo(d.time_zone)
    try:
        return ZoneInfo(fallback)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


# ------------------------------------------------------------------ when


def quiet(local: datetime) -> bool:
    t = local.time()
    return t >= QUIET_FROM or t < QUIET_UNTIL


def next_slot(now: datetime, zone: ZoneInfo, at: dtime) -> datetime:
    """The first moment from `now` that is at or after `at` in `zone` and out of quiet
    hours: `at` today if it's still ahead, now if it has passed and it isn't late yet,
    else `at` tomorrow. In UTC."""
    local = now.astimezone(zone)
    slot = datetime.combine(local.date(), at, tzinfo=zone)
    if local < slot:
        return slot.astimezone(UTC)
    if not quiet(local):
        return now.astimezone(UTC)
    if local.time() < QUIET_UNTIL:  # after midnight: today's slot is still ahead
        return slot.astimezone(UTC)
    return datetime.combine(local.date() + timedelta(days=1), at, tzinfo=zone).astimezone(UTC)


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _sent_today(user: UserModel, now: datetime, zone: ZoneInfo) -> int:
    today = now.astimezone(zone).date()
    return sum(1 for s in user.push_sent if _aware(s).astimezone(zone).date() == today)


def capped(user: UserModel, now: datetime, zone: ZoneInfo) -> bool:
    """Has the week's or the day's share gone out already?"""
    sent = [_aware(s) for s in user.push_sent]
    if sum(1 for s in sent if now - s < timedelta(days=7)) >= WEEKLY_CAP:
        return True
    return _sent_today(user, now, zone) >= DAILY_CAP


def switch_on(user: UserModel, kind: str) -> bool:
    if kind in (QUESTION, MORNING):
        return user.push_questions
    if kind == NEWS:
        return user.push_news
    return user.push_week


def _hour(kind: str) -> dtime:
    return WEEK_AT if kind in (WEEK, MORNING) else QUESTION_AT


# ------------------------------------------------------------------ queue and send


def _allowed(settings: Settings, repo: Repository, user: UserModel) -> bool:
    return bool(user.push_devices) and enabled(settings)


def queue(settings: Settings, repo: Repository, user_id: str, kind: str, text: str, *,
          route: str = "/", now: datetime | None = None) -> bool:
    """Keep a notification for its hour (`flush` sends it). True when kept. Reads and saves
    the person's record itself, so a caller's older copy is never written back."""
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}")
    # Line breaks and runs of spaces go; a no-break space (French "\u00a0:") stays.
    text = re.sub(r"[ \t\r\n]+", " ", text).strip()
    user = repo.get_user_model(user_id)
    if not text or not switch_on(user, kind) or not _allowed(settings, repo, user):
        return False
    now = now or datetime.now(UTC)
    zone = zone_of(user, settings.tz)
    slot = next_slot(now, zone, _hour(kind))
    waiting = next((p for p in user.push_outbox if p.kind == kind
                    and _aware(p.not_before).astimezone(zone).date() == slot.astimezone(zone).date()),
                   None)
    if waiting is not None:
        # One notification for the day's news: joined while it fits, else the latest.
        joined = f"{waiting.text} {text}"
        waiting.text = joined if len(joined) <= MAX_TEXT else text
        waiting.route = route
        waiting.queued_at = now
    else:
        user.push_outbox.append(PendingPush(kind=kind, text=text, route=route,
                                            queued_at=now, not_before=slot))
    repo.save_user_model(user)
    return True


def seen(repo: Repository, user_id: str, queued_at: datetime) -> bool:
    """Did they open the app since the news (or just before it, on screen)?"""
    from app.coach import use_clock

    last = use_clock.last_used(repo, user_id)
    return last is not None and last >= _aware(queued_at) - SEEN_GRACE


def flush(settings: Settings, repo: Repository, user: UserModel,
          now: datetime | None = None) -> int:
    """Send what is due for `user` and drop what no longer should go. Returns how many
    went out. Saves `user` when anything changed."""
    if not user.push_outbox:
        return 0
    now = now or datetime.now(UTC)
    zone = zone_of(user, settings.tz)
    keep: list[PendingPush] = []
    sent = 0
    changed = False
    # The coach's news first: a feature's news only takes a place nobody else needs, and
    # the morning nudge goes last, only on a day nothing else did.
    for p in sorted(user.push_outbox, key=lambda p: (p.kind == MORNING, p.kind == NEWS)):
        if _aware(p.not_before) > now:
            keep.append(p)
            continue
        changed = True
        if now - _aware(p.queued_at) > STALE_AFTER or not switch_on(user, p.kind) \
                or not _allowed(settings, repo, user) or seen(repo, user.user_id, p.queued_at):
            continue
        if quiet(now.astimezone(zone)):  # the loop came late: wait for the morning
            p.not_before = next_slot(now, zone, _hour(p.kind))
            keep.append(p)
            continue
        if p.kind == MORNING:
            # Only the day it was for, and never on top of the coach's other news.
            local = now.astimezone(zone).date()
            if local != _aware(p.queued_at).astimezone(zone).date() or sent \
                    or _sent_today(user, now, zone) or any(
                        q.kind != MORNING and _aware(q.not_before).astimezone(zone).date() == local
                        for q in keep):
                continue
            if deliver(settings, user, p.text, p.route):
                sent += 1
            continue
        if capped(user, now, zone):
            continue  # it stays in the app; never sent late
        if deliver(settings, user, p.text, p.route):
            user.push_sent.append(now)
            sent += 1
    if changed:
        user.push_outbox = keep
        user.push_sent = [s for s in user.push_sent if now - _aware(s) < timedelta(days=8)]
        repo.save_user_model(user)
    return sent


def notify_now(settings: Settings, repo: Repository, user_id: str, text: str, *,
               route: str = "/", now: datetime | None = None) -> bool:
    """Something they are waiting for (the coach's reply after they left the app): right
    away, outside the cap, never in quiet hours. True when it went out."""
    user = repo.get_user_model(user_id)
    if not user.push_week or not _allowed(settings, repo, user):
        return False
    now = now or datetime.now(UTC)
    if quiet(now.astimezone(zone_of(user, settings.tz))):
        return False
    count = len(user.push_devices)
    ok = deliver(settings, user, text, route)
    if len(user.push_devices) != count:
        fresh = repo.get_user_model(user_id)  # forget gone phones without a stale write
        fresh.push_devices = [d for d in fresh.push_devices
                              if d.token in {x.token for x in user.push_devices}]
        repo.save_user_model(fresh)
    return ok


def deliver(settings: Settings, user: UserModel, text: str, route: str) -> bool:
    """Send to each of their phones; phones Apple or Google say are gone are removed from
    `user` (the caller saves). True when at least one phone took it."""
    ok = False
    gone: set[str] = set()
    for d in list(user.push_devices):
        try:
            if d.platform == "ios" and apns_ready(settings):
                result = send_apns(settings, d.token, text, route)
            elif d.platform == "android" and (account := fcm_account(settings)) is not None:
                result = send_fcm(settings, account, d.token, text, route)
            else:
                continue
        except (httpx.HTTPError, jwt.PyJWTError, ValueError) as exc:
            logger.warning("notification to a %s phone failed: %s", d.platform, exc)
            continue
        if result == "sent":
            ok = True
        elif result == "gone":
            gone.add(d.token)
    if gone:
        user.push_devices = [d for d in user.push_devices if d.token not in gone]
    return ok


# ------------------------------------------------------------------ Apple


_tokens: dict[str, tuple[str, float]] = {}
_tokens_lock = threading.Lock()


def _cached(key: str, make, ttl: float) -> str:
    with _tokens_lock:
        hit = _tokens.get(key)
        if hit is not None and hit[1] > time.time():
            return hit[0]
    value = make()
    with _tokens_lock:
        _tokens[key] = (value, time.time() + ttl)
    return value


def apns_jwt(settings: Settings, now: float | None = None) -> str:
    """The provider token Apple asks for (ES256, kept under an hour)."""
    return jwt.encode({"iss": settings.apns_team_id, "iat": int(now or time.time())},
                      settings.apns_key.replace("\\n", "\n"), algorithm="ES256",
                      headers={"kid": settings.apns_key_id})


def apns_payload(text: str, route: str) -> dict:
    return {"aps": {"alert": {"body": text}, "sound": "default"}, "route": route}


def send_apns(settings: Settings, token: str, text: str, route: str) -> str:
    """"sent", "gone" (Apple no longer knows the phone) or "failed"."""
    bearer = _cached(f"apns:{settings.apns_team_id}:{settings.apns_key_id}",
                     lambda: apns_jwt(settings), 50 * 60)
    host = APNS_SANDBOX_HOST if settings.apns_sandbox else APNS_HOST
    with httpx.Client(http2=True, timeout=_TIMEOUT) as client:
        r = client.post(f"{host}/3/device/{token}", json=apns_payload(text, route), headers={
            "authorization": f"bearer {bearer}", "apns-topic": settings.apns_topic,
            "apns-push-type": "alert", "apns-priority": "10"})
    if r.status_code == 200:
        return "sent"
    reason = _json(r).get("reason", "")
    if r.status_code == 410 or reason in ("BadDeviceToken", "DeviceTokenNotForTopic", "Unregistered"):
        return "gone"
    logger.warning("Apple refused a notification: %s %s", r.status_code, reason)
    return "failed"


# ------------------------------------------------------------------ Google


def google_assertion(account: dict, scope: str, now: float | None = None) -> str:
    """The signed request for an access token (Google's service-account flow)."""
    iat = int(now or time.time())
    return jwt.encode({"iss": account["client_email"], "scope": scope,
                       "aud": account.get("token_uri") or "https://oauth2.googleapis.com/token",
                       "iat": iat, "exp": iat + 3600},
                      account["private_key"], algorithm="RS256",
                      headers={"kid": account.get("private_key_id", "")} if account.get("private_key_id")
                      else None)


def google_access_token(account: dict, scope: str) -> str:
    def make() -> str:
        r = httpx.post(account.get("token_uri") or "https://oauth2.googleapis.com/token",
                       data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                             "assertion": google_assertion(account, scope)}, timeout=_TIMEOUT)
        r.raise_for_status()
        token = _json(r).get("access_token")
        if not token:
            raise ValueError("no access token from Google")
        return str(token)

    return _cached(f"google:{scope}:{account['client_email']}", make, 50 * 60)


def fcm_message(token: str, text: str, route: str) -> dict:
    return {"message": {"token": token, "notification": {"body": text},
                        "data": {"route": route},
                        "android": {"notification": {"channel_id": "coach"}}}}


def send_fcm(settings: Settings, account: dict, token: str, text: str, route: str) -> str:
    """"sent", "gone" (Google no longer knows the phone) or "failed"."""
    host = (settings.fcm_host or FCM_HOST).rstrip("/")
    r = httpx.post(f"{host}/v1/projects/{account['project_id']}/messages:send",
                   json=fcm_message(token, text, route),
                   headers={"authorization": f"Bearer {google_access_token(account, FCM_SCOPE)}"},
                   timeout=_TIMEOUT)
    if r.status_code == 200:
        return "sent"
    error = _json(r).get("error") or {}
    status = error.get("status", "") if isinstance(error, dict) else ""
    if r.status_code == 404 or status == "UNREGISTERED":
        return "gone"
    logger.warning("Google refused a notification: %s %s", r.status_code, status)
    return "failed"


def _json(r: httpx.Response) -> dict:
    try:
        body = r.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


# ------------------------------------------------------------------ the app on screen

# Whether the app is on their screen, for `reply_ready` only. Process local, like the
# coach's typing line (app.coach.turn_status): it lives for one chat turn, and a copy that
# doesn't know just sends nothing.
_hidden: dict[str, datetime] = {}
_hidden_lock = threading.Lock()


def app_visible(user_id: str, visible: bool, now: datetime | None = None) -> None:
    with _hidden_lock:
        if visible:
            _hidden.pop(user_id, None)
        else:
            _hidden[user_id] = now or datetime.now(UTC)


def left_during(user_id: str, since: datetime) -> bool:
    """Did they leave the app after `since` and not come back?"""
    with _hidden_lock:
        at = _hidden.get(user_id)
    return at is not None and at >= since


def reply_ready(settings: Settings, repo: Repository, user_id: str, *, plan_changed: bool,
                started: datetime, now: datetime | None = None) -> bool:
    """They left the app while the coach worked on their message: say it's done."""
    if not left_during(user_id, started):
        return False
    from app import i18n

    user = repo.get_user_model(user_id)
    with i18n.use(user.locale):
        text = i18n._("Your new week is ready.") if plan_changed else i18n._("Your coach replied.")
    return notify_now(settings, repo, user_id, text, route="/coach", now=now)
