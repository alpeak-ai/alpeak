/** Today: the week at a glance, tappable days, the next workout and the check-in. */
import type { Page } from '@playwright/test'
import { expect, onboard, tab, test } from './fixtures'
import { API_URL, appNow } from './env'

type PlanDates = { blocks: { weeks: { sessions: { date: string }[] }[] }[] }
/** Every workout day of the plan, in order. */
const sessionDates = (plan: PlanDates): string[] =>
  plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions.map((s) => s.date))).sort()

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Today').click()
})

test('the week strip has seven tappable days that open a day sheet', async ({ page, request }) => {
  const days = page.getByRole('button', { name: /^(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day, / })
  await expect(days).toHaveCount(7)
  // Fix the clock on the day after the plan's last workout: a day with nothing on it, in a
  // week with nothing left, so the strip stays on today's week and today's own day opens
  // its day sheet (a day with one workout opens the workout instead).
  const plans = await (await request.get(`${API_URL}/plans`)).json()
  const dates = sessionDates(plans[0])
  const day = new Date(new Date(`${dates[dates.length - 1]}T12:00:00+01:00`).getTime() + 24 * 3600 * 1000)
  await page.clock.setFixedTime(day)
  await page.reload()
  const today = day.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'Europe/Paris' })
  await page.getByRole('button', { name: new RegExp(`^${today}:`) }).click()
  const sheet = page.getByRole('dialog')
  await expect(sheet.getByRole('heading', { name: /^Today · / })).toBeVisible()
  await sheet.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('a day ahead offers Away or busy, which opens the Plan sheet on Away from that day', async ({ page, request }) => {
  const plans = await (await request.get(`${API_URL}/plans`)).json()
  const dates = sessionDates(plans[0])
  const day = new Date(new Date(`${dates[dates.length - 1]}T12:00:00+01:00`).getTime() + 24 * 3600 * 1000)
  await page.clock.setFixedTime(day)
  await page.reload()
  const today = day.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'Europe/Paris' })
  await page.getByRole('button', { name: new RegExp(`^${today}:`) }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Away or busy' }).click()

  const sheet = page.getByRole('dialog')
  await expect(sheet.getByRole('heading', { name: 'Away or busy' })).toBeVisible()
  await expect(sheet.getByRole('tab', { name: 'Away' })).toHaveAttribute('aria-selected', 'true')
  await expect(sheet.getByLabel('From')).toHaveValue(day.toLocaleDateString('en-CA', { timeZone: 'Europe/Paris' }))
})

test('the next workout opens its details with every exercise', async ({ page }) => {
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await page.getByRole('button', { name: /details$/ }).first().click()
  const sheet = page.getByRole('dialog')
  await expect(sheet).toBeVisible()
  // Each exercise carries a dose, spelled out: "3 sets · 6–12 reps".
  await expect(sheet.getByText(/\d+ sets? · \d+(–\d+)? reps?/).first()).toBeVisible()
})

