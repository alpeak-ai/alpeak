/** How far they've come (switch progress_moment): opens by itself after a workout about once
 *  a month, says it in one screen for any goal, and what comes next goes in the plan, with
 *  Undo. The numbers themselves: services/api/tests/scenarios/test_journey_how_far.py. */
import type { APIRequestContext, Page } from '@playwright/test'

import { API_URL } from './env'
import { expect, onboard, tab, test } from './fixtures'
import type { Plan } from '../src/types'

const shots = process.env.MOMENT_SHOTS
const shoot = async (page: Page, name: string) => {
  if (!shots) return
  await page.waitForTimeout(2600) // the way up and the bars draw themselves
  await page.screenshot({ path: `${shots}/${name}.png` })
}

const everyone = async (request: APIRequestContext, mode: 'on' | 'off' | null) =>
  expect((await request.put(`${API_URL}/debug/features/progress_moment`, { data: { mode } })).ok()).toBeTruthy()

test.afterEach(async ({ request }) => everyone(request, null))

/** A member eight weeks in, as the API sends them (a fresh plan has no such past). Opening
 *  the screen really adds a set to the first workout ahead, so Undo has something to undo
 *  (`saved` false: it only says so, and comes back at every visit). */
async function weeksIn(page: Page, { saved = true, exercises = () => ['Goblet Squat', 'Lat Pulldown', 'Leg Press'] } = {}) {
  const read = async () => ((await (await page.request.get(`${API_URL}/plans`)).json()) as Plan[]).at(-1)!
  const planned = (plan: Plan) => plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).filter((s) => s.status === 'planned')
  const today = planned(await read())[0].date
  const daysAgo = (n: number) => new Date(Date.parse(`${today}T12:00:00Z`) - n * 86400e3).toISOString().slice(0, 10)
  const opened: number[] = []
  const asked = { due: true }
  await page.route('**/progress', (route) => route.fulfill({ json: {
    as_of: today, workouts: 21, weeks: [{ start: daysAgo(7), workouts: 3 }], weeks_in_a_row: 8, records: [],
    lifts: [{ exercise: 'Goblet Squat', weighted: true, sessions: 9, last_done: today, points: [],
      first: { date: daysAgo(50), weight_kg: 16, reps: 10 }, best: { date: today, weight_kg: 24, reps: 10 }, latest: { date: today, weight_kg: 24, reps: 10 } }],
    moment_due: asked.due,
    moment: { since: daysAgo(53), hours: 16, areas: [
      { area: 'legs', percent: 30 }, { area: 'back', percent: 24 }, { area: 'shoulders', percent: 18 }, { area: 'chest', percent: 12 }] },
  } }))
  await page.route('**/progress/moment', async (route) => {
    opened.push(1)
    asked.due = !saved
    const plan = await read()
    const s = planned(plan)[0]
    const p = s.prescriptions.find((x) => x.rep_high)!
    if (saved) {
      const r = await page.request.post(`${API_URL}/plans/${plan.id}/adapt/apply`, { data: {
        ops: [{ op: 'adjust_sets', session_id: s.id, prescription_id: p.id, sets_delta: 1 }],
        scope: 'block', rationale: 'progress', expected_version: plan.version } })
      expect(r.ok(), await r.text()).toBeTruthy()
    }
    await route.fulfill({ json: { plan: await read(), changes: [{ more: true, since: s.date, areas: ['legs', 'back'], exercises: exercises() }] } })
  })
  const sets = async () => planned(await read())[0].prescriptions.map((p) => p.sets)
  return { opened, sets }
}

