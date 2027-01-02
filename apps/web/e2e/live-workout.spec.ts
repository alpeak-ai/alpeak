/** The workout, live in the gym, one set at a time: "Start workout" on today's card shows
 *  the set to do now with its weight and reps filled in and one Done. After Done the whole
 *  screen is the rest, with what comes next; an exercise's last set asks once how it felt,
 *  and the summary saves it all as the workout's log. */
import { API_URL } from './env'
import type { Locator } from '@playwright/test'
import { expect, onboard, tab, test, type Page, skipLighter, startWorkout, setDone } from './fixtures'

type Rx = { display_name: string; rep_low?: number | null; rep_high?: number | null; sets?: number; guess_kg?: number | null; start_kg?: number | null; work_seconds?: number | null; load_per?: string | null; superset_group?: string | null }
type PlanShape = { blocks: { weeks: { sessions: { date: string; prescriptions: Rx[] }[] }[] }[] }
const sessionsOf = (plan: PlanShape) =>
  plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions)).sort((a, b) => a.date.localeCompare(b.date))

/** Put the browser on the plan's first workout day, with time running from there. */
async function onFirstWorkoutDay(page: Page) {
  const plans = await (await page.request.get(`${API_URL}/plans`)).json()
  const first = sessionsOf(plans[0])[0]
  await page.clock.install({ time: new Date(`${first.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  return first
}

let first: { date: string; prescriptions: Rx[] }
test.beforeEach(async ({ page }) => {
  await onboard(page)
  first = await onFirstWorkoutDay(page)
})

/** On the rest screen: answer the weight question if it's asked, then go to the next set. */
async function nextSet(page: Page) {
  const rest = page.getByTestId('live-rest')
  if (!(await rest.isVisible())) return
  const fit = rest.getByTestId('live-fit')
  if (await fit.isVisible()) await fit.getByRole('button', { name: 'Right', exact: true }).click()
  await rest.getByRole('button', { name: 'Start next set' }).click()
}

const repsBox = (live: Locator) => live.getByRole('textbox', { name: /^(reps|seconds)( each side)?$/ })

test('a workout runs one set at a time: Done, rest with what is next, how it felt, then saved', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await expect(live).toBeVisible()
  const name = (await live.getByRole('heading', { level: 1 }).textContent())!
  await expect(live.getByText(/^Set 1 of \d+/)).toBeVisible()
  const total = Number((await live.getByText(/^Set 1 of \d+/).textContent())!.match(/of (\d+)/)![1])
  expect(total).toBeGreaterThan(1)

  // The sets still to do show under the one on screen, so what comes is in view.
  await expect(live.getByTestId('live-done-sets')).toContainText('Set 2:')
  // Leaving tucks the workout away (a chevron down), never an X next to Finish.
  await expect(live.getByRole('button', { name: 'Close' }).locator('path')).toHaveAttribute('d', 'M6 9l6 6 6-6')

  // The reps asked for are in the box, so a set is one tap.
  await expect(repsBox(live)).toHaveAttribute('placeholder', /^\d+–\d+$/)
  const howTo = page.waitForResponse((r) => /\/exercises\/[^/?]+$/.test(new URL(r.url()).pathname))
  await setDone(page)

  // The whole screen is the rest now, and it says what comes next.
  const rest = page.getByTestId('live-rest')
  await expect(rest).toBeVisible()
  await expect(rest.getByTestId('live-next')).toContainText(`${name}Set 2 of ${total} · `)
  // The set just done is said back under the clock, so it's clear it took.
  await expect(rest.getByTestId('live-saved')).toHaveText(/\d+ (kg × \d+|reps)|\d/)
  await expect(rest.getByTestId('live-next')).toContainText('Next set')
  // The coach's one line before the second set: where this exercise should be felt.
  const tip = await (await howTo).json() as { feel: string | null }
  if (tip.feel) await expect(rest.getByTestId('live-coach')).toHaveText(`Feel it in ${tip.feel}.`)
  else await expect(rest.getByTestId('live-coach')).toHaveCount(0)

  // Leaving keeps the workout: it comes back where it was.
  await rest.getByRole('button', { name: 'Close' }).click()
  await expect(rest).toHaveCount(0)
  await page.getByRole('button', { name: 'Back to workout', exact: true }).click()
  await expect(rest).toBeVisible()
  await nextSet(page)
  await expect(live.getByText(`Set 2 of ${total}`)).toBeVisible()
  await expect(live.getByTestId('live-done-sets')).toContainText('Set 1:')

  // The rest of the sets; the last one asks once how the exercise felt.
  for (let n = 2; n < total; n++) {
    await setDone(page)
    await nextSet(page)
  }
  await setDone(page)
  const feel = page.getByTestId('live-feel')
  await expect(feel.getByRole('heading', { name: `How did ${name} feel?` })).toBeVisible()
  await feel.getByRole('radio', { name: 'Too easy' }).click()
  await expect(feel.getByRole('radio', { name: 'Too easy' })).toHaveAttribute('aria-checked', 'true')
  // The next exercise is a different one, and the card says so.
  await expect(rest.getByTestId('live-next')).not.toContainText(name)
  await expect(rest.getByTestId('live-next')).toContainText('Next exercise')

  // Finish: a summary with the time, sets and the coach's line in plain words.
  await rest.getByRole('button', { name: 'Finish' }).click()
  const summary = page.getByTestId('live-summary')
  await expect(summary.getByRole('heading', { name: 'Stopped early' })).toBeVisible()
  await expect(summary.getByText(`Noted: ${name} felt easy.`, { exact: false })).toBeVisible()
  // A first workout has nothing to beat: what was lifted is the starting line, never "0 new bests".
  await expect(summary.getByTestId('live-start')).toContainText(name)
  await expect(summary).not.toContainText(/\b0 new bests\b/)
  await expect(summary).not.toContainText(/RPE|reps in reserve|trait|model/i)
  const logged = page.waitForRequest((r) => r.method() === 'POST' && /\/sessions\/[^/]+\/log$/.test(new URL(r.url()).pathname))
  await summary.getByRole('button', { name: 'Save workout' }).click()
  await expect(summary).toHaveCount(0)
  await expect(page.getByText('Done today')).toBeVisible()
  // It says when it started, on the phone's own clock: the coach learns when they usually train.
  expect((await logged).postDataJSON().started_at).toMatch(/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+0[12]:00$/)

  // Saved as the workout's log: "too easy" is kept as 4 reps left in the tank.
  await page.reload()
  await tab(page, 'Today').click()
  await page.getByRole('button', { name: 'Workout actions' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Edit log' }).click()
  await expect(page.getByTestId('log-review').getByTestId('log-feel').getByRole('radio', { name: 'Too easy' })).toHaveAttribute('aria-checked', 'true')
})

test('the weight and reps change with + and −, and carry to the sets after', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const reps = repsBox(live)
  const before = Number(await reps.inputValue())
  const more = live.getByRole('button', { name: /^More (reps|seconds)$/ })
  await more.click()
  await expect(reps).not.toHaveValue(String(before))
  const changed = await reps.inputValue()
  await setDone(page)
  await nextSet(page)
  await expect(reps).toHaveValue(changed)
})

test('ended before any set: no praise, and it says why there is nothing to save', async ({ page }) => {
  await startWorkout(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  const summary = page.getByTestId('live-summary')
  await expect(summary.getByText("No sets done yet, so there's nothing to save.")).toBeVisible()
  await expect(summary.getByText(/^Good (work|start)/)).toHaveCount(0)
  await expect(summary.getByRole('button', { name: 'Save workout' })).toBeDisabled()
})

test('a weight changed during an exercise stays for its next sets, whatever the weight question says', async ({ page }) => {
  // Thib, 2026-12-08: "when I adjust on the live screen, the next set resets".
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const kg = live.getByRole('textbox', { name: /^kg/ })
  test.skip(!(await kg.isVisible()), 'first exercise has no weight')
  const start = Number(await kg.inputValue())
  for (let i = 0; i < 3; i++) await live.getByRole('button', { name: 'More weight' }).click()
  const changed = await kg.inputValue()
  expect(Number(changed)).toBeGreaterThan(start)
  await setDone(page)
  const fit = page.getByTestId('live-fit')
  if (await fit.isVisible()) await fit.getByRole('button', { name: 'Right', exact: true }).click()
  await expect(page.getByTestId('live-next')).toContainText(`${changed} kg`)
  await page.getByRole('button', { name: 'Start next set' }).click()
  await expect(kg).toHaveValue(changed)
  // Typed in, too.
  await kg.fill('31')
  await setDone(page)
  await page.getByRole('button', { name: 'Start next set' }).click()
  await expect(kg).toHaveValue('31')
})

test('a first-guess weight asks how it was after the first set, and moves the sets after', async ({ page }) => {
  const i = first.prescriptions.findIndex((p) => p.guess_kg != null && p.start_kg == null && !p.work_seconds)
  test.skip(i < 0, 'no first-guess weight in this workout')
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(i).click()
  await skipLighter(page)
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(first.prescriptions[i].display_name)
  const kg = live.getByRole('textbox', { name: /^kg/ })
  const start = Number(await kg.inputValue())
  await setDone(page)
  const fit = page.getByTestId('live-fit')
  await expect(fit.getByRole('heading', { name: 'How was that weight?' })).toBeVisible()
  await fit.getByRole('button', { name: 'Too light' }).click()
  await expect(page.getByTestId('live-next')).not.toContainText(`${start} kg`)
  await page.getByRole('button', { name: 'Start next set' }).click()
  expect(Number(await kg.inputValue())).toBeGreaterThan(start)
  // The first set's weight to try is past: the line keeps to the effort.
  await expect(live.locator('.live-cue')).not.toContainText('kg')
})

test('any set can be called too easy or too hard in its rest: the next sets move, tapped again they come back', async ({ page }) => {
  const i = first.prescriptions.findIndex((p) => (p.guess_kg ?? p.start_kg ?? 0) >= 20 && !p.work_seconds)
  test.skip(i < 0, 'no weight of 20 kg or more in this workout')
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(i).click()
  await skipLighter(page)
  await setDone(page)
  // The first set of a guessed weight has its own question: this one is for the sets after it.
  await nextSet(page)
  const kg = live.getByRole('textbox', { name: /^kg/ })
  const start = Number(await kg.inputValue())
  await setDone(page)
  const rate = page.getByTestId('live-rate')
  const [easy, hard] = [rate.getByRole('button', { name: 'Too easy' }), rate.getByRole('button', { name: 'Too hard' })]
  const line = rate.getByRole('heading')
  const next = page.getByTestId('live-next')
  await easy.click()
  await expect(easy).toHaveAttribute('aria-pressed', 'true')
  await expect(line).toHaveText(/kg more from your next set$/)
  await expect(next).not.toContainText(`${start} kg`)
  await hard.click()
  await expect(easy).toHaveAttribute('aria-pressed', 'false')
  await expect(line).toHaveText(/kg less, 30 s more rest$/)
  await hard.click()
  await expect(next).toContainText(`${start} kg`)
  await hard.click()
  // It never holds the rest, and what they said is saved with the workout.
  await page.getByRole('button', { name: 'Start next set' }).click()
  expect(Number(await kg.inputValue())).toBeLessThan(start)
  await setDone(page)
  await page.getByTestId('live-rest').getByRole('button', { name: 'Finish' }).click()
  const saved = page.waitForRequest((r) => r.method() === 'POST' && /\/log/.test(r.url()))
  const summary = page.getByTestId('live-summary')
  await expect(summary).toContainText(`${first.prescriptions[i].display_name} felt hard`)
  await summary.getByRole('button', { name: 'Save workout' }).click()
  const entry = (await saved).postDataJSON().entries.find((e: { sets: number }) => e.sets === 3)
  expect(entry).toMatchObject({ weight_kg: start, rpe: 10 })
})

test('a set left unrated moves on by itself when the rest is over', async ({ page }) => {
  await startWorkout(page)
  await setDone(page)
  await nextSet(page)
  await setDone(page)
  await expect(page.getByTestId('live-rate')).toBeVisible()
  await page.clock.fastForward(10 * 60_000)
  await expect(page.getByTestId('live-rest')).toHaveCount(0)
})

test('the weight moves in small steps, even on a heavy bar, machine or cable', async ({ page }) => {
  const i = first.prescriptions.findIndex((p) => (p.guess_kg ?? 0) >= 20 && !p.load_per && p.start_kg == null && !p.work_seconds)
  test.skip(i < 0, 'no bar, machine or cable weight of 20 kg or more in this workout')
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(i).click()
  await skipLighter(page)
  const kg = live.getByRole('textbox', { name: /^kg/ })
  const start = Number(await kg.inputValue())
  await live.getByRole('button', { name: 'More weight' }).click()
  await expect(kg).toHaveValue(String(start + 2.5))
  await kg.fill('31')
  await expect(kg).toHaveValue('31')
})

test('a workout can be logged afterwards instead, and a started one discarded', async ({ page }) => {
  await expect(page.getByRole('button', { name: 'Already did it? Log it' })).toBeVisible()
  await startWorkout(page)
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  await page.getByTestId('live-summary').getByRole('button', { name: 'Discard this workout' }).click()
  await expect(page.getByRole('button', { name: 'Start workout' })).toBeVisible()
  await expect(page.getByText('Done today')).toHaveCount(0)
})

test('the rest timer counts down, can be changed, ticks, and moves on by itself', async ({ page }) => {
  // Counts the tones the browser is asked to play (ticks and the end tone).
  await page.evaluate(() => {
    const w = window as unknown as { tones: number }
    w.tones = 0
    const real = AudioContext.prototype.createOscillator
    AudioContext.prototype.createOscillator = function (this: AudioContext) { w.tones++; return real.call(this) }
  })
  const tones = () => page.evaluate(() => (window as unknown as { tones: number }).tones)
  await startWorkout(page)
  await setDone(page)
  const rest = page.getByTestId('live-rest')
  const timer = rest.getByRole('timer')
  await expect(timer).toContainText(/Rest\s*\d+:\d\d/)
  const left = async () => {
    const [, m, s] = (await timer.textContent())!.match(/(\d+):(\d\d)/)!
    return Number(m) * 60 + Number(s)
  }
  const before = await left()
  await rest.getByRole('button', { name: '15 seconds more' }).click()
  expect(await left()).toBeGreaterThan(before + 10)
  await rest.getByRole('button', { name: '15 seconds less' }).click()
  expect(await left()).toBeLessThan(before + 5)
  // Any question about the set answered, time's up: the next set is on screen, no tap.
  const fit = rest.getByTestId('live-fit')
  if (await fit.isVisible()) await fit.getByRole('button', { name: 'Right', exact: true }).click()
  await page.clock.fastForward((await left()) * 1000 + 1500)
  await expect(page.getByTestId('live-workout').getByText(/^Set 2 of/)).toBeVisible()
  await expect(rest).toHaveCount(0)
  // Heard without looking: three ticks and a tone at zero.
  expect(await tones()).toBeGreaterThanOrEqual(1)
})

test('a rest asking how an exercise felt waits for the answer, then moves on by itself', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const total = Number((await live.getByText(/^Set 1 of \d+/).textContent())!.match(/of (\d+)/)![1])
  for (let n = 1; n < total; n++) {
    await setDone(page)
    await nextSet(page)
  }
  await setDone(page)
  const rest = page.getByTestId('live-rest')
  const feel = rest.getByTestId('live-feel')
  await expect(feel).toBeVisible()
  // Time's up, but the question is still open: the rest says go and waits.
  await page.clock.fastForward(10 * 60_000)
  await expect(rest.getByRole('timer')).toContainText('Go')
  await expect(rest).toHaveClass(/\bgo\b/)
  await feel.getByRole('radio', { name: 'About right' }).click()
  await expect(feel.getByRole('radio', { name: 'About right' })).toHaveAttribute('aria-checked', 'true')
  await page.clock.fastForward(2000)
  await expect(rest).toHaveCount(0)
  await expect(live.getByText(/^Set 1 of/)).toBeVisible()
})

test('the app closed and opened again in a rest asks the same question, and still waits for it', async ({ page }) => {
  await startWorkout(page)
  const total = Number((await page.getByTestId('live-workout').getByText(/^Set 1 of \d+/).textContent())!.match(/of (\d+)/)![1])
  for (let n = 1; n < total; n++) {
    await setDone(page)
    await nextSet(page)
  }
  await setDone(page)
  const rest = page.getByTestId('live-rest')
  const feel = rest.getByTestId('live-feel')
  await expect(feel).toBeVisible()
  await page.reload()
  await page.getByRole('button', { name: /^(Resume|Back to) workout$/ }).click()
  await expect(feel).toBeVisible()
  await page.clock.fastForward(10 * 60_000)
  await expect(rest.getByRole('timer')).toContainText('Go')
  await feel.getByRole('radio', { name: 'Too hard' }).click()
  await page.clock.fastForward(2000)
  await expect(rest).toHaveCount(0)
})

test('during a rest, what comes next opens its how-to, and the rest carries on after', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const name = (await live.getByRole('heading', { level: 1 }).textContent())!
  await setDone(page)
  const rest = page.getByTestId('live-rest')
  // A first workout says the card can be tapped; once tapped, it doesn't again.
  await expect(rest.getByTestId('live-next-hint')).toHaveText('Tap to see how')
  await rest.getByTestId('live-next').click()
  const sheet = page.getByRole('dialog', { name })
  await expect(sheet.getByTestId('how-to').locator('ol li').first()).toBeVisible()
  // Reading it holds the rest even once time is up; closing it moves on.
  await page.clock.fastForward(10 * 60_000)
  await expect(sheet.getByTestId('how-to')).toBeVisible()
  await sheet.getByRole('button', { name: 'Close' }).click()
  const fit = rest.getByTestId('live-fit')
  if (await fit.isVisible()) await fit.getByRole('button', { name: 'Right', exact: true }).click()
  await page.clock.fastForward(2000)
  await expect(live.getByText(/^Set 2 of/)).toBeVisible()
  await setDone(page)
  await expect(rest.getByTestId('live-next')).toBeVisible()
  await expect(rest.getByTestId('live-next-hint')).toHaveCount(0)
})

/** Watches the browser's own wake lock: each lock asked for, and how many are held. */
async function watchWakeLock(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { locks: { asked: number; held: number }; lastLock?: WakeLockSentinel }
    w.locks = { asked: 0, held: 0 }
    const real = navigator.wakeLock.request.bind(navigator.wakeLock)
    // A browser that grants it: CI's headless browser refuses a real lock, so a refusal
    // gets a stand-in that is let go the same way.
    const standIn = () => {
      const t = new EventTarget() as EventTarget & { released: boolean; type: 'screen'; release: () => Promise<void> }
      t.released = false
      t.type = 'screen'
      t.release = async () => { if (!t.released) { t.released = true; t.dispatchEvent(new Event('release')) } }
      return t as unknown as WakeLockSentinel
    }
    navigator.wakeLock.request = async (type) => {
      w.locks.asked++
      const lock = await real(type).catch(standIn)
      w.locks.held++
      w.lastLock = lock
      lock.addEventListener('release', () => { w.locks.held-- })
      return lock
    }
  })
  return () => page.evaluate(() => (window as unknown as { locks: { asked: number; held: number } }).locks)
}

test('the screen stays on during a workout and is let go when it is left', async ({ page }) => {
  const locks = await watchWakeLock(page)
  await startWorkout(page)
  await expect(page.getByTestId('live-workout')).toBeVisible()
  await expect.poll(async () => (await locks()).asked).toBe(1)
  await expect.poll(async () => (await locks()).held).toBe(1)
  // The browser lets go when the page is hidden (another app, a call); coming back asks again.
  await page.evaluate(async () => {
    await (window as unknown as { lastLock: WakeLockSentinel }).lastLock.release()
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await expect.poll(async () => (await locks()).asked).toBe(2)
  await expect.poll(async () => (await locks()).held).toBe(1)
  await page.getByTestId('live-workout').getByRole('button', { name: 'Close' }).click()
  await expect.poll(async () => (await locks()).held).toBe(0)
})

test('ending the workout stops its clock, the rest, and lets the screen dim', async ({ page }) => {
  const locks = await watchWakeLock(page)
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await setDone(page)
  await expect(page.getByTestId('live-rest')).toBeVisible()
  await expect.poll(async () => (await locks()).held).toBe(1)
  await page.getByRole('button', { name: 'Finish' }).click()
  const summary = page.getByTestId('live-summary')
  const time = summary.locator('.live-stats b').first()
  await expect(time).toHaveText(/^\d+:\d\d/)
  const ended = await time.textContent()
  // Minutes later on the summary: the time is the workout's, the rest is over, no lock held.
  await page.clock.fastForward(3 * 60_000)
  await expect(time).toHaveText(ended!)
  await expect.poll(async () => (await locks()).held).toBe(0)
  // Back to the workout: the clock carries on from where it stopped, with no rest running.
  await summary.getByRole('button', { name: 'Back' }).click()
  await expect(page.getByTestId('live-rest')).toHaveCount(0)
  const secs = (t: string) => { const [m, x] = t.split(':').map(Number); return m * 60 + x }
  expect(secs((await live.locator('.live-clock').textContent())!) - secs(ended!)).toBeLessThan(10)
  await expect.poll(async () => (await locks()).held).toBe(1)
})

/** The workout's saved log for one exercise, as the API has it. */
async function loggedFor(page: Page, name: string) {
  const plans = await (await page.request.get(`${API_URL}/plans`)).json()
  const s = sessionsOf(plans[0]).find((x) => x.date === first.date) as unknown as { prescriptions: { display_name: string; actuals: Record<string, unknown>[] }[] }
  return s.prescriptions.find((p) => p.display_name === name)?.actuals.at(-1)
}

test('a set can be skipped: the next one is on screen, asking why once, and the log keeps it', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const name = (await live.getByRole('heading', { level: 1 }).textContent())!
  await live.getByRole('button', { name: 'Skip set', exact: true }).click()
  // Nothing was done, so no rest: straight to the next set.
  await expect(page.getByTestId('live-rest')).toHaveCount(0)
  await expect(live.getByText(/^Set 2 of/)).toBeVisible()
  await expect(live.getByTestId('live-done-sets')).toContainText('Set 1 skipped')
  const why = live.getByTestId('live-why')
  await expect(why.getByRole('heading', { name: `Why skip ${name}?` })).toBeVisible()
  await why.getByRole('button', { name: 'Too hard' }).click()
  await expect(why).toHaveCount(0)
  // The rest of the exercise, done; finish and save.
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  const summary = page.getByTestId('live-summary')
  await summary.getByRole('button', { name: 'Save workout' }).click()
  await expect(summary).toHaveCount(0)
  const logged = await loggedFor(page, name)
  expect(logged).toMatchObject({ sets: 1, skipped_sets: 1, skip_reason: 'too_hard', rpe: 10 })
})

test('a whole exercise can be skipped; "not for me" swaps it in the workouts ahead', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const name = (await live.getByRole('heading', { level: 1 }).textContent())!
  await live.getByRole('button', { name: 'Skip exercise' }).click()
  await expect(live.getByRole('heading', { level: 1 })).not.toHaveText(name)
  await live.getByTestId('live-why').getByRole('button', { name: 'Not for me' }).click()
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  await page.getByTestId('live-summary').getByRole('button', { name: 'Save workout' }).click()
  await expect(page.getByText(`${name} won't come back.`, { exact: false })).toBeVisible()
  expect(await loggedFor(page, name)).toMatchObject({ sets: 0, skip_reason: 'not_for_me' })
  // It's gone from the workouts still to do.
  const plans = await (await page.request.get(`${API_URL}/plans`)).json()
  const ahead = sessionsOf(plans[0]).filter((x) => x.date > first.date)
  expect(ahead.flatMap((x) => x.prescriptions).some((p) => p.display_name === name)).toBe(false)
})

test('skipped because it hurts: after the save, the coach is ready to hear about it', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const name = (await live.getByRole('heading', { level: 1 }).textContent())!
  await live.getByRole('button', { name: 'Skip exercise' }).click()
  await live.getByTestId('live-why').getByRole('button', { name: 'It hurts' }).click()
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  await page.getByTestId('live-summary').getByRole('button', { name: 'Save workout' }).click()
  await expect(page).toHaveURL(/\/coach/)
  await expect(page.getByRole('textbox')).toHaveValue(`${name} hurts when I do it.`)
})

test('the whole workout opens from the title: what is done, where you are, what is left', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const name = (await live.getByRole('heading', { level: 1 }).textContent())!
  await live.getByRole('button', { name: 'Skip exercise' }).click()
  const second = (await live.getByRole('heading', { level: 1 }).textContent())!
  await setDone(page)
  const rest = page.getByTestId('live-rest')
  await rest.getByRole('button', { name: 'Whole workout' }).click()
  const list = page.getByTestId('live-overview')
  await expect(list.getByRole('listitem').filter({ hasText: name })).toContainText('Skipped')
  await expect(list.getByRole('listitem').filter({ hasText: second })).toContainText(/1 of \d+ sets done/)
  await expect(list.locator('[aria-current="step"]')).toContainText('Now')
  // Open over a rest that runs out, it holds it; picking another exercise goes there.
  await page.clock.fastForward(10 * 60_000)
  await expect(list).toBeVisible()
  const last = list.getByRole('listitem').last()
  const lastName = (await last.locator('b').textContent())!
  await last.getByRole('button').click()
  await expect(list).toHaveCount(0)
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(lastName)
})

