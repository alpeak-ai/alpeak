/** Profile: what the coach plans around. A short overview, one line per section; each
 *  section opens on its own screen to answer or change it. */
import type { Page } from '@playwright/test'

import { API_URL } from './env'
import { expect, onboard, test } from './fixtures'
import type { Plan } from '../src/types'

const SECTIONS = ['Goals and schedule', 'Equipment', 'Exercises', 'Body and health', 'Level', 'Coaching style', 'What the coach has learned']

async function open(page: Page, name: string) {
  await page.getByRole('navigation', { name: 'Profile' }).getByRole('button', { name: new RegExp(`^${name}`) }).click()
  await expect(page.getByRole('heading', { name, level: 1 })).toBeVisible()
}

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await page.goto('/profile')
  await expect(page.getByRole('heading', { name: 'Profile', level: 1 })).toBeVisible()
})

test('the overview is one line per section, with what was answered in onboarding', async ({ page }) => {
  const rows = page.getByRole('navigation', { name: 'Profile' }).getByRole('button')
  await expect(rows).toHaveCount(SECTIONS.length)
  for (const [i, name] of SECTIONS.entries()) await expect(rows.nth(i)).toContainText(name)
  // The summary carries the values, not field names or where they came from.
  await expect(rows.first()).not.toContainText('Not set yet')
  await expect(page.getByText('You', { exact: true })).toHaveCount(0)
  // Settings live in their own tab.
  await expect(page.getByRole('button', { name: 'Connected apps' })).toHaveCount(0)
})

test('a section opens on its own screen and comes back', async ({ page }) => {
  await open(page, 'Goals and schedule')
  await expect(page).toHaveURL(/\/profile\/training$/)
  await expect(page.getByRole('button', { name: /^Main goal / })).not.toContainText('Not known yet')
  await expect(page.getByRole('button', { name: /^Days per week / })).not.toContainText('Not known yet')
  await expect(page.getByRole('button', { name: /^Workout length / })).not.toContainText('Not known yet')
  // A refresh stays on the section; back returns to the overview.
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Goals and schedule', level: 1 })).toBeVisible()
  await page.getByRole('button', { name: 'Back to Profile' }).click()
  await expect(page).toHaveURL(/\/profile$/)
  await expect(page.getByRole('heading', { name: 'Profile', level: 1 })).toBeVisible()
})

test('age and sex from onboarding show as told, and setup answers are never asked again', async ({ page }) => {
  // First outside tester (2026-11-29): Quick questions asked again what setup had answered,
  // "Skip" for height and weight included.
  await expect(page.getByRole('heading', { name: 'Quick questions', level: 3 })).toHaveCount(0)
  // Onboarding asked both (the first answers: the youngest range, male).
  await open(page, 'Body and health')
  await expect(page.getByRole('button', { name: /^Age / })).toContainText('Under 30')
  await expect(page.getByRole('button', { name: /^Sex / })).toContainText(/male/i)
  // Still editable where it lives.
  await page.getByRole('button', { name: /^Body weight/ }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByRole('textbox').or(sheet.getByRole('spinbutton')).first().fill('72')
  await sheet.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('button', { name: /^Body weight / })).toContainText('72 kg')
  // Sex: three choices only.
  await page.getByRole('button', { name: /^Sex / }).click()
  const sexSheet = page.getByRole('dialog')
  await expect(sexSheet.getByRole('textbox')).toHaveCount(0)
  await sexSheet.getByRole('button', { name: 'Prefer not to say' }).or(sexSheet.getByRole('radio', { name: 'Prefer not to say' })).first().click()
  await sexSheet.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('button', { name: /^Sex / })).toContainText('Prefer not to say')
})

test('an equipment choice is saved', async ({ page }) => {
  await open(page, 'Equipment')
  // Each kind folds under "Fine-tune" once the gym is known.
  const fineTune = page.getByRole('button', { name: /^Fine-tune/ })
  if ((await fineTune.getAttribute('aria-expanded')) !== 'true') await fineTune.click()
  const barbell = page.getByRole('radiogroup', { name: 'Barbell' })
  await barbell.getByRole('radio', { name: 'Never' }).click()
  await expect(barbell.getByRole('radio', { name: 'Never' })).toBeChecked()
  await page.reload()
  // The choice shows in the Fine-tune summary (open by itself once the setup is custom).
  await expect(fineTune).toContainText('Never barbell')
  if ((await fineTune.getAttribute('aria-expanded')) !== 'true') await fineTune.click()
  await expect(page.getByRole('radiogroup', { name: 'Barbell' }).getByRole('radio', { name: 'Never' })).toBeChecked()
  // And on the overview line.
  await page.getByRole('button', { name: 'Back to Profile' }).click()
  await expect(page.getByRole('navigation', { name: 'Profile' }).getByRole('button', { name: /^Equipment/ })).toContainText('never barbell')
})

test('preferring some equipment offers to rework the programme, only on a tap', async ({ page }) => {
  await open(page, 'Equipment')
  const fineTune = page.getByRole('button', { name: /^Fine-tune/ })
  if ((await fineTune.getAttribute('aria-expanded')) !== 'true') await fineTune.click()
  await page.getByRole('radiogroup', { name: 'Dumbbells' }).getByRole('radio', { name: 'Prefer' }).click()
  // Saved; the workouts change only if they choose to.
  await expect(page.getByText('Saved. Change the workouts already planned too?')).toBeVisible()
  await page.getByRole('button', { name: 'Change them', exact: true }).click()
  await expect(page.getByText(/coming workouts( have changed|: )/)).toBeVisible()
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(page.getByText('Undone')).toBeVisible()
})

