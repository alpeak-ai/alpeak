#!/bin/sh
# Checks the web image's nginx from the outside:
# security headers on every kind of response, no version in the Server header, the sign-in
# provider allowed in the policy (and a malformed one refused), and the visitor's address
# taken from the hosting proxy's X-Forwarded-For. Runs with the same few capabilities as
# docker-compose.yml, so a change that needs more fails here. Needs Docker; run from the repo root:
#   sh apps/web/nginx/test-image.sh
set -eu

IMAGE=${IMAGE:-alpeak-web-headers-test}
[ -n "${SKIP_BUILD:-}" ] || docker build -q -f apps/web/Dockerfile -t "$IMAGE" . >/dev/null

fail=0
check() { # description, command...
  desc=$1; shift
  if "$@"; then echo "ok   $desc"; else echo "FAIL $desc"; fail=1; fi
}
start() { # name, env...
  name=$1; shift
  docker rm -f "$name" >/dev/null 2>&1 || true
  # Nothing answers as "api" here: API calls get the "updating" stand-in (section 4 runs one).
  docker run -d --name "$name" --add-host api:127.0.0.1 -p 127.0.0.1::80 \
    --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID --cap-add NET_BIND_SERVICE \
    --security-opt no-new-privileges:true "$@" "$IMAGE" >/dev/null
  port=$(docker port "$name" 80/tcp | head -n1 | sed 's/.*://')
  for _ in $(seq 1 50); do curl -fs "http://127.0.0.1:$port/" >/dev/null 2>&1 && break; sleep 0.2; done
  echo "$port"
}
headers() { curl -s -D - -o /dev/null "$@"; }
has() { printf '%s' "$1" | tr -d '\r' | grep -qi -- "$2"; }
lacks() { ! has "$1" "$2"; }

