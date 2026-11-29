#!/usr/bin/env bash
# Watches the public site while a deploy runs (docs/deploys.md, "Checking a deploy").
#
#   scripts/deploy-probe.sh https://app.alpeak.ai probe.log   # runs until probe.log.stop exists
#   scripts/deploy-probe.sh --report probe.log                 # prints a summary, fails on any error
#
# Two requests a second (the API's health check and the web app's page): enough to see a gap of
# one second, gentle enough for the site's rate limits. Each line is "<epoch> <path> <status>".
set -uo pipefail

if [ "${1:-}" = "--report" ]; then
  log=$2
  total=$(wc -l < "$log" | tr -d ' ')
  bad=$(awk '$3 != "200"' "$log")
  echo "probe: $total requests"
  if [ -n "$bad" ]; then
    echo "probe: $(printf '%s\n' "$bad" | wc -l | tr -d ' ') failed:"
    printf '%s\n' "$bad" | head -50
    exit 1
  fi
  [ "$total" -gt 0 ] || { echo "probe: no requests made"; exit 1; }
  echo "probe: every request answered 200"
  exit 0
fi

base=${1:?site URL}
log=${2:?log file}
: > "$log"
while [ ! -e "$log.stop" ]; do
  for path in /api/healthz /; do
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$base$path" || true)
    echo "$(date +%s) $path ${code:-000}" >> "$log"
    sleep 0.5
  done
done
