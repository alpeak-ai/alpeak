/** Alpeak's own sign-in screen (/auth/login, LoginPage): ZITADEL hands it a sign-in; the
 *  person gets a code by email, types it, and goes on to the app's callback. The browser
 *  tests run without ZITADEL, so the API's answers for the sign-in routes are given here
 *  (the routes themselves are covered by services/api/tests/test_own_login.py). */
import { API_PORT } from './env'
import { expect, test, type Page } from './fixtures'

const RID = 'V2_123'

async function fakeLogin(page: Page, opts: { google?: string; apple?: string; idp?: string; expired?: boolean; done?: 'failed'; locale?: string } = {}) {
  const seen: { path: string; body: unknown }[] = []
  await page.route(`**/auth/login/${RID}**`, async (route) => {
    const url = new URL(route.request().url())
    if (url.port !== String(API_PORT)) return route.fallback()
    const path = url.pathname.replace(/^.*\/auth\/login\/V2_123/, '')
    const body = route.request().postDataJSON() as unknown
    seen.push({ path, body })
    if (opts.expired) return route.fulfill({ status: 410, json: { detail: 'expired' } })
    if (path === '/idp/done' && opts.done) return route.fulfill({ status: 502, json: { detail: opts.done } })
    if (path === '') {
      return route.fulfill({ json: { login_hint: '', idp_id: opts.idp ?? '', google_idp_id: opts.google ?? '', apple_idp_id: opts.apple ?? '', ui_locale: opts.locale ?? '' } })
    }
    if (path === '/code') return route.fulfill({ json: { state: 'sealed' } })
    if (path === '/verify') {
      const code = (body as { code: string }).code
      if (code !== '123456') return route.fulfill({ status: 400, json: { detail: 'wrong_code', left: 4 } })
      return route.fulfill({ json: { callback_url: '/?signed=1' } })
    }
    if (path === '/idp') return route.fulfill({ json: { auth_url: '/?google=1' } })
    return route.fulfill({ status: 404, json: {} })
  })
  return seen
}

