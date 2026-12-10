/** Settings is a few short groups, each a small heading over its own rows, not one long
 *  list. A group with nothing to show on this server is not shown at all. */
import { expect, onboard, tab, test } from './fixtures'

test('settings rows sit in short groups, in order', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Settings').click()
  // Keyless e2e server: no sign-in, so no "Send feedback" / "Sign out"; Help still has the tour.
  await expect(page.getByRole('heading', { level: 2 })).toHaveText(['Training', 'Preferences', 'Help', 'Account'])
  const group = (name: string) => page.locator('.settings-group').filter({ has: page.getByRole('heading', { name, level: 2 }) })
  await expect(group('Training').getByRole('button')).toHaveText([/^Reset plan/])
  await expect(group('Preferences').getByRole('button', { name: /^Appearance/ })).toBeVisible()
  await expect(group('Preferences').getByRole('switch', { name: /^Workout sounds/ })).toBeVisible()
  await expect(group('Help').getByRole('button', { name: 'Show me around' })).toBeVisible()
  await expect(group('Account').getByRole('button')).toHaveText([/^Your data/, /^Start over/])
  // Admin stays one row of its own, after every group.
  await expect(page.getByRole('button', { name: 'Admin' })).toBeVisible()
  await expect(page.locator('.settings-group').getByRole('button', { name: 'Admin' })).toHaveCount(0)
})

test('the bottom of settings says which version this is', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Settings').click()
  // Same release on the web and the server: just the number, nothing to act on.
  await expect(page.locator('.version')).toHaveText(/^Version \d+\.\d+\.\d+$/)
})