test('a check-in is stars where more is better, saved on the stored scales', async ({ page, request }) => {
  // First outside tester (2026-11-29): 5 on Soreness and Stress read as a good day and was
  // stored as their worst. Every line is now "more stars = better".
  await page.getByRole('button', { name: 'Check in' }).click()
  const save = page.getByRole('button', { name: 'Save', exact: true })
  await expect(save).toBeDisabled()
  for (const label of ['Sleep', 'Energy', 'Muscles', 'Stress']) {
    await page.getByRole('radiogroup', { name: label }).getByRole('radio', { name: label === 'Stress' ? '4 stars' : '5 stars' }).click()
  }
  await save.click()
  // Checked in: the line leaves Today.
  await expect(page.getByText('Check-in saved')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Check in' })).toHaveCount(0)
  // Stored on the scales the coach reads: no soreness, low stress.
  const [r] = await (await request.get(`${API_URL}/readiness/history?limit=1`)).json()
  expect([r.soreness, r.stress, r.energy]).toEqual([1, 2, 5])
  // Stored, not just drawn: it survives a reload.
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Today', level: 1 })).toBeVisible()
  await expect(page.getByText('How do you feel today?')).toHaveCount(0)
})

test('sore somewhere: the check-in swaps what is hard on it, and Undo puts it back', async ({ page }) => {
  const doToday = page.getByRole('button', { name: 'Do it today' })
  if (await doToday.isVisible()) {
    await doToday.click()
    await expect(page.getByText(/^Your first workout: today/)).toBeVisible()
  }
  await page.getByRole('button', { name: 'Check in' }).click()
  await page.getByRole('button', { name: 'Show where' }).click()
  const save = page.getByRole('button', { name: 'Save', exact: true })
  await expect(save).toBeDisabled()
  await page.getByRole('button', { name: 'Knees' }).click()
  await save.click()
  const note = page.getByTestId('eased-note')
  await expect(note).toContainText(/Easy on your knees today: .+ instead of .+/)
  await note.getByRole('button', { name: 'Do the usual workout instead' }).click()
  await expect(page.getByText('Keeping your usual workout')).toBeVisible()
  await expect(note).toHaveCount(0)
})

test('a rough check-in makes today\'s workout lighter, and Undo puts it back', async ({ page }) => {
  // Train today: the first workout comes to today when it isn't already.
  const doToday = page.getByRole('button', { name: 'Do it today' })
  if (await doToday.isVisible()) {
    await doToday.click()
    await expect(page.getByText(/^Your first workout: today/)).toBeVisible()
  }
  const meta = page.locator('.upnext .muted').first()
  const before = await meta.textContent()
  await page.getByRole('button', { name: 'Check in' }).click()
  for (const label of ['Sleep', 'Energy']) {
    await page.getByRole('radiogroup', { name: label }).getByRole('radio', { name: '1 star' }).click()
  }
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  const note = page.getByTestId('eased-note')
  await expect(note).toContainText("Rough day, so today's workout is a little lighter")
  await expect(meta).not.toHaveText(before ?? '')
  await note.getByRole('button', { name: 'Do the usual workout instead' }).click()
  await expect(page.getByText('Keeping your usual workout')).toBeVisible()
  await expect(note).toHaveCount(0)
  await expect(meta).toHaveText(before ?? '')
})

test('Today asks nothing: no "Needs you" questions after setup', async ({ page }) => {
  await expect(page.getByText(/^(Your first workout: |Next · )/)).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Needs you' })).toHaveCount(0)
  await expect(page.getByTestId('attention')).toHaveCount(0)
})

test('a week with nothing left shows the next week instead of an empty one', async ({ page, request }) => {
  // Seen on the day before a plan starts: this week is over and the first workout is next
  // week. Put the browser a week before the plan's first workout (same weekday), so its
  // own week has nothing in it, like a plan built on a Sunday that starts Monday.
  const plans = await (await request.get(`${API_URL}/plans`)).json()
  const dates = sessionDates(plans[0])
  const first = new Date(`${dates[0]}T12:00:00+01:00`)
  await page.clock.setFixedTime(new Date(first.getTime() - 7 * 24 * 3600 * 1000))
  await page.reload()

  const week = page.getByRole('region', { name: 'Next week' })
  await expect(week.getByRole('heading', { name: 'Next week' })).toBeVisible()
  await expect(week.getByText(/^\d+ workouts?$/)).toBeVisible()
  await expect(page.getByText('No workouts planned')).toHaveCount(0)
  // The first workout's day is in the strip, and it still leads the screen.
  const firstDay = new Date(`${dates[0]}T12:00:00Z`).toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'UTC' })
  await expect(week.getByRole('button', { name: new RegExp(`^${firstDay}: .*planned`) })).toBeVisible()
  await expect(page.getByText(/^Your first workout: /)).toBeVisible()
})

