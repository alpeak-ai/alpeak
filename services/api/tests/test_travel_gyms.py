"""Gyms in the town a member travels to (app/gyms.py), against a local server that answers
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
            self.wfile.write(json.dumps(answer[1]).encode())

        def log_message(self, *_args) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", asked, answer
    server.shutdown()
    server.server_close()


def test_the_first_three_open_gyms_come_back(google):
    url, asked, answer = google
    answer[1] = {"places": [
        _place("One", shortFormattedAddress="Rua A 1"), _place("Shut", "CLOSED_PERMANENTLY"),
        _place("Two"), _place("Three"), _place("Four")]}
    found = gyms.search("k", "Lisbon", "fr", url)
    assert [g.name for g in found] == ["One", "Two", "Three"]
    assert (found[0].address, found[1].address) == ("Rua A 1", "")
    headers, body = asked[0]
    assert body["textQuery"] == "gym in Lisbon" and body["languageCode"] == "fr"
    # One more field (a rating, opening hours) makes every search dearer.
    sent = {k.lower(): v for k, v in headers.items()}
    assert sent["x-goog-api-key"] == "k"
    assert sent["x-goog-fieldmask"] == gyms.FIELDS


@pytest.mark.parametrize(("status", "body"), [
    (403, {"error": {"message": "bad key"}}), (200, {}), (200, []), (200, {"places": [{}]}),
])
def test_no_answer_is_no_gyms_and_the_town_is_not_logged(google, caplog, status, body):
    url, _asked, answer = google
    answer[:] = [status, body]
    with caplog.at_level(logging.DEBUG, logger="app.gyms"):
        assert gyms.search("k", "Lisbon", "en", url) == []
    assert "Lisbon" not in caplog.text


def test_only_behind_its_switch_and_never_without_a_key(client):  # noqa: F811
    from app.container import get_container

    repo = get_container().repo
    features.set_everyone(repo, gyms.FEATURE, "off")
    assert client.post("/me/gyms", json={"place": "Lisbon"}).status_code == 404
    features.set_everyone(repo, gyms.FEATURE, "on")
    r = client.post("/me/gyms", json={"place": "Lisbon"})
    assert r.status_code == 200 and r.json() == {"gyms": []}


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
