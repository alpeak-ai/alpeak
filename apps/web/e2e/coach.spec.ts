/** The Coach while it works: the typing dots carry a line saying what it is doing.
 *  Keyless, so the coach's answers here are the app's own (an offline note, a built plan).
 *  The real requests are only held back for a few seconds, the way a slow model turn
 *  would hold them, so each line has time to show; nothing is answered in their place. */
import { coachShowsUp, expect, fillSetupFlow, onboard, skipWelcome, test, type Page } from './fixtures'

import type { Route } from '@playwright/test'

import { API_URL, appNow } from './env'

/** Let POST /chat through to the real API only after `ms`. */
async function slowChat(page: Page, ms: number): Promise<void> {
  await page.route(`${API_URL}/chat`, async (route) => {
    if (route.request().method() === 'POST') await new Promise((r) => setTimeout(r, ms))
    await route.continue()
  })
}

test('a typed message shows what the coach is doing until the answer lands', async ({ page }) => {
  await onboard(page)
  await coachShowsUp(page)
  await page.goto('/coach')
  await slowChat(page, 4_000)
  const progress = page.waitForResponse((r) => r.url() === `${API_URL}/chat/progress` && r.ok())

  await page.getByLabel('Message').fill('I train at home with a pair of dumbbells')
  await page.getByRole('button', { name: 'Send' }).click()
  const typing = page.getByTestId('coach-typing')
  await expect(typing).toBeVisible()
  await expect(typing.getByRole('status')).toHaveText('Reading your message…')
  // It asks the API what step the turn is on while it waits.
  await progress
  await expect(typing.getByRole('status')).toHaveText('Thinking it over…')

  // The answer replaces the line (keyless: the message goes back in the box, to send later).
  await expect(typing).toHaveCount(0, { timeout: 10_000 })
  await expect(page.getByLabel('Message')).toHaveValue('I train at home with a pair of dumbbells')
})

test('a long wait never looks stuck: the line keeps taking turns until the answer lands', async ({ page }) => {
  test.setTimeout(45_000)
  await onboard(page)
  await coachShowsUp(page)
  await page.goto('/coach')
  await slowChat(page, 24_000)
  await page.getByLabel('Message').fill('I train at home with a pair of dumbbells')
  await page.getByRole('button', { name: 'Send' }).click()
  const line = page.getByTestId('coach-typing').getByRole('status')
  await expect(line).toHaveText('Putting your answer together…', { timeout: 9_000 })
  // A line held a while takes turns with others, again and again.
  await expect(line).toHaveText('Still working on it…', { timeout: 7_000 })
  await expect(line).toHaveText('Making sure it all fits together…', { timeout: 5_000 })
  await expect(line).toHaveText('Putting your answer together…', { timeout: 5_000 })
  await expect(line).toHaveText('Still working on it…', { timeout: 5_000 })
  await expect(page.getByTestId('coach-typing')).toHaveCount(0, { timeout: 15_000 })
})

test('the build line shows while the plan is made', async ({ page }) => {
  await page.goto('/coach')
  await skipWelcome(page)
  await slowChat(page, 3_500)
  // The flow's Finish builds the plan: no screen to confirm it first.
  await fillSetupFlow(page)
  const typing = page.getByTestId('coach-typing')
  await expect(typing.getByRole('status')).toHaveText('Building your plan…')
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible({ timeout: 15_000 })
})

test('a message that fails to send stays in the thread and goes again on a tap', async ({ page }) => {
  await onboard(page)
  await coachShowsUp(page)
  const sent: string[] = []
  await page.route(`${API_URL}/chat`, async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    sent.push(route.request().postDataJSON().message)
    // The first try finds no connection; the second gets through to the real API.
    if (sent.length === 1) return route.abort('internetdisconnected')
    await route.continue()
  })
  await page.goto('/coach')
  await page.getByLabel('Message').fill('Can we make Saturday shorter?')
  await page.getByRole('button', { name: 'Send' }).click()

  // Kept where it was written, marked, and the box is free for the next one.
  const notSent = page.getByTestId('message-not-sent')
  await expect(notSent).toHaveText('Not sent. Tap to try again.')
  await expect(page.locator('.msg.user', { hasText: 'Can we make Saturday shorter?' })).toBeVisible()
  await expect(page.getByLabel('Message')).toHaveValue('')
  // No browser words in a toast.
  await expect(page.getByText('Failed to fetch')).toHaveCount(0)

  await notSent.click()
  await expect.poll(() => sent).toEqual(['Can we make Saturday shorter?', 'Can we make Saturday shorter?'])
  await expect(notSent).toHaveCount(0)
})

test('a message sent before the earlier ones have loaded stays in the thread', async ({ page }) => {
  await onboard(page)
  await coachShowsUp(page)
  await page.route(`${API_URL}/chat`, (route) => (
    route.request().method() === 'POST' ? route.abort('internetdisconnected') : route.continue()))
  let arrive = () => {}
  const slow = new Promise<void>((done) => { arrive = done })
  await page.route(/\/chat\/messages/, async (route) => { await slow; await route.continue() })
  await page.goto('/coach')
  await page.getByLabel('Message').fill('Can we make Saturday shorter?')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByTestId('message-not-sent')).toBeVisible()
  const loaded = page.waitForResponse(/\/chat\/messages/)
  arrive()
  await (await loaded).finished()
  await expect(page.locator('.msg.assistant').first()).toBeVisible()
  await expect(page.getByTestId('message-not-sent')).toHaveText('Not sent. Tap to try again.')
})

test('what they were typing is still in the box after a reload', async ({ page }) => {
  await onboard(page)
  await coachShowsUp(page)
  await page.goto('/coach')
  await page.getByLabel('Message').fill('Half a thought about my knee')
  await page.reload()
  await expect(page.getByLabel('Message')).toHaveValue('Half a thought about my knee')
})

