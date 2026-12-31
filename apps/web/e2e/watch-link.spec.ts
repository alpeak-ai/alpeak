/** A watch following the live workout (lib/watchLink.ts), with a stand-in watch on the page
 *  in place of the phone app's native link: what the watch is sent, and its presses moving
 *  the workout. The link is slow and can lose a message, so the phone must recover. */
import { API_URL } from './env'
import { expect, onboard, test, workoutToday, type Page } from './fixtures'

type Screen = { scr: string; pair?: string[][]; on: string; paused?: number; off?: number; un?: { scr: string; on: string }; name?: string; big?: string; side?: string; nextWhat?: string; kg?: number; last?: string; end?: number; go?: number; ask?: { act: string; args: unknown[][]; kg?: number[] } }
type View = Screen & { k: string; w: string; t0: number; got?: number; l?: object; fig?: { ex: string }; path?: { after: string; tail: boolean; items: (Partial<Screen> & { scr: string; x?: string[] })[] }; more?: boolean }
type Press = { a: string; args?: unknown[]; on: string; id?: number; t?: number }
type Watch = { sent: View[]; starts: boolean[]; failNext: number; press: (p: Press[]) => void; say: (m: object) => void }

/** The stand-in: takes a message after 100 ms (or loses it while `failNext` > 0) and keeps
 *  everything it got; `press` sends a press the way the watch app does. */
async function standInWatch(page: Page) {
  await page.addInitScript(() => {
    type L = (m: { message: string }) => void
    const listeners: L[] = []
    let n = 0
    const say = (m: object) => { const message = JSON.stringify(m); [...listeners].forEach((f) => f({ message })) }
    const w = {
      sent: [] as View[], failNext: 0, say,
      starts: [] as boolean[],
      press: (p: Press[]) => {
        const { w: id, t0 } = w.sent.filter((m) => m.k === 's').at(-1)!
        const all = p.map((x) => ({ id: ++n, t: Math.floor(Date.now() / 1000), args: [], ...x }))
        say({ k: 'a', id: all.at(-1)!.id, w: id, t0, p: all })
      },
    }
    ;(window as unknown as { watch: typeof w }).watch = w
    ;(window as unknown as { alpeakWatchLink: unknown }).alpeakWatchLink = {
      start: async ({ open }: { open: boolean }) => { w.starts.push(open); setTimeout(() => listeners.forEach((f) => f({ message: '{"k":"hello","id":1}' })), 50) },
      stop: async () => {},
      send: ({ message }: { message: string }) => new Promise<void>((ok, fail) => setTimeout(() => {
        if (w.failNext > 0) { w.failNext--; fail(new Error('not sent')); return }
        w.sent.push(JSON.parse(message)); ok()
      }, 100)),
      addListener: async (_: string, f: L) => { listeners.push(f); return { remove: async () => { listeners.splice(listeners.indexOf(f), 1) } } },
    }
  })
}

const views = (page: Page) => page.evaluate(() => (window as unknown as { watch: Watch }).watch.sent.filter((m) => m.k === 's'))
const lastView = async (page: Page) => (await views(page)).at(-1)
const pressAll = (page: Page, p: Press[]) => page.evaluate((p) => (window as unknown as { watch: Watch }).watch.press(p), p)
const press = (page: Page, a: string, on: string) => pressAll(page, [{ a, on }])
/** The next message after `count` of them. */
const answer = async (page: Page, count: number) => {
  await expect.poll(async () => (await views(page)).length, { timeout: 10_000 }).toBeGreaterThan(count)
  return (await views(page))[count]
}

/** The workout starts, and the watch asks for all it lacks, piece by piece. */
async function startWithAll(page: Page): Promise<View[]> {
  await page.getByRole('button', { name: 'Start workout' }).click()
  await expect.poll(async () => (await lastView(page))?.scr).toBeTruthy()
  for (let i = 0; i < 60 && (await lastView(page))!.more; i++) {
    const count = (await views(page)).length
    await page.evaluate(() => (window as unknown as { watch: Watch }).watch.say({ k: 'more', id: 2 }))
    await answer(page, count)
  }
  expect((await lastView(page))!.more).toBe(false)
  return views(page)
}

