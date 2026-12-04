#!/bin/sh
# Runs the self-host setup exactly as the README says (./alpeak init, ./alpeak up) and saves
# something through it, the way a browser does: on the default address (localhost:8080) and
# behind an HTTPS proxy (how the guide says to reach it from a phone). The browser tests run the API in dev mode,
# so only this catches a setup where the app opens but nothing can be saved.
# Needs Docker and openssl; run from the repo root:
#   sh deploy/test-selfhost.sh
set -eu

WORK=$(mktemp -d)
# Its own .env and project name: a checkout's own setup is left alone.
export ALPEAK_ENV_FILE="$WORK/.env" COMPOSE_PROJECT_NAME=alpeak-selfhost-test
PROXY=alpeak-selfhost-test-https
cleanup() {
  docker rm -f "$PROXY" >/dev/null 2>&1 || true
  COMPOSE_PROFILES=postgres docker compose --env-file "$ALPEAK_ENV_FILE" -f docker-compose.yml \
    -f deploy/selfhost.compose.yml down -v >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

fail=0
check() { # description, command...
  desc=$1; shift
  if "$@"; then echo "ok   $desc"; else echo "FAIL $desc"; fail=1; fi
}

# The README's steps, without a terminal: no AI key (everything but chat works).
./alpeak init </dev/null >/dev/null
check "init fills in the secrets" sh -c "! grep -qE '^(POSTGRES_PASSWORD|APP_TOKEN|ACCOUNT_HASH_KEY)=\$' '$ALPEAK_ENV_FILE'"
check "check is happy with the new settings" ./alpeak check
./alpeak up --build

check "the app answers on localhost:8080" sh -c "curl -fs http://127.0.0.1:8080/api/healthz | grep -q '\"ok\":true'"
check "the data is one SQLite file: no database container" sh -c "! docker ps --format '{{.Names}}' | grep -q '^alpeak-selfhost-test-db'"

save() { # base URL, Origin -> HTTP status of a settings save
  curl -sk -o /dev/null -w '%{http_code}' -X PUT "$1/api/me/settings" \
    -H "Origin: $2" -H 'Content-Type: application/json' -d '{}'
}
check "a save on localhost:8080 goes through" test "$(save http://localhost:8080 http://localhost:8080)" = 200
check "a save from another website is refused" test "$(save http://localhost:8080 https://evil.example)" = 403
# A website's own name pointed at this machine: nothing is served under it, also when the
# request claims a forwarded name.
named() { curl -s -o /dev/null -w '%{http_code}' -H "Host: $1" ${2:+-H "$2"} http://127.0.0.1:8080/api/plans; }
check "the app answers under localhost" test "$(named localhost:8080)" = 200
check "a public name it wasn't given is refused" test "$(named evil.example:8080)" = 403
check "a forwarded name doesn't get it past that" test "$(named evil.example:8080 'X-Forwarded-Host: localhost:8080')" = 403

# Behind an HTTPS proxy: TLS ends there and it talks plain http to the app, as Caddy,
# Traefik or Tailscale Serve do.
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \
  -keyout "$WORK/key.pem" -out "$WORK/cert.pem" >/dev/null 2>&1
cat > "$WORK/proxy.conf" <<'EOF'
server {
  listen 8443 ssl;
  ssl_certificate /certs/cert.pem;
  ssl_certificate_key /certs/key.pem;
  location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
  }
}
# A proxy that calls the app by its own address and says the visitor's in X-Forwarded-Host.
server {
  listen 8444 ssl;
  ssl_certificate /certs/cert.pem;
  ssl_certificate_key /certs/key.pem;
  location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host 127.0.0.1:8080;
    proxy_set_header X-Forwarded-Host $http_host;
    proxy_set_header X-Forwarded-Proto https;
  }
}
EOF
chmod 644 "$WORK/key.pem"
# The web image's own nginx base (apps/web/Dockerfile), so nothing new is pulled.
PROXY_IMAGE=$(sed -n 's/^FROM \(nginx:[^ ]*\).*/\1/p' apps/web/Dockerfile | head -n1)
docker run -d --name "$PROXY" --network host \
  -v "$WORK/proxy.conf:/etc/nginx/conf.d/default.conf:ro" -v "$WORK:/certs:ro" "$PROXY_IMAGE" >/dev/null
