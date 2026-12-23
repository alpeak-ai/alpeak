"""Feature switches: turn a substantial feature on or off for everyone or for one member,
from the Admin page, without a redeploy.

Each feature has a server default: the one written here, unless the environment sets
`FEATURE_<ID>` (e.g. FEATURE_CALENDAR_FEED=on) or one of the feature's older variables
(GARMIN_ENABLED). A default is "on", "off" or "admins" (only admins have it, to try it on
the live server before members do).

On top of that, an admin can set in Admin (stored in the database, app_config "features"):
* for everyone: on / off / admins, or back to the server default;
* for one member: on or off, or back to what everyone gets.

A member's own setting wins, then the setting for everyone, then the server default.

* `is_on(feature_id, user_id)` is the one check code makes.
* Features are registered here (`FEATURES`) and by the hosted service's add-ons
  (`app.hosted.features`, app/extensions.py).
* Checked on each use, read from the database: every copy of the API agrees at once
  (rolling deploys, AGENTS.md rule 7).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Literal

from app import i18n
from app.data.repository import Repository
from app.models import FeatureSwitches, utcnow

logger = logging.getLogger("alpeak.features")

Mode = Literal["on", "off", "admins"]
MODES: tuple[Mode, ...] = ("on", "off", "admins")

_ON = ("1", "true", "on", "yes", "everyone")
_OFF = ("0", "false", "off", "no", "")


@dataclass(frozen=True)
class Feature:
    id: str
    name: str  # for admins, translated when shown (N_)
    description: str  # one line for admins: what the member gets
    default: Mode = "on"
    # Older environment variables that set the default, read after FEATURE_<ID>.
    env: tuple[str, ...] = field(default=())


FEATURES: tuple[Feature, ...] = (
    Feature(
        "calendar_feed",
        i18n.N_("Calendar"),
        i18n.N_("Workouts in their calendar through a private link, and the coach working around their phone calendar."),
        default="off",
    ),
    Feature(
        "life_stretches",
        i18n.N_("Sick and busy stretches"),
        i18n.N_("“I'm sick” keeps everything quiet until they're better, then eases them back in. “Busy for a few weeks” drops to a couple of short workouts a week until they go back to full training."),
        default="admins",
    ),
    Feature(
        "good_days",
        i18n.N_("Harder on good days"),
        i18n.N_("After a good night with good recovery in their health data, today's workout gets a little harder: one more set on its first exercise."),
        default="admins",
    ),
    Feature(
        "photo_log",
        i18n.N_("Log from a photo"),
        i18n.N_("A photo of their gym notes or a machine's screen, sent in chat: the coach reads it and logs the workout."),
        default="admins",
    ),
    Feature(
        "morning_nudge",
        i18n.N_("Morning nudge"),
        i18n.N_("On a workout day, a morning notification naming today's workout, and a line on Today from last night's sleep and recovery. Off with Questions from your coach."),
        default="admins",
    ),
    Feature(
        "health_save",
        i18n.N_("Save workouts to Apple Health"),
        i18n.N_("Workouts done live in Alpeak are saved to Apple Health or Health Connect on their phone, so they show up and count there too. Part of a membership."),
        default="admins",
    ),
    Feature(
        "lock_screen_rest",
        i18n.N_("Rest timer on the lock screen"),
        i18n.N_("In the phone app, the rest between two sets counts down on the lock screen, with the next set under it."),
        default="admins",
    ),
    Feature(
        "walks",
        i18n.N_("Walks on the plan"),
        i18n.N_("Goals like health, fitness and losing weight get a few brisk walks a week on their plan, ticked off by hand or by the walk their phone recorded. The minutes grow with what they really did."),
        default="admins",
    ),
    Feature(
        "new_look",
        i18n.N_("New look"),
        i18n.N_("The mountain on Today, Plan, a finished workout and the first screen: the light follows the time of day, and the way up shows how far they are in their plan. Exercises are shown by a 3D figure that turns with a finger. The first screen changes once it's released to everyone."),
        default="admins",
    ),
)


def all_features() -> list[Feature]:
    from app import extensions

    seen = {f.id: f for f in FEATURES}
    for f in extensions.features():
        seen.setdefault(f.id, f)
    return list(seen.values())


def get(feature_id: str) -> Feature | None:
    return next((f for f in all_features() if f.id == feature_id), None)


def _parse(value: str) -> Mode | None:
    v = value.strip().lower()
    if v == "admins":
        return "admins"
    if v in _ON:
        return "on"
    if v in _OFF and v:
        return "off"
    return None


def server_default(f: Feature) -> Mode:
    """The default before anything set in Admin: FEATURE_<ID>, then the feature's older
    variables, then the code's. An empty older variable means off (GARMIN_ENABLED="")."""
    own = os.environ.get(f"FEATURE_{f.id.upper()}")
    if own is not None and _parse(own):
        return _parse(own) or f.default
    for name in f.env:
        value = os.environ.get(name)
        if value is not None:
            return _parse(value) or "off"
    return f.default