test('exercises done back to back say so, and the switch to the other one is plain', async ({ page }) => {
  // Thib, 2026-12-08: the other exercise's weight was taken for this one's next set.
  const i = first.prescriptions.findIndex((p, k) => p.superset_group && first.prescriptions[k + 1]?.superset_group === p.superset_group)
  test.skip(i < 0, 'no exercises done back to back in this workout')
  const [a, b] = [first.prescriptions[i].display_name, first.prescriptions[i + 1].display_name]
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(i).click()
  await skipLighter(page)
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(a)
  await expect(live.getByText(`back to back with ${b}`)).toBeVisible()
  await setDone(page)
  const rest = page.getByTestId('live-rest')
  const fit = rest.getByTestId('live-fit')
  if (await rest.isVisible()) {
    if (await fit.isVisible()) await fit.getByRole('button', { name: 'Right', exact: true }).click()
    await expect(rest.getByTestId('live-next')).toContainText('Next exercise')
    await expect(rest.getByTestId('live-next')).toContainText(b)
    await rest.getByRole('button', { name: 'Start next set' }).click()
  }
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(b)
  await expect(live.getByText(`back to back with ${a}`)).toBeVisible()
})

test('the warm-up runs one move at a time before the lifts, and lighter sets come before the first working set', async ({ page }) => {
  await page.getByRole('button', { name: 'Start workout' }).click()
  const warm = page.getByTestId('live-warm-up')
  await expect(warm).toBeVisible()
  const plans = await (await page.request.get(`${API_URL}/plans`)).json()
  const today = sessionsOf(plans[0])[0] as unknown as {
    id: string
    warm_up: { steps: { name: string }[] }
    lighter_sets: Record<string, { kg: number; reps: number }[]>
    prescriptions: { id: string }[]
  }
  const steps = today.warm_up.steps
  // Each step: its name, a timer, and the next step's name.
  for (let k = 0; k < steps.length; k++) {
    await expect(warm.getByRole('heading', { level: 1 })).toHaveText(steps[k].name)
    await expect(warm.getByRole('timer')).toContainText(/\d+:\d\d/)
    const last = k === steps.length - 1
    await warm.getByRole('button', { name: last ? 'Start workout' : 'Next', exact: true }).click()
  }
  await expect(warm).toHaveCount(0)

  // Lighter sets, when the first lift has them: weight and reps to do, one Done each.
  const sets = today.lighter_sets[today.prescriptions[0].id] ?? []
  if (sets.length) {
    const lighter = page.getByTestId('live-lighter')
    await expect(lighter.getByText(sets.length === 1 ? 'Warm-up set' : `Warm-up set 1 of ${sets.length}`, { exact: true })).toBeVisible()
    await expect(lighter.getByTestId('live-lighter-load')).toHaveText(`${sets[0].kg} kg × ${sets[0].reps}`)
    await lighter.getByRole('button', { name: 'Done', exact: true }).click()
    await expect(page.getByTestId('live-rest')).toBeVisible()
    await page.getByRole('button', { name: 'Start next set' }).click()
    await skipLighter(page)
  }
  const live = page.getByTestId('live-workout')
  await expect(live.getByText(/^Set 1 of \d+/)).toBeVisible()
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  await page.getByTestId('live-summary').getByRole('button', { name: 'Save workout' }).click()
  await expect(page.getByText('Done today')).toBeVisible()

  // Saved: the warm-up as done, the lighter sets nowhere in the log.
  const after = await (await page.request.get(`${API_URL}/plans`)).json()
  const saved = sessionsOf(after[0]).find((x) => (x as unknown as { id: string }).id === today.id) as unknown as {
    warm_up_done: boolean | null
    prescriptions: { actuals: { sets: number }[] }[]
  }
  expect(saved.warm_up_done).toBe(true)
  expect(saved.prescriptions[0].actuals[0].sets).toBe(1)
})