/** Every screen to come, put together from its pieces the way the watch app does. */
function screensOf(all: View[]): Screen[] {
  let path: Screen[] = []
  const id = (v: Screen) => `${v.scr} ${v.on}`
  for (const { path: piece } of all) {
    if (!piece) continue
    const i = path.findIndex((v) => id(v) === piece.after)
    const last: Record<string, object> = {}
    const items = piece.items.map(({ x, ...v }) => {
      const full = { ...last[v.scr], ...v } as Record<string, unknown>
      for (const k of x ?? []) delete full[k]
      last[v.scr] = full
      return full as unknown as Screen
    })
    path = [...path.slice(0, i + 1), ...items, ...(piece.tail ? path.slice(i + 1 + items.length) : [])]
  }
  return path
}

/** Through the warm-up and its lighter sets from the watch, to the first working set (a
 *  timed one starts by itself). */
async function toFirstSet(page: Page): Promise<View> {
  await page.getByRole('button', { name: 'Start workout' }).click()
  await expect.poll(async () => (await lastView(page))?.scr).toBeTruthy()
  for (let i = 0; i < 20 && !['set', 'work'].includes((await lastView(page))?.scr ?? ''); i++) {
    const v = (await lastView(page))!
    await press(page, v.scr === 'warm' ? 'nextWarm' : v.scr === 'lighter' ? 'skipLighter' : 'leaveRest', v.on)
    await expect.poll(async () => { const w = (await lastView(page))!; return `${w.scr} ${w.on}` }).not.toBe(`${v.scr} ${v.on}`)
  }
  const set = (await lastView(page))!
  expect(['set', 'work']).toContain(set.scr)
  return set
}

/** Someone of 60 or over: stretches held on each side end their workouts. */
const SIXTY = '@sixty'
test.beforeEach(async ({ page }, { tags }) => {
  await standInWatch(page)
  await onboard(page, tags.includes(SIXTY) ? { about: async (flow) => { await flow.getByRole('radio', { name: /60/ }).first().click() } } : {})
  await workoutToday(page)
  await page.reload()
})

test('the watch is sent the whole workout as it starts, and its presses move the phone on', async ({ page }) => {
  await page.request.put(`${API_URL}/debug/features/pair_equipment`, { data: { mode: 'on' } })
  await page.reload()
  const all = await startWithAll(page)
  // The words of the watch's own screens come once, and each exercise's figure once.
  expect(all.filter((m) => m.l)).toHaveLength(1)
  const figs = all.flatMap((m) => m.fig?.ex ?? [])
  expect(figs.length).toBeGreaterThan(0)
  expect(new Set(figs).size).toBe(figs.length)
  // A message is small enough for the link.
  expect(Math.max(...all.map((m) => JSON.stringify(m).length))).toBeLessThan(6000)

  // Every screen to the end, with its times from the moment it comes up.
  const path = screensOf(all)
  expect(path.at(-1)!.scr).toBe('done')
  expect(path.filter((v) => v.scr === 'set' || v.scr === 'work').length).toBeGreaterThan(5)
  expect(new Set(path.map((v) => `${v.scr} ${v.on}`)).size).toBe(path.length)
  for (const v of path.filter((v) => v.scr === 'rest')) expect(v.end).toBeLessThan(10 * 60_000)

  // "How was that weight?" gives the exercise it asks about its own weight, also when another
  // one comes next (back to back).
  const fits = path.flatMap((v) => (v.ask?.act === 'fit' ? [v.ask] : []))
  expect(fits.length).toBeGreaterThan(0)
  for (const { args, kg } of fits) {
    const pid = (args[0] as string[])[0]
    expect(kg?.[1]).toBe(path.find((v) => v.scr === 'set' && v.on.startsWith(`${pid}:`) && v.kg != null)?.kg)
  }

  // The rest before two exercises back to back says what each takes, the next one first.
  const pairs = path.flatMap((v) => (v.pair ? [v.pair] : []))
  expect(pairs.length).toBeGreaterThan(0)
  for (const p of pairs) expect(p.map((x) => x[0])).toEqual(['Next exercise', 'Then straight into'])
  expect(pairs.flat().some((x) => x.length > 2)).toBe(true)

  // LAP on the watch: the phone follows, on the screen the watch already had as next.
  const first = all.at(-1)!
  await press(page, first.scr === 'warm' ? 'nextWarm' : 'done', first.on)
  await expect.poll(async () => (await lastView(page))!.on).toBe(path[0].on)
})

