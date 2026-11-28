#!/usr/bin/env python3
"""post_agent hook: quick checks on changed files.

After the main agent's turn, on the files changed in the working tree (and
committed on this branch vs master): ruff lint on Python, `tsc --noEmit` on
web changes, the unit-test subset with DATABASE_URL=memory:// (live LLM/Garmin
integration tests in tests/integration/ self-skip without credentials), and a
secret scan (gitleaks when installed, plus built-in patterns).

Always exits 0 and reports via {"system_message": ...}: post_agent cannot
block, and a deny would only retry-loop the turn.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SECRET_PATTERNS = [
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\bgh[pousr]_[A-Za-z0-9]{20,}\b",
    r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b",
    r"\bAIza[0-9A-Za-z_-]{35}\b",
    r"\bsk-[A-Za-z0-9]{20,}\b",
    r"(?i)\b(api[_-]?key|secret|token|password)\b\s*[:=]\s*[\"'][^\"'\s]{16,}[\"']",
]


def repo_root():
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        )
        return Path(out.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return Path.cwd()


def git(args, root):
    proc = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=False
    )
    return proc.stdout if proc.returncode == 0 else None


def run(cmd, cwd, timeout, env=None):
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, timeout=timeout, env=env,
            capture_output=True, text=True, check=False,
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        return "timeout", "timed out"
    except FileNotFoundError:
        return "missing", "executable not found"


def changed_files(root):
    files = set()
    out = git(["status", "--porcelain", "-uall"], root)
    if out:
        for line in out.splitlines():
            if len(line) < 4:
                continue
            path = line[3:]
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            files.add(path)
    mb = git(["merge-base", "HEAD", "master"], root)
    if mb:
        out = git(["diff", "--name-only", f"{mb.strip()}..HEAD"], root)
        if out:
            files.update(out.splitlines())
    return sorted(p for p in files if (root / p).is_file())


def tail(text, lines=25):
    return "\n".join(text.splitlines()[-lines:])


def sniff_secrets(root, files):
    findings = []
    for rel in files:
        path = root / rel
        if path.suffix == ".lock" or "node_modules" in rel:
            continue
        try:
            if path.stat().st_size > 1_000_000:
                continue
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(content.splitlines(), 1):
            for pattern in SECRET_PATTERNS:
                if re.search(pattern, line):
                    findings.append(f"{rel}:{lineno}")
                    break
    return findings


def main():
    root = repo_root()
    files = changed_files(root)
    if not files:
        msg = "quick-checks: no changed files, skipped"
        print(json.dumps({"system_message": msg}))
        return 0

    results = []
    failed = False

    api_dir = root / "services/api"
    venv_bin = api_dir / ".venv" / "bin"
    ruff = str(venv_bin / "ruff") if (venv_bin / "ruff").exists() else shutil.which("ruff")
    py_api = [f for f in files if f.startswith("services/api/") and f.endswith(".py")]
    py_other = [f for f in files if f.endswith(".py") and f not in py_api]
    if ruff and py_api:
        code, out = run([ruff, "check", *[str((root / f).resolve()) for f in py_api]], api_dir, 60)
        ok = code == 0
        results.append(f"ruff(api): {'ok' if ok else 'FAILED'} ({len(py_api)} files)")
        if not ok:
            failed = True
            results.append(tail(out, 15))
    if ruff and py_other:
        code, out = run([ruff, "check", "--no-cache", *py_other], root, 60)
        ok = code == 0
        results.append(f"ruff: {'ok' if ok else 'FAILED'} ({len(py_other)} files)")
        if not ok:
            failed = True
            results.append(tail(out, 15))
    if not ruff and (py_api or py_other):
        results.append("ruff: not installed, skipped")

    web = [f for f in files if f.startswith("apps/web/")
           and f.endswith((".ts", ".tsx", "package.json", "tsconfig.json"))]
    tsc = root / "apps" / "web" / "node_modules" / ".bin" / "tsc"
    if web:
        if tsc.exists():
            code, out = run(["npm", "run", "typecheck"], root / "apps" / "web", 200)
            ok = code == 0
            results.append(f"typecheck(web): {'ok' if ok else 'FAILED'}")
            if not ok:
                failed = True
                results.append(tail(out, 15))
        else:
            results.append("typecheck(web): skipped (node_modules absent)")

    api_touched = any(f.startswith("services/api/") for f in files)
    if api_touched:
        candidates = set()
        for f in files:
            if f.startswith("services/api/tests/") and f.endswith(".py"):
                candidates.add(f)
            elif f.startswith("services/api/app/") and f.endswith(".py"):
                stem = Path(f).stem
                t = f"services/api/tests/test_{stem}.py"
                if (root / t).is_file():
                    candidates.add(t)
        pytest = str(venv_bin / "pytest") if (venv_bin / "pytest").exists() else None
        if pytest:
            env = dict(os.environ, DATABASE_URL="memory://")
            args = (
                [pytest, "-q", *[str((root / f).resolve()) for f in sorted(candidates)]]
                if candidates else [pytest, "-q"]
            )
            code, out = run(args, api_dir, 200, env=env)
            if code == 0:
                results.append(f"pytest(unit): ok ({tail(out, 1).strip()})")
            elif code == 5:
                results.append("pytest(unit): no tests collected yet")
            else:
                failed = True
                results.append(f"pytest(unit): FAILED (exit {code})")
                results.append(tail(out, 15))
        else:
            results.append("pytest: skipped (venv absent)")

    findings = sniff_secrets(root, files)
    gitleaks = shutil.which("gitleaks")
    if gitleaks:
        code, out = run([gitleaks, "detect", "--no-banner", "--redact"], root, 120)
        if code == 0:
            results.append("secrets: clean (gitleaks + patterns)")
        elif code == 1:
            failed = True
            results.append("secrets: FAILED (gitleaks findings)")
            results.append(tail(out, 15))
        else:
            results.append("secrets: gitleaks errored, pattern scan used")
    if findings:
        failed = True
        results.append(f"secrets: FAILED (pattern hits: {', '.join(findings[:10])})")
    elif not gitleaks:
        results.append("secrets: clean (pattern scan; gitleaks not installed)")

    summary = "; ".join(results)
    if len(summary) > 600:
        summary = summary[:600] + "…"
    prefix = "quick-checks FAILED: " if failed else "quick-checks: "
    print(json.dumps({"system_message": prefix + summary}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 — post_agent cannot block; report and pass through
        print(json.dumps({"system_message": f"quick-checks error: {exc}"}))
        sys.exit(0)