test('asking for many new exercises offers to change a week that repeats itself', async ({ page, request }) => {
  // Next week's second workout gets an exercise its first one has already.
  const [plan] = (await (await request.get(`${API_URL}/plans`)).json()) as Plan[]
  const [first, second] = plan.blocks[0].weeks.find((w) => w.index === 1)!.sessions
  const has = new Set(first.prescriptions.map((p) => p.exercise_id))
  let twice = ''
  for (const p of second.prescriptions) {
    const url = `${API_URL}/plans/${plan.id}/sessions/${second.id}/prescriptions/${p.id}/swap`
    const { options } = (await (await request.get(url)).json()) as { options: { exercise_id: string; display_name: string }[] }
    const same = options.find((o) => has.has(o.exercise_id))
    if (!same) continue
    expect((await request.post(url, { data: { exercise_id: same.exercise_id, reason: 'this_workout' } })).ok()).toBeTruthy()
    twice = same.display_name
    break
  }
  expect(twice, 'a workout can be given an exercise of another').not.toBe('')
  await page.reload()

  await open(page, 'Coaching style')
  await page.getByRole('radiogroup', { name: 'New exercises' }).getByRole('radio', { name: 'High' }).click()
  await expect(page.getByText('Saved. Change the workouts already planned too?')).toBeVisible()
  await page.getByRole('button', { name: 'Change them', exact: true }).click()
  await expect(page.getByText(/coming workouts( have changed|: )/)).toBeVisible()
})

test('a coaching style dial is saved', async ({ page }) => {
  await open(page, 'Coaching style')
  const push = page.getByRole('radiogroup', { name: 'How hard to push' })
  await push.getByRole('radio', { name: 'High' }).click()
  await expect(push.getByRole('radio', { name: 'High' })).toBeChecked()
  await page.reload()
  await expect(page.getByRole('radiogroup', { name: 'How hard to push' }).getByRole('radio', { name: 'High' })).toBeChecked()
})

test('what the coach has learned does not repeat what the sections show', async ({ page }) => {
  await open(page, 'What the coach has learned')
  const other = page.getByRole('heading', { name: 'Other details', level: 3 }).locator('xpath=ancestor::section[1]')
  await expect(other).toBeVisible()
  // Onboarding answers (goal, days, length, age…) live in their sections, not here.
  for (const label of ['Main goal', 'Goal', 'Days per week', 'Session minutes', 'Workout length', 'Age', 'Sex']) {
    await expect(other.getByRole('button', { name: new RegExp(`^${label} `) })).toHaveCount(0)
  }
})

test('where a fact comes from is one plain sentence, with no scores, counts or dates', async ({ page }) => {
  await open(page, 'What the coach has learned')
  await page.getByRole('button', { name: 'Add something' }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByLabel('What').fill('favourite sport')
  await sheet.getByLabel('Value').fill('climbing')
  await sheet.getByRole('button', { name: 'Add' }).click()
  await expect(sheet).toHaveCount(0)
  await page.getByRole('button', { name: 'Where "Favourite sport" comes from' }).click()
  const why = page.locator('.provenance')
  await expect(why).toHaveText('You told the coach this.')
  await expect(why).not.toContainText(/confident|data point|updated|%/)
})

test('the overview asks what you can already do, and Level goes through the movements one at a time', async ({ page }) => {
  // "Movements, 15 to check" was buried and said nothing about what to do.
  const nudge = page.getByRole('region', { name: 'What can you already do?' })
  await expect(nudge).toContainText('start at the right step')
  const level = page.getByRole('navigation', { name: 'Profile' }).getByRole('button', { name: /^Level/ })
  await expect(level).toContainText('Say what you can do')
  // Start opens Level and the first movement right away.
  await nudge.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByRole('heading', { name: 'Level', level: 1 })).toBeVisible()
  const card = page.getByRole('heading', { name: 'What you can do', level: 3 }).locator('xpath=ancestor::section[1]')

  // First movement: pick a step, save, and the next one opens.
  let sheet = page.getByRole('dialog', { name: 'Pull-ups' })
  await sheet.getByRole('radio', { name: /Chin-up/ }).click()
  await sheet.getByRole('button', { name: 'Save and next' }).click()
  // Second one: never done it, skip.
  sheet = page.getByRole('dialog', { name: 'Rows with your body weight' })
  await sheet.getByRole('button', { name: 'Skip' }).click()
  sheet = page.getByRole('dialog', { name: 'Push-ups' })
  await expect(sheet).toBeVisible()
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // Everyday names, never the movement-science ones.
  await expect(card).not.toContainText(/vertical pull|hinge|anti-extension|to check/i)
  await expect(card.getByRole('button', { name: /^Pull-ups/ })).toContainText('Chin-up')
  await expect(card).toContainText('1 of 16')
  // Any movement opens on its own from the list.
  await card.getByRole('button', { name: /^Push-ups/ }).click()
  await expect(page.getByRole('dialog', { name: 'Push-ups' }).getByRole('button', { name: 'Save' })).toBeVisible()
  await page.getByRole('dialog', { name: 'Push-ups' }).getByRole('button', { name: 'Close' }).click()

  // The overview now counts it, and the card has done its job.
  await page.getByRole('button', { name: 'Back to Profile' }).click()
  await expect(level).toContainText('1 of 16 movements set')
  await expect(nudge).toHaveCount(0)
})

test('"Not now" puts the movements card away', async ({ page }) => {
  const nudge = page.getByRole('region', { name: 'What can you already do?' })
  await nudge.getByRole('button', { name: 'Not now' }).click()
  await expect(nudge).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Profile', level: 1 })).toBeVisible()
  await expect(nudge).toHaveCount(0)
})
