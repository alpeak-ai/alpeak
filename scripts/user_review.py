#!/usr/bin/env python3
"""Blind user review of screens (AGENTS.md rule 14, docs/user-review.md).

Whoever builds a screen reads it through what they know about the code. A blind reviewer
gets only the phone screenshots and the real-life situation, nothing else, and says what
the screens tell them as a person using the app.

  prompt   Copy the screenshots to a fresh folder under neutral names (screen-1.png, ...)
           so file names give nothing away, and print the reviewer's brief.
             python3 scripts/user_review.py prompt \
               --situation "You told the app you're travelling 19-27 Dec." shot1.png ...
  check    CI: a pull request that changes what people see needs a "## User review"
           section in its description. Reads PR_BODY and the changed files (one per line)
           on stdin.
             git diff --name-only BASE...HEAD | PR_BODY="..." python3 scripts/user_review.py check
           --ui PATTERN (repeatable): another repository's screens, instead of this one's.

Standard library only.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

# Files whose changes can change what a person sees or reads in the app.
UI_FILES = (
    "apps/web/src/*.tsx",
    "apps/web/src/*.css",
    "apps/web/src/locales/*",
    "apps/web/src/i18n/*",
    "services/api/app/locales/*",
)

SECTION = "## User review"
VERDICTS = ("clear", "fixed", "raised")
FLAGS = re.MULTILINE | re.IGNORECASE

BRIEF = """\
You are a person who uses a fitness app on your phone to plan and do your workouts.
You are not technical and you have never seen how this app is built.

Your situation: {situation}

You are looking at {count} screen(s) of the app, in the order you saw them:
{files}

Rules:
- Open only these image files, with the Read tool. Do not open any other file, search,
  run commands or browse. You know nothing about this app beyond what the screens show.
- Read the screens as they are. If you have to guess what something means, that is a
  problem: say so. Don't give the app the benefit of the doubt, and don't explain what
  the app "probably means".
- Judge every word, label and button, including small grey text.
- If the screens are in French, judge the French as a native French speaker would
  (natural, spoken, "tu"), but write your answer in English.

For each screen, answer briefly:
1. What is this screen telling me? (in your own words, one or two sentences)
2. What would I do next, and what do I expect to happen when I tap it?
3. What confuses me or makes me hesitate?
4. Which words would a normal person not use, or sound like the app talking about
   itself rather than about my workouts and my week?
5. Is anything I need missing (e.g. did what I just did work, what changed)?
6. Does a message, sign or question take my attention with nothing for me to do about it,
   above all in the middle of a workout? That is a CONFUSES at least, however true it is.

Then list every problem, one per line, starting with its weight:
- BLOCKS: I'd get it wrong, be stuck, or not trust what happened.
- CONFUSES: I'd hesitate or have to guess.
- NIT: small wording or look.
Quote the exact words on screen for each problem, and say what you'd have expected
to read instead, in plain words.

End with exactly one line: "Verdict: clear" if nothing BLOCKS or CONFUSES, otherwise
"Verdict: problems".
"""


def make_prompt(situation: str, shots: list[Path]) -> str:
    folder = Path(tempfile.mkdtemp(prefix="user-review-"))
    names = []
    for i, shot in enumerate(shots, 1):
        target = folder / f"screen-{i}{shot.suffix.lower() or '.png'}"
        shutil.copyfile(shot, target)
        names.append(f"  {i}. {target}")
    return BRIEF.format(situation=situation.strip(), count=len(shots), files="\n".join(names))


def touches_ui(paths: list[str], ui_files: Sequence[str] = UI_FILES) -> list[str]:
    hits = []
    for path in paths:
        path = path.strip()
        if not path or ".test." in path or ".spec." in path:
            continue
        for pattern in ui_files:
            # fnmatch's * crosses folders, so "src/*.tsx" covers every component.
            if fnmatch.fnmatch(path, pattern):
                hits.append(path)
                break
    return hits


def section_text(body: str) -> str | None:
    match = re.search(r"^##\s*User review\s*$(.*?)(?=^##\s|\Z)", body, FLAGS | re.DOTALL)
    return match.group(1).strip() if match else None


def check(body: str, changed: list[str], ui_files: Sequence[str] = UI_FILES) -> list[str]:
    """Problems with the PR description; empty when it passes."""
    ui = touches_ui(changed, ui_files)
    if not ui:
        return []
    text = section_text(body.replace("\r\n", "\n"))
    shown = ", ".join(ui[:5]) + (" ..." if len(ui) > 5 else "")
    if text is None:
        return [
            (
                f"This pull request changes what people see ({shown}) but its description has "
                f'no "{SECTION}" section. Run a blind user review (docs/user-review.md) and '
                "paste its result there."
            )
        ]
    if re.search(r"^Not needed:[ \t]*\S.{2,}", text, FLAGS):
        return []
    problems = []
    if not re.search(r"^Situation:[ \t]*\S.{2,}", text, FLAGS):
        problems.append('The "User review" section needs a "Situation:" line.')
    verdict = re.search(r"^Verdict:[ \t]*(\w+)", text, FLAGS)
    if not verdict or verdict.group(1).lower() not in VERDICTS:
        problems.append(
            'The "User review" section needs "Verdict: clear", "Verdict: fixed" or '
            '"Verdict: raised" (or "Not needed: <why>" when nothing on screen changes).'
        )
    elif verdict.group(1).lower() == "raised" and not re.search(r"^Raised:[ \t]*\S.{2,}", text, FLAGS):
        problems.append('"Verdict: raised" needs a "Raised:" line saying what is left open.')
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prompt")
    p.add_argument("--situation", required=True, help="one line: the person's real-life situation")
    p.add_argument("shots", nargs="+", type=Path)
    c = sub.add_parser("check")
    c.add_argument("--ui", action="append", help="a pattern of files that are screens or text")
    args = parser.parse_args()

    if args.cmd == "prompt":
        missing = [str(s) for s in args.shots if not s.is_file()]
        if missing:
            print("No such file: " + ", ".join(missing), file=sys.stderr)
            return 2
        print(make_prompt(args.situation, args.shots))
        return 0

    problems = check(os.environ.get("PR_BODY", ""), sys.stdin.read().splitlines(), args.ui or UI_FILES)
    for problem in problems:
        print(f"::error::{problem}")
    if not problems:
        print("User review: OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
