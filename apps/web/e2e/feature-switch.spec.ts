/** A feature an admin switches in Admin (for everyone or for one member) reaches an app
 *  that is already open: coming back to it (the phone app from the background, a browser
 *  tab left open) asks the server again instead of keeping what the app read when it opened.
 *  Which person a switch reaches (a member's own setting over everyone's) is the server's
 *  part: services/api/tests/test_features.py checks every feature and every combination. */
import type { APIRequestContext } from '@playwright/test'
import { expect, onboard, tab, test, type Page } from './fixtures'
import { API_URL } from './env'

async function setForEveryone(request: APIRequestContext, feature: string, mode: 'on' | 'off' | null) {
  const r = await request.put(`${API_URL}/admin/features/${feature}`, { data: { mode } })
  expect(r.ok()).toBeTruthy()
}

/** The app goes to the background and comes back (what a phone does when you switch apps). */
async function awayAndBack(page: Page) {
  for (const state of ['hidden', 'visible']) {
    await page.evaluate((s) => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => s })
      document.dispatchEvent(new Event('visibilitychange'))
    }, state)
  }
}

test('a feature switched on in Admin shows up when they come back to the app', async ({ page, request }) => {
  await onboard(page)
  try {
    await setForEveryone(request, 'calendar_feed', 'off')
    await tab(page, 'Settings').click()
    const row = page.getByRole('button', { name: /^Workouts in your calendar/ })
    await expect(page.getByRole('button', { name: /^Reset plan/ })).toBeVisible()
    await expect(row).toHaveCount(0)

    // Switched on while their app is open on Settings: it's there once they come back.
    await setForEveryone(request, 'calendar_feed', 'on')
    await awayAndBack(page)
    await expect(row).toBeVisible()

    // And gone again after it's switched off.
    await setForEveryone(request, 'calendar_feed', 'off')
    await awayAndBack(page)
    await expect(row).toHaveCount(0)
  } finally {
    // Switches live outside the wiped account data: leave them as the next test expects.
    await setForEveryone(request, 'calendar_feed', null)
  }
})
