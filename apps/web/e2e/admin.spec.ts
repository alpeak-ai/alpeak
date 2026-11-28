/** The owner's Admin sheet: who can join (re-audit M1). In token mode the browser is the
 *  owner, and nobody else has signed in, so the members list is empty. */
import { expect, skipWelcome, test } from './fixtures'

test('the owner chooses who can join, and the daily number of new members', async ({ page }) => {
  await page.goto('/settings')
  await skipWelcome(page)
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Settings' }).click()
  await page.getByRole('button', { name: 'Admin' }).click()
  const join = page.getByTestId('admin-join')
  await expect(join.getByRole('heading', { name: 'Who can join' })).toBeVisible()
  const only = join.getByRole('radio', { name: 'People I let in' })
  await expect(only).toHaveAttribute('aria-checked', 'true')
  await expect(join.getByText(/wait until you let them in/)).toBeVisible()
  await join.screenshot({ path: 'test-results/admin-join-invite-only.png' })

  await join.getByRole('radio', { name: 'Anyone' }).click()
  await expect(page.getByText('Anyone can join, up to 5 a day')).toBeVisible()
  const perDay = join.getByLabel(/New members/)
  await perDay.fill('3')
  await perDay.blur()
  await expect(page.getByText('Anyone can join, up to 3 a day')).toBeVisible()
  await join.screenshot({ path: 'test-results/admin-join-anyone.png' })

  // Kept on the server: a fresh sheet shows the same.
  await page.reload()
  await skipWelcome(page)
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Settings' }).click()
  await page.getByRole('button', { name: 'Admin' }).click()
  await expect(page.getByTestId('admin-join').getByRole('radio', { name: 'Anyone' })).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByTestId('admin-join').getByLabel(/New members/)).toHaveValue('3')
  // Back to invite only for the next tests (the wipe keeps owner settings).
  await page.getByTestId('admin-join').getByRole('radio', { name: 'People I let in' }).click()
  await expect(page.getByText('Only people you let in can join')).toBeVisible()
})
