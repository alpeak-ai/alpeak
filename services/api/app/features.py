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
* `Feature.works` says where it works and since which version. An app runs a feature when
  the version of its screens is new enough: a phone only gets screens its store app can
  run, so that one number covers the phone-only parts too. `apps_have_it` and `where` read it.
* Checked on each use, read from the database: every copy of the API agrees at once
  (rolling deploys, AGENTS.md rule 7).
"""

from __future__ import annotations

import logging
import os
from dataclasses import asdict, dataclass, field
from datetime import UTC, timedelta
from typing import Any, Literal

from app import clock, i18n
from app.data.repository import Repository
from app.models import AppClient, FeatureSwitches, utcnow

logger = logging.getLogger("alpeak.features")

Mode = Literal["on", "off", "admins"]
MODES: tuple[Mode, ...] = ("on", "off", "admins")

_ON = ("1", "true", "on", "yes", "everyone")
_OFF = ("0", "false", "off", "no", "")


@dataclass(frozen=True)
class Works:
    """The first version that has the feature on each platform: a version, "next" (the
    release it ships in; scripts/version.py writes the number then), "" for any version,
    None where it doesn't exist."""

    web: str | None = ""
    ios: str | None = ""
    android: str | None = ""


@dataclass(frozen=True)
class Feature:
    id: str
    name: str  # for admins, translated when shown (N_)
    description: str  # one line for admins: what the member gets
    default: Mode = "on"
    works: Works = field(default=Works())
    # Older environment variables that set the default, read after FEATURE_<ID>.
    env: tuple[str, ...] = field(default=())


