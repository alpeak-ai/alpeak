/** The language the app is in (translation plan PR 1): applied at once, kept across a
 *  reload, and sent with every API call so server text matches. The e2e runs as the
 *  admin: a language still being translated is picked on the Admin page (Settings looks
 *  the same as a member's, which has no Language row until a second language ships). */
import { API_URL } from './env'
import { expect, onboard, pickPreviewLanguage, tab, test } from './fixtures'

test('picking French switches the app, survives a reload and asks the server in French', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Settings').click()
  await expect(page.getByRole('button', { name: /^Language/ })).toHaveCount(0)
  await page.getByRole('button', { name: 'Admin', exact: true }).click()
  await page.getByRole('button', { name: 'Languages being translated' }).click()
  const sheet = page.getByRole('dialog', { name: 'Language' })
  await expect(sheet.getByRole('button', { name: /English/ })).toHaveAttribute('aria-pressed', 'true')
  await expect(sheet.getByRole('button', { name: /Français/ })).toHaveText('Français')

  const asked = page.waitForRequest((r) => r.url().includes('/me/settings') && r.method() === 'PUT')
  await sheet.getByRole('button', { name: /Français/ }).click()
  expect((await asked).postDataJSON()).toEqual({ locale: 'fr' })
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Réglages', exact: true }).click()

  await expect(page.getByRole('heading', { name: 'Réglages', level: 1 })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Aujourd’hui' })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('lang', 'fr')

  const call = page.waitForRequest((r) => r.url().startsWith(`${API_URL}/me/settings`))
  await page.reload()
  expect((await call).headers()['accept-language']).toBe('fr')
  await expect(page.getByRole('heading', { name: 'Réglages', level: 1 })).toBeVisible()

  // And back.
  await pickPreviewLanguage(page, 'English')
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible()
})

test('after switching to French, the workout details are in French too', async ({ page }) => {
  await onboard(page)
  // The plan, written in English, is on screen (and cached) before the switch.
  await tab(page, 'Today').click()
  await expect(page.getByRole('button', { name: /details$/ }).first()).toBeVisible()

  await pickPreviewLanguage(page, 'Français')
  await expect(page.getByRole('heading', { name: 'Réglages', level: 1 })).toBeVisible()

  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Aujourd’hui' }).click()
  await page.getByRole('button', { name: /^Détails/ }).first().click()
  const sheet = page.getByRole('dialog')
  // Weight tips and exercise names come from the server, in the language asked for.
  await expect(sheet).toContainText(/Choisis|Commence|Tiens|répétitions/)
  await expect(sheet).not.toContainText(/Pick a weight|Start at|Hold steady|reps in the tank|Barbell|Dumbbell|Cable Row/)
})
