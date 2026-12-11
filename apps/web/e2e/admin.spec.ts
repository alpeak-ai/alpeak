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
  // The overview: one row per screen, in short groups.
  const home = page.getByTestId('admin-home')
  await expect(home.getByTestId('admin-row-waiting')).toContainText('Nobody')
  await page.screenshot({ path: 'test-results/admin-page.png', fullPage: true })
  await home.getByTestId('admin-server').click()
  await expect(page.getByRole('dialog', { name: 'Coach model' })).toContainText('Your spend this month')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)

  await home.getByTestId('admin-row-waiting').click()
  await expect(page).toHaveURL(/\/settings\/admin\/waiting$/)
  await expect(page.getByTestId('admin-waitlist').getByText('Nobody is waiting.')).toBeVisible()
  await page.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(page).toHaveURL(/\/settings\/admin$/)

  // How the app is used and what people said: the browser is the admin, who isn't counted.
  await home.getByRole('button', { name: /^How it's used/ }).click()
  await expect(page.getByTestId('admin-use').getByText('Admins and test members aren\'t counted.')).toBeVisible()
  await page.goBack()
  await home.getByRole('button', { name: /^Feedback/ }).click()
  await expect(page.getByTestId('admin-feedback').getByText('No feedback yet.')).toBeVisible()
  await page.goBack()

  await home.getByTestId('admin-row-join').click()
  await expect(page).toHaveURL(/\/settings\/admin\/join$/)
  const join = page.getByTestId('admin-join')
  await expect(page.getByRole('heading', { name: 'Who can join', level: 1 })).toBeVisible()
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
  // Back to the overview (it shows the choice), then to Settings.
  await page.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(page.getByTestId('admin-row-join')).toContainText('People I let in')
  await page.getByRole('button', { name: 'Back to Settings' }).click()
  await expect(page).toHaveURL(/\/settings$/)
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible()
})

test('a released feature goes back to testing, and out to everyone again', async ({ page }) => {
  await page.goto('/settings')
  await skipWelcome(page)
  await page.getByTestId('setup-flow').getByRole('button', { name: 'Settings' }).click()
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Settings' }).click()
  await page.getByRole('button', { name: 'Admin' }).click()
  await page.getByTestId('admin-row-features').click()
  await expect(page).toHaveURL(/\/settings\/admin\/features$/)
  const phone = page.getByTestId('admin-feature-phone_health')
  await expect(phone.getByRole('heading', { name: 'Apple Health and Health Connect' })).toBeVisible()
  await expect(phone.getByText('Released', { exact: true })).toBeVisible()
  await phone.getByRole('button', { name: 'Back to testing' }).click()
  await expect(page.getByText('Apple Health and Health Connect is back to testing')).toBeVisible()
  await expect(phone.getByText('Testers:')).toBeVisible()
  await page.screenshot({ path: 'test-results/admin-features.png', fullPage: true })
  // Kept on the server.
  await page.reload()
  await skipWelcome(page)
  await expect(page.getByTestId('admin-feature-phone_health').getByText('Testing', { exact: true })).toBeVisible()
  // No announcement for it: released straight away.
  await page.getByTestId('admin-feature-phone_health').getByRole('button', { name: 'Release to everyone' }).click()
  await expect(page.getByText('Apple Health and Health Connect is released')).toBeVisible()
})
