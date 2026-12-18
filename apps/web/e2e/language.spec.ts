/** The language the app is in (translation plan PR 1): picked in Settings, applied at
 *  once, kept across a reload, and sent with every API call so server text matches. A
 *  phone set to a language we ship opens in it. */
import { API_URL } from './env'
import { coachShowsUp, expect, onboard, pickLanguage, tab, test } from './fixtures'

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
  await expect(sheet).not.toContainText(/Pick a weight|Start at|Hold steady|reps in reserve|Barbell|Dumbbell|Cable Row/)
})

test.describe('a phone set to French', () => {
  test.use({ locale: 'fr-CH' })
  test('opens in French without picking anything', async ({ page }) => {
    await page.goto('/')
    await expect(page.locator('html')).toHaveAttribute('lang', 'fr')
    await expect(page.getByRole('button', { name: /^(Plus tard|C’est parti|Commencer)/ }).or(page.getByRole('navigation', { name: 'Main' })).first()).toBeVisible()
  })

  test('but in English, dates are written in English', async ({ page }) => {
    // An English screen on a French phone said "Free trial until 11 janvier".
    await page.addInitScript(() => {
      localStorage.setItem('alpeak.locale', 'en')
      localStorage.setItem('alpeak.locale.picked', 'en')
    })
    await onboard(page)
    await tab(page, 'Plan').click()
    const week = page.getByRole('button', { name: /^Week of / }).first()
    await expect(week).toBeVisible()
    await expect(week).toHaveAccessibleName(/^Week of (\d+ )?(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)/)
  })
})

test('a language picked before signing in wins over the account’s older one', async ({ page, request }) => {
  await onboard(page)
  // The account says English; on this phone they tapped FR on the sign-in screen.
  await request.put(`${API_URL}/me/settings`, { data: { locale: 'en' } })
  await page.evaluate(() => { localStorage.setItem('alpeak.locale', 'fr'); localStorage.setItem('alpeak.locale.picked', 'fr') })
  await coachShowsUp(page)
  const saved = page.waitForRequest((r) => r.url().includes('/me/settings') && r.method() === 'PUT')
  await page.goto('/coach')
  expect((await saved).postDataJSON()).toEqual({ locale: 'fr' })

  // Still French everywhere, the coach's own words included.
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Aujourd’hui' })).toBeVisible()
  await expect(page.getByLabel('Message')).toHaveAttribute('placeholder', 'Comment se passe ta semaine ?')
  await expect(page.getByTestId('quick-replies').getByRole('button').first()).toHaveText('Voir ma première séance')
  expect((await (await request.get(`${API_URL}/me/settings`)).json()).locale).toBe('fr')
})

test('when the account’s language arrives after the first paint, the whole screen follows it', async ({ page, request }) => {
  await onboard(page)
  // Opens in French on this phone, but the account (chosen on another device) says English.
  await request.put(`${API_URL}/me/settings`, { data: { locale: 'en' } })
  await page.evaluate(() => localStorage.setItem('alpeak.locale', 'fr'))
  await coachShowsUp(page)
  await page.goto('/coach')
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  // Nothing left in French: the tabs, the message box, the suggestions.
  await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: 'Today', exact: true })).toBeVisible()
  await expect(page.getByLabel('Message')).toHaveAttribute('placeholder', 'How\'s your week going?')
  await expect(page.getByTestId('quick-replies').getByRole('button').first()).toHaveText('See my first workout')
})

test('before the tabs (welcome, setup), the language switches right there and is saved', async ({ page, request }) => {
  // A fresh account opens on the welcome: no tabs yet, so no Settings.
  await page.goto('/')
  const welcome = page.getByTestId('welcome')
  await expect(welcome).toBeVisible()
  const saved = page.waitForRequest((r) => r.url().includes('/me/settings') && r.method() === 'PUT'
    && r.postDataJSON()?.locale === 'fr')
  await welcome.getByRole('button', { name: 'Français' }).click()
  await saved
  await expect(welcome.getByRole('heading', { level: 1 })).toContainText('Le sport qui')
  await expect.poll(async () => (await (await request.get(`${API_URL}/me/settings`)).json()).locale).toBe('fr')

  // The setup has it too, and back to English from there.
  await welcome.getByRole('button', { name: /^(Passer pour l’instant|C’est parti|Commencer)$/ }).click()
  const flow = page.getByTestId('setup-flow')
  await flow.getByRole('button', { name: 'English' }).click()
  await expect(flow.getByRole('button', { name: 'Français' })).toBeVisible()
  await expect.poll(async () => (await (await request.get(`${API_URL}/me/settings`)).json()).locale).toBe('en')
})