test('the watch goes on with the workout closed on the phone: every press counts, at its time', async ({ page }) => {
  await toFirstSet(page)
  const set = (await lastView(page))!
  const [pid, n] = set.on.split(':')
  await page.getByRole('button', { name: 'Close', exact: true }).first().click()
  await expect(page.getByTestId('live-workout')).toBeHidden()

  // Two sets done meanwhile, with a heavier weight and the first one's reps fixed.
  const next = `${pid}:${Number(n) + 1}`
  const presses = [
    { a: 'edit', args: ['kg', String(set.kg! + 2)], on: set.on }, { a: 'done', on: set.on },
    { a: 'editSet', args: [pid, Number(n), 'reps', '7'], on: next }, { a: 'leaveRest', on: next }, { a: 'done', on: next },
  ].map((x, i) => ({ ...x, id: 100 + i }))
  await page.waitForTimeout(3000)
  const t = await page.evaluate(() => Math.floor(Date.now() / 1000) - 2)
  await pressAll(page, presses.map((x) => ({ ...x, t })))
  await expect.poll(async () => (await lastView(page))!.got).toBe(104)
  const now = (await lastView(page))!
  expect(now).toMatchObject({ scr: 'rest', last: expect.stringContaining(String(set.kg! + 2)) })
  // The rest runs from when the set was done, not from when the phone heard of it.
  const rest = await page.evaluate(() => (JSON.parse(JSON.stringify((window as unknown as { watch: Watch }).watch.sent.at(-1))) as { end: number; tot: number }))
  expect(rest.end).toBe((t + rest.tot) * 1000)

  // The app closed and opened again picks the workout up out of sight, with nothing tapped; the
  // same presses, sent again, don't count twice.
  await page.reload()
  await expect.poll(async () => (await lastView(page))?.got).toBe(104)
  await pressAll(page, presses.map((x) => ({ ...x, t })))
  await page.waitForTimeout(500)
  expect((await lastView(page))!.on).toBe(now.on)
  await expect(page.getByTestId('live-rest')).toBeHidden()

  // Finished on the watch: the summary comes up on the phone, to save it.
  await pressAll(page, [{ a: 'finish', on: now.on, id: 105 }])
  await expect(page.getByTestId('live-summary')).toBeVisible()
  await expect(page.getByTestId('live-unsaved')).toBeVisible()
})

test('a pause on the watch or the phone holds both, and going on takes the pause out of every clock', async ({ page }) => {
  const set = await toFirstSet(page)
  await press(page, 'done', set.on)
  await expect.poll(async () => (await lastView(page))!.scr).toBe('rest')
  const rest = (await lastView(page))!

  // Paused on the watch. A watch app from before the pause is given a still screen to show.
  await press(page, 'pause', rest.on)
  await expect(page.getByTestId('live-paused')).toBeVisible()
  await expect.poll(async () => (await lastView(page))!.paused).toBeTruthy()
  const held = (await lastView(page))!
  expect(held).toMatchObject({ scr: 'lighter', on: 'paused', name: 'Paused', end: rest.end, t0: rest.t0, un: { scr: 'rest', on: rest.on } })
  await page.waitForTimeout(2500)
  await press(page, 'resume', rest.on)
  await expect(page.getByTestId('live-rest')).toBeVisible()
  await expect.poll(async () => (await lastView(page))!.scr).toBe('rest')
  const on = (await lastView(page))!
  expect(on.paused).toBeUndefined()
  // The same workout to the watch, with its rest ending later by the time paused.
  expect(on.t0).toBe(rest.t0)
  expect(on.off).toBeGreaterThan(1000)
  expect(on.end! - rest.end!).toBe(on.off)

  // Paused on the phone; the button of an older watch app goes on, and skips nothing.
  await page.getByTestId('live-pause').click()
  await expect.poll(async () => (await lastView(page))!.on).toBe('paused')
  await press(page, 'doneLighter', 'paused')
  await expect(page.getByTestId('live-rest')).toBeVisible()
  await expect.poll(async () => (await lastView(page))!.on).toBe(rest.on)
})

