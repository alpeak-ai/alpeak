"""Settings: emails from the coach can be turned off, without touching the language."""

from __future__ import annotations

from .harness import Scenario


def test_settings_turn_coach_emails_off_without_touching_the_language(scenario):
    s: Scenario = scenario("steady_intermediate")
    r = s.client.put("/me/settings", json={"locale": "fr"})
    assert r.status_code == 200 and r.json()["coach_emails"] is True
    r = s.client.put("/me/settings", json={"coach_emails": False})
    assert r.json()["coach_emails"] is False and r.json()["locale"] == "fr"
    assert s.client.get("/me/settings").json()["coach_emails"] is False
    # An older app sends only the language: the choice stays.
    s.client.put("/me/settings", json={"locale": "en"})
    assert s.client.get("/me/settings").json()["coach_emails"] is False
