/** Security headers and local data (security review, client findings 1, 4, 9). */
import { API_URL } from './env'
import { expect, onboard, tab, test } from './fixtures'

test('the app and the landing page are served with the security headers', async ({ page }) => {
  for (const path of ['/', '/welcome/']) {
    const res = await page.goto(path)
    const headers = res!.headers()
    const csp = headers['content-security-policy'] ?? ''
    expect(csp, path).toContain("script-src 'self';")
    expect(csp, path).toContain("frame-ancestors 'none'")
    expect(csp, path).toContain("object-src 'none'")
    expect(headers['x-content-type-options'], path).toBe('nosniff')
    expect(headers['x-frame-options'], path).toBe('DENY')
    expect(headers['referrer-policy'], path).toBe('strict-origin-when-cross-origin')
  }
})

test('an inline script injected into the page does not run', async ({ page, csp }) => {
  csp.allowBlocked()
  await page.goto('/')
  const ran = await page.evaluate(async () => {
    const w = window as unknown as { injected?: boolean }
    const el = document.createElement('script')
    el.textContent = 'window.injected = true'
    const blocked = new Promise<void>((r) => document.addEventListener('securitypolicyviolation', () => r(), { once: true }))
    document.body.appendChild(el)
    await Promise.race([blocked, new Promise((r) => setTimeout(r, 1000))])
    return w.injected === true
  })
  expect(ran).toBe(false)
})

test('the landing page script still runs under the policy', async ({ page }) => {
  await page.goto('/welcome/')
  const form = page.locator('form.waitlist').first()
  await form.locator('input[type=email]').fill('not-an-address')
  await form.locator('button[type=submit]').click()
  // The form's own script (welcome/signup.js) checks the address before sending it.
  await expect(form.getByText('Please enter a valid email address.')).toBeVisible()
})

test("another account's cached plan is never shown", async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
  const cached = await page.evaluate(() => JSON.parse(localStorage.getItem('coach.plan') ?? 'null'))
  // Shared-token mode: one athlete, account ''.
  expect(cached).toMatchObject({ owner: '' })
  expect(cached.plan.id).toBeTruthy()
  const first = page.getByText(/^Your first workout: /)

  // Offline (API unreachable), this account's cached plan still opens Today...
  await page.route(`${API_URL}/**`, (route) => route.abort())
  await page.reload()
  await expect(first).toBeVisible()

  // ...but a plan cached for another account on this device is not shown.
  await page.evaluate((c) => localStorage.setItem('coach.plan', JSON.stringify({ ...c, owner: 'someone-else' })), cached)
  await page.reload()
  await expect(page.getByRole('navigation', { name: 'Main' }).or(page.getByTestId('welcome')).first()).toBeVisible()
  await expect(first).toHaveCount(0)
})
