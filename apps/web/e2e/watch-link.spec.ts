/** A watch following the live workout (lib/watchLink.ts), with a stand-in watch on the page
 *  in place of the phone app's native link: what the watch is sent, and its presses moving
 *  the workout. The link is slow and can lose a message, so the phone must recover. */
import { expect, onboard, test, workoutToday, type Page } from './fixtures'

type View = { k: string; v: number; scr: string; name?: string; then?: View & { a: string; at: number } }
type Watch = { sent: View[]; failNext: number; press: (a: string, args: unknown[], v: number) => void }

/** The stand-in: takes a message after 100 ms (or loses it while `failNext` > 0) and keeps
 *  everything it got; `press` sends a press the way the watch app does. */
async function standInWatch(page: Page) {
  await page.addInitScript(() => {
    type L = (m: { message: string }) => void
    const listeners: L[] = []
    let n = 0
    const w = {
      sent: [] as unknown[], failNext: 0,
      press: (a: string, args: unknown[], v: number) => listeners.forEach((f) => f({ message: JSON.stringify({ k: 'a', id: `t-${++n}`, v, a, args }) })),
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
const press = (page: Page, a: string, v: number, args: unknown[] = []) =>
  page.evaluate(([a, args, v]) => (window as unknown as { watch: Watch }).watch.press(a as string, args as unknown[], v as number), [a, args, v] as const)

test.beforeEach(async ({ page }) => {
  await standInWatch(page)
  await onboard(page)
  await workoutToday(page)
  await page.reload()
})

test('the watch is sent the screen, and its presses move the workout on', async ({ page }) => {
  await page.getByRole('button', { name: 'Start workout' }).click()
  await expect.poll(async () => (await lastView(page))?.scr).toBeTruthy()
  // Labels come once, for the watch's own screens.
  await expect.poll(() => page.evaluate(() => (window as unknown as { watch: Watch }).watch.sent.some((m) => m.k === 'l'))).toBe(true)

  // Through the warm-up and its lighter sets from the watch, to the first working set.
  for (let i = 0; i < 20 && (await lastView(page))?.scr !== 'set'; i++) {
    const v = (await lastView(page))!
    await press(page, v.scr === 'warm' ? 'nextWarm' : v.scr === 'lighter' ? 'skipLighter' : 'done', v.v)
    await expect.poll(async () => (await lastView(page))!.v).toBeGreaterThan(v.v)
  }
  const set = (await lastView(page))!
  expect(set.scr).toBe('set')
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
