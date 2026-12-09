/** Admin, a screen of its own (/settings/admin): who can join and the caps on new
 *  members. In token mode the browser is the admin, and nobody else has signed in, so
 *  the members list and the waiting list are empty. */
import { expect, skipWelcome, test } from './fixtures'

test('the owner chooses who can join, and the daily number of new members', async ({ page }) => {
  await page.goto('/settings')
  await skipWelcome(page)
  // Setup has no tabs: its Settings button opens Settings (and the tabs).
  await page.getByTestId('setup-flow').getByRole('button', { name: 'Settings' }).click()
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Settings' }).click()
  // Settings looks the same as a member's: one Admin row is the only difference.
  await expect(page.getByRole('heading', { name: 'Server' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Coach model/ })).toHaveCount(0)
  // Nothing to connect on the website (no phone health store, no Garmin): no Connected apps row.
  await expect(page.getByRole('button', { name: /^Connected apps/ })).toHaveCount(0)
  await page.getByRole('button', { name: 'Admin' }).click()
  await expect(page).toHaveURL(/\/settings\/admin$/)
  await expect(page.getByRole('heading', { name: 'Admin', level: 1 })).toBeVisible()
  const server = page.getByTestId('admin-server')
  await server.getByRole('button', { name: /^Coach model/ }).click()
  await expect(page.getByRole('dialog', { name: 'Coach model' })).toContainText('Your spend this month')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByTestId('admin-waitlist').getByText('Nobody is waiting.')).toBeVisible()
  // How the app is used and what people said: the browser is the admin, who isn't counted.
  await expect(page.getByTestId('admin-use').getByRole('heading', { name: "How it's used" })).toBeVisible()
  await expect(page.getByTestId('admin-use').getByText('Admins and test members aren\'t counted.')).toBeVisible()
  await expect(page.getByTestId('admin-feedback').getByText('No feedback yet.')).toBeVisible()
  await page.screenshot({ path: 'test-results/admin-page.png', fullPage: true })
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
  const total = join.getByLabel(/Members in total/)
  await expect(total).toHaveValue('100')
  await total.fill('40')
  await total.blur()
  await expect(join.getByText(/of 40 members/)).toBeVisible()
  await join.screenshot({ path: 'test-results/admin-join-anyone.png' })

  // Kept on the server, and the address opens Admin again after a reload.
  await page.reload()
  await skipWelcome(page)
  await expect(page.getByTestId('admin-join').getByRole('radio', { name: 'Anyone' })).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByTestId('admin-join').getByLabel(/New members/)).toHaveValue('3')
  await expect(page.getByTestId('admin-join').getByLabel(/Members in total/)).toHaveValue('40')
  // Back to invite only for the next tests (the wipe keeps owner settings).
  await page.getByTestId('admin-join').getByRole('radio', { name: 'People I let in' }).click()
  await expect(page.getByText('Only people you let in can join')).toBeVisible()
  // Back to Settings.
  await page.getByRole('button', { name: 'Back to Settings' }).click()
  await expect(page).toHaveURL(/\/settings$/)
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible()
})