type Coming = { k: string; re?: number; over?: { w: string; t0: number }; plan?: { w: string; name: string; day: string; p: string[] }[]; figs?: Record<string, string>; part?: View[] }
const heard = (page: Page) => page.evaluate(() => (window as unknown as { watch: Watch }).watch.sent.at(-1) ?? {}) as Promise<Coming>
const say = (page: Page, m: object) => page.evaluate((m) => (window as unknown as { watch: Watch }).watch.say(m), m)
/** What the watch holds of the coming workouts, once the phone has it ready. */
async function coming(page: Page) {
  await expect(page.getByRole('button', { name: 'Start workout' })).toBeVisible()
  await say(page, { k: 'hello', id: 1 })
  await expect.poll(async () => (await heard(page)).plan?.length ?? 0, { timeout: 15_000 }).toBeGreaterThan(0)
  return await heard(page) as Required<Coming>
}

test('a timed set on each side is two countdowns on the watch, and its Done for one side leaves the other', { tag: SIXTY }, async ({ page }) => {
  const screens = screensOf(await startWithAll(page))
  const i = screens.findIndex((v) => v.scr === 'work' && v.side)
  const [rest, first, second] = screens.slice(i - 1)
  expect(rest).toMatchObject({ scr: 'rest', on: first.on, nextWhat: expect.stringMatching(/ s each side$/) })
  expect(first).toMatchObject({ scr: 'work', side: 'First side', go: 3000 })
  expect(second).toMatchObject({ scr: 'work', on: `${first.on}:side2`, side: 'Other side', go: 5000, name: first.name })
  expect(second.end! - second.go!).toBe(first.end! - first.go!)

  await page.getByRole('button', { name: 'Skip warm-up' }).click()
  await page.getByRole('group', { name: 'Exercises' }).getByRole('button', { name: first.name }).click()
  await expect.poll(async () => await lastView(page)).toMatchObject({ scr: 'set', on: first.on, side: 'each side' })
  await press(page, 'startTimed', first.on)
  await page.waitForTimeout(5000)
  await press(page, 'done', first.on)
  await expect(page.getByTestId('live-side')).toHaveText('Other side')
  await expect.poll(async () => (await lastView(page))?.on).toBe(second.on)
  // The same Done again (the first side's) isn't for this one.
  const count = (await views(page)).length
  await press(page, 'done', first.on)
  await answer(page, count)
  await expect(page.getByTestId('live-side')).toHaveText('Other side')
})

test('the coming workouts are on the watch before they start: the same screens the live one has', async ({ page }) => {
  const { plan, figs } = await coming(page)
  expect(plan.length).toBeGreaterThan(1)
  expect(plan[0]).toMatchObject({ name: expect.any(String), day: expect.any(String) })
  // It asks for each part by its name; one is small enough for the link.
  const part = async (want: string, id: number) => {
    await say(page, { k: 'more', id, want })
    await expect.poll(async () => await heard(page)).toMatchObject({ k: 'part', re: id, name: want })
    const m = await heard(page)
    expect(JSON.stringify(m).length).toBeLessThan(6000)
    return m.part!
  }
  const items: View[] = []
  for (const [i, name] of plan[0].p.entries()) items.push(...screensOf([{ path: { after: '', tail: false, items: await part(name, 10 + i) } } as unknown as View]) as View[])
  expect(await part(Object.values(figs)[0], 50)).toMatchObject({ ex: Object.keys(figs)[0] })

  // The app opened again tells the watch by itself, with the same names: nothing to fetch twice.
  await page.reload()
  await expect.poll(async () => (await heard(page)).plan).toEqual(plan)

  const live = screensOf(await startWithAll(page))
  expect(items.slice(1)).toEqual(live)
})

