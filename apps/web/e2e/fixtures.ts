/** Shared steps for the browser tests. Selectors are what the athlete sees (roles, names,
 *  labels), so a restyled screen still passes and a renamed button fails loudly. */
import { test as base, expect, type Locator, type Page } from '@playwright/test'

import { API_URL, DAY_SHIFT_MS, TODAY } from './env'

/** Every test starts as a brand-new athlete: the account is wiped through the app's own
 *  endpoint (the same one Settings → Developer uses), not by touching the database. */
export const test = base.extend<{ sameDay: void; fresh: void; csp: { allowBlocked: () => void } }>({
  /** The web build is served with the production security headers (vite.config.ts reads
   *  nginx/security-headers.conf), so anything the Content-Security-Policy blocks fails the
   *  test that hit it instead of breaking the app in production. */
  csp: [
    async ({ page }, use) => {
      const blocked: string[] = []
      page.on('console', (msg) => {
        if (msg.type() === 'error' && /Content Security Policy/i.test(msg.text())) blocked.push(msg.text())
      })
      let allowed = false
      // A test that injects a script on purpose expects it to be blocked.
      await use({ allowBlocked: () => { allowed = true } })
      if (!allowed) expect(blocked, 'blocked by the Content-Security-Policy').toEqual([])
    },
    { auto: true },
  ],
  /** The browser's today is the API's (env.ts TODAY): same time of day, moved by whole days.
   *  A test that needs another moment sets it itself (page.clock.setFixedTime). */
  sameDay: [
    async ({ page }, use) => {
      if (DAY_SHIFT_MS) await page.clock.setSystemTime(new Date(Date.now() + DAY_SHIFT_MS))
      await use()
    },
    { auto: true },
  ],
  fresh: [
    async ({ request }, use) => {
      const res = await request.post(`${API_URL}/debug/wipe`)
      expect(res.ok(), `wipe failed: ${res.status()}`).toBeTruthy()
      await use()
    },
    { auto: true },
  ],
})

export { expect }
export type { Page } from '@playwright/test'

/** Tap through onboarding in the Coach tab: the last answer builds the plan, which lands
 *  on Today (the first workout, with no tour). Taps need no model, so this works keyless.
 *  It answers whatever question is on screen with its first tap answer (multi-picks keep
 *  their suggested days), so new or reordered questions don't break it. */
export async function onboard(page: Page, on: Parameters<typeof fillSetupFlow>[1] = {}): Promise<void> {
  await page.goto('/coach')
  await skipWelcome(page)
  const chips = page.getByTestId('onboarding-chips')
  const flow = page.getByTestId('setup-flow')
  const today = page.getByText(/^(Your first workout: |Next · )/)
  for (let step = 0; step < 15; step++) {
    await expect(today.or(chips).or(flow).first()).toBeVisible()
    if (await today.isVisible()) {
      // Lands on Today: the first workout, ready. No tour of the tabs.
      await expect(page).toHaveURL(/\/$/)
      await expect(page.getByRole('dialog')).toHaveCount(0)
      return
    }
    if (await flow.isVisible()) {
      await fillSetupFlow(page, on)
      await expect(flow).toHaveCount(0)
      continue
    }
    const question = await chips.getAttribute('aria-label')
    const toggles = chips.getByRole('group').getByRole('button')
    if (await toggles.count()) {
      // Multi-pick (training days): keep the suggestion, or pick the first if none is,
      // then the confirm button (last).
      if (!(await chips.locator('[aria-pressed="true"]').count())) await toggles.first().click()
      await chips.getByRole('button').last().click()
    } else {
      // A typed answer ("Something else") or one with its own input ("Add them") answers nothing by itself.
      await chips.locator('button:not([data-keyboard]):not([data-opens])').first().click()
    }
    // The next question (or Today, once built) replaces this one.
    await expect(page.getByTestId('onboarding-chips').and(page.getByLabel(question ?? '', { exact: true })))
      .toHaveCount(0)
  }
  throw new Error('onboarding never built the plan')
}

/** The coach shows as up (keyless runs have no model, so the message box is off): the
 *  real status with `available` set. A message sent then gets the API's real answer. */
