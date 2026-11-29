"""Journey — "after setup, the app doesn't ask me again what I just told it" (DESIGN.md §7).

First outside tester (2026-11-29): right after setup, Today's "Needs you" and Profile's
Quick questions asked about their days, workout length and sex, all answered in setup
(sex as "Prefer not to say", days as "Any days"), from guesses the chat had made.
"""

from __future__ import annotations

from app.models import SINGLE_USER_ID, ProfileTrait, TraitSource, TraitStatus

from .harness import Scenario

ANSWERS = {
    "goal": ["lose_fat"], "experience": ["returning"], "activity": ["light"],
    "age": ["30_44"], "sex": ["unsaid"], "body": ["skip"],
    "days_per_week": ["2"], "training_days": ["any"],
    "session_minutes": ["30"], "kit": ["bands", "dumbbells"], "injuries": ["none"],
}


def test_after_a_full_setup_there_are_no_quick_questions(scenario):
    s: Scenario = scenario("home_light_kit")
    r = s.client.post("/chat", json={
        "message": "Here are my answers",
        "onboarding": {"kind": "form", "answers": ANSWERS},
    })
    assert r.status_code == 200, r.text
    # What chat guessed about the same things (as the analyzer used to store them).
    repo = s.container.repo
    for key, value in (("session_duration", 45), ("sessions_per_week", 3),
                       ("experience_level", "intermediate")):
        repo.save_trait(ProfileTrait(
            user_id=SINGLE_USER_ID, key=key, value=value,
            source=TraitSource.inferred_chat, confidence=0.6, status=TraitStatus.candidate,
        ))
    s.build_from_recap()
    profile = s.profile()
    assert profile["to_confirm"] == []
    assert profile["structured"]["unknown"] == []
    assert profile["structured"]["body"]["sex"]["value"] == "unsaid"
