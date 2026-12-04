/** The Coach while it works: the typing dots carry a line saying what it is doing.
 *  Keyless, so the coach's answers here are the app's own (an offline note, a built plan).
 *  The real requests are only held back for a few seconds, the way a slow model turn
 *  would hold them, so each line has time to show; nothing is answered in their place. */
import { expect, onboard, skipWelcome, test, type Page } from './fixtures'

import { API_URL } from './env'

/** Let POST /chat through to the real API only after `ms`. */
async function slowChat(page: Page, ms: number): Promise<void> {
  await page.route(`${API_URL}/chat`, async (route) => {
    if (route.request().method() === 'POST') await new Promise((r) => setTimeout(r, ms))
    await route.continue()
  })
}

test('a typed message shows what the coach is doing until the answer lands', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  // Typing it all instead of the setup flow's taps.
  await page.getByTestId('setup-flow').getByRole('button', { name: 'Or tell the coach in your own words' }).click()
  await slowChat(page, 4_000)
  const progress = page.waitForResponse((r) => r.url() === `${API_URL}/chat/progress` && r.ok())

  await page.getByLabel('Message').fill('I train at home with a pair of dumbbells')
  await page.getByRole('button', { name: 'Send' }).click()
  const typing = page.getByTestId('coach-typing')
  await expect(typing).toBeVisible()
  await expect(typing.getByRole('status')).toHaveText('Reading your message…')
  // It asks the API what step the turn is on while it waits.
  await progress
  await expect(typing.getByRole('status')).toHaveText('Thinking it over…')

  // The answer replaces the line (keyless: the note to tap an answer instead).
  await expect(typing).toHaveCount(0, { timeout: 10_000 })
  await expect(page.getByText('Tap an answer instead').last()).toBeVisible()
})

test('the build line shows while the plan is made', async ({ page }) => {
  let seen = ''
  await onboard(page, {
    beforeBuild: async () => {
      await slowChat(page, 3_500)
      // Read the button right after the tap, while the build request is held.
      void page.getByTestId('setup-reveal').getByRole('button', { name: 'Building your plan…' })
        .textContent({ timeout: 3_000 }).then((t) => { seen = t ?? '' }).catch(() => {})
    },
  })
  expect(seen).toBe('Building your plan…')
})
