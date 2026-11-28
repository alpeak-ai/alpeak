/** Plan: weeks named by date, sessions that open to their exercises, the "why". */
import { expect, onboard, tab, test } from './fixtures'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Plan').click()
  await expect(page).toHaveURL(/\/plan$/)
})

test('weeks are named by date and a session opens to its exercises', async ({ page }) => {
  await expect(page.getByRole('heading', { name: 'Plan', level: 1 })).toBeVisible()
  // No "Week 2 of 4": later weeks read "Week of <date>".
  await expect(page.getByRole('button', { name: /^Week of / }).first()).toBeVisible()
  const session = page.getByRole('button', { name: /\d+ exercises · \d+ sets/ }).first()
  await session.click()
  await expect(session).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByRole('button', { name: 'Workout details' }).getByRole('listitem').first()).toContainText(/\d+ × \d+/)
})

test('a later week expands to show its sessions', async ({ page }) => {
  const sessions = page.getByRole('button', { name: /\d+ exercises · \d+ sets/ })
  const before = await sessions.count()
  const week = page.getByRole('button', { name: /^Week of / }).first()
  await expect(week).toHaveAttribute('aria-expanded', 'false')
  await week.click()
  await expect(week).toHaveAttribute('aria-expanded', 'true')
  await expect.poll(() => sessions.count()).toBeGreaterThan(before)
})

test('"Why this plan?" explains it in plain words', async ({ page }) => {
  await page.getByRole('button', { name: 'Why this plan?' }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toBeVisible()
  await expect(sheet.getByRole('heading').first()).toBeVisible()
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
})