/** The thread ends with a reply that changed the plan: its card is stored with it (so it
 *  is back after a reload, Undo included). */
async function changeInThread(page: Page, fr: boolean) {
  const plan = (await (await page.request.get(`${API_URL}/plans`)).json()).at(-1)
  const at = appNow().toISOString()
  await page.route(/\/chat\/messages/, (route) => route.fulfill({ json: [
    { id: 'u1', conversation_id: 'main', role: 'user', content: fr ? 'Samedi plus court' : 'Shorter Saturday', created_at: at, tokens_in: null, tokens_out: null },
    { id: 'a1', conversation_id: 'main', role: 'assistant', content: fr ? 'C’est fait.' : 'Done.', created_at: at, tokens_in: null, tokens_out: null,
      card: { plan_id: plan.id, loop: 'short', scope: 'session', rationale: '', applicable: true, rejected_reason: null,
        new_issues: [], expected_version: plan.version, applied: true,
        ops: [{ op: 'set_exercises', card: { day: 'Sat 12 Dec', rows: [{ kind: 'remove', name: 'Face Pull' }] } }] } },
  ] }))
  // Undo hands back the plan as it was (the real one: nothing was changed).
  await page.route(/\/plans\/[^/]+\/undo/, (route) => route.fulfill({ json: plan }))
}

for (const fr of [false, true]) {
  test(`after Undo the suggestions stay about the change${fr ? ' (French)' : ''}`, async ({ page }) => {
    await onboard(page)
    if (fr) {
      await page.request.put(`${API_URL}/me/settings`, { data: { locale: 'fr' } })
      await page.evaluate(() => localStorage.setItem('alpeak.locale', 'fr'))
    }
    await coachShowsUp(page)
    await changeInThread(page, fr)
    await page.goto('/coach')
    const card = page.getByTestId('plan-diff-card')
    await card.getByRole('button', { name: fr ? 'Annuler' : 'Undo' }).click()
    await expect(card).toContainText(fr ? 'Annulé' : 'Undone')
    // Another way to do it, in their language; never the generic check-in.
    await expect(page.getByTestId('quick-replies').getByRole('button')).toHaveText([fr ? 'Propose autre chose' : 'Try something else'])
  })
}

test('a change to many workouts lists its days week by week', async ({ page }) => {
  await onboard(page)
  await coachShowsUp(page)
  const rows = [{ kind: 'add', name: 'Triceps Pushdown', dose: '2×10-15' }]
  const day = (day: string, date: string) => ({ op: 'set_exercises', card: { day, date, rows } })
  const m = { conversation_id: 'main', created_at: appNow().toISOString(), tokens_in: null, tokens_out: null }
  await page.route(/\/chat\/messages/, (route) => route.fulfill({ json: [
    { ...m, id: 'u1', role: 'user', content: 'A bit more triceps from next week' },
    { ...m, id: 'a1', role: 'assistant', content: 'Done.', card: { plan_id: 'p', loop: 'short', scope: 'block', rationale: '',
      applicable: true, rejected_reason: null, new_issues: [], expected_version: 1, applied: true,
      summary: ['Added: Triceps Pushdown'],
      ops: [day('Monday 4 Jan', '2027-01-04'), day('Wednesday 6 Jan', '2027-01-06'), day('Monday 11 Jan', '2027-01-11')] } },
  ] }))
  await page.goto('/coach')
  await page.getByRole('button', { name: 'See the days' }).click()
  const change = page.getByTestId('op-day')
  await expect(change).toHaveCount(1)
  await expect(change).toContainText('Added')
  await expect(change.locator('.op-days li')).toHaveText(['Mon, Jan 4 · Wed, Jan 6', 'Mon, Jan 11'])
})

test('the coach comes back by itself once the server answers again', async ({ page }) => {
  await onboard(page)
  await coachShowsUp(page)
  await page.goto('/coach')
  const box = page.getByLabel('Message')
  await expect(box).toBeEnabled()

  // The server out of reach: the next call fails, the coach pauses as offline.
  const unreachable = (route: Route) => route.abort()
  await page.route(`${API_URL}/**`, unreachable)
  const backOnScreen = () => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await backOnScreen()
  await expect(page.getByText('Offline. Coach unavailable.')).toBeVisible()
  await expect(box).toBeDisabled()

  // Back in reach: the app left open (a phone app kept in memory) clears it on the next
  // answer, without a restart.
  await page.unroute(`${API_URL}/**`, unreachable)
  await backOnScreen()
  await expect(page.getByText('Offline. Coach unavailable.')).toHaveCount(0)
  await expect(box).toBeEnabled()
})

test('the tab bar comes back when the phone keyboard closes, even with the box still focused', async ({ page }) => {
  await onboard(page)
  await coachShowsUp(page)
  await page.goto('/coach')
  const box = page.getByRole('textbox', { name: 'Message' })
  await expect(box).toBeEnabled()
  const bar = page.locator('.tabbar')
  const full = page.viewportSize()!

  // Focus alone (a hardware keyboard, or the keyboard still on its way) keeps the tab bar.
  await box.focus()
  await expect(bar).toBeVisible()
  // The on-screen keyboard takes the bottom of the screen: the tab bar steps aside.
  await page.setViewportSize({ width: full.width, height: full.height - 320 })
  await expect(bar).toBeHidden()
  // Closed without leaving the box (Android's back gesture): the tab bar is back and the
  // box lets go, so a tap on it opens the keyboard again.
  await page.setViewportSize(full)
  await expect(bar).toBeVisible()
  await expect(box).not.toBeFocused()
})