export async function coachShowsUp(page: Page): Promise<void> {
  await page.route(/\/chat\/status$/, async (route) => {
    try {
      const res = await route.fetch()
      await route.fulfill({ response: res, json: { ...(await res.json()), available: true, reason: 'ok', llm_offline: false } })
    } catch (err) {
      // A reload, or the end of the test, while this call was on its way: the page that asked
      // is gone, so there is nobody to answer. Anything else is a real failure.
      if (!/disposed|Test ended|Target page, context or browser has been closed/.test(String(err))) throw err
    }
  })
}

/** The setup flow's answers, as its Finish sends them (POST /chat, kind "form"). */
export function formSent(page: Page): Promise<{ answers: Record<string, string[]>; dumbbell_max_kg?: number; hold?: boolean }> {
  return page.waitForRequest((r) => r.url().endsWith('/chat') && r.method() === 'POST'
    && r.postDataJSON()?.onboarding?.kind === 'form').then((r) => r.postDataJSON().onboarding)
}

/** Walk the setup flow to its end: on each screen, every question with nothing picked
 *  gets its first answer ("Any days work" for the days, 30 minutes, "All good" for the body), then
 *  Continue (goal and experience move on by a tap, with no Continue), and Finish on the
 *  last screen. `on` runs on a screen before that, by its id
 *  (goal, experience, about, week, equipment, care). */
export async function fillSetupFlow(
  page: Page, on: Record<string, (flow: Locator) => Promise<void>> = {},
): Promise<void> {
  const flow = page.getByTestId('setup-flow')
  for (let i = 0; i < 10; i++) {
    await expect(flow).toBeVisible()
    const screen = (await flow.getAttribute('data-screen')) ?? ''
    await on[screen]?.(flow)
    // A one-question screen moves on by itself once answered.
    if ((await flow.getAttribute('data-screen')) !== screen) continue
    const groups = flow.locator('[role="radiogroup"], [role="group"]')
    for (let g = 0; g < (await groups.count()); g++) {
      const group = groups.nth(g)
      const label = (await group.getAttribute('aria-label')) ?? ''
      const chosen = group.locator('[aria-checked="true"], [aria-pressed="true"]')
      if (await chosen.count()) {
        // No Continue where a tap moves on: tapping the answer already chosen does.
        if (screen === 'experience' || (screen === 'goal' && !(await flow.getByLabel('What you want from training').count()))) {
          await chosen.first().click()
          await expect(flow).not.toHaveAttribute('data-screen', screen)
          break
        }
        continue
      }
      if (/Outside of workouts|^Where$/.test(label)) continue // optional
      if (/Which days/.test(label)) {
        if (!(await flow.getByRole('button', { name: 'Any days work' }).getAttribute('aria-pressed') === 'true')) {
          await flow.getByRole('button', { name: 'Any days work' }).click()
        }
        continue
      }
      if (screen === 'care') await group.getByRole('radio', { name: /All good/ }).click()
      // Not the shortest: tests need workouts with a few exercises to change.
      else if (await group.getByRole('radio', { name: '30 min', exact: true }).count()) await group.getByRole('radio', { name: '30 min', exact: true }).click()
      else await group.getByRole(screen === 'equipment' ? 'button' : 'radio').first().click()
      if (screen === 'goal' || screen === 'experience') {
        await expect(flow).not.toHaveAttribute('data-screen', screen)
        break
      }
    }
    if ((await flow.count()) === 0) return
    if ((await flow.getAttribute('data-screen')) !== screen) continue
    const finish = flow.getByRole('button', { name: 'Finish' })
    if (await finish.isVisible()) {
      await finish.click()
      await expect(flow).toBeHidden()
      return
    }
    await flow.getByRole('button', { name: 'Continue' }).click()
    await expect(flow).not.toHaveAttribute('data-screen', screen)
  }
  throw new Error('the setup flow never finished')
}

/** A new athlete first sees the welcome: "Connect …" + "Skip for now", or one "Get
 *  started" when nothing can be connected (as here). Pass it if it is showing; the app then
 *  opens on the Coach's setup flow. */
