#!/bin/sh
# Checks the web image's nginx from the outside (security review, client findings 1 and 5):
# security headers on every kind of response, no version in the Server header, the sign-in
# provider allowed in the policy (and a malformed one refused), and the visitor's address
# taken from the hosting proxy's X-Forwarded-For. Runs with the same few capabilities as
# deploy/docker-compose.yml, so a change that needs more fails here. Needs Docker; run from the repo root:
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
  # "api" must resolve or nginx won't start; nothing listens there (API calls get 502).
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
for path in / /index.html /sw.js /welcome/ /plan /api/healthz /missing.png; do
  h=$(headers "http://127.0.0.1:$p$path")
  check "$path has the policy" has "$h" "^content-security-policy: default-src 'self'; script-src 'self';"
  check "$path allows the sign-in provider" has "$h" "connect-src 'self' https://auth.example.com;"
  check "$path refuses framing" has "$h" "^x-frame-options: DENY"
  check "$path has nosniff" has "$h" "^x-content-type-options: nosniff"
  check "$path has HSTS" has "$h" "^strict-transport-security: max-age=31536000"
  check "$path hides the nginx version" has "$h" "^server: nginx$"
done
check "the shell is still not cached" has "$(headers "http://127.0.0.1:$p/index.html")" "^cache-control: no-cache"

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
docker rm -f web-preview >/dev/null

exit $fail
