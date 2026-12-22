/** A watch following the live workout (lib/watchLink.ts), with a stand-in watch on the page
 *  in place of the phone app's native link: what the watch is sent, and its presses moving
 *  the workout. The link is slow and can lose a message, so the phone must recover. */
import { expect, onboard, test, workoutToday, type Page } from './fixtures'

type View = { k: string; v: number; scr: string; name?: string; kg?: number; last?: string; got?: string; l?: object; figs?: { ex: string }[]; then?: View & { a: string; at: number } }
type Press = { a: string; args?: unknown[]; v: number; id?: string }
type Watch = { sent: View[]; failNext: number; press: (p: Press[]) => void }

/** The stand-in: takes a message after 100 ms (or loses it while `failNext` > 0) and keeps
 *  everything it got; `press` sends a press the way the watch app does. */
async function standInWatch(page: Page) {
  await page.addInitScript(() => {
    type L = (m: { message: string }) => void
    const listeners: L[] = []
    let n = 0
    const w = {
      sent: [] as unknown[], failNext: 0,
      press: (p: Press[]) => { const message = JSON.stringify({ k: 'a', p: p.map((x) => ({ id: `t-${++n}`, args: [], ...x })) }); listeners.forEach((f) => f({ message })) },
    }
    ;(window as unknown as { watch: typeof w }).watch = w
    ;(window as unknown as { alpeakWatchLink: unknown }).alpeakWatchLink = {
      start: async () => { setTimeout(() => listeners.forEach((f) => f({ message: '{"k":"hello"}' })), 50) },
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
const press = (page: Page, a: string, v: number) => pressAll(page, [{ a, v }])

/** Through the warm-up and its lighter sets from the watch, to the first working set. */
async function toFirstSet(page: Page): Promise<View> {
  await page.getByRole('button', { name: 'Start workout' }).click()
  await expect.poll(async () => (await lastView(page))?.scr).toBeTruthy()
  for (let i = 0; i < 20 && (await lastView(page))?.scr !== 'set'; i++) {
    const v = (await lastView(page))!
    await press(page, v.scr === 'warm' ? 'nextWarm' : v.scr === 'lighter' ? 'skipLighter' : 'leaveRest', v.v)
    await expect.poll(async () => (await lastView(page))!.v).toBeGreaterThan(v.v)
  }
  const set = (await lastView(page))!
  expect(set.scr).toBe('set')
  return set
}

test.beforeEach(async ({ page }) => {
  await standInWatch(page)
  await onboard(page)
  await workoutToday(page)
  await page.reload()
})

test('the watch is sent the screen, and its presses move the workout on', async ({ page }) => {
  const set = await toFirstSet(page)
  // The words of the watch's own screens come once, and each stick figure once, with a screen.
  const all = await views(page)
  expect(all.filter((m) => m.l)).toHaveLength(1)
  const figs = all.flatMap((m) => m.figs ?? []).map((f) => f.ex)
  expect(new Set(figs).size).toBe(figs.length)
  await expect(page.getByTestId('live-workout')).toBeVisible()

  // The screen comes with the one LAP leads to, so the watch can show it at once.
  expect(set.then).toMatchObject({ scr: 'rest', a: 'done', v: set.v + 1 })

  // Done on the watch: the phone rests, and so does the watch.
  await press(page, 'done', set.v)
  await expect(page.getByTestId('live-rest')).toBeVisible()
  await expect.poll(async () => (await lastView(page))!.scr).toBe('rest')
})

test('a lost message is sent again, and a press on an old screen gets the current one', async ({ page }) => {
  await page.getByRole('button', { name: 'Start workout' }).click()
  await expect.poll(async () => (await lastView(page))?.scr).toBeTruthy()
  const before = (await lastView(page))!

  // The next update is lost: the watch still gets where the phone is, a moment later.
  await page.evaluate(() => { (window as unknown as { watch: Watch }).watch.failNext = 1 })
  await press(page, before.scr === 'warm' ? 'nextWarm' : before.scr === 'lighter' ? 'skipLighter' : 'done', before.v)
  await expect.poll(async () => (await lastView(page))!.v, { timeout: 10_000 }).toBeGreaterThan(before.v)
  const now = (await lastView(page))!

  // A press from the screen before is dropped, and the watch is sent the current screen again.
  const count = (await views(page)).length
  await press(page, 'done', before.v)
  await expect.poll(async () => (await views(page)).length).toBeGreaterThan(count)
  expect((await lastView(page))!.v).toBe(now.v)
})

test('a weight changed and Done right after it, in one message: both count, with one answer', async ({ page }) => {
  const set = await toFirstSet(page)
  const count = (await views(page)).length
  await pressAll(page, [{ a: 'edit', args: ['kg', String(set.kg! + 2)], v: set.v }, { a: 'done', v: set.v, id: 'last' }])
  await expect.poll(async () => (await lastView(page))!.scr).toBe('rest')
  const after = (await views(page)).slice(count)
  expect(after).toHaveLength(1)
  expect(after[0]).toMatchObject({ v: set.v + 1, got: 'last', last: expect.stringContaining(String(set.kg! + 2)) })

  // The watch asks again (the answer was lost): Done isn't run twice, and it gets its answer.
  await pressAll(page, [{ a: 'done', v: set.v, id: 'last' }])
  await expect.poll(async () => (await views(page)).length).toBe(count + 2)
  expect(await lastView(page)).toMatchObject({ v: set.v + 1, scr: 'rest', got: 'last' })
})

test('with the phone locked (its timers stopped), presses still get their answer', async ({ page }) => {
  const set = await toFirstSet(page)
  await page.evaluate(() => {
    const w = window as unknown as { alpeakWatchLink: { send: unknown }; watch: Watch }
    w.alpeakWatchLink.send = async ({ message }: { message: string }) => { w.watch.sent.push(JSON.parse(message)) }
    window.setTimeout = (() => 0) as unknown as typeof window.setTimeout
    for (let i = 0; i < 10_000; i++) window.clearInterval(i)
  })
  await press(page, 'done', set.v)
  expect(await lastView(page)).toMatchObject({ v: set.v + 1, scr: 'rest' })
  await press(page, 'leaveRest', set.v + 1)
  expect(await lastView(page)).toMatchObject({ v: set.v + 2, scr: 'set' })
})
