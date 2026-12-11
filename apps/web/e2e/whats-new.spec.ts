/** New features announced to the members already here (services/api/app/news.py): nothing
 *  shows until an admin sends one from Admin; then a sheet, once, the next time Today
 *  opens, whose button does what it says. */
import { expect, onboard, tab, test } from './fixtures'

test('an admin sends a new feature; the member sees it once and tries it', async ({ page }) => {
  await onboard(page)
  await expect(page.getByTestId('whats-new')).toHaveCount(0)

  await page.goto('/settings/admin')
  await page.getByTestId('admin-row-features').click()
  const card = page.getByTestId('admin-news-stretching')
  await expect(card.getByRole('heading', { name: 'Stretching in your workouts' })).toBeVisible()
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/admin-news-before.png` })
  await card.getByRole('button', { name: 'Show a card' }).click()
  await expect(page.getByText('Announced to 1 member')).toBeVisible()
  await expect(card.getByText(/Announced .+ · Seen by 0 of 1/)).toBeVisible()

  await page.goto('/')
  const sheet = page.getByRole('dialog', { name: 'New in Alpeak' })
  await expect(sheet.getByRole('heading', { name: 'Stretching in your workouts' })).toBeVisible()
  if (process.env.SHOTS) { await page.waitForTimeout(600); await page.screenshot({ path: `${process.env.SHOTS}/whats-new-sheet.png` }) }
  await sheet.getByRole('button', { name: 'Add stretching' }).click()
  await expect(page).toHaveURL(/\/coach$/)
  // Sent straight away when the coach is up; with no model (these tests), left in the box.
  await expect(page.getByRole('textbox')).toHaveValue("I'd like a few stretches at the end of my workouts.")

  // Never again.
  await page.goto('/')
  await expect(tab(page, 'Today')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Today' })).toBeVisible()
  await expect(page.getByTestId('whats-new')).toHaveCount(0)

  await page.goto('/settings/admin/features')
  await expect(page.getByTestId('admin-news-stretching').getByText(/Seen by 1 of 1/)).toBeVisible()
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/admin-news-after.png` })
})

test('closing it counts as seen too', async ({ page }) => {
  await onboard(page)
  await page.goto('/settings/admin/features')
  await page.getByTestId('admin-news-stretching').getByRole('button', { name: 'Show a card' }).click()
  await expect(page.getByText('Announced to 1 member')).toBeVisible()
  await page.goto('/')
  const sheet = page.getByRole('dialog', { name: 'New in Alpeak' })
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(sheet).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Today' })).toBeVisible()
  await expect(page.getByTestId('whats-new')).toHaveCount(0)
})

test('releasing a feature in testing can announce it in the same step', async ({ page }) => {
  await onboard(page)
  await page.goto('/settings/admin/features')
  const card = page.getByTestId('admin-feature-hard_efforts')
  await expect(card.getByText('Testing', { exact: true })).toBeVisible()
  await card.getByRole('button', { name: 'Release to everyone' }).click()
  const release = card.getByTestId('feature-release')
  await expect(release.getByText('Hard efforts in your workouts')).toBeVisible()
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/feature-release.png` })
  await release.getByRole('button', { name: 'Release with a card', exact: true }).click()
  await expect(page.getByText('Announced to 1 member')).toBeVisible()
  await expect(card.getByText('Released', { exact: true })).toBeVisible()
  await expect(card.getByText(/Announced .+ · Seen by 0 of 1/)).toBeVisible()

  await page.goto('/')
  const sheet = page.getByRole('dialog', { name: 'New in Alpeak' })
  await expect(sheet.getByRole('heading', { name: 'Hard efforts in your workouts' })).toBeVisible()
})
