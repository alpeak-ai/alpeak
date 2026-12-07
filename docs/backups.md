# Backups and restore

The `backup` service in `docker-compose.yml` (image `deploy/backup/`) keeps
encrypted off-site copies of everything the app can't rebuild:

- the Postgres database (`pg_dump --format=custom` of `coach`: plans, logs, chat, profile,
  accounts, usage),
- the `apidata` volume (Garmin tokens, already encrypted by `GARMIN_TOKEN_KEY`, the
  knowledge curation state), mounted read-only.

It uses [restic](https://restic.net): data is encrypted on the server with
`RESTIC_PASSWORD` before it leaves, deduplicated, and kept 7 daily, 4 weekly and 6 monthly.
Every night at `BACKUP_AT` (default 03:30, the container's `TZ`) it takes a snapshot and
prunes old ones. On the 1st of each month it also runs a **restore check**: it restores the
latest dump into a throwaway Postgres inside the backup container (never production), and
counts tables and rows, then verifies a random 5% of the stored data.

A run that can't open the repository (wrong password, store unreachable) fails and pings
`/fail`; a new repository is only created when none exists yet. The plain dump is deleted
when the run ends, whether or not the upload worked.

The server's storage key can also delete snapshots (pruning needs it), so someone who took
over the server could erase the backups too. If the bucket supports it, turn on versioning
or an object lock of a few weeks on the bucket: deleted snapshots then stay recoverable
for that long, without any change here.

With `RESTIC_REPOSITORY` empty the service idles and backs up nothing. Keep it empty on PR
previews (Coolify creates the preview copies of variables blank). On a production server
(`APP_ENV` anything but dev, test, e2e or preview) the container then logs a warning every
day, and it warns at start when `BACKUP_HEARTBEAT_URL` is missing: without the ping, a
backup that stops alerts nobody.

When the last backup went through, and whether the last restore check failed, are kept on
the small `backupstate` volume, so they survive deploys (each one starts a new
container). A container that starts and finds no backup in the last 26 hours runs one two
minutes later: a deploy at backup time, or a brand-new server, doesn't wait for the next
night.

**Before the first person is invited:** set the heartbeat URL, turn on object lock or
versioning on both buckets (below), and run `backup.sh restore-check` once by hand.

## Setup (Coolify env of the app)

| Variable | Value |
| --- | --- |
| `RESTIC_REPOSITORY` | e.g. `s3:https://s3.example.com/my-backups` (any restic backend) |
| `RESTIC_PASSWORD` | long random (`openssl rand -base64 48`). **Without it no backup can be read**: keep a copy in your password manager, outside the server. |
| `BACKUP_S3_ACCESS_KEY_ID`, `BACKUP_S3_SECRET_ACCESS_KEY` | an S3 key that can only reach the backup bucket |
| `BACKUP_S3_REGION` | the provider's region, if it needs one |
| `BACKUP_HEARTBEAT_URL` | optional: a healthchecks.io-style URL, pinged after each run (`/fail` on error), so a silent stop alerts you |
| `BACKUP_AT` | optional, `HH:MM` |
| `BACKUP_EXTRA_DATABASES` | optional: other databases on the same Postgres to back up too, space-separated (e.g. `zitadel` when the sign-in service keeps its data there). One dump each, in the same snapshot; the restore check restores only the app's database. |

The repository is created on the first run.

## Second copy (optional)

A second store at another provider gets its own
snapshot of the same nightly dump, by default once a week. It has its own password and its
own storage key, so losing either store, or one provider's account, leaves the other one
readable. It is a separate restic repository, restored exactly like the first.

| Variable | Value |
| --- | --- |
| `RESTIC_COPY_REPOSITORY` | e.g. `s3:https://<account-id>.eu.r2.cloudflarestorage.com/my-backups` |
| `RESTIC_COPY_PASSWORD` | a different long random password; keep it in your password manager too |
| `BACKUP_COPY_S3_ACCESS_KEY_ID`, `BACKUP_COPY_S3_SECRET_ACCESS_KEY` | a key that can only reach that bucket |
| `BACKUP_COPY_S3_REGION` | `auto` for R2, or the provider's region |
| `BACKUP_COPY_DAY` | optional: `1`-`7` (Monday = 1, default `7`), or `daily` |

Retention there is 8 weekly and 6 monthly snapshots: the privacy notice tells people
backup copies are gone after six months, so neither store keeps one longer (don't raise
`BACKUP_KEEP_MONTHLY` or `BACKUP_COPY_KEEP_MONTHLY` past 6 without changing the notice). The monthly restore check runs on
both stores. With `RESTIC_COPY_REPOSITORY` empty there is no second copy.

Only one job runs at a time (a hand-run job during the nightly one is refused). The
monthly restore check must find as many tables as the database had when it was dumped; if
it fails, the heartbeat keeps reporting a failure every night until a restore check passes
(`backup.sh restore-check`), so the next night's upload can't clear the alarm.

## Run it by hand

From the server (or through the Coolify terminal of the `backup` container):

```sh
docker exec <backup-container> backup.sh once            # a snapshot now
docker exec <backup-container> backup.sh snapshots       # what exists
docker exec <backup-container> backup.sh restore-check   # restore drill, no production impact
docker exec <backup-container> backup.sh copy            # a snapshot to the second copy now
docker exec <backup-container> backup.sh snapshots copy  # what the second copy holds
docker exec <backup-container> backup.sh restore-check copy
```

`deploy/backup/test-roundtrip.sh` runs the whole cycle against a throwaway Postgres in CI.

## Restore production

1. Stop the `api` service (so the scheduler doesn't write or push while restoring).
2. Pull the latest snapshot into the backup container's scratch space:
   `docker exec <backup> restic restore latest --host alpeak --tag nightly --target /tmp/r`
   From the second copy instead:
   `docker exec <backup> sh -c 'RESTIC_REPOSITORY=$RESTIC_COPY_REPOSITORY RESTIC_PASSWORD=$RESTIC_COPY_PASSWORD AWS_ACCESS_KEY_ID=$COPY_AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY=$COPY_AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION=$COPY_AWS_DEFAULT_REGION restic restore latest --host alpeak --tag nightly --target /tmp/r'`
3. Database: `docker exec <backup> pg_restore --clean --if-exists --no-owner --single-transaction --exit-on-error --dbname coach /tmp/r/tmp/backup/coach.dump`
   (one transaction: it either restores everything or leaves the database as it was, never half)
   (the container already has `PGHOST`/`PGUSER`/`PGPASSWORD` for the `db` service).
4. API volume: copy `/tmp/r/apidata/` back into the `apidata` volume (for example a
   one-off container with both mounted). Keep the same `GARMIN_TOKEN_KEY`, or the Garmin
   tokens can't be opened and Garmin must be connected again.
5. Start `api`, open `/api/healthz`, check a plan and the chat.
6. Erase again the accounts people deleted after the snapshot was taken (a restore brings
   their data back; their sign-in at ZITADEL stays deleted, which is how they are found):
   `docker exec <api> python -m app.replay_deletions` lists them,
   `docker exec <api> python -m app.replay_deletions --apply` erases them. Needs
   `OIDC_ADMIN_TOKEN`. Do this before telling anyone the app is back.

Moving to a new server is the same restore with a fresh Coolify: set the env first
(including `GARMIN_TOKEN_KEY` and the backup variables), restore, then start.
