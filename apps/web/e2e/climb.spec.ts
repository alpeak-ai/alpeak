/** The plan's mountain: with the climb switch on, the flag at the top opens how many
 *  workouts are left to the hardest week, and takes you to that week. Off, it's a picture. */
import type { APIRequestContext } from '@playwright/test'
import { API_URL } from './env'
import { expect, onboard, tab, test } from './fixtures'

async function climb(request: APIRequestContext, mode: 'on' | null) {
  const r = await request.put(`${API_URL}/admin/features/climb`, { data: { mode } })
  expect(r.ok()).toBeTruthy()
}

test.afterEach(async ({ page }) => { await climb(page.request, null) })

test('the flag at the end of the programme shows the workouts left and opens the last week', async ({ page }) => {
  await onboard(page)
  await climb(page.request, 'on')
  await page.reload()
  await tab(page, 'Plan').click()
  await page.getByTestId('ridge-flag').click()
  const sheet = page.getByTestId('summit-sheet')
  await expect(sheet).toContainText(/\d+ workouts? to the top/)
  await expect(sheet).toContainText('Your last workout of this programme')
  // Nothing about weights: the top is the same for every goal.
  await expect(sheet).not.toContainText('kg')
  await sheet.getByRole('button', { name: 'See the last week' }).click()
  await expect(sheet).toHaveCount(0)
  await expect(page.locator('.week-card .week-head').last()).toHaveAttribute('aria-expanded', 'true')
})

test('with the switch off, the flag is only a picture', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Plan').click()
  await expect(page.getByTestId('ridge')).toBeVisible()
  await expect(page.getByTestId('ridge-flag')).toHaveCount(0)
})
