/** Browser end-to-end tests (quality harness layer 3): the real web build against the real
 *  API, keyless (no model key, chat offline) and in shared-token mode (no account sign-in).
 *  Nothing is mocked: every screen talks to a fresh SQLite database the API creates on
 *  start. Run with `npm run e2e` (needs `uv` for the API and a Chromium for Playwright). */
import { defineConfig, devices } from '@playwright/test'

import { API_PORT, API_URL, TZ, WEB_PORT } from './e2e/env'

export default defineConfig({
  testDir: './e2e',
  // One athlete (the shared-token owner) and one database: tests run one at a time and
  // each starts from a wiped account (e2e/fixtures.ts). fullyParallel only lets CI split
  // the tests one by one across shards (`--shard=i/n`, each with its own API and database);
  // with one worker they still run one after another.
  workers: 1,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  timeout: 30_000,
  expect: { timeout: 7_000 },
  use: {
    ...devices['Pixel 7'],
    baseURL: `http://localhost:${WEB_PORT}`,
    timezoneId: TZ,
    locale: 'en-US',
    // The PWA's service worker would serve cached pages across tests.
    serviceWorkers: 'block',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: [
    {
      // A fresh database every run; no LLM key (chat offline), no Garmin, no APP_TOKEN
      // (the API then only answers localhost, which is where the browser is).
      command: `rm -rf e2e/.data && mkdir -p e2e/.data && cd ../../services/api && uv run uvicorn app.main:app --port ${API_PORT}`,
      url: `${API_URL}/healthz`,
      env: {
        DATABASE_URL: `sqlite:///${process.cwd()}/e2e/.data/coach.db`,
        LLM_PROVIDER: 'offline',
        APP_TOKEN: '',
        OIDC_ISSUER: '',
        GARMIN_PUSH_ENABLED: 'false',
        APP_ENV: 'e2e',
        TZ,
      },
      reuseExistingServer: !process.env.CI,
      timeout: 180_000,
    },
    {
      // The production bundle, as deployed, pointed at the test API.
      command: `npx vite build && npx vite preview --port ${WEB_PORT} --strictPort`,
      url: `http://localhost:${WEB_PORT}`,
      env: { VITE_API_URL: API_URL },
      reuseExistingServer: !process.env.CI,
      timeout: 180_000,
    },
  ],
})
