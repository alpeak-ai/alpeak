/** Today: the week at a glance, tappable days, the next workout and the check-in. */
import { expect, onboard, tab, test } from './fixtures'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
})

test('the week strip has seven tappable days that open a day sheet', async ({ page }) => {
  const days = page.getByRole('button', { name: /^(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day, / })
  await expect(days).toHaveCount(7)
  // Today's own day says so in its sheet.
  const today = new Date().toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'Europe/Paris' })
  await page.getByRole('button', { name: new RegExp(`^${today}:`) }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet.getByRole('heading', { name: /^Today · / })).toBeVisible()
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('the next workout opens its details with every exercise', async ({ page }) => {
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await page.getByRole('button', { name: /details$/ }).first().click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toBeVisible()
  // Each exercise carries a dose (sets × reps).
  await expect(sheet.getByText(/\d+ × \d+/).first()).toBeVisible()
})

test('a check-in is saved and shown on the card', async ({ page }) => {
  await page.getByRole('button', { name: 'Check in' }).click()
  const save = page.getByRole('button', { name: 'Save', exact: true })
  await expect(save).toBeDisabled()
  // Answer every scale on the card (sleep, energy, soreness, stress today).
  const scales = page.getByRole('radiogroup')
  await expect(scales.first()).toBeVisible()
  for (const scale of await scales.all()) await scale.getByRole('radio', { name: '4' }).click()
  await save.click()
  await expect(page.getByText(/Energy 4/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Check in' })).toHaveCount(0)
  // Stored, not just drawn: it survives a reload.
  await page.reload()
  await expect(page.getByText(/Energy 4/)).toBeVisible()
})
