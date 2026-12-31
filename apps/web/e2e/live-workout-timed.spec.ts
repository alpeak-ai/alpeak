/** Timed work in the live workout (cardio, holds): it counts down after a short get-ready
 *  and its rest starts by itself. A goal with cardio in it has timed work. */
import type { Page } from '@playwright/test'
import { API_URL } from './env'
import { expect, onboard, onWorkoutDay, tab, test, skipLighter, startWorkout } from './fixtures'

type Rx = { id: string; display_name: string; sets: number; work_seconds?: number | null; switch_sides?: boolean; steady_cardio?: boolean }
type Day = { id: string; date: string; prescriptions: Rx[] }
type PlanShape = { id: string; blocks: { weeks: { sessions: Day[] }[] }[] }

/** The exercises stepped through in the live workout: easy steady cardio after the first
 *  lift is offered once the workout is done instead. */
const inWorkout = (d: Day) => {
  const first = d.prescriptions.findIndex((p) => !p.steady_cardio)
  return d.prescriptions.filter((p, k) => !(k > first && p.steady_cardio))
}

/** Onboarded with cardio, on the plan's first day with timed work, in the live workout on
 *  that timed exercise (not started). `sides`: one done on each side in turn, for someone of
 *  60 or over (stretches end their workouts). */
async function openTimed(page: Page, sides = false) {
  await onboard(page, sides
    ? { about: async (flow) => { await flow.getByRole('radio', { name: /60/ }).first().click() } }
    // The third goal (fitness, fat loss) puts cardio in the workouts.
    : { goal: async (flow) => { await flow.getByRole('radio').nth(2).click() } })
  const fits = (p: Rx) => !!p.work_seconds && !!p.switch_sides === sides
  // The plan's first workout with a hold, on its day.
  const plans = await (await page.request.get(`${API_URL}/plans`)).json() as PlanShape[]
  const day = plans[0].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
    .sort((a, b) => a.date.localeCompare(b.date))
    .find((x) => inWorkout(x).some(fits))
  expect(day, 'a plan with cardio has timed work').toBeTruthy()
  await onWorkoutDay(page, plans[0], day!.date)
  // Timed work done in more than one set, so its rest and next set show (else any).
  const list = inWorkout(day!)
  const timedAt = list.map((p, k) => (fits(p) ? k : -1)).filter((k) => k >= 0)
  const i = timedAt.find((k) => list[k].sets > 1) ?? timedAt[0]
  const several = list[i].sets > 1
  const secs = list[i].work_seconds!

  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(i).click()
  await skipLighter(page)
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(list[i].display_name)
  return { live, several, secs }
}

test('a timed set counts down after a get-ready, and its rest starts by itself', async ({ page }) => {
  const { live, several, secs } = await openTimed(page)
  // Not started by itself when jumped to: one tap starts it, after a get-ready.
  await expect(live.getByTestId('live-work')).toHaveCount(0)
  await live.getByRole('button', { name: 'Start', exact: true }).click()
  const timer = live.getByTestId('live-work')
  await expect(timer).toContainText('Get ready')
  await page.clock.fastForward(3500)
  await expect(timer).not.toContainText('Get ready')
  await expect(timer).toContainText(/\d+:\d\d/)
  // Time's up: the set is done and its rest (or the next exercise) is on screen, no tap.
  await page.clock.fastForward(secs * 1000)
  await expect(timer).toHaveCount(0)
  if (!several) return
  const rest = page.getByTestId('live-rest')
  await expect(rest).toBeVisible()
  await expect(rest.getByTestId('live-next')).toContainText('Set 2 of')
  // The rest runs out: the next set starts counting by itself.
  const left = (await rest.getByRole('timer').textContent())!.match(/(\d+):(\d\d)/)!
  await page.clock.fastForward((Number(left[1]) * 60 + Number(left[2])) * 1000 + 500)
  await expect(rest).toHaveCount(0)
  await expect(live.getByText(/^Set 2 of/)).toBeVisible()
  await expect(timer).toContainText(/\d+:\d\d/)
  // Stopped early, it counts the seconds really done.
  await page.clock.fastForward(5000)
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(timer).toHaveCount(0)
})

test('a timed set on a one-sided exercise counts down each side, with time to switch', async ({ page }) => {
  await page.addInitScript(listenToTones)
  const { live, secs } = await openTimed(page, true)
  await expect(live.getByText('seconds each side')).toBeVisible()
  await live.getByRole('button', { name: 'Start', exact: true }).click()
  const timer = live.getByTestId('live-work')
  const side = live.getByTestId('live-side')
  await expect(side).toHaveText('Either side first')
  await page.clock.runFor(3500)
  await expect(timer).not.toContainText('Get ready')
  await expect(side).toHaveText('First side')
  // The first side's time is up: not the end of the set, but time to switch, then as long again.
  await page.clock.fastForward((secs - 3) * 1000)
  await page.clock.runFor(3500)
  await expect(side).toHaveText('Other side')
  await expect(timer).toContainText('Get ready')
  await expect.poll(async () => (await tones(page)).slice(-2)).toEqual([880, 1320])
  await page.clock.runFor(5000)
  await expect(timer).not.toContainText('Get ready')
  expect(seconds(await timer.textContent())).toBeGreaterThan(secs - 5)
  // Paused on the other side, it goes on there.
  await page.getByTestId('live-pause').click()
  await page.clock.fastForward(60_000)
  await page.getByTestId('live-paused').getByRole('button', { name: 'Resume' }).click()
  await expect(side).toHaveText('Other side')
  await page.clock.fastForward(secs * 1000)
  await expect(timer).toHaveCount(0)
})

