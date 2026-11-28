"""Session export — dump *everything* that happened in a run for offline analysis.

Milestone-2 persists the full picture of a run (DESIGN §8: the episodic store is ground
truth) across several document tables: the chat transcript, every plan the Planner built,
the crystallized `UserModel` + learnings, and the per-request cost metering. When something
looks off in a live session, you want all of that in one place — the prompts, the replies,
the plan the coach actually holds, and the proposed changes — so you can read the whole
story and spot where it went wrong.

This reads through the *same* `Repository` seam the app uses, so it works unchanged against
`memory://`, SQLite (dev), or Postgres (deploy) — just point `DATABASE_URL` at the store
you want to inspect (it defaults to `services/api/.env`, i.e. the dev `coach.db`).

Usage (from `services/api/`):

    uv run python -m app.tools.export_session               # Markdown transcript to stdout
    uv run python -m app.tools.export_session --format json # full machine-readable dump
    uv run python -m app.tools.export_session -o run.md     # write to a file
    uv run python -m app.tools.export_session --conversation <id>  # one conversation only

With no `--conversation`, every conversation found in the store is exported.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from app.config import get_settings
from app.data.repository import Repository, make_repository
from app.models import SINGLE_USER_ID, Plan


# --------------------------------------------------------------------- gather
def _conversation_ids(repo: Repository) -> list[str]:
    """All conversation ids present in the message store, chronological by first message.

    The `Repository` protocol has no "list conversations", but the concrete stores keep
    their messages grouped by conversation; we read that structure directly (and fall back
    to scanning for the SQL backends)."""
    msgs = getattr(repo, "_messages", None)
    if isinstance(msgs, dict):  # InMemoryRepository
        return list(msgs.keys())
    # SQL backends: query the distinct conversation ids, oldest first.
    execute = getattr(repo, "_execute", None)
    lock = getattr(repo, "_lock", None)
    if execute is not None and lock is not None:
        with lock:
            rows = execute(
                "SELECT conversation_id FROM messages GROUP BY conversation_id "
                "ORDER BY MIN(seq)"
            ).fetchall()
        return [r[0] for r in rows]
    return []


def _usage_as_dicts(repo: Repository, user_id: str) -> list[dict[str, Any]]:
    return [e.model_dump(mode="json") for e in repo.list_usage(user_id)]


def _collect(repo: Repository, user_id: str, conversation_id: str | None) -> dict[str, Any]:
    conv_ids = [conversation_id] if conversation_id else _conversation_ids(repo)
    conversations: list[dict[str, Any]] = []
    for cid in conv_ids:
        messages = repo.get_messages(cid)
        summary = repo.get_summary(cid)
        conversations.append(
            {
                "conversation_id": cid,
                "message_count": len(messages),
                "messages": [m.model_dump(mode="json") for m in messages],
                "rolling_summary": summary.model_dump(mode="json") if summary else None,
            }
        )

    plans = repo.list_plans(user_id)
    user = repo.get_user_model(user_id)
    learnings = repo.list_learnings(user_id)
    usage = _usage_as_dicts(repo, user_id)

    return {
        "user_id": user_id,
        "user_model": user.model_dump(mode="json"),
        "learnings": [x.model_dump(mode="json") for x in learnings],
        "plans": [p.model_dump(mode="json") for p in plans],
        "usage": usage,
        "usage_total_usd": round(sum(e.get("cost_usd", 0.0) for e in usage), 6),
        "conversations": conversations,
    }


# --------------------------------------------------------------- render: markdown
def _render_message(m: dict[str, Any]) -> str:
    role = m.get("role", "?")
    content = (m.get("content") or "").rstrip()
    tin, tout = m.get("tokens_in") or 0, m.get("tokens_out") or 0
    meta = f"  _(in {tin} / out {tout} tok)_" if (tin or tout) else ""
    return f"**{role}:**{meta}\n\n{content}\n"


def _render_plan(p: dict[str, Any]) -> str:
    lines = [
        f"### Plan `{p['id']}` — {p.get('title', '')}",
        (
            f"version **{p.get('version')}** · "
            f"updated {p.get('updated_at')}"
        ),
        "",
    ]
    plan = Plan.model_validate(p)
    for block in plan.blocks:
        lines.append(f"- **Block:** {block.name} ({block.goal})")
        for week in block.weeks:
            tag = " _(deload)_" if week.is_deload else ""
            lines.append(f"  - Week {week.index}{tag}")
            for s in week.sessions:
                lines.append(f"    - {s.date} · {s.focus} · **{s.status.value}**")
                for pr in s.prescriptions:
                    rng = ""
                    if pr.rep_low is not None:
                        rng = f" {pr.sets}×{pr.rep_low}" + (
                            f"-{pr.rep_high}" if pr.rep_high else ""
                        )
                    note = f" — {pr.notes}" if pr.notes else ""
                    actuals = ""
                    if pr.actuals:
                        a = pr.actuals[-1]
                        actuals = (
                            f"  [actual: {a.sets or '?'}×{a.reps or '?'} "
                            f"@ {a.weight_kg or '?'}kg RPE {a.rpe or '?'} ({a.source})]"
                        )
                    lines.append(f"      - {pr.display_name}{rng}{note}{actuals}")
    lines.append("")
    return "\n".join(lines)


def _render_markdown(data: dict[str, Any]) -> str:
    out: list[str] = ["# AI Gym Coach — session export", ""]

    out.append("## User model (crystallized profile)")
    out.append("```json")
    out.append(json.dumps(data["user_model"], indent=2))
    out.append("```")
    out.append("")

    if data["learnings"]:
        out.append("## Learnings (what the coach knows about you)")
        for x in data["learnings"]:
            out.append(
                f"- **{x['type']}** `{x['key']}` = {x['value']} "
                f"(status={x['status']}, confidence={x['confidence']})"
            )
        out.append("")

    out.append(f"## Plans ({len(data['plans'])})")
    out.append(
        "> The plan is the source of truth; every chat edit / adaptation bumps `version`. "
        "This is the plan the backend actually holds (incl. any applied swaps)."
    )
    out.append("")
    for p in data["plans"]:
        out.append(_render_plan(p))

    for conv in data["conversations"]:
        out.append(f"## Conversation `{conv['conversation_id']}` "
                   f"({conv['message_count']} messages)")
        if conv["rolling_summary"]:
            out.append("> **Rolling summary (compaction):** "
                       + (conv["rolling_summary"].get("summary") or ""))
        out.append("")
        for m in conv["messages"]:
            out.append(_render_message(m))
        out.append("")

    out.append("## Cost (per-request metering)")
    out.append(f"**Total: ${data['usage_total_usd']}** across {len(data['usage'])} calls")
    out.append("")
    for e in data["usage"]:
        out.append(
            f"- {e.get('feature')} · {e.get('model')} · in {e.get('tokens_in')} / "
            f"out {e.get('tokens_out')} · ${e.get('cost_usd')}"
        )
    out.append("")
    return "\n".join(out)


# --------------------------------------------------------------------- cli
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="export_session", description="Export a full coaching session for analysis."
    )
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown")
    parser.add_argument("--conversation", help="limit to one conversation id")
    parser.add_argument("--user", default=SINGLE_USER_ID, help="user id (default single-user)")
    parser.add_argument("-o", "--output", help="write to this file instead of stdout")
    args = parser.parse_args(argv)

    settings = get_settings()
    repo = make_repository(settings)
    data = _collect(repo, args.user, args.conversation)

    rendered = (
        json.dumps(data, indent=2)
        if args.format == "json"
        else _render_markdown(data)
    )

    if args.output:
        with open(args.output, "w") as fh:
            fh.write(rendered)
        print(f"wrote {args.output} ({len(rendered)} bytes) from {settings.database_url}",
              file=sys.stderr)
    else:
        print(rendered)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
