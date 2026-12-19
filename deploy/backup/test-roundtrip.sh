#!/usr/bin/env bash
# Keyless round trip of the backup image (CI `build` job, or locally with Docker):
# a Postgres with pgvector data -> backup.sh once -> backup.sh restore-check must find the
# rows again; and a backup whose database is unreachable must fail (exit != 0), never
# report "done". Uses a local restic repository in a throwaway volume.
set -euo pipefail
cd "$(dirname "$0")/../.."
tag=alpeak-backup:roundtrip
id=$RANDOM
net=bk-$id db=bk-db-$id repo=bk-repo-$id copy=bk-copy-$id data=bk-data-$id
cleanup() {
  docker rm -f "$db" >/dev/null 2>&1 || true
  docker volume rm -f "$repo" "$copy" "$data" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
}
trap cleanup EXIT

# BACKUP_IMAGE= an already built image (skips the build).
if [ -n "${BACKUP_IMAGE:-}" ]; then tag=$BACKUP_IMAGE; else docker build -q -t "$tag" -f deploy/backup/Dockerfile . >/dev/null; fi
docker network create "$net" >/dev/null
docker volume create "$repo" >/dev/null && docker volume create "$copy" >/dev/null && docker volume create "$data" >/dev/null
# Volumes as the API leaves them: owned by its unprivileged user, tokens owner-only.
docker run --rm --user root --entrypoint sh -v "$repo:/repo" -v "$copy:/copy" -v "$data:/data" "$tag" -c \
  'mkdir -p /data/garminconnect && echo sealed > /data/garminconnect/garmin_tokens.json &&
   chmod 700 /data/garminconnect && chmod 600 /data/garminconnect/garmin_tokens.json &&
   chown -R 10001:10001 /repo /copy /data'
docker run -d --name "$db" --network "$net" --user postgres --entrypoint docker-entrypoint.sh \
  -e POSTGRES_USER=coach -e POSTGRES_PASSWORD=pw -e POSTGRES_DB=coach "$tag" postgres >/dev/null
for _ in $(seq 1 30); do docker exec "$db" pg_isready -U coach -q && break; sleep 1; done
sleep 2
docker exec "$db" psql -U coach -d coach -qc \
  "create extension vector; create table t(id int, v vector(3));
   insert into t select g, '[1,2,3]' from generate_series(1, 321) g;"

run() {
  docker run --rm --network "$net" --cap-drop ALL --security-opt no-new-privileges:true \
    -e PGHOST="$1" -e PGPASSWORD=pw -e RESTIC_REPOSITORY=/repo -e RESTIC_PASSWORD=test \
    -v "$repo:/repo" -v "$data:/apidata:ro" "$tag" "${@:2}"
}

run "$db" once
out=$(run "$db" restore-check 2>&1) || { echo "$out"; exit 1; }
echo "$out" | grep -q "restore check ok: 1 tables, 321 rows" || { echo "$out"; echo "restore check lost rows"; exit 1; }
# A listing is read whole before it is searched: `| grep -q` stops reading at the first
# match, the command writing it then fails on a closed pipe, and pipefail calls that a miss.
out=$(run "$db" snapshots)
grep -q /apidata <<<"$out" || { echo "apidata missing from the snapshot"; exit 1; }
# Other databases of the same server (BACKUP_EXTRA_DATABASES) get their own dump.
docker exec "$db" psql -U coach -d coach -qc "create database extra"
docker run --rm --network "$net" --cap-drop ALL --security-opt no-new-privileges:true \
  -e PGHOST="$db" -e PGPASSWORD=pw -e RESTIC_REPOSITORY=/repo -e RESTIC_PASSWORD=test \
  -e BACKUP_EXTRA_DATABASES=extra -v "$repo:/repo" -v "$data:/apidata:ro" "$tag" once >/dev/null
out=$(docker run --rm --entrypoint restic -e RESTIC_REPOSITORY=/repo -e RESTIC_PASSWORD=test \
  -v "$repo:/repo" "$tag" ls latest)
grep -q '/extra.dump$' <<<"$out" || { echo "extra database missing from the snapshot"; exit 1; }
if run nohost once >/dev/null 2>&1; then
  echo "a backup with no database reported success"; exit 1
fi
# A wrong password must fail the run, never start a fresh empty repository over the real one.
if docker run --rm --network "$net" --cap-drop ALL --security-opt no-new-privileges:true \
    -e PGHOST="$db" -e PGPASSWORD=pw -e RESTIC_REPOSITORY=/repo -e RESTIC_PASSWORD=wrong \
    -v "$repo:/repo" -v "$data:/apidata:ro" "$tag" once >/dev/null 2>&1; then
  echo "a backup with the wrong password reported success"; exit 1
fi
out=$(run "$db" snapshots)
grep -q /apidata <<<"$out" || { echo "the repository was replaced after a wrong password"; exit 1; }
# A failed backup leaves no plain dump behind.
left=$(docker run --rm --network "$net" --cap-drop ALL --entrypoint sh \
    -e PGHOST=nohost -e PGPASSWORD=pw -e RESTIC_REPOSITORY=/repo -e RESTIC_PASSWORD=test \
    -v "$repo:/repo" "$tag" -c 'backup.sh once >/dev/null 2>&1; ls /tmp/backup 2>/dev/null | wc -l')
