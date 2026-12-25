/** Signing in from the phone app (src/nativeAuth.ts): the sign-in page opens in the phone's
 *  browser and the phone hands its return URL back. The phone (Capacitor's bridge) and the
 *  account server's answers are given here; the app's own sign-in code is the real one. */
import { WEB_PORT } from './env'
import { expect, test, type Page } from './fixtures'

const ISSUER = `http://localhost:${WEB_PORT}/account-server`
const ERROR = /Couldn't reach the sign-in page/

type Phone = { opened: string[]; fire: (event: string, data?: unknown) => void }
const phone = <T>(page: Page, fn: (p: Phone) => T) =>
  page.evaluate(`(${fn.toString()})(window.phone)`) as Promise<T>

/** The app on an Android phone, signed out, on its sign-in screen. `offline.on`: requests to
 *  the account server get no answer. */
async function signInScreen(page: Page) {
  const offline = { on: false }
  const exchanges: string[] = []
  await page.route('**/auth/config', (r) => r.fulfill({ json: { mode: 'oidc', issuer: ISSUER, client_id: 'app' } }))
  await page.route(`${ISSUER}/**`, async (r) => {
    if (offline.on) return r.abort('internetdisconnected')
    if (r.request().url().endsWith('/openid-configuration')) {
      return r.fulfill({ json: { issuer: ISSUER, authorization_endpoint: `${ISSUER}/authorize`, token_endpoint: `${ISSUER}/token` } })
    }
    exchanges.push(r.request().postData() ?? '')
    const part = (o: unknown) => Buffer.from(JSON.stringify(o)).toString('base64url')
    const now = Math.floor(Date.now() / 1000)
    const id_token = `${part({ alg: 'RS256' })}.${part({ iss: ISSUER, aud: 'app', sub: 'sam', iat: now, exp: now + 86_400 * 30 })}.sig`
    return r.fulfill({ json: { access_token: 'a', token_type: 'Bearer', expires_in: 86_400 * 30, id_token } })
  })
  await page.addInitScript(() => {
    localStorage.setItem('coach.signed-in-before', '1')
    const heard: Record<string, ((e: unknown) => void)[]> = {}
    const w = window as unknown as Record<string, unknown>
    const opened: string[] = []
    w.phone = { opened, fire: (event: string, data: unknown = {}) => (heard[event] ?? []).forEach((fn) => fn(data)) }
    const listen = { name: 'addListener', rtype: 'callback' }
    w.CapacitorCustomPlatform = { name: 'android' }
    w.Capacitor = {
      PluginHeaders: [
        { name: 'App', methods: [listen, { name: 'getLaunchUrl', rtype: 'promise' }] },
        { name: 'Browser', methods: [listen, { name: 'open', rtype: 'promise' }] },
      ],
      nativeCallback: (_plugin: string, _method: string, o: { eventName: string }, fn: (e: unknown) => void) => {
        (heard[o.eventName] ??= []).push(fn)
        return o.eventName
      },
      nativePromise: async (_plugin: string, method: string, o: { url: string }) => { if (method === 'open') opened.push(o.url) },
    }
  })
  await page.goto('/')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect.poll(() => phone(page, (p) => p.opened.length)).toBe(1)
  return { offline, exchanges }
}

/** The account server sends the browser back to the app. */
const comeBack = (page: Page) => phone(page, (p) => {
  const state = new URL(p.opened[0]).searchParams.get('state')
  p.fire('appUrlOpen', { url: `ai.alpeak.app:/auth/callback?code=c-1&state=${state}` })
})

const signedIn = (page: Page) => expect(page.getByText('Sign in to pick up where you left off.')).toHaveCount(0)

test('the phone gives the app its connection back a moment after the return: still signed in', async ({ page }) => {
  const { offline, exchanges } = await signInScreen(page)
  offline.on = true
  await comeBack(page)
  await page.waitForTimeout(400)
  await expect(page.getByText(ERROR)).toHaveCount(0)
  offline.on = false
  await signedIn(page)
  expect(exchanges).toHaveLength(1)
})

test('the sheet is reported closed too early: the return still signs the person in', async ({ page }) => {
  const { exchanges } = await signInScreen(page)
  await phone(page, (p) => p.fire('browserFinished'))
  // The buttons are back, and closing the page is not an error.
  await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeEnabled()
  await expect(page.getByText(ERROR)).toHaveCount(0)
  await comeBack(page)
  await signedIn(page)
  expect(exchanges).toHaveLength(1)
})

test('the return of a sign-out just before does not end the next sign-in', async ({ page }) => {
  const { exchanges } = await signInScreen(page)
  await phone(page, (p) => p.fire('appUrlOpen', { url: 'ai.alpeak.app:/auth/signed-out' }))
  await page.waitForTimeout(400)
  await expect(page.getByText(ERROR)).toHaveCount(0)
  await comeBack(page)
  await signedIn(page)
  expect(exchanges).toHaveLength(1)
})
