#!/usr/bin/env python3
"""App version tooling. `VERSION` (repo root) is the single source of truth (semver).

    python3 scripts/version.py show
    python3 scripts/version.py bump patch|minor|major   # writes VERSION + mirrors it
    python3 scripts/version.py check
    python3 scripts/version.py release --labels "minor,ui"

PRs never touch VERSION (AGENTS.md rule 6): a release bumps it (.github/workflows/release.yml,
started by the maintainer), by the merged PRs' `major` / `minor` labels, `patch` without.
`release` is that step: it bumps the tree and prints the version to tag (`--commit SHA`
does nothing when that commit already changed VERSION by hand).

`bump` also mirrors the number into the package manifests (pyproject.toml, uv.lock,
package.json, package-lock.json) and the iOS project (marketing version + build number;
Android reads VERSION itself at build time) so nothing in the repo shows a stale version, and
turns "next" into the number in `works` (services/api/app/features.py). `check`
fails when VERSION is not semver or a manifest disagrees with it; CI runs it on every PR.
Stdlib only: runs with any python3, no uv/venv needed.
"""

from __future__ import annotations

import argparse
import os
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")

FEATURES = ROOT / "services/api/app/features.py"
PYPROJECT = ROOT / "services/api/pyproject.toml"
UV_LOCK = ROOT / "services/api/uv.lock"
PACKAGE_JSON = ROOT / "apps/web/package.json"
PACKAGE_LOCK = ROOT / "apps/web/package-lock.json"
XCODE_PROJECT = ROOT / "apps/web/ios/App/App.xcodeproj/project.pbxproj"

# [project] version in pyproject; the project's own entry in uv.lock.
_PYPROJECT_RE = re.compile(r'(\[project\]\nname = "ai-gym-coach-api"\nversion = ")([^"]+)(")')
_UV_LOCK_RE = re.compile(r'(\[\[package\]\]\nname = "ai-gym-coach-api"\nversion = ")([^"]+)(")')


def parse(v: str) -> tuple[int, int, int]:
    m = SEMVER.match(v.strip())
    if not m:
        raise ValueError(f"not a semantic version (MAJOR.MINOR.PATCH): {v!r}")
    return int(m[1]), int(m[2]), int(m[3])


def current() -> str:
    return VERSION_FILE.read_text().strip()


def build_number(v: str) -> int:
    """The store build number for `v`: must grow with every release (App Store build
    number, Play versionCode; apps/web/android/app/build.gradle uses the same formula)."""
    major, minor, patch = parse(v)
    return major * 1_000_000 + minor * 1_000 + patch


_XCODE_MARKETING_RE = re.compile(r"(MARKETING_VERSION = )([^;]+)(;)")
_XCODE_BUILD_RE = re.compile(r"(CURRENT_PROJECT_VERSION = )([^;]+)(;)")


def bumped(v: str, part: str) -> str:
    major, minor, patch = parse(v)
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def manifest_versions() -> dict[str, str | None]:
    """The version each mirrored manifest currently carries (None = pattern not found)."""
    out: dict[str, str | None] = {}
    for path, rx in ((PYPROJECT, _PYPROJECT_RE), (UV_LOCK, _UV_LOCK_RE)):
        m = rx.search(path.read_text())
        out[str(path.relative_to(ROOT))] = m[2] if m else None
    pkg = json.loads(PACKAGE_JSON.read_text())
    out[str(PACKAGE_JSON.relative_to(ROOT))] = pkg.get("version")
    lock = json.loads(PACKAGE_LOCK.read_text())
    out[str(PACKAGE_LOCK.relative_to(ROOT))] = lock.get("version")
    out[str(PACKAGE_LOCK.relative_to(ROOT)) + ' (packages."")'] = (
        lock.get("packages", {}).get("", {}).get("version")
    )
    xcode = XCODE_PROJECT.read_text()
    marketing = set(m[2] for m in _XCODE_MARKETING_RE.finditer(xcode))
    builds = set(m[2] for m in _XCODE_BUILD_RE.finditer(xcode))
    key = str(XCODE_PROJECT.relative_to(ROOT))
    out[key] = marketing.pop() if len(marketing) == 1 else None
    # The build number has no semver form: report the version it was derived from.
    expected = str(build_number(out[key])) if out[key] and SEMVER.match(out[key]) else None
    out[key + " (build)"] = out[key] if builds == {expected} else None
    return out