test('a watch whose app is closed is given the coming workouts unasked, each part once', async ({ page }) => {
  // Nothing comes from the watch, now or ever before.
  const sent = () => page.evaluate(() => (window as unknown as { watch: { sent: unknown[] } }).watch.sent) as Promise<(Coming & { name?: string })[]>
  const parts = async () => (await sent()).filter((m) => m.k === 'part').map((m) => m.name)
  const planned = async () => { const m = (await sent()).filter((m) => m.plan?.length).at(-1); return m ? [...new Set([...m.plan!.flatMap((x) => x.p), ...Object.values(m.figs!)])] : [] }
  await expect.poll(async () => { const all = await planned(); return all.length > 0 && (await parts()).length === all.length }, { timeout: 40_000 }).toBe(true)
  expect(await parts()).toEqual(await planned())

  // The app opened again has nothing more to give.
  await page.reload()
  await expect.poll(async () => (await planned()).length, { timeout: 15_000 }).toBeGreaterThan(0)
  await page.waitForTimeout(10_000)
  expect(await parts()).toEqual([])
  // It says its version as it opens, which the phone keeps for its own reports.
  const version = () => page.evaluate(() => localStorage.getItem('alpeak.watch'))
  expect(await version()).toBeNull()
  for (const m of [{ k: 'hello', id: 5, v: '1.19.0' }, { k: 'more', id: 6 }]) {
    await page.evaluate((m) => (window as unknown as { watch: Watch }).watch.say(m), m)
    expect(await version()).toBe('1.19.0')
  }
})

test('a workout done on the watch with the phone away: the phone picks it up, finished, to save it', async ({ page }) => {
  const { plan: [first] } = await coming(page)
  await page.evaluate(() => { (window as unknown as { watch: Watch }).watch.sent.length = 0 })
  const t0 = await page.evaluate(() => Date.now() - 40 * 60_000)
  const t = Math.floor(t0 / 1000)
  await say(page, { k: 'a', id: 900, w: first.w, t0, p: [{ id: 890, on: 'warm:0', t: t + 20, a: 'nextWarm', args: [true] }, { id: 900, on: 'end', t: t + 1800, a: 'finish', args: [] }] })
  await expect(page.getByTestId('live-summary')).toBeVisible()
  await expect.poll(async () => await lastView(page)).toMatchObject({ scr: 'done', w: first.w, t0, got: 900, re: 900 })

  // The next one started on the watch meanwhile waits for this one, and is not lost.
  await say(page, { k: 'a', id: 950, w: 'another', t0: t0 + 35 * 60_000, p: [] })
  await expect.poll(async () => await heard(page)).toMatchObject({ k: 'kept', re: 950 })

  // Thrown away here: the same presses again are answered with "over", and open nothing.
  await page.getByRole('button', { name: 'Discard this workout' }).click()
  await expect.poll(async () => await heard(page)).toMatchObject({ k: 'idle', over: { w: first.w, t0 } })
  await say(page, { k: 'a', id: 960, w: first.w, t0, p: [{ id: 900, on: 'end', t: t + 1800, a: 'finish', args: [] }] })
  await expect.poll(async () => await heard(page)).toMatchObject({ k: 'idle', re: 960, over: { w: first.w, t0 } })
  await expect(page.getByTestId('live-summary')).toHaveCount(0)
})

test('thrown away on the watch: the phone drops it too, live or not opened yet, and it can be done again', async ({ page }) => {
  const { plan: [first] } = await coming(page)
  const now = () => page.evaluate(() => Date.now())
  const discard = (id: number, t0: number) => say(page, { k: 'a', id, w: first.w, t0, p: [{ id, on: 'end', t: Math.floor(t0 / 1000), a: 'discard', args: [] }] })
  // Done and thrown away with the phone away: it never opens here.
  const away = await now() - 60_000
  await discard(900, away)
  await expect.poll(async () => await heard(page)).toMatchObject({ k: 'idle', over: { w: first.w, t0: away } })
  await expect(page.locator('[data-testid^="live-"]')).toHaveCount(0)

  // Live on the phone's screen: it closes, and today's workout is still to do.
  await page.getByRole('button', { name: 'Start workout' }).click()
  await expect.poll(async () => (await lastView(page))?.scr).toBeTruthy()
  const { t0 } = (await lastView(page))!
  await discard(910, t0)
  await expect.poll(async () => await heard(page)).toMatchObject({ k: 'idle', over: { w: first.w, t0 } })
  await expect(page.getByRole('button', { name: 'Start workout' })).toBeVisible()
})

