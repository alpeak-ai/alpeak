/** Alpeak's own sign-in screen (/auth/login, LoginPage): ZITADEL hands it a sign-in; the
 *  person gets a code by email, types it, and goes on to the app's callback. The browser
 *  tests run without ZITADEL, so the API's answers for the sign-in routes are given here
 *  (the routes themselves are covered by services/api/tests/test_own_login.py). */
import { API_PORT } from './env'
import { expect, test, type Page } from './fixtures'

const RID = 'V2_123'

async function fakeLogin(page: Page, opts: { google?: string; idp?: string } = {}) {
  const seen: { path: string; body: unknown }[] = []
  await page.route(`**/auth/login/${RID}**`, async (route) => {
    const url = new URL(route.request().url())
    if (url.port !== String(API_PORT)) return route.fallback()
    const path = url.pathname.replace(/^.*\/auth\/login\/V2_123/, '')
    const body = route.request().postDataJSON() as unknown
    seen.push({ path, body })
    if (path === '') {
      return route.fulfill({ json: { login_hint: '', idp_id: opts.idp ?? '', google_idp_id: opts.google ?? '', apple_idp_id: '' } })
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

test('a sign-in the app started with Google goes straight to Google', async ({ page }) => {
  await fakeLogin(page, { google: 'g-1', idp: 'g-1' })
  await page.goto(`/auth/login?authRequest=${RID}`)
  await page.waitForURL('**/?google=1')
})

test('without a sign-in to finish, the page says so', async ({ page }) => {
  await page.goto('/auth/login')
  await expect(page.getByRole('heading', { name: "Let's start again" })).toBeVisible()
})
