#!/usr/bin/env bash
# Prints the commits on master's first-parent line in <range> that are NOT the release
# job's own "Release X.Y.Z" commits (one "<sha> <subject>" per line, nothing when none).
#
# A release commit is recognised by what it is, never by who it says wrote it (an author
# name and a subject are whatever a pull request's commits say): its subject is exactly
# "Release X.Y.Z" and it changes nothing but the version lines scripts/version.py writes.
# Anything else is a merge whose own CI has to pass before it ships.
set -euo pipefail
range="$1"
version_files='^(VERSION|services/api/pyproject\.toml|services/api/uv\.lock|apps/web/package\.json|apps/web/package-lock\.json|apps/web/ios/App/App\.xcodeproj/project\.pbxproj)$'

# The lines a release changes, and nothing else: the version itself, in each file's own
# spelling. A commit named "Release X.Y.Z" that touches only the lock files but changes a
# dependency in them is not a release (third audit L30): every line it adds must carry
# exactly X.Y.Z (or the build number), every line it removes must be a version line, and
# VERSION itself must be among the files.
is_release() {
  local c="$1" subject="$2" v files body
  [[ "$subject" =~ ^Release\ ([0-9]+\.[0-9]+\.[0-9]+)$ ]] || return 1
  v="${BASH_REMATCH[1]//./\\.}"
  files=$(git diff-tree --no-commit-id --name-only -r -m --first-parent "$c")
  grep -qx 'VERSION' <<<"$files" || return 1
  if grep -qvE "$version_files" <<<"$files"; then return 1; fi
  body=$(git diff-tree -p -U0 --no-commit-id -m --first-parent "$c" \
    | grep -E '^[+-]' | grep -vE '^(\+\+\+|---) ' || true)
  [ -n "$body" ] || return 1
  [ "$(wc -l <<<"$body")" -le 24 ] || return 1
  local added='^\+(('"$v"')|[[:space:]]*"version": "'"$v"'",?|version = "'"$v"'"|[[:space:]]*MARKETING_VERSION = '"$v"';|[[:space:]]*CURRENT_PROJECT_VERSION = [0-9]+;)$'
  local removed='^-(([0-9]+\.[0-9]+\.[0-9]+)|[[:space:]]*"version": "[0-9]+\.[0-9]+\.[0-9]+",?|version = "[0-9]+\.[0-9]+\.[0-9]+"|[[:space:]]*MARKETING_VERSION = [0-9.]+;|[[:space:]]*CURRENT_PROJECT_VERSION = [0-9]+;)$'
  if grep -E '^\+' <<<"$body" | grep -qvE "$added"; then return 1; fi
  if grep -E '^-' <<<"$body" | grep -qvE "$removed"; then return 1; fi
  return 0
}

for c in $(git rev-list --first-parent "$range"); do
  subject=$(git log -1 --format=%s "$c")
  if is_release "$c" "$subject"; then
    continue
  fi
  echo "$c $subject"
done
