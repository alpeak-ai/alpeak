/** New features announced to the members already here (services/api/app/news.py): nothing
 *  shows until an admin sends one (the hosted service's Admin screen; here the debug
 *  route); then a sheet, once, the next time Today opens, whose button does what it says. */
import type { APIRequestContext } from '@playwright/test'
import { expect, onboard, tab, test } from './fixtures'
import { API_URL } from './env'

async function send(request: APIRequestContext, id: string) {
  expect((await request.post(`${API_URL}/debug/news/${id}`)).ok()).toBeTruthy()
}

test('a sent new feature shows once and its button tries it', async ({ page, request }) => {
  await onboard(page)
  await expect(page.getByTestId('whats-new')).toHaveCount(0)
  await send(request, 'stretching')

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
})

test('closing it counts as seen too', async ({ page, request }) => {
  await onboard(page)
  await send(request, 'stretching')
  await page.goto('/')
  const sheet = page.getByRole('dialog', { name: 'New in Alpeak' })
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(sheet).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Today' })).toBeVisible()
  await expect(page.getByTestId('whats-new')).toHaveCount(0)
})

test('Settings keeps the list of new features, to try later', async ({ page, request }) => {
  await onboard(page)
  await send(request, 'stretching')
  await page.request.post(`${API_URL}/me/news/seen`)
  await page.goto('/settings')
  await page.getByTestId('whats-new-row').click()
  const list = page.getByRole('dialog', { name: "What's new" })
  await expect(list.getByRole('heading', { name: 'Stretching in your workouts' })).toBeVisible()
  if (process.env.SHOTS) { await page.waitForTimeout(600); await page.screenshot({ path: `${process.env.SHOTS}/whats-new-list.png` }) }
  // A server run for oneself: nobody reads feedback.
  await expect(list.getByRole('button', { name: 'Tell us what you think' })).toHaveCount(0)
  await list.getByRole('button', { name: 'Add stretching' }).click()
  await expect(page).toHaveURL(/\/coach$/)
})

test('a self-hosted Admin has no Features screen', async ({ page }) => {
  await onboard(page)
  await page.goto('/settings/admin')
  await expect(page.getByTestId('admin-home')).toBeVisible()
  await expect(page.getByTestId('admin-row-features')).toHaveCount(0)
  await page.goto('/settings/admin/features')
  await expect(page.getByTestId('admin-home')).toBeVisible()
})
