/** New features announced to the members already here (services/api/app/news.py): nothing
 *  shows until an admin sends one from Admin; then a sheet, once, the next time Today
 *  opens, whose button does what it says. */
import { expect, onboard, tab, test } from './fixtures'

test('an admin sends a new feature; the member sees it once and tries it', async ({ page }) => {
  await onboard(page)
  await expect(page.getByTestId('whats-new')).toHaveCount(0)

  await page.goto('/settings/admin')
  await page.getByTestId('admin-row-news').click()
  await expect(page).toHaveURL(/\/settings\/admin\/news$/)
  const card = page.getByTestId('admin-news-stretching')
  await expect(card.getByRole('heading', { name: 'Stretching in your workouts' })).toBeVisible()
  await expect(card.getByText('Reaches 1 member who joined before today')).toBeVisible()
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/admin-news-before.png` })
  await card.getByRole('button', { name: 'In the app' }).click()
  await expect(page.getByText('Sent to 1 member')).toBeVisible()
  await expect(card.getByText(/Sent .+, in the app · Seen by 0 of 1/)).toBeVisible()

  await page.goto('/')
  const sheet = page.getByRole('dialog', { name: 'New in Alpeak' })
  await expect(sheet.getByRole('heading', { name: 'Stretching in your workouts' })).toBeVisible()
  if (process.env.SHOTS) { await page.waitForTimeout(600); await page.screenshot({ path: `${process.env.SHOTS}/whats-new-sheet.png` }) }
  await sheet.getByRole('button', { name: 'Ask your coach' }).click()
  await expect(page).toHaveURL(/\/coach$/)
  await expect(page.getByRole('textbox')).toHaveValue("I'd like a few stretches at the end of my workouts.")

  // Never again.
  await page.goto('/')
  await expect(tab(page, 'Today')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Today' })).toBeVisible()
  await expect(page.getByTestId('whats-new')).toHaveCount(0)

  await page.goto('/settings/admin/news')
  await expect(page.getByTestId('admin-news-stretching').getByText(/Seen by 1 of 1/)).toBeVisible()
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/admin-news-after.png` })
})

test('closing it counts as seen too', async ({ page }) => {
  await onboard(page)
  await page.goto('/settings/admin/news')
  await page.getByTestId('admin-news-stretching').getByRole('button', { name: 'In the app' }).click()
  await expect(page.getByText('Sent to 1 member')).toBeVisible()
  await page.goto('/')
  const sheet = page.getByRole('dialog', { name: 'New in Alpeak' })
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(sheet).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Today' })).toBeVisible()
  await expect(page.getByTestId('whats-new')).toHaveCount(0)
})