FEATURES: tuple[Feature, ...] = (
    Feature(
        "calendar_feed",
        i18n.N_("Calendar"),
        i18n.N_("Workouts in their calendar through a private link, and the coach working around their phone calendar."),
        default="off",
        works=Works(ios="2.4.0", android="2.4.0"),
    ),
    Feature(
        "life_stretches",
        i18n.N_("Sick and busy stretches"),
        i18n.N_("“I'm sick” keeps everything quiet until they're better, then eases them back in. “Busy for a few weeks” drops to a couple of short workouts a week until they go back to full training."),
        default="admins",
        works=Works(web="2.7.0", ios="2.7.0", android="2.7.0"),
    ),
    Feature(
        "welcome_back",
        i18n.N_("Welcome back"),
        i18n.N_("After a week or more without a workout, Today offers to pick the plan up where they stopped, with a short, easier workout first. Nothing is moved or asked while they're away."),
        default="admins",
        works=Works(web="2.14.0", ios="2.14.0", android="2.14.0"),
    ),
    Feature(
        "good_days",
        i18n.N_("Harder on good days"),
        i18n.N_("After a good night with good recovery in their health data, today's workout gets a little harder: one more set on its first exercise."),
        default="admins",
        works=Works(web="2.8.0"),
    ),
    Feature(
        "photo_log",
        i18n.N_("Log from a photo"),
        i18n.N_("A photo of their gym notes or a machine's screen, sent in chat: the coach reads it and logs the workout."),
        default="admins",
        works=Works(web="2.8.0", ios="2.9.0", android="2.8.0"),
    ),
    Feature(
        "morning_nudge",
        i18n.N_("Morning nudge"),
        i18n.N_("On a workout day, a morning notification with today's workout, and a line on Today about last night's sleep and recovery. Members who turned off “Questions from your coach” don't get it."),
        default="admins",
        works=Works(web="2.8.0"),
    ),
    Feature(
        "health_save",
        i18n.N_("Save workouts to Apple Health"),
        i18n.N_("Workouts done live in Alpeak are saved to Apple Health or Health Connect on their phone, so they show up and count there too. Part of a membership."),
        default="admins",
        works=Works(web=None, ios="2.8.0", android="2.8.0"),
    ),
    Feature(
        "lock_screen_rest",
        i18n.N_("Rest timer on the lock screen"),
        i18n.N_("In the phone app, the rest between two sets counts down on the lock screen, with the next set under it."),
        default="admins",
        works=Works(web=None, ios="2.8.0", android="2.8.0"),
    ),
    Feature(
        "workout_banner",
        i18n.N_("Workout banner"),
        i18n.N_("Leaving the live workout with its down arrow keeps it going: a banner at the top of the app shows the exercise or the rest with its countdown, and a tap goes back to it."),
        default="admins",
        works=Works(web="2.17.0", ios="2.17.0", android="2.17.0"),
    ),
    Feature(
        "garmin_watch",
        i18n.N_("Garmin watch app"),
        i18n.N_("With the Alpeak app on their Garmin watch, they do the whole workout from the watch, with or without the phone nearby."),
        default="admins",
        works=Works(web=None, ios=None, android="2.11.0"),
    ),
    Feature(
        "walks",
        i18n.N_("Walks on the plan"),
        i18n.N_("Goals like health, fitness and losing weight get a few brisk walks a week on their plan, ticked off by hand or by the walk their phone recorded. The minutes grow with what they really did."),
        default="admins",
        works=Works(web="2.9.0", ios="2.9.0", android="2.9.0"),
    ),
    Feature(
        "mobility_routine",
        i18n.N_("Mobility programme"),
        i18n.N_("Setup offers one more goal, “Improve mobility”. Their programme is then a few gentle minutes on the days they choose, for wherever they feel stiff or sore. What feels good to them comes back more often, and how it feels after shapes the next one. Everyone else sees nothing new."),
        default="admins",
        works=Works(web="2.14.0", ios="2.14.0", android="2.14.0"),
    ),
    Feature(
        "new_look",
        i18n.N_("New look"),
        i18n.N_("A mountain on the main screens shows how far they are in their plan, and a 3D figure they can turn with a finger shows each exercise. The first screen, before sign-in, changes once it's released to everyone."),
        default="admins",
        works=Works(web="2.8.0", ios="2.8.0", android="2.8.0"),
    ),
    Feature(
        "travel_gyms",
        i18n.N_("Gyms when they travel"),
        i18n.N_("When they say they'll train at a gym on a trip, the app lists a few near where they stay (the address from their calendar, or typed) and marks the best for their workouts, and Today has a link to the gyms near them while they're there. The list needs a Google Maps key on the server; without one they get a link to Google Maps."),
        default="admins",
        works=Works(web="2.12.0", ios="2.12.0", android="2.12.0"),
    ),
    Feature(
        "invite_friends",
        i18n.N_("Invite a friend"),
        i18n.N_("Members get a link to send to a friend, in Settings and when they finish a plan. Once the friend has trained on 3 different days, both get a free month (at most 2 a year for inviting). Only where payments are on."),
        default="admins",
        works=Works(web="2.16.0", ios="2.16.0", android="2.16.0"),
    ),
    Feature(
        "progress_moment",
        i18n.N_("How far you've come"),
        i18n.N_("About once a month, after a workout and only when something went up, a screen shows what they've done since they started and how much stronger they got, then puts what comes next in their plan, with Undo. It takes the place of “Review my progress” on Plan."),
        default="admins",
        works=Works(web="2.17.0", ios="2.17.0", android="2.17.0"),
    ),
    Feature(
        "rate_sets",
        i18n.N_("Too easy or too hard, after any set"),
        i18n.N_("In the rest after a set, they can say it was too easy or too hard: the exercise's next sets get heavier or lighter, and a hard set gets a longer rest. Members who turned off “Questions after sets” don't see it."),
        default="admins",
        works=Works(web="2.17.0", ios="2.17.0", android="2.17.0"),
    ),
    Feature(
        "pause_workout",
        i18n.N_("Pause a workout"),
        i18n.N_("A pause button in the live workout stops the clock and any countdown until they go on."),
        default="admins",
        works=Works(web="2.17.0", ios="2.17.0", android="2.17.0"),
    ),
    Feature(
        "next_plan_preview",
        i18n.N_("What's in the next plan"),
        i18n.N_("In the last week of a plan, Today and Plan show what comes next: when it starts, the new exercises and where their weights are heading. It follows what they do and say until the plan is built."),
        default="admins",
        works=Works(web="2.19.0", ios="2.19.0", android="2.19.0"),
    ),
    Feature(
        "add_weight",
        i18n.N_("Add weight to bodyweight exercises"),
        i18n.N_("On bodyweight exercises often done with a weight (Russian twist, pull-up, push-up), “Add weight” opens a weight box. The weight is kept for next time."),
        default="admins",
        works=Works(web="2.17.0", ios="2.17.0", android="2.17.0"),
    ),
    Feature(
        "pair_equipment",
        i18n.N_("Equipment for back-to-back exercises"),
        i18n.N_("Before two exercises done back to back, the live workout shows the equipment both of them take, with the weights, while there is still time to fetch it."),
        default="admins",
        works=Works(web="2.20.0", ios="2.20.0", android="2.20.0"),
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


# --- Where it works ---------------------------------------------------------------------------

def _recent(a: AppClient) -> bool:
    from app.versions import ACTIVE_DAYS

    seen = a.seen_at if a.seen_at.tzinfo else a.seen_at.replace(tzinfo=UTC)
    return clock.now() - seen <= timedelta(days=ACTIVE_DAYS)


def _has(works: Works, a: AppClient) -> bool:
    from app.version import app_version
    from app.versions import newer

    since = getattr(works, a.platform)
    if since == "next":  # a build that isn't released yet: the apps of that same build
        since = app_version()
    return since is not None and not newer(since, a.bundle_version)


def apps_have_it(f: Feature, repo: Repository, user_id: str) -> bool:
    """Every app they used lately, where the feature exists, is new enough for it."""
    if f.works.ios == f.works.android == "":  # and the website always runs the release
        return True
    apps = [a for p, since in asdict(f.works).items()
            if since is not None and (a := repo.get_app_client(user_id, p)) and _recent(a)]
    return bool(apps) and all(_has(f.works, a) for a in apps)


def _store_build(since: str, builds: list[str]) -> str:
    """The store app that brings `since`: the first one built from then on. Without one, the
    newest: it takes later releases by itself."""
    from app.versions import newer

    return next((b for b in builds if not newer(since, b)), builds[-1] if builds else since)


def where(works: Works, facts: dict[str, Any]) -> list[dict[str, Any]]:
    """For admins, where something that works since `works` stands, per platform (`facts`:
    versions.outside_facts):

    * `since`: the first version with it, None when it doesn't exist there or has none yet;
    * `build`: the store app it needs there, None when any will do;
    * `state`: `none` (doesn't exist there), `next` (comes with the next release), `live`,
      or where that app stands: app.stores' own word for it (`review`...), `testing` (on a
      test track, not sent for review), `unsent`, `not_live` when its review can't be seen,
      or `unknown` when the store wasn't read;
    * `holds`: releasing the feature now would leave people there without it. A store nobody
      can get the app from yet holds nothing back."""
    from app.versions import newer, version_key

    builds = facts.get("phone_builds") or []
    out = []
    for platform, since in asdict(works).items():
        store = facts.get(platform)
        build, state = None, "live"
        if since is None or since == "next":
            state = since or "none"
        elif since and platform != "web" and not store:
            state = "unknown"
        elif store and (since or not store["live"]):  # the website always runs the release
            coming, tested = store["next"], [t["version"] for t in store["tests"]]
            # In any version, but the app isn't in the store: the first one to get there.
            build = _store_build(since, builds) if since else (
                coming["version"] if coming else max(tested, key=version_key, default=None))
            if build is None or not store["live"] or newer(build, store["live"]):
                state = coming["state"] if coming and build and not newer(build, coming["version"]) else "unsent"
                if state in ("unsent", "draft") and build and any(not newer(build, v) for v in tested):
                    state = "testing"
                elif state == "unsent" and not store["sees_review"]:
                    state = "not_live"
        holds = state == "next" or state not in ("none", "live", "unknown") and bool(store and store["live"])
        out.append({"platform": platform, "since": since if since != "next" else None, "build": build,
                    "state": state, "holds": holds})
    return out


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
