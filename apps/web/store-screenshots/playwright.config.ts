/** App Store screenshots (not a test suite): `npx playwright test -c store-screenshots`.
 *  The real web build against the real API, like the browser tests (e2e/), at the
 *  6.9-inch iPhone size the App Store asks for (1320 × 2868). Pictures land in
 *  store-screenshots/out/. */
import { defineConfig } from '@playwright/test'

import base from '../playwright.config'

export default defineConfig({
  ...base,
  testDir: '.',
  testMatch: /shots\.spec\.ts/,
  retries: 0,
  timeout: 120_000,
  reporter: 'list',
  use: {
    ...base.use,
    viewport: { width: 440, height: 956 },
    deviceScaleFactor: 3,
    isMobile: true,
    hasTouch: true,
    userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148',
    screenshot: 'off',
    trace: 'off',
    ...(process.env.PW_CHROMIUM ? { launchOptions: { executablePath: process.env.PW_CHROMIUM } } : {}),
  },
  // The same servers, started from apps/web as there.
  webServer: (base.webServer as object[]).map((s) => ({ ...s, cwd: '..' })),
})
