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
  // What most exercises share (the effort) is said once above the list; a weight never is:
  // every weighted row says its own, so none is left with no weight to go on.
  const shared = sheet.getByTestId('shared-cue')
  if (await shared.count()) await expect(shared).toHaveText(/^(Every set: stop when you could do \d to \d more|Pick a weight)/)
  const cue = /^(Try (a )?\d+(\.\d+)? kg|Start with a|Pick a weight|Start at|Bodyweight|Hold steady|Easy pace|Hard for)/
  for (let i = 0; i < n; i++) {
    const own = exercises.nth(i).locator('.wo-cue')
    if (await own.count()) await expect(own).toHaveText(cue)
    else await expect(shared).toHaveText(/^Pick a weight/)
  }
  // Nothing measured yet: weighted lifts get a light first guess to try, on their own row.
  await expect(sheet.locator('.wo-ex .wo-cue').getByText(/^Try (\d+(\.\d+)? kg( per (dumbbell|kettlebell)|, bar included)?|a \d+(\.\d+)? kg (dumbbell|kettlebell))$/).first()).toBeVisible()
  // One dumbbell held (the goblet squat) says so; never "per dumbbell".
  const goblet = sheet.locator('.wo-ex').filter({ hasText: 'Goblet Squat' })
  if (await goblet.count()) await expect(goblet.locator('.wo-cue')).toHaveText(/^Try a \d+(\.\d+)? kg dumbbell$/)
  await expect(shared).toHaveText(/^Every set: stop when you could do \d to \d more$/)
  await expect(sheet).not.toContainText(/\bRIR\b|\bRPE\b|e1RM/)
  // Logged from here when it's today's; otherwise it can move to today (the first workout
  // is on the next training day, so which one shows depends on the weekday the test runs).
  await expect(sheet.getByRole('button', { name: /^(Already did it\? Log it|Log workout|Do it today)$/ })).toBeVisible()
})

test('"Add the weights you usually lift" sets the starting weight on the first workout', async ({ page }) => {
  // Every row already has a first guess to try, so Today's card doesn't ask: the link is
  // in the workout's details.
  await expect(page.getByRole('button', { name: 'Set starting weights' })).toHaveCount(0)
  await page.getByRole('button', { name: /details$/ }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Add the weights you usually lift' }).click()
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
  await expect(sheet).toHaveCount(0)

  // The workout, still open, now says where to start on that lift.
  const workout = page.getByRole('dialog')
  const row = workout.locator('.wo-ex').filter({ hasText: lift }).first()
  await expect(row.locator('.wo-cue')).toHaveText(/^Start (at|with an?) \d+(\.\d+)? kg/)
  // Stored, not just drawn: it survives a reload.
  await page.reload()
  await page.getByRole('button', { name: /details$/ }).first().click()
  await expect(page.getByRole('dialog').locator('.wo-ex').filter({ hasText: lift }).first().locator('.wo-cue'))
    .toHaveText(/^Start (at|with an?) /)
})