test('the workout list starts with the warm-up, which opens its moves', async ({ page }) => {
  await page.getByRole('button', { name: / details$/ }).first().click()
  const row = page.getByTestId('warm-up-row')
  await expect(row).toBeVisible()
  await expect(row).toContainText(/Warm-up\s*\d+ min/)
  await row.getByRole('button').click()
  await expect(page.getByTestId('warm-up-steps').getByRole('button').first()).toBeVisible()
})

test('the coach opens over the workout, and back is the same set', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  // First workouts: the chat button pulses (nothing laid over the workout); it stops once used.
  await expect(live.getByTestId('live-chat')).toHaveClass(/nudge/)
  await setDone(page)
  const rest = page.getByTestId('live-rest')
  const fit = rest.getByTestId('live-fit')
  if (await fit.isVisible()) await fit.getByRole('button', { name: 'Right', exact: true }).click()
  await rest.getByRole('button', { name: 'Talk to your coach' }).click()
  const box = page.getByRole('textbox', { name: 'Message' })
  await expect(box).toBeVisible()
  await expect(box).toHaveAttribute('placeholder', /workout going|Coach offline/)
  // Talking holds a rest that runs out; back, it moves on.
  await page.clock.fastForward(10 * 60_000)
  await page.getByRole('button', { name: 'Back to workout' }).click()
  await expect(box).toBeHidden()
  await page.clock.fastForward(1000)
  await expect(live.getByText(/^Set 2 of/)).toBeVisible()
  await expect(live.getByTestId('live-chat')).not.toHaveClass(/nudge/)
})

