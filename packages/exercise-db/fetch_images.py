#!/usr/bin/env python3
"""Store a small copy of each catalog exercise's picture from free-exercise-db (public
domain) that the app serves itself: apps/web/public/exercises/<id>.webp.

Served from the app, not linked to GitHub, so a picture never tells a third party who is
looking at which exercise. 360 px wide WebP, about 7 KB each. Needs Pillow, and git and
network unless given a clone. Run after `enrich_full.py`:

    python3 fetch_images.py [path/to/free-exercise-db]
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).parent
SEED = HERE / "seed_exercises.json"
OUT = HERE.parent.parent / "apps" / "web" / "public" / "exercises"
REPO = "https://github.com/yuhonas/free-exercise-db"


def build(clone: Path) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    recs = [r for r in json.loads(SEED.read_text()) if r.get("image_source")]
    new = 0
    for r in recs:
        dest = OUT / f"{r['id']}.webp"
        if dest.exists():
            continue
        im = Image.open(clone / "exercises" / r["image_source"]).convert("RGB")
        im.thumbnail((360, 360))
        im.save(dest, "WEBP", quality=70, method=6)
        new += 1
    keep = {f"{r['id']}.webp" for r in recs}
    for stale in OUT.glob("*.webp"):
        if stale.name not in keep:
            stale.unlink()
    size = sum(p.stat().st_size for p in OUT.glob("*.webp")) // 1024
    print(f"{new} new, {len(keep)} pictures, {size} KB in {OUT}")


def main() -> None:
    if len(sys.argv) > 1:
        build(Path(sys.argv[1]))
        return
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "clone", "-q", "--depth", "1", REPO, tmp], check=True)
        build(Path(tmp))


if __name__ == "__main__":
    main()