test('the watch is asked to open the app only when it does not answer', async ({ page }) => {
  await coming(page)
  await page.getByRole('button', { name: 'Start workout' }).click()
  await page.waitForTimeout(9000)
  expect(await page.evaluate(() => (window as unknown as { watch: Watch }).watch.starts)).toEqual([false])
})

test('watch first: started there, it opens on the phone, and the watch hears when it is over', async ({ page }) => {
  const { plan: [first] } = await coming(page)
  await say(page, { k: 'a', id: 2, w: first.w, t0: await page.evaluate(() => Date.now()), p: [] })
  await expect(page.locator('[data-testid^="live-"]').first()).toBeVisible()
  await expect.poll(async () => (await lastView(page))?.on).toBeTruthy()

  // Thrown away on the phone: the watch hears it without asking.
  await press(page, 'finish', (await lastView(page))!.on)
  await page.getByRole('button', { name: 'Discard this workout' }).click()
  await expect.poll(async () => await heard(page)).toMatchObject({ k: 'idle' })
})

test('a lost message is sent again, and a press on an old screen gets the current one', async ({ page }) => {
  await page.getByRole('button', { name: 'Start workout' }).click()
  await expect.poll(async () => (await lastView(page))?.scr).toBeTruthy()
  const before = (await lastView(page))!

  // The next update is lost: the watch still gets where the phone is, a moment later.
  await page.evaluate(() => { (window as unknown as { watch: Watch }).watch.failNext = 1 })
  await press(page, before.scr === 'warm' ? 'nextWarm' : before.scr === 'lighter' ? 'skipLighter' : 'done', before.on)
  await expect.poll(async () => (await lastView(page))!.on, { timeout: 10_000 }).not.toBe(before.on)
  const now = (await lastView(page))!

  // A press from the screen before is dropped, and the watch is sent the current screen again.
  const count = (await views(page)).length
  await press(page, 'done', before.on)
  expect((await answer(page, count)).on).toBe(now.on)
})

test('a weight changed and Done right after it, in one message: both count, with one answer', async ({ page }) => {
  const set = await toFirstSet(page)
  const count = (await views(page)).length
  await pressAll(page, [{ a: 'edit', args: ['kg', String(set.kg! + 2)], on: set.on, id: 98 }, { a: 'done', on: set.on, id: 99 }])
  const after = await answer(page, count)
  expect(after).toMatchObject({ scr: 'rest', got: 99, last: expect.stringContaining(String(set.kg! + 2)) })
  await page.waitForTimeout(500)
  expect(await views(page)).toHaveLength(count + 1)

  // The watch asks again (the answer was lost): Done isn't run twice, and it gets its answer.
  await pressAll(page, [{ a: 'done', on: set.on, id: 99 }])
  expect(await answer(page, count + 1)).toMatchObject({ on: after.on, scr: 'rest', got: 99 })
})

for (const timed of [false, true]) {
  test(`the watch adds a weight to a Russian twist ${timed ? 'for time' : 'for reps'}, and takes it off again`, async ({ page }) => {
    // Every exercise of the plan is a Russian twist.
    await page.route('**/plans', async (route) => {
      const plans = await (await route.fetch()).json()
      for (const p of plans.flatMap((x: any) => x.blocks.flatMap((b: any) => b.weeks.flatMap((w: any) => w.sessions.flatMap((s: any) => s.prescriptions))))) {
        Object.assign(p, { exercise_id: 'russian_twist', display_name: 'Russian Twist', can_add_weight: true, needs_weight: false, start_kg: null, guess_kg: null, load_per: null },
          timed ? { rep_low: null, rep_high: null, work_seconds: 30 } : { rep_low: 12, rep_high: 15, work_seconds: null })
      }
      await route.fulfill({ json: plans })
    })
    await page.reload()
    const set = await toFirstSet(page)
    expect(set).toMatchObject({ opt: 0, step: 2.5 })
    // Watch apps from before it know a timed set by its having no `kg`.
    expect(set.kg).toBeUndefined()
    await pressAll(page, [{ a: 'edit', args: ['kg', '10.0'], on: set.on, id: 50 }])
    await expect.poll(async () => await lastView(page)).toMatchObject(timed ? { opt: 10, small: '10 kg', big: '30 s' } : { kg: 10, big: '10 kg' })
    await pressAll(page, [{ a: 'edit', args: ['kg', '0.0'], on: set.on, id: 51 }])
    await expect.poll(async () => await lastView(page)).toMatchObject({ opt: 0, big: set.big })
  })
}