for _ in $(seq 1 50); do curl -fsk https://localhost:8443/api/healthz >/dev/null 2>&1 && break; sleep 0.2; done
check "a save behind an HTTPS proxy goes through" test "$(save https://localhost:8443 https://localhost:8443)" = 200
check "a save behind a proxy that sends X-Forwarded-Host goes through" test "$(save https://localhost:8444 https://localhost:8444)" = 200
check "behind HTTPS, a plain-http origin is refused" test "$(save https://localhost:8443 http://localhost:8443)" = 403

# Backup and restore (SQLite): a setting saved before the backup comes back after a
# restore, whatever changed in between.
locale() { curl -s http://localhost:8080/api/me/settings | sed -n 's/.*"locale":"\{0,1\}\([a-z]*\).*/\1/p'; }
setlocale() { curl -s -o /dev/null -X PUT http://localhost:8080/api/me/settings \
  -H 'Origin: http://localhost:8080' -H 'Content-Type: application/json' -d "{\"locale\":\"$1\"}"; }
export ALPEAK_BACKUP_DIR="$WORK/backups"
setlocale fr
./alpeak backup >/dev/null
copy=$(ls "$ALPEAK_BACKUP_DIR"/alpeak-*.tar.gz 2>/dev/null | head -n1)
check "backup writes a copy" test -s "$copy"
check "the copy holds the database" sh -c "tar -tzf '$copy' | grep -qx coach.db"
setlocale en
./alpeak restore "$copy" </dev/null >/dev/null
check "restore brings the saved setting back" test "$(locale)" = fr

logs() { docker compose --env-file "$ALPEAK_ENV_FILE" -f docker-compose.yml -f deploy/selfhost.compose.yml logs "$@"; }
check "no hosted-service warnings in the logs" sh -c "! { $(command -v docker) compose --env-file '$ALPEAK_ENV_FILE' -f docker-compose.yml -f deploy/selfhost.compose.yml logs api web 2>&1 | grep -i 'warning'; }"
check "no backup container unless asked for" sh -c "! docker ps --format '{{.Names}}' | grep -q '^alpeak-selfhost-test-backup'"
[ "$fail" = 0 ] || logs api web | tail -n 50

# Postgres instead (DATABASE=postgres): its own container, and backup/restore through it.
docker rm -f "$PROXY" >/dev/null 2>&1 || true
COMPOSE_PROFILES=postgres docker compose --env-file "$ALPEAK_ENV_FILE" -f docker-compose.yml \
  -f deploy/selfhost.compose.yml down -v >/dev/null 2>&1
sed -i 's/^DATABASE=.*/DATABASE=postgres/' "$ALPEAK_ENV_FILE"
./alpeak up >/dev/null
check "postgres: the database container runs" sh -c "docker ps --format '{{.Names}}' | grep -q '^alpeak-selfhost-test-db'"
check "postgres: the app uses it" sh -c "curl -s http://localhost:8080/api/healthz | grep -q '\"database\":\"ok\"'"
setlocale fr
check "postgres: a save goes through" test "$(locale)" = fr
./alpeak backup >/dev/null
dump=$(ls "$ALPEAK_BACKUP_DIR"/alpeak-*.dump 2>/dev/null | head -n1)
check "postgres: backup writes a dump" test -s "$dump"
setlocale en
./alpeak restore "$dump" </dev/null >/dev/null
check "postgres: restore brings the saved setting back" test "$(locale)" = fr
[ "$fail" = 0 ] || logs api db | tail -n 50
exit $fail
