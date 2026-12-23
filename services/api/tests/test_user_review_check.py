"""A pull request that changes what people see carries a blind user review in its
description (scripts/user_review.py, AGENTS.md rule 14)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def _load():
    spec = importlib.util.spec_from_file_location(
        "user_review", REPO / "scripts" / "user_review.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["user_review"] = mod
    spec.loader.exec_module(mod)
    return mod


ur = _load()

SCREEN = ["apps/web/src/components/DaySheet.tsx"]
REVIEW = """## What changes and why

Day sheet wording.

## User review

Situation: You told the app you're travelling 19-27 Dec and open Saturday 19.
Screens: 3 (EN + FR, phone)
Found: "This workout is still on it." confused the reviewer; reworded, second review clear.
Verdict: fixed

## How it was checked
"""


def test_changes_nobody_sees_need_no_review():
    files = ["services/api/app/coach/days.py", "apps/web/src/api.ts", "apps/web/e2e/today.spec.ts"]
    assert ur.check("", files) == []
    assert ur.check("", ["apps/web/src/components/DaySheet.test.tsx"]) == []


def test_screens_copy_and_styles_need_a_review():
    for path in (
        "apps/web/src/App.tsx",
        "apps/web/src/components/today/Strip.tsx",
        "apps/web/src/styles.css",
        "apps/web/src/locales/fr/messages.po",
        "services/api/app/locales/fr/LC_MESSAGES/messages.po",
    ):
        assert ur.check("## What changes and why\n\nStuff.", [path]), path


def test_a_filled_in_review_passes():
    assert ur.check(REVIEW, SCREEN) == []
    assert ur.check(REVIEW.replace("\n", "\r\n"), SCREEN) == []


def test_review_needs_situation_and_a_known_verdict():
    assert ur.check(REVIEW.replace("Situation:", "Context:"), SCREEN)
    assert ur.check(REVIEW.replace("Verdict: fixed", "Verdict:"), SCREEN)
    assert ur.check(REVIEW.replace("Verdict: fixed", "Verdict: looks fine"), SCREEN)
    # The template's empty section doesn't count.
    assert ur.check("## User review\n\nSituation:\nVerdict:\n", SCREEN)


def test_raised_needs_what_is_left_open():
    raised = REVIEW.replace("Verdict: fixed", "Verdict: raised")
    assert ur.check(raised, SCREEN)
    raised = raised.replace(
        "Verdict: raised", "Verdict: raised\nRaised: where Move it goes, owner to pick."
    )
    assert ur.check(raised, SCREEN) == []


def test_not_needed_with_a_reason_passes():
    body = "## User review\n\nNot needed: renames a prop, nothing on screen changes.\n"
    assert ur.check(body, SCREEN) == []
    assert ur.check("## User review\n\nNot needed:\n", SCREEN)
    # A reason may start with a short word.
    assert ur.check("## User review\n\nNot needed: no screen changes.\n", SCREEN) == []


def test_prompt_hides_file_names_and_gives_only_the_situation(tmp_path):
    shot = tmp_path / "away-day-sheet-still-on-it.png"
    shot.write_bytes(b"\x89PNG")
    brief = ur.make_prompt("You're travelling 19-27 Dec.", [shot])
    assert "away-day-sheet" not in brief
    assert "screen-1.png" in brief
    assert "You're travelling 19-27 Dec." in brief
    copied = Path(next(line.split()[-1] for line in brief.splitlines() if "screen-1.png" in line))
    assert copied.read_bytes() == b"\x89PNG"


def test_the_empty_template_fails():
    template = (REPO / ".github" / "pull_request_template.md").read_text()
    assert len(ur.check(template, SCREEN)) == 2


def test_another_repository_names_its_own_screens():
    """The watch app's repository runs the same check on its own files."""
    watch = ["garmin/app/source/*", "garmin/app/resources*"]
    assert ur.check("No section.", ["garmin/app/source/WorkoutView.mc"], watch)
    assert ur.check("No section.", ["garmin/app/resources-fre/strings/strings.xml"], watch)
    assert not ur.check("No section.", ["garmin/sim/run.sh"], watch)
    assert not ur.check(REVIEW, ["garmin/app/source/WorkoutView.mc"], watch)
