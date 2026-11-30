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
import threading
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


class Watcher(threading.Thread):
    """Polls GET /chat/progress while a turn runs, like the chat screen: when the reply
    first shows as it is written (`draft`), the perceived wait."""

    def __init__(self, c: Client) -> None:
        super().__init__(daemon=True)
        self.c = c
        self.started = time.perf_counter()
        self.first_words_ms: int | None = None
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.wait(0.25):
            try:
                status, p, _, _ = self.c.call("GET", "/chat/progress", timeout=5)
            except OSError:
                continue
            if status == 200 and p.get("draft") and self.first_words_ms is None:
                self.first_words_ms = round((time.perf_counter() - self.started) * 1000)


def turn(c: Client, label: str, body: dict) -> dict:
    watch = Watcher(c)
    watch.start()
    try:
        status, payload, headers, ms = c.call("POST", "/chat", body)
    finally:
        watch.stop.set()
    timing = parse_server_timing(headers.get("Server-Timing") or headers.get("server-timing"))
    reply = (payload.get("reply") or "")[:90].replace("\n", " ")
    total = next((d for n, d, _ in timing if n == "total"), None)
    print(f"\n{label}: {ms / 1000:.1f}s wall"
          + (f", {total / 1000:.1f}s on the server" if total is not None else "")
          + (f", first words at {watch.first_words_ms / 1000:.1f}s"
             if watch.first_words_ms is not None else "")
          + f" (HTTP {status})")
    for name, dur, desc in timing:
        if name != "total":
            print(f"   {dur / 1000:6.2f}s  {name}" + (f"  [{desc}]" if desc else ""))
    if reply:
        print(f"   reply: {reply}…")
    first = watch.first_words_ms if watch.first_words_ms is not None else round(ms)
    return {"label": label, "status": status, "wall_ms": round(ms), "server_ms": total,
            "first_words_ms": first,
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


#: The most a turn may take, median over the runs (seconds): wall time until the checked
#: reply lands, and until its first words show. --check exits 1 when one is over. Set
#: from the 2026-11-30 work (before: 13 s setup message, 9-43 s chat turns).
BUDGETS = {
    "recap message": {"wall": 8.0, "first_words": 4.0},
    "Build my plan": {"wall": 6.0},
    "chat": {"wall": 10.0, "first_words": 6.0},
}


def over_budget(runs: list[list[dict]]) -> list[str]:
    out = []
    for idx, first in enumerate(runs[0]):
        budget = next((b for k, b in BUDGETS.items() if first["label"].startswith(k)), None)
        if budget is None:
            continue
        for key, field in (("wall", "wall_ms"), ("first_words", "first_words_ms")):
            if key not in budget:
                continue
            med = statistics.median(r[idx][field] for r in runs if idx < len(r)) / 1000
            if med > budget[key]:
                out.append(f"{first['label']}: {key} {med:.1f}s > {budget[key]:.0f}s")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("base", help="the preview's web address, e.g. http://42.preview.alpeak.ai")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--out", help="write every run's numbers to this JSON file")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 when a turn's median is over its budget (BUDGETS)")
    args = ap.parse_args()
    runs = []
    for i in range(args.runs):
        print(f"\n=== run {i + 1}/{args.runs} ===")
        runs.append(run_once(args.base))
    print("\n=== median per turn: reply landed / first words shown ===")
    for idx, first in enumerate(runs[0]):
        walls = [r[idx]["wall_ms"] for r in runs if idx < len(r)]
        words = [r[idx]["first_words_ms"] for r in runs if idx < len(r)]
        print(f"{statistics.median(walls) / 1000:6.1f}s / {statistics.median(words) / 1000:5.1f}s"
              f"  {first['label']}")
    if args.out:
        with open(args.out, "w") as f:
            json.dump({"base": args.base, "runs": runs}, f, indent=2)
        print(f"\nwrote {args.out}")
    if args.check:
        if over := over_budget(runs):
            print("\nOVER BUDGET:\n  " + "\n  ".join(over))
            sys.exit(1)
        print("\nevery turn within its budget")


if __name__ == "__main__":
    main()