def _repo(repo: Repository | None) -> Repository:
    if repo is not None:
        return repo
    from app.container import get_container

    return get_container().repo


def switches(repo: Repository | None = None) -> FeatureSwitches:
    return _repo(repo).get_feature_switches() or FeatureSwitches()


def everyone_mode(f: Feature, sw: FeatureSwitches) -> Mode:
    stored = sw.everyone.get(f.id)
    return stored if stored in MODES else server_default(f)  # type: ignore[return-value]


def is_on(feature_id: str, user_id: str, repo: Repository | None = None) -> bool:
    """Whether `user_id` has the feature now."""
    f = get(feature_id)
    if f is None:
        raise KeyError(f"unknown feature {feature_id!r}")
    r = _repo(repo)
    sw = switches(r)
    own = sw.members.get(f.id, {}).get(user_id)
    if own is not None:
        return own
    mode = everyone_mode(f, sw)
    if mode == "admins":
        from app import roles

        return roles.is_admin(user_id, r)
    return mode == "on"


def on_for_everyone(feature_id: str, repo: Repository | None = None) -> bool:
    """Whether someone with no account yet has the feature."""
    f = get(feature_id)
    if f is None:
        raise KeyError(f"unknown feature {feature_id!r}")
    return everyone_mode(f, switches(repo)) == "on"


def for_user(user_id: str, repo: Repository | None = None) -> dict[str, bool]:
    r = _repo(repo)
    return {f.id: is_on(f.id, user_id, r) for f in all_features()}


def set_everyone(repo: Repository, feature_id: str, mode: Mode | None) -> FeatureSwitches:
    """None = back to the server default."""
    sw = switches(repo)
    if mode is None:
        sw.everyone.pop(feature_id, None)
    else:
        sw.everyone[feature_id] = mode
    sw.updated_at = utcnow()
    return repo.save_feature_switches(sw)


def set_member(repo: Repository, feature_id: str, user_id: str, on: bool | None) -> FeatureSwitches:
    """None = back to what everyone gets."""
    sw = switches(repo)
    members = sw.members.setdefault(feature_id, {})
    if on is None:
        members.pop(user_id, None)
    else:
        members[user_id] = on
    if not members:
        sw.members.pop(feature_id, None)
    sw.updated_at = utcnow()
    return repo.save_feature_switches(sw)


def forget(repo: Repository, user_id: str) -> None:
    """A deleted account: drop its own settings."""
    sw = repo.get_feature_switches()
    if sw is None or not any(user_id in m for m in sw.members.values()):
        return
    for fid in list(sw.members):
        sw.members[fid].pop(user_id, None)
        if not sw.members[fid]:
            del sw.members[fid]
    sw.updated_at = utcnow()
    repo.save_feature_switches(sw)
