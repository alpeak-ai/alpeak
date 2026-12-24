"""Gyms where a member travels to (app/gyms.py), against a local server that answers
the way Google's documentation says (no key here, so Google itself is not asked)."""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app import features, gyms
from app.coach import away
from tests.test_calendar_read import client  # noqa: F401


def _place(name: str, status: str = "OPERATIONAL", **more) -> dict:
    return {"displayName": {"text": name}, "googleMapsUri": f"https://maps.google.com/?cid={name}",
            "businessStatus": status, **more}


@pytest.fixture
def google():
    """(its address, what it was asked, what it answers: status and body)."""
    asked: list[tuple[dict, dict]] = []
    answer: list = [200, {}]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            asked.append((dict(self.headers.items()), json.loads(body)))
            self.send_response(answer[0])
            self.end_headers()
            # A list of answers: one for each call, in order.
            many = isinstance(answer[1], list) and answer[1]
            self.wfile.write(json.dumps(answer[1][len(asked) - 1] if many else answer[1]).encode())

        def log_message(self, *_args) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/", asked, answer
    server.shutdown()
    server.server_close()


#: 100 m north is about 0.0009 degrees.
HOTEL = {"location": {"latitude": 38.71, "longitude": -9.14}, "types": ["hotel", "lodging"]}
EVERY_DAY = [{"open": {"day": d, "hour": 7, "minute": 0}, "close": {"day": d, "hour": 21, "minute": 0}}
             for d in range(7)]
MORNINGS = [{"open": {"day": d, "hour": 7, "minute": 0}, "close": {"day": d, "hour": 12, "minute": 0}}
            for d in range(7)]


def _gym(name: str, metres: int, periods: list | None = None, rating: float = 4.6, count: int = 200,
         **more) -> dict:
    return _place(name, location={"latitude": 38.71 + metres * 0.000009, "longitude": -9.14},
                  rating=rating, userRatingCount=count,
                  **({"regularOpeningHours": {"periods": periods}} if periods else {}), **more)


def test_in_a_town_the_list_is_googles_and_no_gym_is_marked(google):
    url, asked, answer = google
    answer[1] = {"places": [
        _place("One", shortFormattedAddress="Rua A 1"), _place("Shut", "CLOSED_PERMANENTLY"),
        _place("Two"), _place("Hotel's own", types=["gym", "lodging"]), _place("Three"), _place("Four")]}
    found = gyms.search("k", "Lisbon", "", "fr", [], url)
    assert [g.name for g in found] == ["One", "Two", "Three"]
    assert (found[0].address, found[1].address) == ("Rua A 1", "")
    assert not any(g.best or g.metres is not None for g in found)
    headers, body = asked[0]
    assert body["textQuery"] == "gym in Lisbon" and body["languageCode"] == "fr"
    sent = {k.lower(): v for k, v in headers.items()}
    assert sent["x-goog-api-key"] == "k" and sent["x-goog-fieldmask"] == gyms.FIELDS


TUESDAY_EVENING = [(2, 18 * 60 + 30)]


def test_the_best_is_the_nearest_open_when_they_train_and_well_rated(google):
    url, asked, answer = google
    answer[1] = [{"places": [HOTEL]}, {"places": [
        _gym("Mornings only", 100, MORNINGS), _gym("Badly rated", 200, EVERY_DAY, rating=3.1),
        _gym("Three ratings", 300, EVERY_DAY, count=3), _gym("The one", 600, EVERY_DAY),
        _gym("Further", 900, EVERY_DAY)]}]
    found = gyms.search("k", "Lisbon", "Hotel Sol, Lisbon", "en", TUESDAY_EVENING, url)
    # Ours in front, then Google's own order.
    assert [(g.name, g.best, g.open) for g in found] == [
        ("The one", True, True), ("Mornings only", False, False), ("Badly rated", False, True)]
    assert found[0].metres is not None and abs(found[0].metres - 600) < 5
    assert [b["textQuery"] for _, b in asked] == ["Hotel Sol, Lisbon", "gym"]
    assert asked[1][1]["locationBias"]["circle"]["center"] == HOTEL["location"]


def test_no_gym_is_marked_when_none_is_open_or_its_hours_are_unknown(google):
    url, _asked, answer = google
    answer[1] = [{"places": [HOTEL]}, {"places": [_gym("Mornings", 100, MORNINGS), _gym("Who knows", 200)]}]
    found = gyms.search("k", "", "Hotel Sol", "en", TUESDAY_EVENING, url)
    assert [(g.name, g.open, g.best) for g in found] == [("Mornings", False, False), ("Who knows", None, False)]


