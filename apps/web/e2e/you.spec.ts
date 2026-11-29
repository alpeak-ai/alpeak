/** Profile: what the coach plans around. A short overview, one line per section; each
 *  section opens on its own screen to answer or change it. */
import type { Page } from '@playwright/test'

import { expect, onboard, test } from './fixtures'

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
  await expect(page.getByRole('button', { name: 'Integrations' })).toHaveCount(0)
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

test('age and sex from onboarding show as told; a quick question is answered', async ({ page }) => {
  const quick = page.getByRole('heading', { name: 'Quick questions', level: 3 }).locator('xpath=ancestor::section[1]')
  const count = quick.locator('.pill')
  const before = Number(await count.textContent())
  await quick.getByRole('button', { name: /^Body weight/ }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByRole('textbox').or(sheet.getByRole('spinbutton')).first().fill('72')
  await sheet.getByRole('button', { name: 'Save' }).click()
  if (before > 1) await expect(count).toHaveText(String(before - 1))
  else await expect(quick).toHaveCount(0)
  // Onboarding asked both (the first answers: the youngest range, male).
  await open(page, 'Body and health')
  await expect(page.getByRole('button', { name: /^Age / })).toContainText('Under 30')
  await expect(page.getByRole('button', { name: /^Sex / })).toContainText(/male/i)
  await expect(page.getByRole('button', { name: /^Body weight / })).toContainText('72 kg')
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