[ "$left" = "0" ] || { echo "a failed backup left the dump on disk"; exit 1; }

# Second copy: its own repository and password, a snapshot of the same dump, restorable alone.
copyrun() {
  docker run --rm --network "$net" --cap-drop ALL --security-opt no-new-privileges:true \
    -e PGHOST="$1" -e PGPASSWORD=pw -e RESTIC_REPOSITORY=/repo -e RESTIC_PASSWORD=test \
    -e RESTIC_COPY_REPOSITORY=/copy -e RESTIC_COPY_PASSWORD="${COPY_PW:-copytest}" -e BACKUP_COPY_DAY=daily \
    -v "$repo:/repo" -v "$copy:/copy" -v "$data:/apidata:ro" "$tag" "${@:2}"
}
copyrun "$db" once
out=$(copyrun "$db" snapshots copy)
grep -q /apidata <<<"$out" || { echo "the second copy has no snapshot"; exit 1; }
out=$(copyrun "$db" restore-check copy 2>&1) || { echo "$out"; exit 1; }
echo "$out" | grep -q "restore check ok: 1 tables, 321 rows" || { echo "$out"; echo "second copy lost rows"; exit 1; }
# Not due today: only the first store gets the night's snapshot.
out=$(docker run --rm --network "$net" --cap-drop ALL -e PGHOST="$db" -e PGPASSWORD=pw \
  -e RESTIC_REPOSITORY=/repo -e RESTIC_PASSWORD=test -e RESTIC_COPY_REPOSITORY=/copy \
  -e RESTIC_COPY_PASSWORD=copytest -e BACKUP_COPY_DAY=9 \
  -v "$repo:/repo" -v "$copy:/copy" -v "$data:/apidata:ro" "$tag" once 2>&1) || { echo "$out"; exit 1; }
if echo "$out" | grep -q "second copy"; then echo "the second copy ran on a day it wasn't due"; exit 1; fi
# A wrong copy password fails the run (never a fresh empty copy) and is reported.
if COPY_PW=wrong copyrun "$db" once >/dev/null 2>&1; then
  echo "a second copy with the wrong password reported success"; exit 1
fi

# State that outlives the container (every deploy starts a new one): a start with no
# backup in the last day runs one, a start after one doesn't, and a failed restore check
# is still known to the next container.
state=bk-state-$id
docker volume create "$state" >/dev/null
trap 'docker rm -f "$sched" >/dev/null 2>&1 || true; docker volume rm -f "$state" >/dev/null 2>&1 || true; cleanup' EXIT
sched=bk-sched-$id
staterun() {  # $1 = seconds to let the scheduler run, then extra `docker run` args
  secs=$1; shift
  docker rm -f "$sched" >/dev/null 2>&1 || true
  docker run -d --name "$sched" --network "$net" --cap-drop ALL --security-opt no-new-privileges:true \
    -e BACKUP_CATCHUP_DELAY=0 "$@" "$tag" schedule >/dev/null
  for _ in $(seq 1 "$secs"); do
    docker logs "$sched" 2>&1 | grep -q "backup: done" && break; sleep 1
  done
  docker logs "$sched" 2>&1; docker rm -f "$sched" >/dev/null 2>&1 || true
}
withrepo=(-e PGHOST="$db" -e PGPASSWORD=pw -e RESTIC_REPOSITORY=/repo -e RESTIC_PASSWORD=test
  -v "$repo:/repo" -v "$data:/apidata:ro" -v "$state:/state")
out=$(staterun 60 "${withrepo[@]}")
echo "$out" | grep -q "no backup in the last day" || { echo "$out"; echo "a new server did not back up at start"; exit 1; }
echo "$out" | grep -q "backup: done" || { echo "$out"; echo "the catch-up backup did not finish"; exit 1; }
echo "$out" | grep -q "WARNING no BACKUP_HEARTBEAT_URL" || { echo "$out"; echo "production with no alert ping said nothing"; exit 1; }
out=$(staterun 8 "${withrepo[@]}")
if echo "$out" | grep -q "no backup in the last day"; then echo "$out"; echo "a redeploy ran a second backup"; exit 1; fi
docker run --rm --entrypoint sh -v "$state:/state" "$tag" -c ': > /state/backup.check-failed'
out=$(staterun 8 "${withrepo[@]}")
echo "$out" | grep -q "the last restore check failed" || { echo "$out"; echo "a failed restore check was forgotten by the next container"; exit 1; }
# Production without backups says so; a preview stays quiet.
out=$(staterun 4)
echo "$out" | grep -q "NO BACKUPS" || { echo "$out"; echo "production without backups said nothing"; exit 1; }
out=$(staterun 4 -e APP_ENV=preview)
if echo "$out" | grep -q "NO BACKUPS"; then echo "a preview warned about backups"; exit 1; fi

echo "backup round trip ok"