test('with the phone locked (its timers stopped), presses still get their answer', async ({ page }) => {
  const set = await toFirstSet(page)
  await page.evaluate(() => {
    const w = window as unknown as { alpeakWatchLink: { send: unknown }; watch: Watch }
    w.alpeakWatchLink.send = async ({ message }: { message: string }) => { w.watch.sent.push(JSON.parse(message)) }
    window.setTimeout = (() => 0) as unknown as typeof window.setTimeout
    for (let i = 0; i < 10_000; i++) window.clearInterval(i)
  })
  await press(page, 'done', set.on)
  const rest = (await lastView(page))!
  expect(rest.scr).toBe('rest')
  await press(page, 'leaveRest', rest.on)
  expect(await lastView(page)).toMatchObject({ on: rest.on, scr: 'set' })
})

test('a press from an earlier go at the workout, thrown away since, changes nothing', async ({ page }) => {
  await startWithAll(page)
  const { on } = (await lastView(page))!
  const count = (await views(page)).length
  await page.evaluate(({ w, t0 }) => localStorage.setItem('alpeak.watch.over', JSON.stringify({ w, t0: t0 - 1000 })), (await lastView(page))!)
  const { w, t0 } = (await lastView(page))!
  await say(page, { k: 'a', id: 500, w, t0: t0 - 1000, p: [{ id: 500, on, t: Math.floor(Date.now() / 1000), a: 'finish', args: [] }] })
  const v = await answer(page, count)
  expect(v.on).toBe(on)
  // Answered all the same, so the watch lets go of it.
  expect(v.got).toBeTruthy()
  await expect(page.getByTestId('live-summary')).toHaveCount(0)
})

test('with the questions turned off, the watch asks nothing either', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('alpeak.asks', 'off'))
  await page.reload()
  const path = screensOf(await startWithAll(page))
  expect(path.length).toBeGreaterThan(5)
  expect(path.filter((v) => 'ask' in v)).toEqual([])
})

test('the rest is on the lock screen with a watch too, which alone says it is over', async ({ page }) => {
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>
    const rests: unknown[] = []
    w.rests = rests
    w.CapacitorCustomPlatform = { name: 'android' }
    w.Capacitor = {
      PluginHeaders: [{ name: 'WorkoutPhone', methods: ['keepAwake', 'play', 'showRest', 'endRest'].map((name) => ({ name, rtype: 'promise' })) }],
      nativePromise: async (_: string, method: string, options: unknown) => { if (method === 'showRest') rests.push(options) },
    }
  })
  await page.reload()
  const set = await toFirstSet(page)
  // The set is ended on the watch: the phone may be locked in a pocket.
  await press(page, 'done', set.on)
  await expect.poll(() => page.evaluate(() => (window as unknown as { rests: unknown[] }).rests.at(-1)))
    .toMatchObject({ rest: 'Rest', detail: expect.stringMatching(/^Set 2 of /), alert: false })
})

test('with the feature off for them, the watch hears nothing', async ({ page }) => {
  const set = (mode: 'off' | null) => page.request.put(`${API_URL}/debug/features/garmin_watch`, { data: { mode } })
  expect((await set('off')).ok()).toBeTruthy()
  try {
    await page.evaluate(() => localStorage.removeItem('alpeak.features'))
    const read = page.waitForResponse((r) => r.url().endsWith('/me/features'))
    await page.reload()
    await read
    await page.getByRole('button', { name: 'Start workout' }).click()
    await expect(page.locator('.live-screen')).toBeVisible()
    await page.waitForTimeout(1000)
    expect(await page.evaluate(() => (window as unknown as { watch: Watch }).watch)).toMatchObject({ sent: [], starts: [] })
  } finally {
    await set(null)
  }
})
