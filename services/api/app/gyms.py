"""Gyms where a member travels to, from Google Maps, and the one that suits them best.

The days-away sheet asks for them when someone says they'll train at a gym there. Google
gets the address (or the town) and the language, nothing about who asks. Its terms shape the
rest: what it answers is shown under its name and never stored, its list keeps its order,
and the coach's model never sees it. Our pick among them is marked, with what it is based on.

The pick is the nearest gym that is open for the workouts planned on those days and rated
well. Google says nothing about what is inside a gym, so neither do we.

Without a key (GOOGLE_PLACES_API_KEY), or when Google doesn't answer, there are none and
the app keeps its link to Google Maps.
"""

from __future__ import annotations

import logging
import math
from datetime import date

import httpx
from pydantic import BaseModel

from app.coach import training_time
from app.models import Plan, SessionStatus

logger = logging.getLogger(__name__)

FEATURE = "travel_gyms"

GOOGLE = "https://places.googleapis.com/v1/places:"
FIELDS = ("places.displayName,places.shortFormattedAddress,places.googleMapsUri,"
          "places.businessStatus,places.location,places.types,places.regularOpeningHours.periods,"
          "places.rating,places.userRatingCount")
SHOWN = 3
#: How far around the address to look (metres).
AROUND = 10_000
#: Rated well: at least this, by enough people for it to mean something.
GOOD_RATING, ENOUGH_RATINGS = 4.0, 20
#: How long the gym has to stay open once they start.
STAY_MINUTES = 60
#: Google's types for a town, a region or a country: too wide to say what is near.
_AREAS = frozenset({"locality", "political", "country", "postal_code", "administrative_area_level_1",
                    "administrative_area_level_2"})
_WEEK = 7 * 24 * 60


class Gym(BaseModel):
    name: str
    address: str
    url: str
    #: In a straight line from where they stay. None: only the town is known.
    metres: int | None = None
    #: Open for the workouts planned there. None: not known.
    open: bool | None = None
    #: The one that suits them best, at most one.
    best: bool = False


class Suggestion(BaseModel):
    name: str
    detail: str
    text: str


def workout_times(plan: Plan | None, usual: object, start: date, end: date) -> list[tuple[int, int | None]]:
    """(weekday, minute they usually start or None) of each workout planned on those days."""
    out = []
    for s in plan.all_sessions() if plan else []:
        if start <= s.date <= end and s.status == SessionStatus.planned:
            window = training_time.start_on(usual, s.date)
            out.append((s.date.isoweekday() % 7, window[0] if window else None))
    return out


def _ask(key: str, what: str, body: dict, fields: str, url: str) -> dict:
    """Google's answer, {} when there is none. The kind of error only is logged: where
    someone travels stays out of the logs."""
    try:
        r = httpx.post(url + what, json=body, timeout=5.0,
                       headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": fields})
        r.raise_for_status()
        answer = r.json()
        return answer if isinstance(answer, dict) else {}
    except (httpx.HTTPError, ValueError) as exc:
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else ""
        logger.warning("%s failed (%s %s)", what, type(exc).__name__, status)
        return {}


def suggest(key: str, text: str, language: str, url: str = GOOGLE) -> list[Suggestion]:
    """Addresses and places that match what they typed so far."""
    found = _ask(key, "autocomplete", {"input": text, "languageCode": language},
                 "suggestions.placePrediction.text.text,suggestions.placePrediction.structuredFormat", url)
    out = []
    for s in found.get("suggestions", []):
        p = s.get("placePrediction", {})
        parts = p.get("structuredFormat", {})
        whole = p.get("text", {}).get("text", "")
        if whole:
            out.append(Suggestion(name=parts.get("mainText", {}).get("text", whole),
                                  detail=parts.get("secondaryText", {}).get("text", ""), text=whole))
    return out


def _spot(key: str, address: str, language: str, url: str) -> tuple[float, float] | None:
    """Where an address is. None when it isn't found, or is a whole town."""
    found = _ask(key, "searchText", {"textQuery": address, "languageCode": language, "pageSize": 1},
                 "places.location,places.types", url).get("places", [])
    if not found or _AREAS & set(found[0].get("types", [])) or "location" not in found[0]:
        return None
    return found[0]["location"].get("latitude", 0.0), found[0]["location"].get("longitude", 0.0)


def _metres(a: tuple[float, float], b: tuple[float, float]) -> int:
    (la, lo), (lb, lp) = ((math.radians(x), math.radians(y)) for x, y in (a, b))
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin((lp - lo) / 2) ** 2
    return round(2 * 6_371_000 * math.asin(math.sqrt(h)))


def _open_for(periods: list[dict], times: list[tuple[int, int | None]]) -> bool | None:
    """Whether it is open for every workout: at their usual hour, or that day at all when
    the hour isn't known. None: no opening hours, or no workout there."""
    if not periods or not times:
        return None
    if any("close" not in p for p in periods):
        return True  # always open: one period that never closes

    def minute(point: dict) -> int:
        return point.get("day", 0) * 1440 + point.get("hour", 0) * 60 + point.get("minute", 0)

    spans = []
    for p in periods:
        start = minute(p["open"])
        spans.append((start, start + ((minute(p["close"]) - start) % _WEEK or _WEEK)))

    def covered(day: int, at: int | None) -> bool:
        if at is None:
            return any(start // 1440 == day for start, _ in spans)
        t = day * 1440 + at
        return any(start <= x and x + STAY_MINUTES <= end for start, end in spans for x in (t, t + _WEEK))

    return all(covered(day, at) for day, at in times)


def search(key: str, place: str, address: str, language: str, times: list[tuple[int, int | None]],
           url: str = GOOGLE) -> list[Gym]:
    """Up to `SHOWN` open gyms: around `address`, nearest first and with our pick in front, or
    in the town `place` as Google lists them when the address says no more than a town."""
    where = address or place
    spot = _spot(key, address, language, url) if address else None
    gym = {"includedType": "gym", "strictTypeFiltering": True, "languageCode": language, "pageSize": 20}
    found: list[dict] = []
    if spot:
        centre = {"latitude": spot[0], "longitude": spot[1]}
        found = _ask(key, "searchText", {
            **gym, "textQuery": "gym", "rankPreference": "DISTANCE",
            "locationBias": {"circle": {"center": centre, "radius": AROUND}}}, FIELDS, url).get("places", [])
    if not found:
        spot = None
        found = _ask(key, "searchText", {**gym, "textQuery": f"gym in {where}"}, FIELDS, url).get("places", [])
    gyms: list[Gym] = []
    rated: list[bool] = []
    for p in found:
        name, link = p.get("displayName", {}).get("text"), p.get("googleMapsUri")
        # A hotel's own gym is for its guests.
        if not name or not link or p.get("businessStatus") != "OPERATIONAL" or "lodging" in p.get("types", []):
            continue
        at = p.get("location", {})
        gyms.append(Gym(
            name=name, address=p.get("shortFormattedAddress", ""), url=link,
            metres=_metres(spot, (at.get("latitude", 0.0), at.get("longitude", 0.0))) if spot and at else None,
            open=_open_for(p.get("regularOpeningHours", {}).get("periods", []), times)))
        rated.append(p.get("rating", 0) >= GOOD_RATING and p.get("userRatingCount", 0) >= ENOUGH_RATINGS)
    fits = [g for g, good in zip(gyms, rated, strict=True)
            if good and g.metres is not None and (g.open or not times)]
    if not fits:
        return gyms[:SHOWN]
    best = min(fits, key=lambda g: g.metres or 0)
    best.best = True
    return [best, *(g for g in gyms if g is not best)][:SHOWN]
