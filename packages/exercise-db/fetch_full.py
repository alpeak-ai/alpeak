#!/usr/bin/env python3
"""Download the full public-domain free-exercise-db dataset.

Writes `full_exercises.json` (gitignored) next to this script. Requires network.
Run: `python3 fetch_full.py`
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

SRC = "https://raw.githubusercontent.com/yuhonas/free-exercise-db/main/dist/exercises.json"
OUT = Path(__file__).parent / "full_exercises.json"


def main() -> None:
    print(f"Downloading {SRC} ...")
    with urllib.request.urlopen(SRC, timeout=60) as resp:
        data = json.load(resp)
    OUT.write_text(json.dumps(data, indent=2))
    print(f"Wrote {OUT} ({len(data)} exercises, {OUT.stat().st_size // 1024} KB)")
    print("Next: enrich with movement_pattern / unilateral / garmin mapping.")


if __name__ == "__main__":
    main()
