/** A deploy while the app is open (zero-downtime deploys, plan 2026-11-29, PR 2). For a few
 *  seconds no API answers: the web server sends a marked 503 instead (nginx.conf,
 *  @api_updating) and the hosting proxy a 502. Here those answers are sent in the API's
 *  place for the first requests only; everything after goes to the real API. The test API
 *  is on another port, so the stand-ins carry the CORS headers the real one would. */
import { expect, onboard, skipWelcome, tab, test, type Page } from './fixtures'

import { API_URL } from './env'

const UPDATING = {
  status: 503,
  headers: {
    'Content-Type': 'application/json',
    'X-Alpeak-Updating': '1',
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Expose-Headers': 'X-Alpeak-Updating',
  },
  body: JSON.stringify({ detail: { reason: 'updating', message: 'Alpeak is updating. Try again in a few seconds.' } }),
}

/** The first `n` GET /plans calls find no API (alternating the web server's stand-in and the
 *  proxy's 502); later ones reach it. */
async function apiRestarting(page: Page, n: number): Promise<void> {
  let left = n
  await page.route(`${API_URL}/plans`, async (route) => {
    if (route.request().method() === 'GET' && left > 0) {
      left -= 1
      await route.fulfill(left % 2 ? UPDATING : { status: 502, body: 'Bad Gateway', headers: { 'Access-Control-Allow-Origin': '*' } })
      return
    }
    await route.continue()
  })
}

test('reads wait out a restarting API and the screen fills in, no error', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
  await apiRestarting(page, 3)
  await page.evaluate(() => localStorage.removeItem('coach.plan')) // nothing cached to show
  await page.reload()

  await expect(page.getByRole('status').filter({ hasText: 'Alpeak is updating' })).toBeVisible()
  await expect(page.getByText(/^Your first workout: /)).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText('Alpeak is updating')).toHaveCount(0)
})

test('a message sent while the API restarts is not sent twice and says to try again', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  // Typing it all instead of the setup flow's taps.
  await page.getByTestId('setup-flow').getByRole('button', { name: 'Or tell the coach in your own words' }).click()
  let posts = 0
  await page.route(`${API_URL}/chat`, async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    posts += 1
    await route.fulfill(UPDATING)
  })

  await page.getByLabel('Message').fill('I train at home with a pair of dumbbells')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByText('Alpeak is updating. Try again in a few seconds.')).toBeVisible()
  expect(posts).toBe(1)
})
