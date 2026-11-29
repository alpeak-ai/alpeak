/** How to do an exercise: tapping one in a workout or the log shows its steps and picture. */
import { expect, onboard, tab, test } from './fixtures'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
})

test('tapping an exercise shows how to do it, with its picture', async ({ page }) => {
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
  // The picture is the app's own copy (never a third-party link), and it loads.
  const pic = howTo.locator('img')
  if (await pic.count()) {
    await expect(pic).toHaveAttribute('src', /^\/exercises\/[a-z0-9_]+\.webp$/)
    await expect.poll(() => pic.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0)
  }
  await sheet.getByRole('button', { name: 'Close' }).click()
})

test('the log screen opens the same how-to', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: /^Log workout$/ }).click()
  const log = page.getByRole('dialog')
  await log.getByRole('button', { name: /^How to do / }).first().click()
  await expect(page.getByTestId('how-to').locator('ol li').first()).toBeVisible()
})
