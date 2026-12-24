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
  // The most common mistake and where to feel it, under the key point.
  await expect(howTo.getByText('Common mistake:')).toBeVisible()
  await expect(howTo.getByText('Feel it in:')).toBeVisible()
  // No pictures: the old ones were not free to use. The figure is drawn by the app.
  await expect(howTo.locator('img')).toHaveCount(0)
  await sheet.getByRole('button', { name: 'Close' }).click()
})

test('a how-to opened from a workout: Back returns to the workout, Close shuts both', async ({ page }) => {
  // Thib (2026-12-09): closing the sheet on top shouldn't leave the one below to close too.
  await page.getByRole('button', { name: /details$/ }).first().click()
  const workout = page.getByRole('dialog')
  const workoutName = await workout.getAttribute('aria-label')
  await workout.getByRole('button', { name: /^How to do / }).first().click()
  await expect(page.getByTestId('how-to')).toBeVisible()
  await page.getByRole('dialog').getByRole('button', { name: 'Back', exact: true }).click()
  await expect(page.getByRole('dialog', { name: workoutName ?? '' })).toBeVisible()
  // The workout itself has no Back: it wasn't opened from another sheet.
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Back', exact: true })).toHaveCount(0)
  await page.getByRole('dialog').getByRole('button', { name: /^How to do / }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('back from an exercise, the workout is where it was left', async ({ page }) => {
  // Thib (2026-12-23): back from an exercise went to the top of the workout.
  await page.setViewportSize({ width: 390, height: 560 })
  await page.getByRole('button', { name: /details$/ }).first().click()
  const dialog = page.getByRole('dialog')
  const body = dialog.locator('.sheet-body')
  const top = () => body.evaluate((el) => el.scrollTop)
  const last = dialog.getByRole('button', { name: /^How to do / }).last()
  await last.scrollIntoViewIfNeeded()
  const left = await top()
  expect(left).toBeGreaterThan(50)
  const back = dialog.getByRole('button', { name: 'Back', exact: true })

  await last.click()
  await expect(page.getByTestId('how-to').locator('ol li').first()).toBeVisible()
  // The exercise itself opens at its top.
  expect(await top()).toBe(0)
  await back.click()
  await expect(last).toBeInViewport()
  expect(await top()).toBe(left)

  // Two sheets deep ("Why this exercise?" has the exercise's own name as its title).
  await last.click()
  await dialog.getByRole('button', { name: 'Why this exercise?' }).click()
  await expect(page.getByTestId('how-to')).toHaveCount(0)
  await back.click()
  await expect(page.getByTestId('how-to')).toBeVisible()
  await back.click()
  await expect(last).toBeInViewport()
  expect(await top()).toBe(left)

  // Closed and opened again, it starts at its top.
  await dialog.getByRole('button', { name: 'Close' }).click()
  await expect(dialog).toHaveCount(0)
  await page.getByRole('button', { name: /details$/ }).first().click()
  await expect(dialog).toBeVisible()
  expect(await top()).toBe(0)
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
    const figure = page.getByRole('dialog').getByTestId('how-to-figure')
    if (await figure.count()) {
      await expect(figure).toBeVisible()
      const pause = figure.getByRole('button', { name: 'Pause' })
      if (await pause.count()) {
        await pause.click()
        await expect(figure.getByRole('button', { name: 'Play' })).toBeVisible()
      }
      return
    }
    await page.getByRole('dialog').getByRole('button', { name: 'Back', exact: true }).click()
  }
  throw new Error('No exercise in the first workout has a figure')
})

test('the log screen opens the same how-to', async ({ page }) => {
  // On a day that isn't a training day the first workout is ahead: moved to today, it can
  // be logged (which one shows depends on the weekday the test runs).
  const moveToday = page.getByRole('button', { name: 'Do it today' })
  if (await moveToday.isVisible()) {
    await moveToday.click()
    await expect(page.getByText('Moved to today')).toBeVisible()
  }
  await page.getByRole('button', { name: /details$/ }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: /^Already did it\? Log it$/ }).click()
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