test('a change to today\'s workout mid-way reaches the live screen', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await setDone(page)
  // The last exercise is swapped for this workout (as the coach would), then the app reloads.
  const plans = await (await page.request.get(`${API_URL}/plans`)).json()
  const today = sessionsOf(plans[0]).find((x) => x.date === first.date) as unknown as { id: string; prescriptions: { id: string; display_name: string }[] }
  const last = today.prescriptions.at(-1)!
  const base = `${API_URL}/plans/${plans[0].id}/sessions/${today.id}/prescriptions/${last.id}/swap`
  const [option] = (await (await page.request.get(base)).json()).options as { exercise_id: string; display_name: string }[]
  test.skip(!option, 'nothing to swap the last exercise for')
  expect((await page.request.post(base, { data: { exercise_id: option.exercise_id, reason: 'this_workout' } })).ok()).toBe(true)
  await page.reload()
  await tab(page, 'Today').click()
  await page.getByRole('button', { name: 'Back to workout', exact: true }).click()
  // Where it was, with the new exercise in the workout.
  await expect(page.getByTestId('live-rest').or(live).first()).toBeVisible()
  const rest = page.getByTestId('live-rest')
  if (await rest.isVisible()) await rest.getByRole('button', { name: 'Start next set' }).click()
  await expect(live.getByText(/^Set 2 of/)).toBeVisible()
  await live.getByRole('group', { name: 'Exercises' }).getByRole('button').last().click()
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(option.display_name)
})

