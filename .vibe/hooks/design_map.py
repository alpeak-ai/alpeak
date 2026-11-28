#!/usr/bin/env python3
"""session_start hook: inject a section map of DESIGN.md as context.

Reads the hook payload on stdin (ignored), scans DESIGN.md at the repo root
for `## N. Title` headings, and prints a structured response whose
additional_context is added to the session's first user message.
"""

import json
import re
import subprocess
import sys
from pathlib import Path


def repo_root():
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        )
        return Path(out.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return Path.cwd()


def main():
    design = repo_root() / "DESIGN.md"
    if not design.is_file():
        return 0
    sections = []
    for line in design.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^## (\d+)\.\s+(.+)$", line)
        if m:
            sections.append(f"§{m.group(1)} {m.group(2)}")
    if not sections:
        return 0
    text = (
        "DESIGN.md (the product contract) section map:\n"
        + "\n".join(f"- {s}" for s in sections)
        + "\nQuote the relevant section and list its invariants at the start of"
        " every task (see the design-contract and dev-workflow skills in .vibe/skills/)."
    )
    print(json.dumps({"hook_specific_output": {"additional_context": text}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
