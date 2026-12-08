/** The Coach while it works: the typing dots carry a line saying what it is doing.
 *  Keyless, so the coach's answers here are the app's own (an offline note, a built plan).
 *  The real requests are only held back for a few seconds, the way a slow model turn
 *  would hold them, so each line has time to show; nothing is answered in their place. */
import { coachShowsUp, expect, fillSetupFlow, onboard, skipWelcome, test, type Page } from './fixtures'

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
  await page.goto('/coach')
  await skipWelcome(page)
  await slowChat(page, 3_500)
  // The flow's Finish builds the plan: no screen to confirm it first.
  await fillSetupFlow(page)
  const typing = page.getByTestId('coach-typing')
  await expect(typing.getByRole('status')).toHaveText('Building your plan…')
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible({ timeout: 15_000 })
})

test('a message that fails to send stays in the thread and goes again on a tap', async ({ page }) => {
  await onboard(page)
  await coachShowsUp(page)
  const sent: string[] = []
  await page.route(`${API_URL}/chat`, async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    sent.push(route.request().postDataJSON().message)
    // The first try finds no connection; the second gets through to the real API.
    if (sent.length === 1) return route.abort('internetdisconnected')
    await route.continue()
  })
  await page.goto('/coach')
  await page.getByLabel('Message').fill('Can we make Saturday shorter?')
  await page.getByRole('button', { name: 'Send' }).click()

  // Kept where it was written, marked, and the box is free for the next one.
  const notSent = page.getByTestId('message-not-sent')
  await expect(notSent).toHaveText('Not sent. Tap to try again.')
  await expect(page.locator('.msg.user', { hasText: 'Can we make Saturday shorter?' })).toBeVisible()
  await expect(page.getByLabel('Message')).toHaveValue('')
  // No browser words in a toast.
  await expect(page.getByText('Failed to fetch')).toHaveCount(0)

  await notSent.click()
  await expect.poll(() => sent).toEqual(['Can we make Saturday shorter?', 'Can we make Saturday shorter?'])
  await expect(notSent).toHaveCount(0)
})

test('what they were typing is still in the box after a reload', async ({ page }) => {
  await onboard(page)
  await coachShowsUp(page)
  await page.goto('/coach')
  await page.getByLabel('Message').fill('Half a thought about my knee')
  await page.reload()
  await expect(page.getByLabel('Message')).toHaveValue('Half a thought about my knee')
})
