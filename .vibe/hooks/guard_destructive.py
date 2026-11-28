#!/usr/bin/env python3
"""pre_tool guard: deny destructive shell commands.

Reads the hook payload on stdin. Prints a {"decision": "deny", ...} JSON and
exits 0 when the command is destructive; exits 0 with no output otherwise.
Any failure exits non-zero — the hook is strict, so that denies the call
(fail closed).
"""

import json
import re
import shlex
import sys


def segments(command):
    """Split a shell line into tokenized command segments (;, |, ||, &&)."""
    out = []
    for part in re.split(r";|\|\|?|&&", command):
        try:
            tokens = shlex.split(part)
        except ValueError:
            tokens = part.split()
        if tokens:
            out.append(tokens)
    return out


def short_flags(tokens):
    """Concatenated short-option letters of all flag tokens in the segment."""
    flags = ""
    for tok in tokens:
        if tok.startswith("--"):
            continue
        if tok.startswith("-") and len(tok) > 1:
            flags += tok[1:]
    return flags


def destructive_reason(tokens):
    """Return a human-readable reason if the segment is destructive, else None."""
    for i, tok in enumerate(tokens):
        base = tok.rsplit("/", 1)[-1]
        rest = tokens[i + 1:]
        if base == "rm":
            flags = short_flags(rest)
            longs = [t for t in rest if t.startswith("--")]
            recursive = "r" in flags or "R" in flags or "--recursive" in longs
            force = "f" in flags or "--force" in longs
            if recursive and force:
                return "rm -rf (recursive force delete)"
        elif base == "git" and rest:
            sub = rest[0]
            args = rest[1:]
            flags = short_flags(args)
            if sub == "push" and (
                "f" in flags
                or any(a == "--force" or a.startswith("--force=") for a in args)
            ):
                # --force-with-lease is a distinct token and stays allowed.
                return "git push --force"
            if sub == "reset" and "--hard" in args:
                return "git reset --hard"
            if sub == "clean" and "f" in flags and "d" in flags:
                return "git clean -fd"
            if sub == "stash" and any(a in ("drop", "clear") for a in args):
                return "git stash drop/clear"
            if sub == "branch" and "D" in flags:
                return "git branch -D (force delete)"
        elif base == "mkfs" or base.startswith("mkfs."):
            return "mkfs (filesystem format)"
        elif base == "dd" and any(a.startswith("of=/dev/") for a in rest):
            return "dd writing to a block device"
    return None


def main():
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 2  # strict hook: fail closed
    tool_input = payload.get("tool_input") or {}
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return 0  # nothing to inspect
    for seg in segments(command):
        reason = destructive_reason(seg)
        if reason:
            print(json.dumps({
                "decision": "deny",
                "reason": "destructive command blocked by repo policy: "
                f"{reason} (command: {command.strip()[:200]})",
            }))
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
