/** How to do an exercise: tapping one in a workout or the log shows its steps. */
import { expect, onboard, tab, test } from './fixtures'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
})

test('tapping an exercise shows how to do it', async ({ page }) => {
  // First outside tester (2026-11-29): "I didn't know how to do half of these".
  await page.getByRole('button', { name: /details$/ }).first().click()
  const workout = page.getByRole('dialog')
  const first = workout.getByRole('button', { name: /^How to do / }).first()
  const name = ((await first.getAttribute('aria-label')) ?? '').replace('How to do ', '')
  await first.click()
  const sheet = page.getByRole('dialog', { name })
  const howTo = sheet.getByTestId('how-to')
  await expect(howTo.locator('ol li').first()).toBeVisible()
  expect(await howTo.locator('ol li').count()).toBeLessThanOrEqual(3)
  // No pictures: the old ones were not free to use.
  await expect(howTo.locator('img')).toHaveCount(0)
  await sheet.getByRole('button', { name: 'Close' }).click()
})

test('the log screen opens the same how-to', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: /^Log workout$/ }).click()
  const log = page.getByRole('dialog')
  await log.getByRole('button', { name: /^How to do / }).first().click()
  await expect(page.getByTestId('how-to').locator('ol li').first()).toBeVisible()
})
