/** Settings → Start over deletes everything and opens the app as for someone new;
 *  Settings → Reset plan only replaces the plan. Both end on Today with the new plan. */
import { expect, fillSetupFlow, onboard, tab, test } from './fixtures'

test('Start over warns, deletes everything and opens as a new member', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Coach').click()
  await expect(page.getByRole('log').getByText(/^Your plan is ready/)).toHaveCount(1)

  await tab(page, 'Settings').click()
  await page.getByRole('button', { name: /^Start over/ }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toContainText('All your data is deleted')
  await expect(sheet).toContainText("This can't be undone.")
  await sheet.getByRole('button', { name: 'Delete everything' }).click()

  // A brand-new member's start: the welcome or the setup, no tabs, no plan.
  const welcome = page.getByRole('button', { name: /^(Skip for now|Get started)$/ })
  await expect(welcome.or(page.getByTestId('setup-flow')).first()).toBeVisible()
  await expect(page).toHaveURL(/\/$|\/coach$/)

  await onboard(page)
  await tab(page, 'Coach').click()
  // The old chat is gone: only this setup's plan.
  await expect(page.getByRole('log').getByText(/^Your plan is ready/)).toHaveCount(1)
})

test('Reset plan keeps the chat and lands on Today with the new plan', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Settings').click()
  await page.getByRole('button', { name: /^Reset plan/ }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toContainText('Your logged workouts, profile and chat stay.')
  await sheet.getByRole('button', { name: 'Reset plan' }).click()

  await fillSetupFlow(page)
  // The new plan lands on Today, like the first one.
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await expect(page).toHaveURL(/\/$/)
  await tab(page, 'Coach').click()
  await expect(page.getByRole('log').getByText(/^Your plan is ready/)).toHaveCount(2)
})