def write_all(v: str) -> None:
    VERSION_FILE.write_text(v + "\n")
    for path, rx in ((PYPROJECT, _PYPROJECT_RE), (UV_LOCK, _UV_LOCK_RE)):
        text, n = rx.subn(lambda m: m[1] + v + m[3], path.read_text())
        if n != 1:
            raise SystemExit(f"could not find the version line in {path}")
        path.write_text(text)
    # Targeted text edits (not json.dump) so key order/formatting stay as npm wrote them.
    pkg = PACKAGE_JSON.read_text()
    pkg, n = re.subn(r'^(  "version": ")[^"]+(")', lambda m: m[1] + v + m[2], pkg, count=1,
                     flags=re.M)
    if n != 1:
        raise SystemExit(f"could not find the version line in {PACKAGE_JSON}")
    PACKAGE_JSON.write_text(pkg)
    lock = PACKAGE_LOCK.read_text()
    lock, n1 = re.subn(r'^(  "version": ")[^"]+(")', lambda m: m[1] + v + m[2], lock, count=1,
                       flags=re.M)
    lock, n2 = re.subn(r'(\n    "": \{\n      "name": "[^"]+",\n      "version": ")[^"]+(")',
                       lambda m: m[1] + v + m[2], lock, count=1)
    if n1 != 1 or n2 != 1:
        raise SystemExit(f"could not find the version lines in {PACKAGE_LOCK}")
    PACKAGE_LOCK.write_text(lock)
    xcode = XCODE_PROJECT.read_text()
    xcode, n1 = _XCODE_MARKETING_RE.subn(lambda m: m[1] + v + m[3], xcode)
    xcode, n2 = _XCODE_BUILD_RE.subn(lambda m: m[1] + str(build_number(v)) + m[3], xcode)
    if n1 < 1 or n2 < 1:
        raise SystemExit(f"could not find the version lines in {XCODE_PROJECT}")
    XCODE_PROJECT.write_text(xcode)
    stamp_features(v)


def stamp_features(v: str) -> None:
    """Features that ship with this release (`works` says "next") get its number."""
    FEATURES.write_text(re.sub(r'\b((?:web|ios|android)=)"next"', rf'\g<1>"{v}"',
                               FEATURES.read_text()))


def version_at(ref: str) -> str | None:
    """VERSION at `ref`, or None if the file (or the ref) doesn't exist there."""
    r = subprocess.run(["git", "show", f"{ref}:VERSION"], check=False, cwd=ROOT, capture_output=True,
                       text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def part_from_labels(labels: list[str]) -> str:
    """The bump a merged PR asks for: its `major` / `minor` label, else `patch`."""
    names = {label.strip().lower() for label in labels}
    for part in ("major", "minor"):
        if part in names:
            return part
    return "patch"


def changed_by_hand(commit: str) -> bool:
    """True when `commit` itself changed VERSION against its first parent (a PR from before
    main bumped by itself, or a deliberate hand bump): main then doesn't bump again."""
    before, after = version_at(f"{commit}^1"), version_at(commit)
    return after is not None and before is not None and after != before


def release(commit: str | None, labels: list[str]) -> tuple[str, bool]:
    """Bump the working tree for merged `commit` (None = bump regardless). Returns
    (version to tag, bumped?)."""
    if commit and changed_by_hand(commit):
        return current(), False
    new = bumped(current(), part_from_labels(labels))
    write_all(new)
    return new, True


def check() -> int:
    errors: list[str] = []
    v = current()
    try:
        parse(v)
    except ValueError as e:
        errors.append(f"VERSION: {e}")
    for name, mv in manifest_versions().items():
        if mv != v:
            errors.append(f"{name} has version {mv!r}, VERSION has {v!r} "
                          f"(run `python3 scripts/version.py bump ...`, don't edit by hand)")
    for e in errors:
        print(f"::error::{e}" if "GITHUB_ACTIONS" in os.environ else e,
              file=sys.stderr)
    if not errors:
        print(f"version {v} ok")
    return 1 if errors else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    b = sub.add_parser("bump")
    b.add_argument("part", choices=["patch", "minor", "major"])
    sub.add_parser("check")
    r = sub.add_parser("release")
    r.add_argument("--commit", help="the merged commit on main (omit: always bump)")
    r.add_argument("--labels", default="", help="the merged PR's labels, comma-separated")
    args = ap.parse_args()
    if args.cmd == "show":
        print(current())
        return 0
    if args.cmd == "bump":
        new = bumped(current(), args.part)
        write_all(new)
        print(new)
        return 0
    if args.cmd == "release":
        v, did = release(args.commit, [x for x in args.labels.split(",") if x.strip()])
        print(f"{'bumped' if did else 'kept'} {v}")
        return 0
    return check()


if __name__ == "__main__":
    sys.exit(main())
