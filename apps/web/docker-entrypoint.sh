#!/bin/sh
set -e

CONF=/etc/nginx/conf.d/default.conf

# Mirrors the API's own check (services/api/app/auth.py check_auth_settings): the shared
# APP_TOKEN makes everyone who reaches the site the owner, so a production web container
# never adds it unless that is set on purpose.
if [ -n "$OIDC_ISSUER" ]; then
  # Account sign-in is on: every visitor signs in and the browser sends its own token.
  # Injecting the shared APP_TOKEN here would sign every visitor in as the owner.
  sed -i '/proxy_set_header Authorization/d' "$CONF"
elif [ -n "$APP_TOKEN" ]; then
  # Production is any APP_ENV but dev, test, e2e and preview (app/config.py), so a typo
  # like "prod" gets production's checks.
  case "$(printf '%s' "${APP_ENV:-production}" | tr '[:upper:]' '[:lower:]' | tr -d ' ')" in
    dev|test|e2e|preview) production=false ;;
    *) production=true ;;
  esac
  if [ "$production" = "true" ] && [ "$ALLOW_TOKEN_AUTH_IN_PRODUCTION" != "true" ]; then
    echo "refusing to start: production without account sign-in (OIDC_ISSUER) would make every visitor the owner." >&2
    echo "Set OIDC_ISSUER, or ALLOW_TOKEN_AUTH_IN_PRODUCTION=true to use the shared APP_TOKEN on purpose." >&2
    exit 1
  fi
  # The token is written into the nginx config: only characters that can't end the
  # header value or start a directive there.
  case "$APP_TOKEN" in
    *[!A-Za-z0-9._~+/=-]*)
      echo "refusing to start: APP_TOKEN may only hold letters, digits and . _ ~ + / = -" >&2
      exit 1 ;;
  esac
  # Self-hosted single user: the proxy adds the shared token to every API call.
  escaped=$(printf '%s' "$APP_TOKEN" | sed 's/[&/\]/\\&/g')
  sed -i "s/\${APP_TOKEN}/$escaped/g" "$CONF"
else
  # No token at all: send none (the API refuses or, in dev, answers localhost only).
  sed -i '/proxy_set_header Authorization/d' "$CONF"
fi
unset APP_TOKEN

# Where the API answers: the compose service by default, or the API app's network alias
# where it runs as its own Coolify app with rolling updates. Only a
# plain host:port, since it is written into the nginx config.
API_UPSTREAM=${API_UPSTREAM:-api:8080}
if ! printf '%s' "$API_UPSTREAM" | grep -Eq '^[A-Za-z0-9][A-Za-z0-9.-]*:[0-9]{1,5}$'; then
  echo "refusing to start: API_UPSTREAM must be host:port (got '$API_UPSTREAM')" >&2
  exit 1
fi
sed -i "s/__API_UPSTREAM__/$API_UPSTREAM/" "$CONF"

# A preview installs on a phone as its own app next to the real one: its own name and an
# orange icon. Its own address already keeps its data apart. Safe to run again on a restart.
if [ "$(printf '%s' "${APP_ENV:-}" | tr '[:upper:]' '[:lower:]' | tr -d ' ')" = "preview" ]; then
  HTML=/usr/share/nginx/html
  sed -i -e 's/"name":"Alpeak"/"name":"Alpeak Preview"/' -e 's/"short_name":"Alpeak"/"short_name":"Preview"/' \
    -e 's#"/icon-#"/preview-icon-#g' "$HTML/manifest.webmanifest"
  sed -i -e 's#href="/icon.svg"#href="/preview-icon.svg"#' \
    -e 's#href="/apple-touch-icon.png"#href="/preview-apple-touch-icon.png"#' \
    -e 's#<title>Alpeak</title>#<title>Alpeak Preview</title>#' "$HTML/index.html"
fi

# Security headers + the visitor's real address (nginx/security-headers.sh).
/security-headers.sh

# Start nginx
exec nginx -g 'daemon off;'