def test_an_address_that_is_a_whole_town_says_no_distance(google):
    url, asked, answer = google
    answer[1] = [{"places": [{**HOTEL, "types": ["locality", "political"]}]}, {"places": [_gym("One", 100)]}]
    found = gyms.search("k", "", "Lisbon", "en", [], url)
    assert [(g.name, g.metres, g.best) for g in found] == [("One", None, False)]
    assert asked[1][1]["textQuery"] == "gym in Lisbon"


@pytest.mark.parametrize(("periods", "times", "expected"), [
    ([{"open": {"day": 0, "hour": 0, "minute": 0}}], [(3, 60)], True),  # never closes
    ([{"open": {"day": 6, "hour": 6}, "close": {"day": 0, "hour": 2}}], [(0, 30)], True),  # past midnight
    ([{"open": {"day": 6, "hour": 6}, "close": {"day": 0, "hour": 2}}], [(0, 90)], False),  # closes too soon
    ([{"open": {"day": 2, "hour": 9}, "close": {"day": 2, "hour": 12}}], [(2, None)], True),
    ([{"open": {"day": 2, "hour": 9}, "close": {"day": 2, "hour": 12}}], [(2, None), (3, None)], False),
    (EVERY_DAY, [], None), ([], TUESDAY_EVENING, None),
])
def test_open_for_every_workout_there(periods, times, expected):
    assert gyms._open_for(periods, times) is expected


def test_the_workouts_are_those_planned_on_the_trip():
    from tests.test_away_mode import _plan

    plan = _plan(3)
    first, second = plan.all_sessions()[:2]
    usual = {"weekdays": "18:30-19:30", "weekend": "09:00-10:00"}
    times = gyms.workout_times(plan, usual, first.date, second.date)
    assert times == [(s.date.isoweekday() % 7, 540 if s.date.weekday() >= 5 else 1110) for s in (first, second)]
    assert gyms.workout_times(plan, None, first.date, first.date) == [(first.date.isoweekday() % 7, None)]


def test_addresses_as_they_type(google):
    url, asked, answer = google
    answer[1] = {"suggestions": [
        {"placePrediction": {"text": {"text": "Hotel Sol, Rua A, Lisbon"}, "structuredFormat": {
            "mainText": {"text": "Hotel Sol"}, "secondaryText": {"text": "Rua A, Lisbon"}}}},
        {"queryPrediction": {"text": {"text": "hotels"}}}]}
    assert [s.model_dump() for s in gyms.suggest("k", "hotel s", "en", url)] == [
        {"name": "Hotel Sol", "detail": "Rua A, Lisbon", "text": "Hotel Sol, Rua A, Lisbon"}]
    assert asked[0][1] == {"input": "hotel s", "languageCode": "en"}


@pytest.mark.parametrize(("status", "body"), [
    (403, {"error": {"message": "bad key"}}), (200, {}), (200, []), (200, {"places": [{}]}),
])
def test_no_answer_is_no_gyms_and_the_address_is_not_logged(google, caplog, status, body):
    url, _asked, answer = google
    answer[:] = [status, body]
    with caplog.at_level(logging.DEBUG, logger="app.gyms"):
        assert gyms.search("k", "Lisbon", "Hotel Sol", "en", [], url) == []
        assert gyms.suggest("k", "Hotel Sol", "en", url) == []
    assert "Lisbon" not in caplog.text and "Hotel" not in caplog.text


def test_only_behind_its_switch_and_never_without_a_key(client):  # noqa: F811
    from app.container import get_container

    repo = get_container().repo
    features.set_everyone(repo, gyms.FEATURE, "off")
    assert client.post("/me/gyms", json={"place": "Lisbon"}).status_code == 404
    assert client.post("/me/places", json={"text": "Hotel"}).status_code == 404
    features.set_everyone(repo, gyms.FEATURE, "on")
    r = client.post("/me/gyms", json={"place": "Lisbon"})
    assert r.status_code == 200 and r.json() == {"gyms": [], "at": []}
    assert client.post("/me/gyms", json={}).status_code == 422
    assert client.post("/me/places", json={"text": "Hotel"}).json() == {"places": []}


def test_a_day_of_searches_ends(client, monkeypatch):  # noqa: F811
    from app.coach.turn_limits import DailyBudget
    from app.container import get_container

    c = get_container()
    features.set_everyone(c.repo, gyms.FEATURE, "on")
    monkeypatch.setattr(c.settings, "google_places_api_key", "k")
    monkeypatch.setattr(gyms, "search", lambda *_a: [])
    monkeypatch.setattr(c, "gym_searches", DailyBudget(1, "Enough for today."))
    assert client.post("/me/gyms", json={"place": "Lisbon"}).status_code == 200
    assert client.post("/me/gyms", json={"place": "Lisbon"}).status_code == 429


def test_a_gym_is_an_answer_like_the_others():
    assert "full_gym" in away.KIT_CHOICES
    assert "barbell" in away.equipment_for("full_gym")
    assert all(away.kit_label(k) != k for k in away.KIT_CHOICES)
