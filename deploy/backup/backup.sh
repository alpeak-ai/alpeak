#!/bin/sh
# Encrypted off-site backups of the database and the API volume (docs/backups.md).
#
#   backup.sh schedule        nightly at BACKUP_AT (default 03:30, container TZ), and a
#                             restore check on the 1st of the month; the container's job
#   backup.sh once            one backup now (plus the second copy if it's due today)
#   backup.sh copy            one backup to the second copy now
#   backup.sh restore-check [copy]
#                             restore the latest snapshot into a throwaway Postgres and
#                             count rows, without touching production
#   backup.sh snapshots [copy]
#                             list snapshots
#
# Everything goes to one restic repository (encrypted client-side with RESTIC_PASSWORD
# before it leaves the server): a custom-format pg_dump of the coach database, plus the
# apidata volume (Garmin tokens, already sealed by GARMIN_TOKEN_KEY, knowledge state).
# BACKUP_EXTRA_DATABASES (space-separated) adds other databases of the same server, one
# dump each (the restore check still restores the coach database only).
# Retention: 7 daily, 4 weekly, 6 monthly.
#
# Second copy (optional, e.g. a weekly copy at another provider): RESTIC_COPY_REPOSITORY +
# RESTIC_COPY_PASSWORD, with its own S3 key in COPY_AWS_ACCESS_KEY_ID /
# COPY_AWS_SECRET_ACCESS_KEY / COPY_AWS_DEFAULT_REGION. It gets its own snapshot of the
# same dump on BACKUP_COPY_DAY (1-7, Monday = 1, default 7; `daily` for every night), so it
# never depends on the first store being readable. Retention there: 8 weekly, 6 monthly
# (no copy outlives the six months the privacy notice gives for backups).
#
# Off when RESTIC_REPOSITORY is empty (local runs, PR previews): the container idles.
# Optional BACKUP_HEARTBEAT_URL (e.g. healthchecks.io): pinged on success, `/fail` on error.
set -eu

: "${PGHOST:=db}" "${PGUSER:=coach}" "${PGDATABASE:=coach}"
export PGHOST PGUSER PGDATABASE
APIDATA="${APIDATA:-/apidata}"
WORK="${BACKUP_WORK_DIR:-/tmp/backup}"
COPY_KEEP="--keep-weekly ${BACKUP_COPY_KEEP_WEEKLY:-8} --keep-monthly ${BACKUP_COPY_KEEP_MONTHLY:-6}"
KEEP="--keep-daily ${BACKUP_KEEP_DAILY:-7} --keep-weekly ${BACKUP_KEEP_WEEKLY:-4} --keep-monthly ${BACKUP_KEEP_MONTHLY:-6}"

LOCK="${BACKUP_LOCK_DIR:-/tmp/backup.lock}"
# What must outlive the container (every deploy starts a new one): the `backupstate`
# volume. Without it (a hand run of the image), the container's own scratch space.
STATE="${BACKUP_STATE_DIR:-/state}"
[ -d "$STATE" ] && [ -w "$STATE" ] || STATE=/tmp
# Left by a failed restore check until one passes: a backup that can't be restored keeps
# the alarm on, whatever the next night's upload says (and whatever was deployed since).
CHECK_FAILED="${BACKUP_CHECK_MARKER:-$STATE/backup.check-failed}"
# Touched by each backup that went through: a start that finds it old runs one now.
LAST_OK="$STATE/backup.last-ok"

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) backup: $*"; }

heartbeat() {  # $1 = "" (ok) or "/fail"
  [ -n "${BACKUP_HEARTBEAT_URL:-}" ] || return 0
  state=$1
  if [ -z "$state" ] && [ -e "$CHECK_FAILED" ]; then
    log "the last restore check failed: reporting that until one passes"
    state="/fail"
  fi
  curl -fsS -m 10 --retry 3 -o /dev/null "${BACKUP_HEARTBEAT_URL%/}$state" || log "heartbeat ping failed"
}

take_lock() {
  # One job at a time: a hand-run backup during the nightly one would share the scratch
  # directory and prune under it. A lock older than six hours is a run that died.
  if mkdir "$LOCK" 2>/dev/null; then return 0; fi
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +"${BACKUP_LOCK_STALE_MINUTES:-360}" 2>/dev/null)" ]; then
    log "taking over a lock left by a run that never finished"
    rmdir "$LOCK" 2>/dev/null || true
    mkdir "$LOCK" 2>/dev/null && return 0
  fi
  log "another backup job is running: not started"
  return 1
}

require_repo() {
  if [ -z "${RESTIC_REPOSITORY:-}" ] || [ -z "${RESTIC_PASSWORD:-}" ]; then
    log "RESTIC_REPOSITORY / RESTIC_PASSWORD not set: backups are off"
    return 1
  fi
}