test('a side stopped early goes on to the other, and the set counts what each side did', async ({ page }) => {
  const { live, secs } = await openTimed(page, true)
  await live.getByRole('button', { name: 'Start', exact: true }).click()
  await page.clock.fastForward(3000 + 10_000)
  await live.getByRole('button', { name: 'Skip to the other side' }).click()
  await expect(live.getByTestId('live-side')).toHaveText('Other side')
  // Ready before the five seconds are up.
  await live.getByRole('button', { name: 'Start now' }).click()
  await page.clock.fastForward(20_000)
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(live.getByTestId('live-work')).toHaveCount(0)
  const logged = await page.evaluate(() => JSON.parse(localStorage.getItem('alpeak.liveWorkout')!) as { sets: Record<string, { reps: string; done: boolean }[]> })
  const [done] = Object.values(logged.sets).flat().filter((r) => r.done)
  expect(Number(done.reps)).toBeGreaterThanOrEqual(15)
  expect(Number(done.reps)).toBeLessThan(Math.min(secs, 19))
})

/** Every tone the app starts, by pitch (the real Web Audio graph still plays it). */
const listenToTones = () => {
  const heard: number[] = []
  ;(window as unknown as { heard: number[] }).heard = heard
  const start = OscillatorNode.prototype.start
  OscillatorNode.prototype.start = function (this: OscillatorNode, ...args: Parameters<typeof start>) {
    heard.push(Math.round(this.frequency.value))
    return start.apply(this, args)
  }
}
/** The tones heard, without the quieter octave each one carries (880 Hz tick, 1320 Hz high). */
const tones = async (page: Page) => (await page.evaluate(() => (window as unknown as { heard: number[] }).heard))
  .filter((f) => f !== 1760 && f !== 2640)

test('a Russian twist for time with a weight: added while it counts down, carried on, and saved', async ({ page }) => {
  const { live } = await openTimed(page)
  await live.getByTestId('live-exercise-name').click()
  const sheet = page.getByRole('dialog', { name: 'Which exercise did you do?' })
  await sheet.getByTestId('done-instead-search').fill('russian twist')
  await sheet.getByRole('button', { name: 'Russian Twist', exact: true }).click()
  await expect(live.getByRole('heading', { level: 1 })).toHaveText('Russian Twist')
  await live.getByRole('button', { name: 'Start', exact: true }).click()
  await expect(live.getByTestId('live-work')).toBeVisible()
  await live.getByRole('button', { name: 'Add weight' }).click()
  await live.getByRole('textbox', { name: 'kg', exact: true }).fill('10')
  await page.clock.fastForward(8000)
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  await page.getByRole('button', { name: 'Finish' }).click()
  await page.getByTestId('live-summary').getByRole('button', { name: 'Save workout' }).click()
  await expect.poll(async () => {
    const plans = await (await page.request.get(`${API_URL}/plans`)).json() as { blocks: { weeks: { sessions: { prescriptions: { exercise_id: string; actuals: object[] }[] }[] }[] }[] }[]
    return plans[0].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions.flatMap((s) => s.prescriptions)))
      .find((p) => p.exercise_id === 'russian_twist' && p.actuals.length)?.actuals
  }).toEqual([expect.objectContaining({ weight_kg: 10, reps: null, duration_seconds: expect.any(Number) })])
})

test('timed sets sound: 3-2-1 then go after the get-ready, 3-2-1 then a different stop at the end', async ({ page }) => {
  await page.addInitScript(listenToTones)
  const { live, secs } = await openTimed(page)
  await live.getByRole('button', { name: 'Start', exact: true }).click()
  // Second by second (a jump would skip the ticks, as a phone in a pocket would).
  await page.clock.runFor(3500)
  await expect.poll(() => tones(page)).toEqual([880, 880, 880, 1320])
  await page.clock.fastForward(Math.max(0, secs * 1000 - 4500))
  await page.clock.runFor(4500)
  await expect(live.getByTestId('live-work')).toHaveCount(0)
  // The end: three ticks, then two falling notes (high, then low), never the single "go".
  await expect.poll(async () => (await tones(page)).slice(4)).toEqual([880, 880, 880, 1320, 880])
})

