"""After restoring a backup: erase again the accounts deleted since it was taken.

    python -m app.replay_deletions            # list them, change nothing
    python -m app.replay_deletions --apply    # erase them

See docs/backups.md ("Restore production") and app.coach.my_data.replay_deletions.
"""

from __future__ import annotations

import sys


def main(argv: list[str]) -> int:
    from app.coach import my_data
    from app.container import get_container

    apply = "--apply" in argv
    try:
        gone = my_data.replay_deletions(get_container(), apply=apply)
    except RuntimeError as exc:
        print(f"Not run: {exc}")
        return 2
    if not gone:
        print("No account was deleted since this backup was taken.")
        return 0
    verb = "Erased again" if apply else "Deleted since the backup (run with --apply to erase)"
    print(f"{verb}: {len(gone)} account(s)")
    for user_id in gone:
        print(f"  {user_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