copy_configured() {
  [ -n "${RESTIC_COPY_REPOSITORY:-}" ] && [ -n "${RESTIC_COPY_PASSWORD:-}" ]
}

copy_due() {
  copy_configured || return 1
  day="${BACKUP_COPY_DAY:-7}"
  [ "$day" = "daily" ] || [ "$(date +%u)" = "$day" ]
}

in_copy() {  # run "$@" against the second copy, with its own repository and key
  (
    export RESTIC_REPOSITORY="$RESTIC_COPY_REPOSITORY" RESTIC_PASSWORD="$RESTIC_COPY_PASSWORD"
    export AWS_ACCESS_KEY_ID="${COPY_AWS_ACCESS_KEY_ID:-}"
    export AWS_SECRET_ACCESS_KEY="${COPY_AWS_SECRET_ACCESS_KEY:-}"
    export AWS_DEFAULT_REGION="${COPY_AWS_DEFAULT_REGION:-}"
    "$@"
  )
}

require_copy() {
  copy_configured && return 0
  log "RESTIC_COPY_REPOSITORY / RESTIC_COPY_PASSWORD not set: no second copy"
  return 1
}

ensure_repo() {
  # Only a repository that is really not there yet is created (restic exits 10 for that).
  # A wrong password, a lock or an unreachable store fails the run instead: creating a
  # fresh repository then would hide the problem behind an empty one.
  rc=0
  restic cat config >/dev/null 2>&1 || rc=$?
  case "$rc" in
    0) ;;
    10) log "initialising the repository"; restic init ;;
    *) log "the repository can't be opened (restic exit $rc)"; return "$rc" ;;
  esac
}

dump() {
  # The dump is plain text until restic encrypts it: never left behind, even when the
  # upload fails (this runs in `run`'s subshell, so the trap fires when the job ends).
  trap 'rm -rf "$WORK"' EXIT
  rm -rf "$WORK" && (umask 077 && mkdir -p "$WORK")
  log "dumping $PGDATABASE from $PGHOST"
  pg_dump --format=custom --no-owner --file "$WORK/coach.dump"
  # How many tables the database had, kept beside the dump: the restore check must find
  # as many again.
  psql -Atc "select count(*) from information_schema.tables where table_schema = 'public'" \
    > "$WORK/tables.count" 2>/dev/null || rm -f "$WORK/tables.count"
  # Other databases on the same server (e.g. `zitadel` when the sign-in service keeps its
  # data here): one dump each, in the same snapshot.
  for db in ${BACKUP_EXTRA_DATABASES:-}; do
    case "$db" in
      *[!a-z0-9_]*) log "skipping database name '$db' (letters, digits and _ only)"; return 1 ;;
    esac
    log "dumping $db from $PGHOST"
    pg_dump --format=custom --no-owner --dbname "$db" --file "$WORK/$db.dump"
  done
}

upload() {  # $1 = tag, then the `restic forget` retention flags
  tag=$1; shift
  log "uploading snapshot"
  if [ -d "$APIDATA" ]; then
    restic backup --host alpeak --tag "$tag" "$WORK" "$APIDATA"
  else
    restic backup --host alpeak --tag "$tag" "$WORK"
  fi
  restic forget --host alpeak --tag "$tag" "$@" --prune
}

backup_once() {
  require_repo || return 0
  ensure_repo
  if copy_due; then in_copy ensure_repo; fi
  dump
  # shellcheck disable=SC2086
  upload nightly $KEEP
  if copy_due; then
    log "second copy"
    # shellcheck disable=SC2086
    in_copy upload nightly $COPY_KEEP
  fi
  log "done"
}

copy_once() {
  require_copy || return 1
  in_copy ensure_repo
  dump
  # shellcheck disable=SC2086
  in_copy upload nightly $COPY_KEEP
  log "done"
}

