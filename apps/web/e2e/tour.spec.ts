/** The tour of the tabs: no longer opened by itself after setup (Build lands on the first
 *  workout, and each tab says what it's for the first time it opens: TabHint). Settings
 *  still offers it: a card walks through each tab (Plan, Today, Coach, Profile, Settings)
 *  with that tab open behind it. */
import { expect, onboard, tab, test } from './fixtures'

const STOPS = [
  { title: 'Your plan', url: /\/plan$/, tab: 'Plan' },
  { title: 'Today', url: /\/$/, tab: 'Today' },
  { title: 'Your coach', url: /\/coach$/, tab: 'Coach' },
  { title: 'Profile', url: /\/profile$/, tab: 'Profile' },
  { title: 'Settings', url: /\/settings$/, tab: 'Settings' },
] as const

test('from Settings, the tour opens each tab in turn and ends where it began', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Settings').click()
  await page.getByRole('button', { name: 'Show me around' }).click()
  for (const [i, stop] of STOPS.entries()) {
    const card = page.getByRole('dialog', { name: stop.title })
    await expect(card).toBeVisible()
    await expect(card.getByText(`${i + 1} of ${STOPS.length}`)).toBeVisible()
    await expect(page).toHaveURL(stop.url)
    await expect(tab(page, stop.tab)).toHaveAttribute('aria-current', 'page')
    // Plain words only: nothing about how the app works inside.
    await expect(card).not.toContainText(/trait|model|server|API|profile key|session/i)
    await card.getByRole('button', { name: i === STOPS.length - 1 ? 'Done' : 'Next' }).click()
  }
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page).toHaveURL(/\/settings$/)

  // Not again by itself after a reload.
  await page.reload()
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('Back goes to the previous stop, and Skip ends the tour where it began', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Settings').click()
  await page.getByRole('button', { name: 'Show me around' }).click()
  await page.getByRole('dialog', { name: 'Your plan' }).getByRole('button', { name: 'Next' }).click()
  const today = page.getByRole('dialog', { name: 'Today' })
  await today.getByRole('button', { name: 'Back' }).click()
  await expect(page.getByRole('dialog', { name: 'Your plan' })).toBeVisible()
  await expect(page).toHaveURL(/\/plan$/)

  await page.getByRole('dialog', { name: 'Your plan' }).getByRole('button', { name: 'Next' }).click()
  await page.getByRole('dialog', { name: 'Today' }).getByRole('button', { name: 'Skip' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page).toHaveURL(/\/settings$/)
  await page.reload()
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test.describe('each tab says what it is for, once', () => {
  test.use({ hintsSeen: false })
  test('the first visit to Plan shows one line; closed or left, it never comes back', async ({ page }) => {
    await onboard(page)
    // Today (where Build lands) has none.
    await expect(page.getByTestId('tab-hint')).toHaveCount(0)
    await tab(page, 'Plan').click()
    const hint = page.getByTestId('tab-hint')
    await expect(hint).toContainText('Tap a workout')
    await expect(hint).not.toContainText(/trait|model|server|API|session/i)
    await hint.getByRole('button', { name: 'Close' }).click()
    await expect(hint).toHaveCount(0)
    // Coach: shown, then left by switching tabs.
    await tab(page, 'Coach').click()
    await expect(page.getByTestId('tab-hint')).toBeVisible()
    await tab(page, 'Today').click()
    await tab(page, 'Coach').click()
    await expect(page.getByTestId('tab-hint')).toHaveCount(0)
    await page.reload()
    await tab(page, 'Plan').click()
    await expect(page.getByTestId('tab-hint')).toHaveCount(0)
  })
})

test('Settings replays the tour', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Settings').click()
  await page.getByRole('button', { name: 'Show me around' }).click()
  await expect(page.getByRole('dialog', { name: 'Your plan' })).toBeVisible()
  await expect(page).toHaveURL(/\/plan$/)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  // Ends where it was started from.
  await expect(page).toHaveURL(/\/settings$/)
})
