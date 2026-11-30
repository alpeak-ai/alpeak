/** Shared steps for the browser tests. Selectors are what the athlete sees (roles, names,
 *  labels), so a restyled screen still passes and a renamed button fails loudly. */
import { test as base, expect, type Locator, type Page } from '@playwright/test'

import { API_URL } from './env'

/** Every test starts as a brand-new athlete: the account is wiped through the app's own
 *  endpoint (the same one Settings → Developer uses), not by touching the database. */
export const test = base.extend<{ fresh: void; csp: { allowBlocked: () => void } }>({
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

/** Tap through onboarding in the Coach tab, down to "Build my plan" (which opens Plan and
 *  the tour of the tabs, skipped unless `tour: 'keep'`).
 *  Taps need no model,
 *  so this works keyless. It answers whatever question is on screen with its first tap answer
 *  (multi-picks keep their suggested days), so new or reordered questions don't break it. */
export async function onboard(
  page: Page,
  { tour = 'skip', beforeBuild }: { tour?: 'skip' | 'keep'; beforeBuild?: () => Promise<void> } = {},
): Promise<void> {
  await page.goto('/coach')
  await skipWelcome(page)
  const build = page.getByRole('button', { name: 'Build my plan' })
  const chips = page.getByTestId('onboarding-chips')
  const flow = page.getByTestId('setup-flow')
  for (let step = 0; step < 15; step++) {
    await expect(build.or(chips).or(flow).first()).toBeVisible()
    if (await flow.isVisible()) {
      await fillSetupFlow(page)
      await expect(flow).toHaveCount(0)
      continue
    }
    if (await build.isVisible()) {
      await beforeBuild?.()
      await build.click()
      // Build lands on Plan, with the plan's weeks.
      await expect(page).toHaveURL(/\/plan$/)
      await expect(page.getByRole('heading', { name: 'Plan', level: 1 })).toBeVisible()
      // A new plan opens the tour of the tabs; most tests skip it.
      const tourCard = page.getByRole('dialog', { name: 'Your plan' })
      await expect(tourCard).toBeVisible()
      if (tour === 'skip') {
        await tourCard.getByRole('button', { name: 'Skip' }).click()
        await expect(tourCard).toHaveCount(0)
      }
      return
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
    // The next question (or the recap) replaces this one.
    await expect(page.getByTestId('onboarding-chips').and(page.getByLabel(question ?? '', { exact: true })))
      .toHaveCount(0)
  }
  throw new Error('onboarding never reached the recap card')
}

/** Walk the setup flow to its end: on each screen, every question with nothing picked
 *  gets its first answer ("Any days work" for the days, "All good" for the body), then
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
      await expect(flow).toHaveCount(0)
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
  await expect(skip.or(nav).first()).toBeVisible()
  if (await skip.isVisible()) {
    await skip.click()
    await expect(nav).toBeVisible()
  }
}

/** The bottom navigation tab. */
export function tab(page: Page, name: 'Today' | 'Plan' | 'Coach' | 'Profile' | 'Settings') {
  return page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name, exact: true })
}
