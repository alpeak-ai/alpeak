/** How to do an exercise: tapping one in a workout or the log shows its steps. */
import { API_URL } from './env'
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
  // The most common mistake and where to feel it, under the key point.
  await expect(howTo.getByText('Common mistake:')).toBeVisible()
  await expect(howTo.getByText('Feel it in:')).toBeVisible()
  // No pictures: the old ones were not free to use. The figure is drawn by the app.
  await expect(howTo.locator('img')).toHaveCount(0)
  await sheet.getByRole('button', { name: 'Close' }).click()
})

test('a how-to shows the movement as a moving figure you can pause', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  const workout = page.getByRole('dialog')
  const links = workout.getByRole('button', { name: /^How to do / })
  // Most exercises have a figure; a few (pelvic floor, swimming) don't.
  for (let i = 0; i < (await links.count()); i++) {
    await links.nth(i).click()
    const howTo = page.getByTestId('how-to')
    await expect(howTo.locator('ol li').first()).toBeVisible()
    const figure = howTo.getByTestId('how-to-figure')
    if (await figure.count()) {
      await expect(figure).toBeVisible()
      const pause = howTo.getByRole('button', { name: 'Pause' })
      if (await pause.count()) {
        await pause.click()
        await expect(howTo.getByRole('button', { name: 'Play' })).toBeVisible()
      }
      return
    }
    await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()
  }
  throw new Error('No exercise in the first workout has a figure')
})

test('the log screen opens the same how-to', async ({ page }) => {
  // A workout is logged on its day: be on the first one (a Sunday sign-up starts Monday).
  const plans = await (await page.request.get(`${API_URL}/plans`)).json()
  const first = plans[0].blocks.flatMap((b: { weeks: { sessions: { date: string }[] }[] }) => b.weeks.flatMap((w) => w.sessions))
    .map((x: { date: string }) => x.date).sort()[0]
  await page.clock.install({ time: new Date(`${first}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  await page.getByRole('button', { name: /details$/ }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: /^Log workout$/ }).click()
  const log = page.getByRole('dialog')
  await log.getByRole('button', { name: /^How to do / }).first().click()
  await expect(page.getByTestId('how-to').locator('ol li').first()).toBeVisible()
})

test('each workout row shows the movement and opens its how-to, with why it is there', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  const workout = page.getByRole('dialog')
  const row = workout.getByRole('button', { name: /^How to do / }).first()
  // A still of the movement on the row says it opens something.
  await expect(row.locator('.fig-thumb')).toBeVisible()
  // The rest is one line per exercise, never a second "before next exercise" box saying the same.
  await expect(workout.locator('.wo-next')).toHaveCount(0)
  const name = ((await row.getAttribute('aria-label')) ?? '').replace('How to do ', '')
  await row.click()
  const sheet = page.getByRole('dialog', { name })
  await sheet.getByRole('button', { name: 'Why this exercise?' }).click()
  await expect(page.getByRole('dialog', { name })).toBeVisible()
  await expect(page.getByTestId('how-to')).toHaveCount(0)
})