test('the first workout says "tomorrow" the day before, not the weekday', async ({ page, request }) => {
  const plans = await (await request.get(`${API_URL}/plans`)).json()
  const dates = sessionDates(plans[0])
  const first = new Date(`${dates[0]}T12:00:00+01:00`)
  await page.clock.setFixedTime(new Date(first.getTime() - 24 * 3600 * 1000))
  await page.reload()
  await expect(page.getByText(/^Your first workout: tomorrow$/)).toBeVisible()
})


test('"Make the coach yours" leads the first day, then waits under the week', async ({ page }) => {
  const yours = page.getByTestId('make-it-yours')
  const week = page.getByRole('region', { name: /^(This|Next) week$/ })
  const above = async () => (await yours.boundingBox())!.y < (await week.boundingBox())!.y
  await expect(yours).toBeVisible()
  expect(await above()).toBe(true)
  // The next day, nothing done yet: the week comes first.
  const plans = (await (await page.request.get(`${API_URL}/plans`)).json()) as PlanDates[]
  const next = new Date(`${sessionDates(plans[0])[0]}T09:00:00+01:00`)
  next.setDate(next.getDate() + 1)
  await page.clock.install({ time: next })
  await page.clock.resume()
  await page.reload()
  await expect(yours).toBeVisible()
  expect(await above()).toBe(false)
})

/** The phone shell as the app sees it (Capacitor's bridge). `answer` is what a native call
 *  gives back (undefined: an empty answer); the calls made are kept in `window.nativeCalls`. */
async function phoneShell(page: Page, answer: (method: string) => unknown) {
  await page.exposeFunction('nativeAnswer', answer)
  await page.addInitScript(() => {
    localStorage.setItem('alpeak.nativeShell', 'shell-a')
    const w = window as unknown as Record<string, unknown>
    const calls: string[] = []
    w.nativeCalls = calls
    const promise = (name: string) => ({ name, rtype: 'promise' })
    w.CapacitorCustomPlatform = { name: 'android' }
    w.Capacitor = {
      PluginHeaders: [
        { name: 'App', methods: [{ name: 'addListener', rtype: 'callback' }, promise('getInfo')] },
        { name: 'AppUpdate', methods: ['getAppUpdateInfo', 'openAppStore'].map(promise) },
        { name: 'CapacitorUpdater', methods: ['notifyAppReady', 'current', 'cancelDelay', 'list', 'download', 'next', 'set'].map(promise) },
      ],
      nativeCallback: (_plugin: string, _method: string, o: { eventName: string }) => o.eventName,
      nativePromise: async (_plugin: string, method: string, o?: { id?: string }) => {
        calls.push(o?.id ? `${method} ${o.id}` : method)
        if (method === 'getInfo') return { version: '1.0.0' }
        if (method === 'current') return { bundle: { id: 'downloaded' } }
        return await (w.nativeAnswer as (m: string) => Promise<unknown>)(method) ?? {}
      },
    }
  })
}
const nativeCalls = (page: Page) => page.evaluate(() => (window as unknown as { nativeCalls: string[] }).nativeCalls)

test('a new version already on the phone offers a restart, which switches to it', async ({ page }) => {
  let starts = false
  await phoneShell(page, (method) => {
    if (method === 'list') return { bundles: [] }
    if (method === 'download') return { id: 'new-bundle', version: '999.0.0' }
    if (method === 'set' && !starts) throw new Error('no such bundle')
    return undefined
  })
  await page.route('**/app-updates/latest.json', (r) => r.fulfill({
    json: { version: '999.0.0', zip: '999.0.0.zip', sha256: 'f'.repeat(64), shell: 'shell-a', oldestApp: null, stores: {} },
  }))
  await page.reload()
  const update = page.getByTestId('update-ready')
  await expect(update).toContainText('A new version of Alpeak is ready')
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/ready-today.png` })

  // Not while a workout is going, also tucked away.
  await page.getByRole('button', { name: 'Start workout' }).click()
  await expect(page.locator('.live-screen')).toBeVisible()
  await expect(update).toHaveCount(0)
  await page.evaluate(() => localStorage.removeItem('alpeak.liveWorkout'))
  await page.reload()

  // Put away on Today for the day; Settings keeps it.
  await update.getByRole('button', { name: 'Dismiss' }).click()
  await expect(update).toHaveCount(0)
  await tab(page, 'Settings').click()
  await expect(update).toBeVisible()
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/ready-settings.png` })

  // It doesn't start: says what to do, and can be tried again.
  await update.getByRole('button', { name: 'Restart' }).click()
  await expect(page.getByText("Alpeak couldn't restart. Close it and open it again.")).toBeVisible()
  starts = true
  await update.getByRole('button', { name: 'Restart' }).click()
  await expect.poll(async () => (await nativeCalls(page)).filter((c) => c === 'set new-bundle').length).toBe(2)
})