test('it opens by itself, once, and what comes next can be undone', async ({ page, request }) => {
  await everyone(request, 'on')
  await onboard(page)
  const { opened, sets } = await weeksIn(page)
  const before = await sets()
  await page.goto('/')
  const screen = page.getByTestId('progress-moment')
  await expect(screen.getByRole('heading', { name: "You've come a long way!" })).toBeVisible()
  await expect(screen.locator('.live-stats')).toHaveText(/21workouts done16\sh?of training8weeks in a row/)
  await expect(screen.getByRole('listitem')).toHaveText(['Legs+30%', 'Back+24%', 'Shoulders+18%', 'Chest+12%'])
  // Progress in everyday words: what each exercise's weight did stays one tap away.
  await expect(screen).not.toContainText(/kg/)
  const next = screen.getByTestId('moment-next')
  await expect(next).toContainText('Going well: legs and back')
  await expect(next).toContainText(/Added to your plan: 1 more set of each, starting \w+dayGoblet Squat, Lat Pulldown, and Leg Press/)
  expect(await sets()).not.toEqual(before)
  // The whole of it on a phone, without scrolling, and no label over another.
  await expect(next.getByRole('button', { name: 'Undo' })).toBeInViewport({ ratio: 1 })
  const labels = await screen.locator('.peak-label').evaluateAll((all) => all.map((e) => e.getBoundingClientRect().toJSON()))
  expect(labels).toHaveLength(3)
  for (const [i, a] of labels.entries()) {
    expect(a.left).toBeGreaterThanOrEqual(0)
    for (const b of labels.slice(i + 1)) {
      expect(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top, 'labels apart').toBeTruthy()
    }
  }
  await shoot(page, 'en')
  await next.getByRole('button', { name: 'Undo' }).click()
  await expect(next).toHaveText('Your plan is back as it was.')
  expect(await sets()).toEqual(before)
  await shoot(page, 'en-undone')

  await screen.getByRole('button', { name: 'Progress by exercise' }).click()
  await expect(page.getByTestId('progress')).toContainText('Goblet Squat')
  await page.getByRole('dialog').getByRole('button', { name: 'Back' }).click()
  await screen.getByRole('button', { name: 'Done' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // Not again by itself; from "Your progress" whenever they like, and then it changes nothing.
  await page.reload()
  await expect(page.getByTestId('progress-card')).toBeVisible()
  await expect(screen).toHaveCount(0)
  await page.getByTestId('progress-card').click()
  await expect(screen).toBeVisible()
  await expect(next).toHaveCount(0)
  expect(opened).toHaveLength(1)
  await shoot(page, 'en-reopened')
  await screen.getByRole('button', { name: 'Done' }).click()
  await tab(page, 'Plan').click()
  await page.getByRole('button', { name: 'Plan actions' }).click()
  await expect(page.getByRole('button', { name: 'Review my progress' })).toHaveCount(0)
})

test('it fits in every language, on a small phone too', async ({ page, request }) => {
  await everyone(request, 'on')
  await onboard(page)
  // The server names exercises in the member's language.
  const names = {
    fr: ['Goblet squat', 'Tirage vertical', 'Presse à cuisses'], de: ['Goblet Squat', 'Latzug', 'Beinpresse'], it: ['Goblet squat', 'Lat machine', 'Leg press'],
  }
  let lang: keyof typeof names = 'fr'
  await weeksIn(page, { saved: false, exercises: () => names[lang] })
  for (lang of ['fr', 'de', 'it'] as const) {
    await page.evaluate((l) => { for (const k of ['alpeak.locale', 'alpeak.locale.picked']) localStorage.setItem(k, l) }, lang)
    for (const width of [360, 390]) {
      await page.setViewportSize({ width, height: 844 })
      await page.goto('/')
      const screen = page.getByTestId('progress-moment')
      // On the smallest the last line may need a scroll; what changed and Undo never do.
      await expect(screen.getByTestId('moment-next').getByRole('button')).toBeInViewport({ ratio: 1 })
      await expect(screen.locator('.moment-change .ok-text')).toBeInViewport({ ratio: 1 })
      await expect(page.locator('html')).toHaveAttribute('lang', lang)
      const wide = await screen.evaluate((el) => [...el.querySelectorAll<HTMLElement>('*')]
        .filter((e) => !e.childElementCount && e.innerText?.trim() && (e.getBoundingClientRect().right > innerWidth || (e.clientWidth && e.scrollWidth > e.clientWidth + 2))).map((e) => e.innerText))
      expect(wide, `${lang} at ${width}`).toEqual([])
      if (width === 390) await shoot(page, lang)
    }
  }
})