test('an email code signs the person in', async ({ page }) => {
  const seen = await fakeLogin(page, { google: 'g-1' })
  await page.goto(`/auth/login?authRequest=${RID}`)
  await expect(page.getByRole('heading', { name: 'Sign in or create your account' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Continue with Google' })).toBeVisible()
  await page.getByLabel('Email').fill('sam@example.com')
  await page.getByRole('button', { name: 'Send me a code' }).click()
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible()
  await expect(page.getByText('We sent a 6-digit code to sam@example.com.')).toBeVisible()

  await page.getByLabel('Code').fill('111111')
  await expect(page.getByRole('alert')).toHaveText("That code doesn't match.")
  await page.getByLabel('Code').fill('123456')  // six digits go on their own
  await page.waitForURL('**/?signed=1')
  expect(seen.map((s) => s.path)).toEqual(['', '/code', '/verify', '/verify'])
  expect(seen[1].body).toEqual({ email: 'sam@example.com' })
})

for (const [where, userAgent] of Object.entries({
  'Instagram on an iPhone': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/22B83 Instagram 360.0.0.30.109',
  'another app on Android': 'Mozilla/5.0 (Linux; Android 15; Pixel 9 Build/AP4A; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/131.0.0.0 Mobile Safari/537.36',
})) {
  test.describe(`opened inside ${where}`, () => {
    test.use({ userAgent })
    test('Google, which refuses to open there, is not offered; Apple and email are', async ({ page }) => {
      await fakeLogin(page, { google: 'g-1', apple: 'a-1' })
      await page.goto(`/auth/login?authRequest=${RID}`)
      await expect(page.getByRole('button', { name: 'Continue with Apple' })).toBeVisible()
      await expect(page.getByLabel('Email')).toBeVisible()
      await expect(page.getByRole('button', { name: 'Continue with Google' })).toHaveCount(0)
    })
  })
}

test('a sign-in the app started with Google goes straight to Google', async ({ page }) => {
  await fakeLogin(page, { google: 'g-1', idp: 'g-1' })
  await page.goto(`/auth/login?authRequest=${RID}`)
  await page.waitForURL('**/?google=1')
})

test('without a sign-in to finish, the page says so', async ({ page }) => {
  await page.goto('/auth/login')
  await expect(page.getByRole('heading', { name: "Let's start again" })).toBeVisible()
})

test('a code pasted from the email goes in whole, spaces and all', async ({ page }) => {
  await fakeLogin(page)
  await page.goto(`/auth/login?authRequest=${RID}`)
  await page.getByLabel('Email').fill('sam@example.com')
  await page.getByRole('button', { name: 'Send me a code' }).click()
  await page.getByLabel('Code').focus()
  await page.keyboard.insertText('1 2 3 4 5 6')  // what a paste of a spaced-out code types
  await page.waitForURL('**/?signed=1')
})

test('an expired sign-in starts again on its own, once', async ({ page }) => {
  await fakeLogin(page, { expired: true })
  await page.goto(`/auth/login?authRequest=${RID}`)
  await page.waitForURL((u) => u.pathname === '/')
  // Straight back to an expired one: no loop, a button to start again.
  await page.goto(`/auth/login?authRequest=${RID}`)
  await expect(page.getByRole('heading', { name: "Let's start again" })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sign in again' })).toBeVisible()
})

test('a Google sign-in that fails leaves the screen ready to try again', async ({ page }) => {
  await fakeLogin(page, { google: 'g-1', done: 'failed' })
  await page.goto(`/auth/login?authRequest=${RID}&idp=done&id=i-1&token=t-1`)
  await expect(page.getByRole('alert')).toHaveText("Google sign-in didn't go through. Try again, or use your email.")
  await expect(page.getByRole('button', { name: 'Continue with Google' })).toBeVisible()
})

test('Apple has its own button, and a failed Apple sign-in names Apple', async ({ page }) => {
  const seen = await fakeLogin(page, { google: 'g-1', apple: 'a-1', done: 'failed' })
  await page.goto(`/auth/login?authRequest=${RID}`)
  await expect(page.getByRole('button', { name: 'Continue with Google' })).toBeVisible()
  await page.getByRole('button', { name: 'Continue with Apple' }).click()
  await page.waitForURL('**/?google=1')
  expect(seen.find((s) => s.path === '/idp')?.body).toEqual({ idp_id: 'a-1' })
  // Back from Apple (same tab, so the screen remembers which provider it was).
  await page.goto(`/auth/login?authRequest=${RID}&idp=done&id=i-1&token=t-1`)
  await expect(page.getByRole('alert')).toHaveText("Apple sign-in didn't go through. Try again, or use your email.")
})

test('the sign-in screen can switch language', async ({ page }) => {
  await fakeLogin(page)
  await page.goto(`/auth/login?authRequest=${RID}`)
  await page.getByRole('button', { name: 'Français' }).click()
  await expect(page.getByRole('heading', { name: 'Connecte-toi ou crée ton compte' })).toBeVisible()
})

test.describe('on a phone set to French', () => {
  test.use({ locale: 'fr-CH' })
  test('the sign-in screen opens in the language the app is in', async ({ page }) => {
    // The phone app's sign-in sheet is a browser that never saw the app: setup in
    // English, then a French sign-in screen. The app's language comes with the sign-in.
    const seen = await fakeLogin(page, { locale: 'en' })
    await page.goto(`/auth/login?authRequest=${RID}`)
    await expect(page.getByRole('heading', { name: 'Sign in or create your account' })).toBeVisible()
    await page.getByLabel('Email').fill('sam@example.com')
    const code = page.waitForRequest((r) => r.url().endsWith('/code'))
    await page.getByRole('button', { name: 'Send me a code' }).click()
    // The code email follows it too.
    expect((await code).headers()['accept-language']).toBe('en')
    expect(seen.map((s) => s.path)).toContain('/code')
  })

  test('without a language from the app, it follows the phone', async ({ page }) => {
    await fakeLogin(page)
    await page.goto(`/auth/login?authRequest=${RID}`)
    await expect(page.getByRole('heading', { name: 'Connecte-toi ou crée ton compte' })).toBeVisible()
  })
})