restore_check() {
  require_repo || return 0
  dir="$(mktemp -d)"
  trap 'pg_ctl -D "$dir/pg" -m immediate stop >/dev/null 2>&1 || true; rm -rf "$dir"' EXIT
  log "restoring the latest snapshot into a throwaway Postgres"
  restic restore latest --host alpeak --tag nightly --target "$dir/restore" \
    --include "$WORK/coach.dump" --include "$WORK/tables.count"
  initdb -D "$dir/pg" -U postgres --auth=trust >/dev/null
  pg_ctl -D "$dir/pg" -o "-c listen_addresses='' -c unix_socket_directories=$dir" -w start >/dev/null
  createdb -h "$dir" -U postgres coach_check
  pg_restore -h "$dir" -U postgres --no-owner --exit-on-error --single-transaction \
    --dbname coach_check "$dir/restore$WORK/coach.dump"
  tables=$(psql -h "$dir" -U postgres -d coach_check -Atc \
    "select count(*) from information_schema.tables where table_schema = 'public'")
  psql -h "$dir" -U postgres -d coach_check -Atc "analyze" >/dev/null
  rows=$(psql -h "$dir" -U postgres -d coach_check -Atc \
    "select coalesce(sum(n_live_tup), 0) from pg_stat_user_tables")
  if [ "${tables:-0}" -lt "${BACKUP_MIN_TABLES:-1}" ]; then
    log "restore check FAILED: fewer than ${BACKUP_MIN_TABLES:-1} tables"; return 1
  fi
  expected=$(cat "$dir/restore$WORK/tables.count" 2>/dev/null || true)
  if [ -n "$expected" ] && [ "$tables" != "$expected" ]; then
    log "restore check FAILED: $tables tables restored, the database had $expected"; return 1
  fi
  if [ "${rows:-0}" -lt "${BACKUP_MIN_ROWS:-0}" ]; then
    log "restore check FAILED: $rows rows, fewer than ${BACKUP_MIN_ROWS:-0}"; return 1
  fi
  restic check --read-data-subset=5%
  # Said only once everything above held.
  log "restore check ok: $tables tables, $rows rows"
}

run() {  # one job with heartbeat reporting; never kills the scheduler
  # The job runs in a subshell with `set -e` in force: called from `if`, a shell function
  # silently ignores `set -e`, and a failed pg_dump would still report "done".
  take_lock || return 75
  set +e
  ( set -e; "$@" )
  rc=$?
  set -e
  rmdir "$LOCK" 2>/dev/null || true
  case "$*" in
    *restore_check*)
      if [ "$rc" -eq 0 ]; then rm -f "$CHECK_FAILED"; else : > "$CHECK_FAILED"; fi ;;
    backup_once)
      if [ "$rc" -eq 0 ]; then : > "$LAST_OK"; fi ;;
  esac
  if [ "$rc" -eq 0 ]; then heartbeat ""; else log "$* failed (exit $rc)"; heartbeat "/fail"; fi
  return "$rc"
}

production() {  # like the API: anything but dev, test, e2e and preview
  case "$(printf '%s' "${APP_ENV:-production}" | tr '[:upper:]' '[:lower:]' | tr -d ' ')" in
    dev|test|e2e|preview) return 1 ;;
    *) return 0 ;;
  esac
}

overdue() {  # no backup went through in the last 26 hours (or ever)
  [ -z "$(find "$LAST_OK" -mmin -"${BACKUP_OVERDUE_MINUTES:-1560}" 2>/dev/null)" ]
}

schedule() {
  if ! require_repo; then
    # A production server with no backups must say so where the operator looks, again
    # every day: one line at start scrolls away.
    if production; then
      while :; do
        log "WARNING this is a production server with NO BACKUPS: set RESTIC_REPOSITORY and RESTIC_PASSWORD (docs/backups.md)"
        sleep 86400
      done
    fi
    exec sleep infinity
  fi
  at="${BACKUP_AT:-03:30}"
  log "nightly backup at $at ($(date +%Z)), restore check on the 1st"
  copy_configured && log "second copy on day ${BACKUP_COPY_DAY:-7} (1 = Monday)"
  if production && [ -z "${BACKUP_HEARTBEAT_URL:-}" ]; then
    log "WARNING no BACKUP_HEARTBEAT_URL: a backup that stops will not alert anyone (docs/backups.md)"
  fi
  [ -e "$CHECK_FAILED" ] && log "WARNING the last restore check failed: run backup.sh restore-check"
  if overdue; then
    # A deploy at backup time stops that night's run, and a new server has none yet:
    # catch up once the database has had time to start.
    log "no backup in the last day: running one in ${BACKUP_CATCHUP_DELAY:-120} s"
    sleep "${BACKUP_CATCHUP_DELAY:-120}"
    run backup_once || true
  fi
  while :; do
    now=$(date +%s)
    next=$(date -d "today $at" +%s)
    [ "$next" -le "$now" ] && next=$(date -d "tomorrow $at" +%s)
    sleep $((next - now))
    run backup_once || true
    if [ "$(date +%d)" = "01" ]; then
      run restore_check || true
      copy_configured && { run in_copy restore_check || true; }
    fi
  done
}

case "${1:-schedule}" in
  schedule) schedule ;;
  once) run backup_once ;;
  copy) run copy_once ;;
  restore-check)
    if [ "${2:-}" = "copy" ]; then require_copy && run in_copy restore_check; else run restore_check; fi ;;
  snapshots)
    if [ "${2:-}" = "copy" ]; then require_copy && in_copy restic snapshots; else require_repo && restic snapshots; fi ;;
  *) echo "usage: backup.sh [schedule|once|copy|restore-check [copy]|snapshots [copy]]" >&2; exit 2 ;;
esac