test('a workout done without the live screen is asked how it felt, from Today', async ({ page }) => {
  // Done as prescribed (or recorded by a watch): nothing said about how it felt yet.
  await page.getByRole('button', { name: 'Workout actions' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Done as prescribed' }).click()
  await page.getByRole('button', { name: 'How did it feel?' }).click()
  const review = page.getByTestId('log-review')
  const name = (await review.getByRole('heading', { level: 1 }).textContent())!
  await review.getByTestId('log-feel').getByRole('radio', { name: 'Too hard' }).click()
  await review.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(review).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'How did it feel?' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Edit log' })).toBeVisible()
  expect(await loggedFor(page, name)).toMatchObject({ rpe: 10 })
})

/** The workout's first exercise with a weight and at least `sets` sets, opened on screen. */
async function weightedLift(page: Page, sets: number) {
  const i = first.prescriptions.findIndex((p) => !p.work_seconds && (p.guess_kg ?? p.start_kg) != null && (p.sets ?? 0) >= sets && !p.superset_group)
  test.skip(i < 0, `no weighted exercise with ${sets} sets in this workout`)
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(i).click()
  await skipLighter(page)
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(first.prescriptions[i].display_name)
  return { live, rx: first.prescriptions[i] }
}

test('a weight that looks mistyped asks before it is logged; the athlete decides', async ({ page }) => {
  const { live } = await weightedLift(page, 3)
  const kg = live.getByRole('textbox', { name: /^kg/ })
  await setDone(page)
  await nextSet(page)
  const done = Number(await kg.inputValue())
  // Ten times the set before: a slipped digit, asked about instead of logged.
  await kg.fill(String(done * 10))
  await setDone(page)
  const ask = page.getByTestId('live-odd')
  await expect(ask).toContainText(`${done * 10} kg instead of ${done} kg, is that right?`)
  await expect(page.getByTestId('live-rest')).toHaveCount(0)
  // "Change it": back to the box, nothing logged.
  await ask.getByRole('button', { name: 'Change the weight' }).click()
  await expect(ask).toHaveCount(0)
  await expect(kg).toBeFocused()
  await kg.fill(String(done))
  await setDone(page)
  await expect(page.getByTestId('live-rest')).toBeVisible()
  await nextSet(page)
  // "Yes, that's right": they really went that heavy, so it is logged as typed.
  await kg.fill(String(done * 10))
  await setDone(page)
  await page.getByTestId('live-odd').getByRole('button', { name: `Yes, log ${done * 10} kg` }).click()
  await expect(page.getByTestId('live-odd')).toHaveCount(0)
  await expect(live.getByTestId('live-done-sets').or(page.getByTestId('live-rest')).or(page.getByTestId('live-summary')).first()).toBeVisible()
})

test('a set that falls short of the reps gets a longer rest, and says so', async ({ page }) => {
  const { live, rx } = await weightedLift(page, 3)
  test.skip(!rx.rep_low || rx.rep_low < 3, 'no rep target to fall short of')
  // As planned: the usual rest, no line about it.
  await setDone(page)
  const rest = page.getByTestId('live-rest')
  await expect(rest).toBeVisible()
  await expect(rest).not.toContainText('more rest after a hard set')
  await nextSet(page)
  // Two reps short of the plan's lowest: more rest.
  await repsBox(live).fill(String(rx.rep_low! - 2))
  await setDone(page)
  await expect(rest.getByTestId('live-coach')).toHaveText(`The plan was at least ${rx.rep_low} reps, so 60 s more rest.`)
  // One hard set isn't the new target: the next set keeps the plan's reps.
  await expect(rest.getByTestId('live-next')).not.toContainText(`× ${rx.rep_low! - 2}`)
})

test('the reps really done are put right in the rest: the rest and the next set follow, and the log', async ({ page }) => {
  const { live, rx } = await weightedLift(page, 3)
  test.skip(!rx.rep_low || rx.rep_low < 3, 'no rep target to fall short of')
  await setDone(page)
  const rest = page.getByTestId('live-rest')
  const reps = rest.getByRole('textbox', { name: 'Reps done' })
  const [fewer, more] = [rest.getByRole('button', { name: 'Fewer reps' }), rest.getByRole('button', { name: 'More reps' })]
  const coach = rest.getByTestId('live-coach')
  const did = Number(await reps.inputValue())
  // One more than was logged: the next set asks for as many.
  await more.click() // once the screen has slid in
  const box = await more.boundingBox()
  await expect(rest.getByTestId('live-saved')).toContainText(`× ${did + 1}`)
  await expect(rest.getByTestId('live-next')).toContainText(`× ${did + 1}`)
  // Short of the plan's lowest: a longer rest, and the next set stays as it was.
  await reps.fill(String(rx.rep_low! - 2))
  await expect(coach).toHaveText(`The plan was at least ${rx.rep_low} reps, so 60 s more rest.`)
  await expect(rest.getByTestId('live-next')).toContainText(`× ${did + 1}`)
  // The buttons stay under the thumb while the rest of the screen changes.
  expect(await more.boundingBox()).toEqual(box)
  // Back in the plan's range: the usual rest again.
  await reps.fill(String(rx.rep_low!))
  await expect(rest).not.toContainText('The plan was')
  // An emptied box leaves the set as it was.
  await reps.fill('')
  await expect(rest.getByTestId('live-saved')).toContainText(`× ${rx.rep_low}`)
  await fewer.click()
  await expect(reps).toHaveValue(String(rx.rep_low! - 1))
  await page.getByRole('button', { name: 'Start next set' }).click()
  await expect(live).toBeVisible()
  await page.getByRole('button', { name: 'Finish' }).click()
  const saved = page.waitForRequest((r) => r.method() === 'POST' && /\/log/.test(r.url()))
  await page.getByTestId('live-summary').getByRole('button', { name: 'Save workout' }).click()
  expect((await saved).postDataJSON().entries).toContainEqual(expect.objectContaining({ sets: 1, reps: rx.rep_low! - 1 }))
})

test('the weight filled in is the one the coach says to start with, not last time’s', async ({ page }) => {
  type P = Rx & { id: string; guess_kg?: number | null }
  type S = { id: string; date: string; status: string; prescriptions: P[] }
  const planNow = async () => (await (await page.request.get(`${API_URL}/plans`)).json()).at(-1)
  const plan = await planNow()
  const [one] = sessionsOf(plan) as unknown as S[]
  // Light and easy for every lift, so the coach asks for more next time.
  const LAST = 10
  const entries = one.prescriptions.filter((p) => p.guess_kg != null && !p.work_seconds)
    .map((p) => ({ prescription_id: p.id, sets: 3, reps: 15, weight_kg: LAST, rpe: 6 }))
  expect((await page.request.post(`${API_URL}/plans/${plan.id}/sessions/${one.id}/log`, { data: { entries } })).ok()).toBeTruthy()
  const lifted = one.prescriptions.filter((p) => entries.some((e) => e.prescription_id === p.id)).map((p) => p.display_name)
  const next = (sessionsOf(await planNow()) as unknown as S[]).find((s) => s.status !== 'done'
    && s.prescriptions.some((p) => lifted.includes(p.display_name) && p.start_kg != null && p.start_kg !== LAST))
  expect(next, 'a later workout with a weight set from this one').toBeTruthy()
  const i = next!.prescriptions.findIndex((p) => lifted.includes(p.display_name) && p.start_kg != null && p.start_kg !== LAST)
  const rx = next!.prescriptions[i]

  await page.clock.setFixedTime(new Date(`${next!.date}T09:00:00+01:00`))
  await page.reload()
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(i).click()
  await skipLighter(page)
  await expect(live.getByRole('heading', { level: 1 })).toHaveText(rx.display_name)
  await expect(live.getByRole('textbox', { name: /^kg/ })).toHaveValue(String(rx.start_kg))
  // The reps show as the range asked for.
  expect(rx.start_kg).toBeGreaterThan(LAST)
  await expect(repsBox(live)).toHaveAttribute('placeholder', `${rx.rep_low}–${rx.rep_high}`)
})

test('a set with a range of reps asks how many were done, and the next one starts from that', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const reps = repsBox(live)
  const [low] = (await reps.getAttribute('placeholder'))!.split('–').map(Number)
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  // Nothing is saved until they say.
  const ask = live.getByTestId('live-how-many')
  await expect(ask.getByRole('heading', { name: 'How many reps?' })).toBeVisible()
  await expect(page.getByTestId('live-rest')).toHaveCount(0)
  // A number that isn't listed, or Done tapped too soon: back to the box.
  await ask.getByRole('button', { name: 'Other' }).click()
  await expect(ask).toHaveCount(0)
  await expect(reps).toBeFocused()
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  await ask.getByRole('button', { name: String(low + 1), exact: true }).click()
  await expect(page.getByTestId('live-saved')).toContainText(String(low + 1))
  await nextSet(page)
  // The number is on screen now, so Done saves what it shows.
  await expect(reps).toHaveValue(String(low + 1))
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  await expect(page.getByTestId('live-rest')).toBeVisible()
})

test('the questions about how sets felt can be turned off, from the workout or Settings', async ({ page }) => {
  await startWorkout(page)
  await setDone(page)
  const rest = page.getByTestId('live-rest')
  await expect(rest.getByTestId('live-fit')).toBeVisible()
  await rest.getByRole('button', { name: 'Whole workout' }).click()
  await page.getByRole('switch', { name: 'Questions after sets' }).click()
  await page.keyboard.press('Escape')
  await expect(rest).toBeVisible()
  await expect(rest.getByTestId('live-fit')).toHaveCount(0)

  // To the next exercise, and on the summary: nothing asked.
  while (!/Next exercise/.test((await rest.getByTestId('live-next').textContent())!)) {
    await rest.getByRole('button', { name: 'Start next set' }).click()
    await setDone(page)
    await expect(rest).toBeVisible()
  }
  await expect(rest.getByTestId('live-feel')).toHaveCount(0)
  await rest.getByRole('button', { name: 'Finish' }).click()
  const summary = page.getByTestId('live-summary')
  await expect(summary.getByRole('heading', { name: 'Stopped early' })).toBeVisible()
  await expect(summary.getByTestId('live-feel')).toHaveCount(0)
  await summary.getByRole('button', { name: 'Save workout' }).click()
  // Nor on Today, once it's saved.
  await expect(page.getByRole('button', { name: 'Edit log' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'How did it feel?' })).toHaveCount(0)

  await tab(page, 'Settings').click()
  await expect(page.getByRole('switch', { name: 'Questions after sets' })).toHaveAttribute('aria-checked', 'false')
})

test('an exercise swapped in the plan mid-workout comes with its own weight, a typed one stays', async ({ page }) => {
  type P = Rx & { id: string; exercise_id: string; cue: string; rep_high: number }
  const plan = (await (await page.request.get(`${API_URL}/plans`)).json()).at(-1)
  const one = sessionsOf(plan)[0] as unknown as { id: string; prescriptions: P[] }
  const swapOf = (p: P) => `${API_URL}/plans/${plan.id}/sessions/${one.id}/prescriptions/${p.id}/swap`
  // Swaps whose first guess differs from the planned exercise's, at the same reps.
  let found: { i: number; to: string; kg: number } | null = null
  for (const [i, p] of one.prescriptions.entries()) {
    if (p.guess_kg == null || p.work_seconds) continue
    const { options } = (await (await page.request.get(swapOf(p))).json()) as { options: { exercise_id: string; guess_kg: number | null }[] }
    const o = options.find((x) => x.guess_kg != null && x.guess_kg !== p.guess_kg)
    if (o) { found = { i, to: o.exercise_id, kg: o.guess_kg! }; break }
  }
  expect(found, 'a swap that starts at another weight').toBeTruthy()
  const { i, to, kg } = found!
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const box = live.getByRole('textbox', { name: /^kg/ })
  const open = async () => {
    await live.getByRole('group', { name: 'Exercises' }).getByRole('button').nth(i).click()
    await skipLighter(page)
  }
  await open()
  await expect(box).toHaveValue(String(one.prescriptions[i].guess_kg))
  expect((await page.request.post(swapOf(one.prescriptions[i]), { data: { exercise_id: to, reason: 'this_workout' } })).ok()).toBeTruthy()
  await page.reload()
  await page.getByRole('button', { name: 'Back to workout', exact: true }).click()
  await open()
  await expect(live.locator('.live-cue')).toContainText(`${kg} kg`)
  await expect(box).toHaveValue(String(kg))
  await box.fill('31')
  await page.reload()
  await page.getByRole('button', { name: 'Back to workout', exact: true }).click()
  await open()
  await expect(box).toHaveValue('31')
})

test('a set done earlier can be put right: tap it, change it, and carry on where you were', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  const name = (await live.getByRole('heading', { level: 1 }).textContent())!
  const box = live.getByRole('textbox', { name: /^kg/ })
  await box.fill('20')
  await repsBox(live).fill('10')
  await setDone(page)
  await nextSet(page)
  await box.fill('22')
  await repsBox(live).fill('8')
  await setDone(page)
  await nextSet(page)
  const sets = live.getByTestId('live-done-sets')
  await sets.getByRole('button', { name: 'Set 1: 20 kg × 10' }).click()
  await expect(live.getByText('Change set 1')).toBeVisible()
  await expect(live.getByRole('button', { name: 'Skip set' })).toHaveCount(0)
  await repsBox(live).fill('3')
  await live.getByRole('button', { name: 'Cancel' }).click()
  await expect(live.getByText(/^Set (3 of \d+|1 of \d+)/)).toBeVisible()
  await sets.getByRole('button', { name: 'Set 1: 20 kg × 10' }).click()
  await repsBox(live).fill('12')
  await box.fill('18')
  await live.getByRole('button', { name: 'Save', exact: true }).click()
  // No rest again, and the other sets keep their own numbers.
  await expect(page.getByTestId('live-rest')).toHaveCount(0)
  await expect(sets).toContainText('Set 1: 18 kg × 12')
  await expect(sets).toContainText('Set 2: 22 kg × 8')
  await page.getByRole('button', { name: 'Finish' }).click()
  await page.getByTestId('live-summary').getByRole('button', { name: 'Save workout' }).click()
  await expect(page.getByTestId('live-summary')).toHaveCount(0)
  const plans = await (await page.request.get(`${API_URL}/plans`)).json()
  const done = sessionsOf(plans[0])[0].prescriptions.find((p) => p.display_name === name) as Rx & { actuals: { sets: number; each_set: { reps: number; weight_kg: number }[] }[] }
  expect(done.actuals[0].sets).toBe(2)
  expect(done.actuals[0].each_set.map((x) => [x.weight_kg, x.reps])).toEqual([[18, 12], [22, 8]])
})

test('reps done on each side say so wherever a set is written', async ({ page }) => {
  await page.route('**/plans', async (route) => {
    const plans = await (await route.fetch()).json()
    for (const s of plans.flatMap((x: any) => x.blocks.flatMap((b: any) => b.weeks.flatMap((w: any) => w.sessions)))) {
      if (s.prescriptions[0]) Object.assign(s.prescriptions[0], { exercise_id: 'dumbbell_rear_lunge', display_name: 'Dumbbell Rear Lunge', per_side: true, switch_sides: false, rep_low: 10, rep_high: 12, work_seconds: null, sets: 3, start_kg: 14, guess_kg: null, superset_group: null })
    }
    await route.fulfill({ json: plans })
  })
  await page.reload()
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await expect(live.getByText('Set 2: 14 kg × 10–12 each side')).toBeVisible()
  await live.getByRole('button', { name: 'Done', exact: true }).click()
  const ask = live.getByRole('region', { name: 'How many reps each side?' })
  await ask.getByRole('button', { name: '11', exact: true }).click()
  await expect(page.getByTestId('live-rest').getByTestId('live-next')).toContainText('× 11 each side')
})
