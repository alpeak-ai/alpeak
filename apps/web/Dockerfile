# Multi-stage: build the PWA, serve the static bundle with nginx.
# Build context is the REPO ROOT (vite.config.ts reads the root VERSION file); the paths
# mirror the repo so ../../VERSION resolves the same in the image as in a checkout.
# Base images pinned by digest (Dependabot bumps them); dependencies strictly from the
# lockfile.
FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS build
WORKDIR /repo/apps/web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web/ ./
COPY VERSION /repo/VERSION
# API URL is baked at build time (Vite). Set it in Coolify's build args for prod.
# Empty = same-origin /api (nginx proxies it to the API container).
ARG VITE_API_URL=
ENV VITE_API_URL=$VITE_API_URL
RUN npm run build

FROM nginx:alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8
# Copy built assets
COPY --from=build /repo/apps/web/dist /usr/share/nginx/html
# Copy nginx config, plus the security headers and real-client-address rules that
# nginx/security-headers.sh fills in at start.
COPY apps/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY apps/web/nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY apps/web/nginx/security-headers.sh /security-headers.sh
# The API address the bundle was built with: allowed in the page's policy when it isn't
# this same address.
ARG VITE_API_URL=
ENV WEB_API_URL=$VITE_API_URL
# Copy entrypoint script
COPY apps/web/docker-entrypoint.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh /security-headers.sh
# Coolify's rolling update waits for this before the new web container takes traffic.
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --start-interval=1s --retries=3 \
  CMD ["curl", "-fs", "-o", "/dev/null", "http://localhost/"]
ENTRYPOINT ["/docker-entrypoint.sh"]
EXPOSE 80
