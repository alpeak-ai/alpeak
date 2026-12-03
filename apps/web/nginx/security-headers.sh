#!/bin/sh
# Fills the placeholders in security-headers.conf and writes the real-client-address rules.
# Run by docker-entrypoint.sh before nginx starts. Values that aren't plain origins are
# refused (logged and left out), so a bad setting can't inject into the nginx config.
set -e

HEADERS=/etc/nginx/snippets/security-headers.conf
REAL_IP=/etc/nginx/snippets/real-ip.conf
FORWARDED_PROTO=/etc/nginx/snippets/forwarded-proto.conf

# scheme://host[:port] of a URL, or nothing if it isn't a plain http(s) URL.
origin_of() {
  printf '%s' "$1" | sed -nE 's#^(https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?)(/[A-Za-z0-9._~%/-]*)?$#\1#p'
}

connect=""
frame=""
# The sign-in provider: discovery, token refresh and revocation (connect), and the hidden
# frame oidc-client-ts falls back to for a silent renew (frame).
if [ -n "$OIDC_ISSUER" ]; then
  o=$(origin_of "$OIDC_ISSUER")
  if [ -n "$o" ]; then connect="$connect $o"; frame="$frame $o"
  else echo "security-headers: OIDC_ISSUER is not a plain https URL, left out of the policy" >&2; fi
fi
# An API on another address than the page (VITE_API_URL baked into the build).
case "$WEB_API_URL" in
  http://*|https://*)
    o=$(origin_of "$WEB_API_URL")
    if [ -n "$o" ]; then connect="$connect $o"
    else echo "security-headers: VITE_API_URL is not a plain URL, left out of the policy" >&2; fi
    ;;
esac

# Like the API (app.config NON_PRODUCTION_ENVS): anything but these counts as production.
production=1
case "${APP_ENV:-production}" in dev|test|e2e|preview) production="" ;; esac
# Warnings about a public site's hardening (HSTS, the trusted proxies) are for a server with
# account sign-in. Without it the server is one person's own (self-hosted, shared token)
# and listens on localhost or a VPN, where they would only be noise.
public=""
[ -n "$production" ] && [ -n "$OIDC_ISSUER" ] && public=1

hsts=""
if [ -n "$HSTS_MAX_AGE" ]; then
  case "$HSTS_MAX_AGE" in
    *[!0-9]*) echo "security-headers: HSTS_MAX_AGE must be a number of seconds, HSTS stays off" >&2 ;;
    *) hsts="max-age=$HSTS_MAX_AGE" ;;
  esac
elif [ -n "$public" ]; then
  # Off by default so a LAN address with a self-signed certificate keeps working, but a
  # public production site should send it: say so on every start until it's set.
  echo "security-headers: WARNING HSTS is off in production; set HSTS_MAX_AGE (e.g. 31536000) once the address has a real certificate" >&2
fi

sed -i -e "s#__CONNECT_SRC__#$connect#" -e "s#__FRAME_SRC__#$frame#" -e "s#__HSTS__#$hsts#" "$HEADERS"
# The pay page's own policy (pay-headers.conf) gets the same HSTS.
PAY_HEADERS=/etc/nginx/snippets/pay-headers.conf
[ -f "$PAY_HEADERS" ] && sed -i -e "s#__HSTS__#$hsts#" "$PAY_HEADERS"

# The real visitor's address (rate limits, logs). The app sits behind the hosting proxy
# (Coolify's Traefik, later a tunnel), so nginx's peer is that proxy: trust the address it
# passes on from it only. REAL_IP_FROM lists the proxies' exact addresses or networks; the
# default is every private range, which also trusts any visitor on a private network (they
# could then claim any address), so production warns until it is narrowed. Set it to "off"
# when nginx faces visitors directly. REAL_IP_HEADER is where the proxy puts the visitor's
# address: X-Forwarded-For (default) or CF-Connecting-IP behind a Cloudflare tunnel.
if [ -z "$REAL_IP_FROM" ]; then
  REAL_IP_FROM="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 127.0.0.1/32"
  [ -n "$public" ] && echo "security-headers: WARNING REAL_IP_FROM is not set; trusting every private address as a proxy. Set it to the hosting proxy's address (docs/security.md)" >&2
fi
case "${REAL_IP_HEADER:=X-Forwarded-For}" in
  X-Forwarded-For|CF-Connecting-IP|X-Real-IP) ;;
  *) echo "security-headers: REAL_IP_HEADER '$REAL_IP_HEADER' ignored, using X-Forwarded-For" >&2; REAL_IP_HEADER=X-Forwarded-For ;;
esac
: > "$REAL_IP"
# The scheme and address the visitor used: an HTTPS proxy in front terminates TLS and may
# call nginx by another name, so take its X-Forwarded-Proto and X-Forwarded-Host, from the
# same trusted proxies only.
printf 'geo $realip_remote_addr $from_trusted_proxy {\n  default 0;\n' > "$FORWARDED_PROTO"
if [ "$REAL_IP_FROM" != "off" ]; then
  for net in $REAL_IP_FROM; do
    case "$net" in
      *[!0-9a-fA-F.:/]*) echo "security-headers: REAL_IP_FROM entry '$net' ignored" >&2 ;;
      *) echo "set_real_ip_from $net;" >> "$REAL_IP"; echo "  $net 1;" >> "$FORWARDED_PROTO" ;;
    esac
  done
  printf 'real_ip_header %s;\nreal_ip_recursive on;\n' "$REAL_IP_HEADER" >> "$REAL_IP"
fi
cat >> "$FORWARDED_PROTO" <<'EOF'
}
map "$from_trusted_proxy:$http_x_forwarded_proto" $visitor_scheme {
  default $scheme;
  "~^1:\s*(?<fwd_proto>https?)\s*(,|$)" $fwd_proto;
}
map "$from_trusted_proxy:$http_x_forwarded_host" $visitor_host {
  default $request_host;
  "~^1:\s*(?<fwd_host>[A-Za-z0-9.-]+(:[0-9]{1,5})?)\s*(,|$)" $fwd_host;
}
EOF