test('workout sounds can be turned off, on this device, from the workout or Settings', async ({ page }) => {
  await page.addInitScript(listenToTones)
  const { live } = await openTimed(page)
  await live.getByRole('button', { name: 'Whole workout' }).click()
  const row = page.getByTestId('workout-sounds')
  await expect(row).toHaveAttribute('aria-checked', 'true')
  await row.click()
  await expect(row).toHaveAttribute('aria-checked', 'false')
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('live-overview')).toHaveCount(0)
  const before = (await tones(page)).length
  await live.getByRole('button', { name: 'Start', exact: true }).click()
  await page.clock.runFor(3500)
  await expect(live.getByTestId('live-work')).not.toContainText('Get ready')
  expect((await tones(page)).length).toBe(before)

  // Kept on this device; turned back on in Settings, one tick lets them hear how loud it is.
  await live.getByRole('button', { name: 'Close' }).first().click()
  await tab(page, 'Settings').click()
  const setting = page.getByTestId('workout-sounds')
  await expect(setting).toHaveAttribute('aria-checked', 'false')
  await setting.click()
  await expect(setting).toHaveAttribute('aria-checked', 'true')
  await expect.poll(async () => (await tones(page)).slice(before)).toEqual([880])
})

test('easy steady cardio after the lifting is offered when the workout is done, not as a set', async ({ page }) => {
  await onboard(page, { goal: async (flow) => { await flow.getByRole('radio').nth(2).click() } })
  const plans = await (await page.request.get(`${API_URL}/plans`)).json() as PlanShape[]
  const day = plans[0].blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions))
    .sort((a, b) => a.date.localeCompare(b.date))
    .find((x) => x.prescriptions.length > inWorkout(x).length)
  expect(day, 'a plan with cardio has easy minutes after a workout').toBeTruthy()
  const easy = day!.prescriptions.find((p) => !inWorkout(day!).includes(p))!
  await onWorkoutDay(page, plans[0], day!.date)
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  // Not one of the workout's exercises…
  const names = await live.getByRole('group', { name: 'Exercises' }).getByRole('button').count()
  expect(names).toBe(inWorkout(day!).length)
  await skipLighter(page)
  await live.getByRole('button', { name: 'Finish' }).click()
  // …but offered once it's done, and saved only when they say they did it.
  const after = page.getByTestId('live-after')
  await expect(after).toContainText(easy.display_name)
  await expect(after).toContainText('min')
  const done = after.getByRole('button', { name: 'Done' })
  await expect(done).toHaveAttribute('aria-pressed', 'false')
  await done.click()
  await expect(done).toHaveAttribute('aria-pressed', 'true')
})

/** "m:ss" as seconds. */
const seconds = (text: string | null) => { const [, m, s] = text!.match(/(\d+):(\d\d)/)!; return Number(m) * 60 + Number(s) }

test('a paused workout stands still, also closed and opened again, and goes on where it was', async ({ page }) => {
  const { live, several, secs } = await openTimed(page)
  const paused = page.getByTestId('live-paused')
  const total = async () => seconds(await page.locator('.live-clock').textContent())

  // In the middle of a timed set: five minutes later it has as long left as it had.
  await live.getByRole('button', { name: 'Start', exact: true }).click()
  await page.clock.fastForward(8000)
  await page.getByTestId('live-pause').click()
  const left = seconds(await paused.getByRole('timer').textContent())
  const clock = await total()
  expect(left).toBeLessThan(secs)
  await page.clock.fastForward(5 * 60_000)
  expect(seconds(await paused.getByRole('timer').textContent())).toBe(left)
  // Closed and opened again, it is still paused.
  await page.reload()
  await page.getByTestId('live-banner').click()
  await expect(paused).toBeVisible()
  expect(seconds(await paused.getByRole('timer').textContent())).toBe(left)
  expect(await total()).toBe(clock)
  await paused.getByRole('button', { name: 'Resume' }).click()
  const timer = live.getByTestId('live-work')
  expect(left - seconds(await timer.textContent())).toBeLessThanOrEqual(3)
  expect(await total() - clock).toBeLessThanOrEqual(3)

  // The set ends when its time is really up; a pause in the rest holds the next set back.
  await page.clock.fastForward(left * 1000)
  await expect(timer).toHaveCount(0)
  if (!several) return
  await page.getByTestId('live-rest').getByTestId('live-pause').click()
  await page.clock.fastForward(5 * 60_000)
  await expect(paused).toContainText('Set 2 of')
  await paused.getByRole('button', { name: 'Resume' }).click()
  await expect(page.getByTestId('live-rest')).toBeVisible()

  // Finished from a pause: the time paused isn't in the workout's.
  await page.getByTestId('live-pause').click()
  await page.clock.fastForward(5 * 60_000)
  const end = await total()
  await paused.getByRole('button', { name: 'Finish' }).click()
  const summary = page.getByTestId('live-summary')
  expect(seconds(await summary.locator('.live-stats b').first().textContent()) - end).toBeLessThanOrEqual(1)
})
