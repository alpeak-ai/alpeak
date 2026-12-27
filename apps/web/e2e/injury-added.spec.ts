/** An injury added on the Profile page changes the workouts still to do, with no model:
 *  the app says so, the coach shows what changed, and Undo puts them back. */
import { expect, onboard, test } from './fixtures'

test('an injury added on Profile changes the coming workouts', async ({ page }) => {
  await onboard(page)
  await page.goto('/profile/body')
  await page.getByRole('button', { name: /^Injuries/ }).click()
  const sheet = page.getByRole('dialog')
  await sheet.getByPlaceholder('Add…').fill('lower back')
  await sheet.getByRole('button', { name: 'Add', exact: true }).click()
  await sheet.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Plan updated', { exact: true }).last()).toBeVisible()
  await page.getByRole('button', { name: 'See', exact: true }).click()
  await expect(page.getByText("From now on, your workouts leave out what strains the injury you added.").first()).toBeVisible()
  await page.getByRole('button', { name: 'Undo' }).last().click()
  await expect(page.getByRole('button', { name: 'Undo' })).toHaveCount(0)
})
