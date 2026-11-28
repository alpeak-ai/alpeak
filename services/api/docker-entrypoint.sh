#!/bin/sh
# Start the API as the unprivileged `app` user (services/api/Dockerfile).
#
# Volumes made by earlier images are owned by root, so when the container starts as root it
# first gives /data to `app` (only what isn't already theirs), keeps the Garmin tokenstore
# owner-only, then drops privileges for good with setpriv. Started as any other user (e.g.
# `docker run --user`), it just runs the command.
set -eu
if [ "$(id -u)" = "0" ]; then
  if [ -d /data ]; then
    find /data \( ! -user app -o ! -group app \) -exec chown app:app {} +
    [ -d /data/garminconnect ] && chmod 700 /data/garminconnect
  fi
  exec setpriv --reuid=app --regid=app --init-groups --no-new-privs -- "$@"
fi
exec "$@"