export async function skipWelcome(page: Page): Promise<void> {
  const skip = page.getByRole('button', { name: /^(Skip for now|Get started)$/ })
  const nav = page.getByRole('navigation', { name: 'Main' })
  // Setup takes the whole screen (no tabs) until the plan is built.
  const setup = page.getByTestId('setup-flow')
  // Coach stays mounted (hidden) on other tabs: only what shows counts.
  await expect(skip.or(nav).or(setup).filter({ visible: true }).first()).toBeVisible()
  if (await skip.isVisible()) {
    await skip.click()
    await expect(nav.or(setup).filter({ visible: true }).first()).toBeVisible()
  }
}

/** The bottom navigation tab. */
export function tab(page: Page, name: 'Today' | 'Plan' | 'Coach' | 'Profile' | 'Settings') {
  return page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name, exact: true })
}

/** Switch to a language still being translated: only admins get those, on the Admin
 *  page (Settings → Admin → Languages being translated). Ends back on Settings. */
export async function pickLanguage(page: Page, language: 'Français' | 'English') {
  const fr = language === 'English'
  await page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name: fr ? 'Réglages' : 'Settings', exact: true }).click()
  await page.getByRole('button', { name: fr ? /^Langue/ : /^Language/ }).click()
  await page.getByRole('dialog').getByRole('button', { name: new RegExp(language) }).click()
}

/** Past the lighter sets of the lift on screen, if it has any (they are never logged). */
export async function skipLighter(page: Page): Promise<void> {
  const lighter = page.getByTestId('live-lighter')
  if (await lighter.isVisible()) await lighter.getByRole('button', { name: /^Skip warm-up sets?$/ }).click()
}

/** Today on `date`, one of the plan's workout days. The days before it are skipped, not
 *  missed: after a week of missed ones Today says welcome back instead. */
export async function onWorkoutDay(
  page: Page, plan: { id: string; blocks: { weeks: { sessions: { id: string; date: string }[] }[] }[] }, date: string,
): Promise<void> {
  for (const s of plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).filter((x) => x.date < date)) {
    const r = await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${s.id}/status`, { data: { status: 'skipped' } })
    expect(r.ok()).toBeTruthy()
  }
  await page.clock.install({ time: new Date(`${date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
}

/** "Start workout", past the warm-up and the first lift's lighter sets: the first working set. */
export async function startWorkout(page: Page): Promise<void> {
  await page.getByRole('button', { name: 'Start workout' }).click()
  const warm = page.getByTestId('live-warm-up')
  await expect(warm.or(page.getByTestId('live-workout')).or(page.getByTestId('live-lighter'))).toBeVisible()
  if (await warm.isVisible()) await warm.getByRole('button', { name: 'Skip warm-up' }).click()
  await skipLighter(page)
}

/** The set on screen, done; asked how many reps, all that were asked for. */
export async function setDone(page: Page): Promise<void> {
  const live = page.getByTestId('live-workout')
  await expect(live).toBeVisible()
  const asks = await live.locator('#live-reps.range').count()
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  // The numbers go two past the top of the range, then "Other".
  if (asks) await live.getByTestId('live-how-many').getByRole('button').nth(-4).click()
}

/** The plan's first workout is today (TODAY), for a test that starts or shows today's
 *  workout: a plan built on a Sunday starts on Monday, so on a Sunday it is moved here. */
export async function workoutToday(page: Page): Promise<void> {
  type Weeks = { weeks: { sessions: { id: string; date: string }[] }[] }
  const plan = (await (await page.request.get(`${API_URL}/plans`)).json()).at(-1)
  const sessions = plan.blocks.flatMap((b: Weeks) => b.weeks.flatMap((w) => w.sessions))
    .sort((a: { date: string }, b: { date: string }) => a.date.localeCompare(b.date))
  if (sessions[0].date === TODAY) return
  const res = await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${sessions[0].id}/move`,
    { data: { new_date: TODAY } })
  expect(res.ok(), `moving the first workout to today: ${res.status()}`).toBeTruthy()
  await page.reload()
}
