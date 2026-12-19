/** Settings says which account this is: the email they signed in with, first in the Account group.
 *  The e2e server has no account sign-in, so this test stands in for one in the browser:
 *  a signed-in session in storage, the sign-in setup, and the email /me/settings returns. */
import { expect, onboard, tab, test, type Page } from './fixtures'
import { API_URL } from './env'

const ISSUER = 'https://sign-in.example.test'
const CLIENT = 'alpeak-web'

async function signedInAs(page: Page, email: string): Promise<void> {
  // Nothing reaches the made-up account server (silent renew, sign-out).
  await page.route(`${ISSUER}/**`, (route) => route.abort())
  // The API here answers without a token; the stand-in session's token is left out.
  await page.route(`${API_URL}/**`, async (route) => {
    const headers = { ...route.request().headers() }
    delete headers.authorization
    const path = new URL(route.request().url()).pathname
    if (path === '/auth/config') {
      await route.fulfill({ json: { mode: 'oidc', issuer: ISSUER, client_id: CLIENT } })
      return
    }
    if (path === '/me/settings' && route.request().method() === 'GET') {
      const res = await route.fetch({ headers })
      await route.fulfill({ response: res, json: { ...(await res.json()), email } })
      return
    }
    await route.continue({ headers })
  })
  await page.addInitScript(([key]) => {
    const inAnHour = Math.floor(Date.now() / 1000) + 3600
    localStorage.setItem(key, JSON.stringify({
      access_token: 'stand-in', token_type: 'Bearer', expires_at: inAnHour, scope: 'openid profile email',
      profile: { sub: 'member-1', iss: 'https://sign-in.example.test', aud: 'alpeak-web', exp: inAnHour, iat: inAnHour - 60 },
    }))
  }, [`oidc.user:${ISSUER}:${CLIENT}`])
}

test('settings shows the email they are signed in with, in Account', async ({ page }) => {
  await onboard(page)
  await signedInAs(page, 'sam.rivera@example.test')
  const cameFrom = page.waitForRequest((r) => r.url().endsWith('/me/came-from') && r.method() === 'POST')
  await page.goto('/settings')
  // A signed-in member agrees to the privacy notice once (this stand-in session is new).
  await page.getByRole('checkbox').first().check()
  await page.getByRole('checkbox').nth(1).check()
  await page.getByRole('button', { name: 'Continue' }).click()
  // Signed in before any setup and agreed just now: still counted as joining on the website.
  expect((await cameFrom).postDataJSON()).toEqual({ ref: null, platform: 'web' })
  await tab(page, 'Settings').click()
  const account = page.locator('.settings-group').filter({ has: page.getByRole('heading', { name: 'Account', level: 2 }) })
  // First in Account, a line to read (not a button), and Sign out stays as it was.
  await expect(account.locator('.setting').first()).toHaveText(/^Signed in assam\.rivera@example\.test$/)
  await expect(account.getByRole('button')).toHaveText([/^Your data/, /^Start over/, 'Sign out'])
})