test('a page left open through a release offers a restart, which loads the new one', async ({ page }) => {
  await page.route('**/version.json', (r) => r.fulfill({ json: { version: '999.0.0' } }))
  await page.reload()
  await tab(page, 'Settings').click()
  const update = page.getByTestId('update-ready')
  await expect(update).toContainText('A new version of Alpeak is ready')
  await page.unroute('**/version.json')
  const loaded = page.waitForEvent('load')
  await update.getByRole('button', { name: 'Restart' }).click()
  await loaded
  await expect(page.locator('.version')).toBeVisible()
  await expect(update).toHaveCount(0)
})

test('an app the store has a newer version of says so, with its release notes', async ({ page }) => {
  // A release for newer native parts; `store` is what Google Play answers.
  const store = { updateAvailability: 1, availableVersionCode: '1' }
  await phoneShell(page, (method) => (method === 'getAppUpdateInfo' ? store : undefined))
  await page.route('**/app-updates/latest.json', (r) => r.fulfill({
    json: {
      version: '999.0.0', zip: '999.0.0.zip', sha256: 'f'.repeat(64), shell: 'shell-b', oldestApp: null,
      stores: { android: 'https://play.example/alpeak' },
    },
  }))
  await page.route('**/me/store-notes?platform=android&build=2008000', (r) => r.fulfill({
    json: {
      notes: r.request().headers()['accept-language'] === 'fr'
        ? '• Le temps de repos sur l’écran verrouillé\n• Des figures pour chaque exercice'
        : '• Rest timer on the lock screen\n• A figure for every exercise',
    },
  }))

  // Google Play doesn't have it yet: nothing to say.
  const asked = page.waitForResponse('**/app-updates/latest.json')
  await page.reload()
  await asked
  await expect(page.getByRole('button', { name: 'Start workout' })).toBeVisible()
  const update = page.getByTestId('store-update')
  await expect(update).toHaveCount(0)

  Object.assign(store, { updateAvailability: 2, availableVersionCode: '2008000' })
  await page.reload()
  await expect(update).toContainText('A new version of Alpeak is on Google Play')
  await expect(update).toContainText(/What’s new:\s*• Rest timer on the lock screen/)
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/update-en.png` })
  if (process.env.SHOTS) {
    await page.evaluate(() => { localStorage.setItem('alpeak.locale', 'fr'); localStorage.setItem('alpeak.locale.picked', 'fr') })
    await page.reload()
    await expect(update).toContainText('Nouveautés')
    await page.screenshot({ path: `${process.env.SHOTS}/update-fr.png` })
    await page.evaluate(() => { localStorage.setItem('alpeak.locale', 'en'); localStorage.setItem('alpeak.locale.picked', 'en') })
    await page.reload()
  }
  await update.getByRole('button', { name: 'Update' }).click()
  await expect.poll(() => nativeCalls(page)).toContain('openAppStore')

  // Put away for the day, back the next.
  await update.getByRole('button', { name: 'Dismiss' }).click()
  await expect(update).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('button', { name: 'Start workout' })).toBeVisible()
  await expect(update).toHaveCount(0)
  await page.clock.setFixedTime(new Date(appNow().getTime() + 86_400_000))
  await page.reload()
  await expect(update).toBeVisible()
})
