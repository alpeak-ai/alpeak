/** Admin > Test accounts: make an address and code to sign in with (an app store's
 *  reviewer, a tester), read them again, delete the account. In token mode the browser is
 *  the admin. */
import { expect, skipWelcome, test } from './fixtures'

test('an admin makes a test account, reads its address and code, and deletes it', async ({ page }) => {
  await page.goto('/settings/admin')
  await skipWelcome(page)
  await page.goto('/settings/admin')
  const home = page.getByTestId('admin-home')
  await home.getByTestId('admin-row-tests').click()
  await expect(page).toHaveURL(/\/settings\/admin\/tests$/)
  await expect(page.getByRole('heading', { name: 'Test accounts', level: 1 })).toBeVisible()
  await page.screenshot({ path: 'test-results/test-accounts-1-empty.png', fullPage: true })

  const card = page.getByTestId('admin-test-accounts')
  await card.getByLabel(/^Name/).fill('Google review')
  await card.getByRole('button', { name: 'Make a test account' }).click()
  await expect(page.getByText('Test account made')).toBeVisible()
  const made = page.getByTestId('admin-test-account')
  await expect(made).toHaveCount(1)
  await expect(made.getByRole('heading', { name: 'Google review' })).toBeVisible()
  await expect(made.getByText(/test-google-review-[0-9a-f]{4}@/)).toBeVisible()
  await expect(made.getByText(/^\d{6}$/)).toBeVisible()
  await expect(made.getByText('Nobody has used this account yet.')).toBeVisible()
  await page.screenshot({ path: 'test-results/test-accounts-2-made.png', fullPage: true })

  // Still there after a reload: the code can be read again to paste into a store's form.
  await page.reload()
  await expect(page.getByTestId('admin-test-account').getByText(/^\d{6}$/)).toBeVisible()

  await page.getByTestId('admin-test-account').getByRole('button', { name: 'Delete test account' }).click()
  await expect(page.getByText('Test account deleted')).toBeVisible()
  await expect(page.getByTestId('admin-test-account')).toHaveCount(0)
})
