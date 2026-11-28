#!/usr/bin/env python3
"""Supply-chain guards that are easy to undo by accident (security review M13/M14).

    python3 scripts/check_supply_chain.py      # exit 1 and list every problem

- Every `uses:` in .github/workflows pins a full 40-character commit SHA (local `./` ok).
- Every workflow declares a top-level `permissions:` block (the token default is broad).
- No TLS verification turned off (`curl -k`, `--insecure`, `CERT_NONE`) in workflows/scripts.
- No `${{ secrets.* }}` written straight into a `run:` script (pass it through `env:`).
- The API image installs from uv.lock (`uv sync --frozen`), the web image with plain
  `npm ci`, and every Dockerfile base image is pinned by digest.

Run by tests/test_supply_chain.py in the keyless suite. Standard library only.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

USES = re.compile(r"^\s*-?\s*uses:\s*([^\s#]+)")
SHA_PIN = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
INSECURE = re.compile(r"curl\b[^\n]*\s(-k|--insecure)\b|CERT_NONE|verify\s*=\s*False")
SECRET_IN_RUN = re.compile(r"\$\{\{\s*secrets\.")
FROM = re.compile(r"^\s*FROM\s+(\S+)", re.IGNORECASE)


def check_workflow(name: str, text: str) -> list[str]:
    problems = []
    if not re.search(r"^permissions:", text, re.MULTILINE):
        problems.append(f"{name}: no top-level `permissions:` block")
    in_run, run_indent = False, 0
    for n, line in enumerate(text.splitlines(), 1):
        m = USES.match(line)
        if m and not m.group(1).startswith("./") and not SHA_PIN.match(m.group(1)):
            problems.append(f"{name}:{n}: action not pinned to a commit SHA: {m.group(1)}")
        if INSECURE.search(line) and not line.lstrip().startswith("#"):
            problems.append(f"{name}:{n}: TLS verification turned off")
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if in_run and stripped and indent <= run_indent:
            in_run = False
        if re.match(r"(-\s+)?run:\s*", stripped):
            in_run, run_indent = True, indent
            if SECRET_IN_RUN.search(stripped):
                problems.append(f"{name}:{n}: secret interpolated into a run script (use env:)")
            continue
        if in_run and SECRET_IN_RUN.search(line):
            problems.append(f"{name}:{n}: secret interpolated into a run script (use env:)")
    return problems


def check_dockerfile(name: str, text: str) -> list[str]:
    problems = []
    args = dict(re.findall(r"^\s*ARG\s+(\w+)=(\S+)", text, re.MULTILINE))
    stages = set(re.findall(r"^\s*FROM\s+\S+\s+AS\s+(\S+)", text, re.MULTILINE | re.IGNORECASE))
    for n, line in enumerate(text.splitlines(), 1):
        m = FROM.match(line)
        if not m:
            continue
        image = m.group(1)
        image = re.sub(r"\$\{(\w+)\}", lambda a: args.get(a.group(1), a.group(0)), image)
        if image in stages:
            continue
        if "@sha256:" not in image:
            problems.append(f"{name}:{n}: base image not pinned by digest: {image}")
    if re.search(r"npm (ci|install)\s*\|\|", text) or re.search(r"\bnpm install\b", text):
        problems.append(f"{name}: npm must install with plain `npm ci` from the lockfile")
    if re.search(r"\bpip install\b(?!\s+--no-cache-dir\s+uv==)", text):
        problems.append(f"{name}: pip install outside the lockfile (use uv sync --frozen)")
    return problems


def main() -> list[str]:
    problems: list[str] = []
    for wf in sorted((REPO / ".github" / "workflows").glob("*.y*ml")):
        problems += check_workflow(str(wf.relative_to(REPO)), wf.read_text())
    for script in sorted((REPO / ".github" / "scripts").glob("*")):
        for n, line in enumerate(script.read_text().splitlines(), 1):
            if INSECURE.search(line) and not line.lstrip().startswith("#"):
                problems.append(f"{script.relative_to(REPO)}:{n}: TLS verification turned off")
    dockerfiles = [
        REPO / "services/api/Dockerfile",
        REPO / "apps/web/Dockerfile",
        REPO / "deploy/backup/Dockerfile",
    ]
    for df in dockerfiles:
        problems += check_dockerfile(str(df.relative_to(REPO)), df.read_text())
    api = (REPO / "services/api/Dockerfile").read_text()
    if "uv sync --frozen" not in api:
        problems.append("services/api/Dockerfile: dependencies must come from uv.lock (uv sync --frozen)")
    compose = (REPO / "deploy/docker-compose.yml").read_text()
    for m in re.finditer(r"^\s*image:\s*(\S+)", compose, re.MULTILINE):
        if "@sha256:" not in m.group(1):
            problems.append(f"deploy/docker-compose.yml: image not pinned by digest: {m.group(1)}")
    return problems


if __name__ == "__main__":
    found = main()
    for p in found:
        print(p)
    sys.exit(1 if found else 0)
