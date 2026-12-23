"""Gyms in the town a member travels to, from Google Maps.

The days-away sheet asks for them when someone says they'll train at a gym there. Google
gets the town and the language, nothing about who asks. Its terms shape the rest: what it
answers is shown under its name and never stored, and the coach's model never sees it.

Without a key (GOOGLE_PLACES_API_KEY), or when Google doesn't answer, there are none and
the app keeps its link to Google Maps.
"""

from __future__ import annotations

import logging

import httpx
from pydantic import BaseModel

logger = logging.getLogger(__name__)

FEATURE = "travel_gyms"

URL = "https://places.googleapis.com/v1/places:searchText"
#: These fields only: ratings, opening hours or websites put every search in a dearer tier.
FIELDS = "places.displayName,places.shortFormattedAddress,places.googleMapsUri,places.businessStatus"
SHOWN = 3


class Gym(BaseModel):
    name: str
    address: str
    url: str


def search(key: str, place: str, language: str, url: str = URL) -> list[Gym]:
    """Up to `SHOWN` open gyms in `place`, in Google's order."""
    body = {"textQuery": f"gym in {place}", "includedType": "gym", "strictTypeFiltering": True,
            "languageCode": language, "pageSize": 10}
    try:
        r = httpx.post(url, json=body, timeout=5.0,
                       headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": FIELDS})
        r.raise_for_status()
        found = r.json().get("places", [])
        return [Gym(name=p["displayName"]["text"], address=p.get("shortFormattedAddress", ""),
                    url=p["googleMapsUri"])
                for p in found if p.get("businessStatus") == "OPERATIONAL"][:SHOWN]
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        # The kind of error only: where someone travels stays out of the logs.
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else ""
        logger.warning("gym search failed (%s %s)", type(exc).__name__, status)
        return []
