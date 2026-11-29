/** A weight for every exercise: the first workout says what to lift on each exercise, in
 *  plain words, and "Set starting weights" sets them for the weighted exercises. */
import { expect, onboard, tab, test } from './fixtures'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
})

test('the first workout gives every exercise a weight or a cue, never "RIR"', async ({ page }) => {
  await page.getByRole('button', { name: /details$/ }).first().click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toBeVisible()
  const exercises = sheet.locator('.wo-ex')
  const n = await exercises.count()
  expect(n).toBeGreaterThan(0)
  for (let i = 0; i < n; i++) {
    await expect(exercises.nth(i).locator('.wo-cue')).toHaveText(/^(Pick a weight|Start at|Bodyweight|Hold steady)/)
  }
  // Nothing measured yet: weighted lifts say how to choose a weight from the reps.
  await expect(sheet.getByText(/^Pick a weight you could lift \d to \d more times than the reps shown$/).first()).toBeVisible()
  await expect(sheet).not.toContainText(/\bRIR\b|\bRPE\b|e1RM/)
  await expect(sheet.getByRole('button', { name: 'Log workout' })).toBeVisible()
})

test('"Set starting weights" sets the starting weight on the first workout', async ({ page }) => {
  // The link sits on the first-workout card on Today.
  await page.getByRole('button', { name: 'Set starting weights' }).first().click()
  const sheet = page.getByRole('dialog', { name: 'Starting weights' })
  await expect(sheet).toBeVisible()
  const save = sheet.getByRole('button', { name: 'Set my starting weights' })
  await expect(save).toBeDisabled()
  const kg = sheet.getByRole('textbox', { name: / kg$/ }).first()
  const label = (await kg.getAttribute('aria-label')) ?? ''
  const lift = label.replace(/ kg$/, '')
  await kg.fill('60')
  await sheet.getByRole('textbox', { name: `${lift} reps` }).fill('8')
  await save.click()
  await expect(page.getByText('Starting weights set for your next workouts')).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // The workout now says where to start on that lift.
  await page.getByRole('button', { name: /details$/ }).first().click()
  const workout = page.getByRole('dialog')
  const row = workout.locator('.wo-ex').filter({ hasText: lift }).first()
  await expect(row.locator('.wo-cue')).toHaveText(/^Start at \d+(\.\d+)? kg/)
  // Stored, not just drawn: it survives a reload.
  await page.reload()
  await page.getByRole('button', { name: /details$/ }).first().click()
  await expect(page.getByRole('dialog').locator('.wo-ex').filter({ hasText: lift }).first().locator('.wo-cue'))
    .toHaveText(/^Start at /)
})
