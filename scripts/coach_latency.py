#!/usr/bin/env python3
"""How long the coach takes to answer, on a running app (a preview), turn by turn.

Plays a new member end to end through the web app's own address (its proxy adds the
shared token, so this only works on a preview, as the owner): a throwaway test member,
consent, the setup card, a typed message at the recap, "Build my plan", then a few
typed messages once the plan exists. For each turn it prints the wall time and the
server's breakdown (the `Server-Timing` header from app/coach/timing.py: each step and
each model call).

    python3 scripts/coach_latency.py http://42.preview.alpeak.ai --runs 3 --out before.json

Only the standard library: runs anywhere with Python 3.10+. It spends a little of the
preview's model allowance (a few cents a run). The test member is erased at the end.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request

FORM = {
    "goal": ["build_muscle"], "experience": ["few_years"], "activity": ["active"],
    "age": ["30_44"], "sex": ["male"], "body": ["180 cm, 78 kg"],
    "days_per_week": ["3"], "training_days": ["monday", "wednesday", "friday"],
    "session_minutes": ["60"], "kit": ["bench", "dumbbells", "pull_up_bar"],
    "injuries": ["none"],
}
#: Typed at the recap card, before the plan exists (Thib's slow message, 2026-11-30).
SETUP_MESSAGES = ["Other sports I do: bouldering, running"]
#: Typed once the plan exists: a question, a change, a log, how they feel.
CHAT_MESSAGES = [
    "Why do I have so many pulling exercises?",
    "Can you swap the first exercise on Monday for something else?",
    "My legs are sore today from running, anything I should change?",
]


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/") + "/api"
        self.member: str | None = None

    def call(self, method: str, path: str, body: dict | None = None,
             timeout: float = 180) -> tuple[int, dict, dict[str, str], float]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.member:
            req.add_header("X-Test-Member", self.member)
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw, status, headers = r.read(), r.status, dict(r.headers)
        except urllib.error.HTTPError as e:
            raw, status, headers = e.read(), e.code, dict(e.headers)
        ms = (time.perf_counter() - started) * 1000
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {"raw": raw[:300].decode(errors="replace")}
        return status, payload, headers, ms


def parse_server_timing(header: str | None) -> list[tuple[str, int, str]]:
    out = []
    for metric in (header or "").split(","):
        parts = [p.strip() for p in metric.split(";") if p.strip()]
        if not parts:
            continue
        dur, desc = 0, ""
        for p in parts[1:]:
            if p.startswith("dur="):
                dur = round(float(p[4:]))
            elif p.startswith("desc="):
                desc = p[5:].strip('"')
        out.append((parts[0], dur, desc))
    return out


def turn(c: Client, label: str, body: dict) -> dict:
    status, payload, headers, ms = c.call("POST", "/chat", body)
    timing = parse_server_timing(headers.get("Server-Timing") or headers.get("server-timing"))
    reply = (payload.get("reply") or "")[:90].replace("\n", " ")
    total = next((d for n, d, _ in timing if n == "total"), None)
    print(f"\n{label}: {ms / 1000:.1f}s wall"
          + (f", {total / 1000:.1f}s on the server" if total is not None else "")
          + f" (HTTP {status})")
    for name, dur, desc in timing:
        if name != "total":
            print(f"   {dur / 1000:6.2f}s  {name}" + (f"  [{desc}]" if desc else ""))
    if reply:
        print(f"   reply: {reply}…")
    return {"label": label, "status": status, "wall_ms": round(ms), "server_ms": total,
            "steps": [{"name": n, "ms": d, "desc": s} for n, d, s in timing]}


def run_once(base: str) -> list[dict]:
    c = Client(base)
    status, payload, _, _ = c.call("POST", "/admin/test-member")
    if status != 200:
        sys.exit(f"could not start a test member (HTTP {status}): {payload}")
    c.member = payload["user_id"]
    results: list[dict] = []
    try:
        _, consent, _, _ = c.call("GET", "/me/consent")
        c.call("POST", "/me/consent", {"version": consent.get("version", ""), "adult": True})
        c.call("POST", "/onboarding/welcome", {"choice": "skip"})
        results.append(turn(c, "setup card (no model)", {
            "message": "Here are my answers", "onboarding": {"kind": "form", "answers": FORM}}))
        for m in SETUP_MESSAGES:
            results.append(turn(c, f"recap message: {m!r}", {"message": m}))
        results.append(turn(c, "Build my plan", {
            "message": "Build my plan", "onboarding": {"kind": "build"}}))
        for m in CHAT_MESSAGES:
            results.append(turn(c, f"chat: {m!r}", {"message": m}))
    finally:
        c.call("DELETE", f"/admin/test-member/{c.member}")
    return results


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("base", help="the preview's web address, e.g. http://42.preview.alpeak.ai")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--out", help="write every run's numbers to this JSON file")
    args = ap.parse_args()
    runs = []
    for i in range(args.runs):
        print(f"\n=== run {i + 1}/{args.runs} ===")
        runs.append(run_once(args.base))
    print("\n=== median wall time per turn ===")
    for idx, first in enumerate(runs[0]):
        walls = [r[idx]["wall_ms"] for r in runs if idx < len(r)]
        print(f"{statistics.median(walls) / 1000:6.1f}s  {first['label']}")
    if args.out:
        with open(args.out, "w") as f:
            json.dump({"base": args.base, "runs": runs}, f, indent=2)
        print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
