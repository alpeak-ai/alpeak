#!/bin/sh
# Xcode Cloud runs this right after cloning, before it resolves Swift packages: the
# Capacitor plugins are local packages under apps/web/node_modules and the app bundles
# the web build, so both must exist first. ALPEAK_API_URL (a workflow environment
# variable) points the build at another server; it defaults to production.
set -eu
brew install node
cd "$CI_PRIMARY_REPOSITORY_PATH/apps/web"
npm ci
VITE_API_URL="${ALPEAK_API_URL:-https://app.alpeak.ai/api}" npm run cap:sync -- ios