# 1. Account sign-in, HSTS on.
p=$(start web-oidc -e OIDC_ISSUER=https://auth.example.com -e HSTS_MAX_AGE=31536000)
for path in / /index.html /sw.js /privacypolicy.html /plan /api/healthz /missing.png; do
  h=$(headers "http://127.0.0.1:$p$path")
  check "$path has the policy" has "$h" "^content-security-policy: default-src 'self'; script-src 'self';"
  check "$path allows the sign-in provider" has "$h" "connect-src 'self' https://auth.example.com;"
  check "$path refuses framing" has "$h" "^x-frame-options: DENY"
  check "$path has nosniff" has "$h" "^x-content-type-options: nosniff"
  check "$path has HSTS" has "$h" "^strict-transport-security: max-age=31536000"
  check "$path hides the nginx version" has "$h" "^server: nginx$"
done
check "the shell is still not cached" has "$(headers "http://127.0.0.1:$p/index.html")" "^cache-control: no-cache"
# No live updates in this image (the hosted one adds them): a plain 404, never the app's
# page, which the phone app would try to read as the update list.
check "no live update list is a 404" has "$(headers "http://127.0.0.1:$p/app-updates/latest.json")" "^HTTP/1.1 404"

curl -s -o /dev/null -H 'X-Forwarded-For: 203.0.113.7' "http://127.0.0.1:$p/"
sleep 0.3
check "the visitor's address comes from the proxy's X-Forwarded-For" sh -c "docker logs web-oidc 2>/dev/null | grep -q '^203.0.113.7 '"
docker rm -f web-oidc >/dev/null

# 2. Shared-token mode, no HSTS, a malformed issuer and untrusted proxy addresses.
p=$(start web-token -e APP_TOKEN=abc123 -e "OIDC_ISSUER=https://evil.example.com; script-src *" -e HSTS_MAX_AGE=soon -e REAL_IP_FROM=off)
h=$(headers "http://127.0.0.1:$p/")
check "a malformed issuer is left out of the policy" lacks "$h" "evil.example.com"
check "the policy is intact" has "$h" "connect-src 'self'; frame-src 'self'; "
check "no HSTS unless asked for" lacks "$h" "strict-transport-security"
check "a self-hosted server (shared token) doesn't warn about public-site settings" sh -c "! docker logs web-token 2>&1 | grep -q 'WARNING'"
curl -s -o /dev/null -H 'X-Forwarded-For: 203.0.113.9' "http://127.0.0.1:$p/"
sleep 0.3
check "X-Forwarded-For is ignored when no proxy is trusted" sh -c "! docker logs web-token 2>/dev/null | grep -q '^203.0.113.9 '"
docker rm -f web-token >/dev/null

# 3. Production without HSTS or a narrowed proxy list says so; a tunnel's header is used.
p=$(start web-tunnel -e OIDC_ISSUER=https://auth.example.com -e REAL_IP_HEADER=CF-Connecting-IP)
check "production warns when HSTS is off" sh -c "docker logs web-tunnel 2>&1 | grep -q 'WARNING HSTS is off'"
check "production warns when REAL_IP_FROM is the broad default" sh -c "docker logs web-tunnel 2>&1 | grep -q 'WARNING REAL_IP_FROM is not set'"
curl -s -o /dev/null -H 'CF-Connecting-IP: 198.51.100.4' -H 'X-Forwarded-For: 203.0.113.11' "http://127.0.0.1:$p/"
sleep 0.3
check "behind a tunnel the visitor's address comes from CF-Connecting-IP" sh -c "docker logs web-tunnel 2>/dev/null | grep -q '^198.51.100.4 '"
docker rm -f web-tunnel >/dev/null
p=$(start web-preview -e APP_ENV=preview -e APP_TOKEN=abc123 -e REAL_IP_FROM=172.18.0.1/32)
check "a preview doesn't warn about production settings" sh -c "! docker logs web-preview 2>&1 | grep -q 'WARNING'"
# A preview installs as its own app (name, icon) next to the real one on a phone.
check "a preview installs as Alpeak Preview" sh -c "curl -s http://127.0.0.1:$p/manifest.webmanifest | grep -q '\"name\":\"Alpeak Preview\",\"short_name\":\"Preview\"'"
check "a preview's app icons are its own" sh -c "curl -s http://127.0.0.1:$p/manifest.webmanifest | grep -q '\"/preview-icon-192.png\"' && ! curl -s http://127.0.0.1:$p/manifest.webmanifest | grep -q '\"/icon-'"
check "a preview's page has its own title and icons" sh -c "curl -s http://127.0.0.1:$p/ | grep -q '<title>Alpeak Preview</title>' && curl -s http://127.0.0.1:$p/ | grep -q 'href=\"/preview-apple-touch-icon.png\"'"
check "the preview icons are served" sh -c "curl -sf -o /dev/null http://127.0.0.1:$p/preview-icon-512.png"
docker restart web-preview >/dev/null
p=$(docker port web-preview 80/tcp | head -n1 | sed 's/.*://')
for _ in $(seq 1 50); do curl -fs "http://127.0.0.1:$p/" >/dev/null 2>&1 && break; sleep 0.2; done
check "a restarted preview keeps one name" sh -c "curl -s http://127.0.0.1:$p/manifest.webmanifest | grep -q '\"name\":\"Alpeak Preview\",'"
docker rm -f web-preview >/dev/null
p=$(start web-prod -e OIDC_ISSUER=https://auth.example.com)
check "production stays Alpeak" sh -c "curl -s http://127.0.0.1:$p/manifest.webmanifest | grep -q '\"name\":\"Alpeak\",\"short_name\":\"Alpeak\"' && curl -s http://127.0.0.1:$p/ | grep -q '<title>Alpeak</title>'"
docker rm -f web-prod >/dev/null

# 4. A deploy replaces the API container (zero-downtime deploys, PR 2): while none answers,
#    the app gets a marked 503 it retries; a new container at a new address is found again
#    within seconds (nginx looks the name up again instead of keeping the first address).
#    The API is reached by a network alias set in API_UPSTREAM, as in production where the API
#    is its own Coolify app.
NET=alpeak-web-test-net
API_IMAGE=${API_IMAGE:-python:3.12-slim}
docker network rm "$NET" >/dev/null 2>&1 || true
docker network create "$NET" >/dev/null
api_up() { # name: a stand-in API that answers every path with it
  docker run -d --name "$1" --network "$NET" --network-alias alpeak-api "$API_IMAGE" \
    python -c "import http.server as h
class H(h.BaseHTTPRequestHandler):
    def do_GET(s):
        b=('$1 '+s.path).encode()
        if s.path=='/echo': b=('host=%s proto=%s' % (s.headers['Host'], s.headers['X-Forwarded-Proto'])).encode()
        s.send_response(200); s.send_header('Content-Type','text/plain'); s.end_headers(); s.wfile.write(b)
h.ThreadingHTTPServer(('',8080),H).serve_forever()" >/dev/null
}
docker rm -f web-deploy api-old api-new >/dev/null 2>&1 || true
docker run -d --name web-deploy --network "$NET" -p 127.0.0.1::80 -e OIDC_ISSUER=https://auth.example.com \
  -e API_UPSTREAM=alpeak-api:8080 \
  --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID --cap-add NET_BIND_SERVICE \
  --security-opt no-new-privileges:true "$IMAGE" >/dev/null
p=$(docker port web-deploy 80/tcp | head -n1 | sed 's/.*://')
for _ in $(seq 1 50); do curl -fs "http://127.0.0.1:$p/" >/dev/null 2>&1 && break; sleep 0.2; done
h=$(headers "http://127.0.0.1:$p/api/healthz")
check "no API: a 503 the app recognises" has "$h" "^HTTP/1.1 503"
check "no API: marked as updating" has "$h" "^x-alpeak-updating: 1"
check "no API: the stand-in has the policy" has "$h" "^content-security-policy: default-src 'self'"
check "no API: the stand-in is JSON" sh -c "curl -s http://127.0.0.1:$p/api/healthz | grep -q '\"reason\":\"updating\"'"
api_up api-old
for _ in $(seq 1 50); do curl -fs "http://127.0.0.1:$p/api/healthz" >/dev/null 2>&1 && break; sleep 0.2; done
check "the API gets the path without /api, query kept" sh -c "curl -s 'http://127.0.0.1:$p/api/plans/x?week=2' | grep -qx 'api-old /plans/x?week=2'"
# The API refuses writes whose Origin isn't the address the browser used, so it must see
# that address with its port, and https when an HTTPS proxy in front says so.
check "the API sees the address with its port" sh -c "curl -s http://127.0.0.1:$p/api/echo | grep -qx 'host=127.0.0.1:$p proto=http'"
check "a trusted proxy's https reaches the API" sh -c "curl -s -H 'X-Forwarded-Proto: https' http://127.0.0.1:$p/api/echo | grep -q 'proto=https$'"
check "a trusted proxy's X-Forwarded-Host reaches the API" sh -c "curl -s -H 'X-Forwarded-Host: box.example.ts.net' http://127.0.0.1:$p/api/echo | grep -q '^host=box.example.ts.net '"
check "a malformed X-Forwarded-Host is ignored" sh -c "curl -s -H 'X-Forwarded-Host: a b;c' http://127.0.0.1:$p/api/echo | grep -q '^host=127.0.0.1:$p '"
check "an unknown X-Forwarded-Proto value is ignored" sh -c "curl -s -H 'X-Forwarded-Proto: gopher' http://127.0.0.1:$p/api/echo | grep -q 'proto=http$'"
docker rm -f web-untrusted >/dev/null 2>&1 || true
docker run -d --name web-untrusted --network "$NET" -p 127.0.0.1::80 -e OIDC_ISSUER=https://auth.example.com \
  -e API_UPSTREAM=alpeak-api:8080 -e REAL_IP_FROM=off \
  --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID --cap-add NET_BIND_SERVICE \
  --security-opt no-new-privileges:true "$IMAGE" >/dev/null
pu=$(docker port web-untrusted 80/tcp | head -n1 | sed 's/.*://')
for _ in $(seq 1 50); do curl -fs "http://127.0.0.1:$pu/" >/dev/null 2>&1 && break; sleep 0.2; done
check "X-Forwarded-Host is ignored when no proxy is trusted" sh -c "curl -s -H 'X-Forwarded-Host: evil.example' http://127.0.0.1:$pu/api/echo | grep -q '^host=127.0.0.1:$pu '"
check "X-Forwarded-Proto is ignored when no proxy is trusted" sh -c "curl -s -H 'X-Forwarded-Proto: https' http://127.0.0.1:$pu/api/echo | grep -q 'proto=http$'"
docker rm -f web-untrusted >/dev/null
docker rm -f api-old >/dev/null
check "API gone: the stand-in again" sh -c "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:$p/api/healthz | grep -qx 503"
docker run -d --name api-pad --network "$NET" "$API_IMAGE" sleep 60 >/dev/null  # takes the old address
api_up api-new
ok=1
for _ in $(seq 1 50); do curl -s "http://127.0.0.1:$p/api/healthz" | grep -q '^api-new' && { ok=0; break; }; sleep 0.2; done
check "a new API container at a new address is found within 10 s" test "$ok" = 0
docker rm -f web-deploy api-new api-pad >/dev/null
docker network rm "$NET" >/dev/null

# 5. API_UPSTREAM is written into the config: anything but host:port is refused.
docker rm -f web-badup >/dev/null 2>&1 || true
docker run --name web-badup -e 'API_UPSTREAM=api:8080; include /etc/passwd' "$IMAGE" >/dev/null 2>&1 || true
check "a malformed API_UPSTREAM stops the container" sh -c "docker logs web-badup 2>&1 | grep -q 'refusing to start: API_UPSTREAM'"
docker rm -f web-badup >/dev/null

exit $fail
