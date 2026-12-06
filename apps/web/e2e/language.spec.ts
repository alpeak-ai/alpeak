/** The language the app is in (translation plan PR 1): picked in Settings, applied at
 *  once, kept across a reload, and sent with every API call so server text matches. A
 *  phone set to a language we ship opens in it. */
import { API_URL } from './env'
import { expect, onboard, pickLanguage, tab, test } from './fixtures'

test('picking French switches the app, survives a reload and asks the server in French', async ({ page }) => {
  await onboard(page)
  await tab(page, 'Settings').click()
  await page.getByRole('button', { name: /^Language/ }).click()
  const sheet = page.getByRole('dialog', { name: 'Language' })
  await expect(sheet.getByRole('button', { name: /English/ })).toHaveAttribute('aria-pressed', 'true')
  await expect(sheet.getByRole('button', { name: /Français/ })).toHaveText('Français')

  const asked = page.waitForRequest((r) => r.url().includes('/me/settings') && r.method() === 'PUT')
  await sheet.getByRole('button', { name: /Français/ }).click()
  expect((await asked).postDataJSON()).toEqual({ locale: 'fr' })

  await expect(page.getByRole('heading', { name: 'Réglages', level: 1 })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Aujourd’hui' })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('lang', 'fr')

  const call = page.waitForRequest((r) => r.url().startsWith(`${API_URL}/me/settings`))
  await page.reload()
  expect((await call).headers()['accept-language']).toBe('fr')
  await expect(page.getByRole('heading', { name: 'Réglages', level: 1 })).toBeVisible()

  // And back.
  await pickLanguage(page, 'English')
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible()
})

test('after switching to French, the workout details are in French too', async ({ page }) => {
  await onboard(page)
  // The plan, written in English, is on screen (and cached) before the switch.
  await tab(page, 'Today').click()
  await expect(page.getByRole('button', { name: /details$/ }).first()).toBeVisible()

  await pickLanguage(page, 'Français')
  await expect(page.getByRole('heading', { name: 'Réglages', level: 1 })).toBeVisible()

  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Aujourd’hui' }).click()
  await page.getByRole('button', { name: /^Détails/ }).first().click()
  const sheet = page.getByRole('dialog')
  // Weight tips and exercise names come from the server, in the language asked for.
  await expect(sheet).toContainText(/Choisis|Commence|Tiens|répétitions/)
  await expect(sheet).not.toContainText(/Pick a weight|Start at|Hold steady|reps in the tank|Barbell|Dumbbell|Cable Row/)
})

test.describe('a phone set to French', () => {
  test.use({ locale: 'fr-CH' })
  test('opens in French without picking anything', async ({ page }) => {
    await page.goto('/')
    await expect(page.locator('html')).toHaveAttribute('lang', 'fr')
    await expect(page.getByRole('button', { name: /^(Plus tard|C’est parti|Commencer)/ }).or(page.getByRole('navigation', { name: 'Main' })).first()).toBeVisible()
  })
})
