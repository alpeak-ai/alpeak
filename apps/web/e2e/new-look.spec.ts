/** The mountain (switch new_look) over Today, Plan, a finished workout and the first screen: the way up is the plan, the dot moves
 *  with the workouts done, and the workout stands on the picture. Off: the plain cards. */
import type { APIRequestContext } from '@playwright/test'

import { API_URL } from './env'
import { expect, onboard, startWorkout, tab, test, setDone } from './fixtures'

type PlanShape = { id: string; blocks: { weeks: { index: number; sessions: { id: string; date: string }[] }[] }[] }

const everyone = async (request: APIRequestContext, mode: 'on' | 'off' | null) =>
  expect((await request.put(`${API_URL}/debug/features/new_look`, { data: { mode } })).ok()).toBeTruthy()

/** The plan's own workouts, in order (the lead-in week isn't part of the climb). */
async function workouts(request: APIRequestContext) {
  const [plan] = (await (await request.get(`${API_URL}/plans`)).json()) as PlanShape[]
  const all = plan.blocks.flatMap((b) => b.weeks).filter((w) => w.index > 0).flatMap((w) => w.sessions)
    .sort((a, b) => a.date.localeCompare(b.date))
  const finish = async (id: string) =>
    expect((await request.post(`${API_URL}/plans/${plan.id}/sessions/${id}/status`, { data: { status: 'done' } })).ok()).toBeTruthy()
  return { all, finish }
}

test.afterEach(async ({ request }) => everyone(request, null))

test('the dot says which workout this is, moves up once it is done, and opens the plan', async ({ page, request }) => {
  await everyone(request, 'on')
  await onboard(page)
  const { all, finish } = await workouts(request)
  for (const s of all.slice(0, 2)) await finish(s.id)
  await page.clock.setFixedTime(new Date(`${all[2].date}T08:00:00+01:00`))
  await page.goto('/')

  const peak = page.getByTestId('peak')
  await expect(peak.locator('.peak-picture')).toHaveAttribute('data-light', 'dawn')
  await expect(page.getByRole('heading', { name: 'Today', level: 1 })).toBeAttached()
  await expect(peak.getByRole('button', { name: 'Start workout' })).toBeVisible()
  const place = peak.getByRole('button', { name: `Workout 3 of ${all.length}` })
  await expect(place).toBeVisible()
  // The words under the picture never reach the dot's label.
  const label = (await place.locator('span').boundingBox())!
  const words = (await peak.locator('.upnext').boundingBox())!
  expect(label.y + label.height).toBeLessThanOrEqual(words.y)

  await finish(all[2].id)
  await page.clock.setFixedTime(new Date(`${all[2].date}T18:00:00+01:00`))
  await page.goto('/')
  await expect(peak.locator('.peak-picture')).toHaveAttribute('data-light', 'dusk')
  await expect(peak.getByRole('heading', { name: 'Nice work' })).toBeVisible()
  await peak.getByRole('button', { name: `3 of ${all.length} done` }).click()
  await expect(page).toHaveURL(/\/plan$/)
})

test('a finished workout stands on the mountain, with the dot where it takes them', async ({ page, request }) => {
  await everyone(request, 'on')
  await onboard(page)
  const { all, finish } = await workouts(request)
  await finish(all[0].id)
  await finish(all[1].id)
  await page.clock.setFixedTime(new Date(`${all[2].date}T08:00:00+01:00`))
  await page.goto('/plan')
  // Plan and Today count the same workouts.
  await expect(page.getByTestId('peak')).toContainText(`2 of ${all.length} workouts done`)
  await tab(page, 'Today').click()
  await startWorkout(page)
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  const summary = page.getByTestId('live-summary')
  // One set of many: it says so, and counts all the same.
  await expect(summary.getByRole('heading', { name: 'Stopped early' })).toBeVisible()
  await expect(summary.getByTestId('peak')).toContainText(`Workout 3 of ${all.length}`)
  await summary.getByRole('button', { name: 'Save workout' }).click()
  await expect(summary).toHaveCount(0)
  await expect(page.getByTestId('peak')).toContainText(`3 of ${all.length} done`)
})

test('the words on the mountain never run through the phone\'s clock', async ({ page, request }) => {
  await everyone(request, 'on')
  await page.setViewportSize({ width: 412, height: 460 }) // short, so every screen scrolls
  await onboard(page)
  const { all } = await workouts(request)
  await page.clock.setFixedTime(new Date(`${all[0].date}T12:00:00+01:00`))
  const phone = await page.context().newCDPSession(page)
  await phone.send('Emulation.setSafeAreaInsetsOverride', { insets: { top: 40 } })
  await page.goto('/')
  const shots = process.env.CLOCK_SHOTS
  /** What covers the clock's strip on the screen in front: the picture's own, or the page's. */
  const strips = (screen: string) => page.evaluate((sel) => {
    const own = document.querySelector(`${sel} .peak-strip`)!
    const box = own.getBoundingClientRect()
    return {
      own: getComputedStyle(own).opacity === '1' && box.top === 0 && box.height >= 40,
      page: getComputedStyle(document.querySelector(sel)!, '::before').display !== 'none',
    }
  }, screen)
  const check = async (screen: string, scroller: string, name: string) => {
    const to = (top: number) => page.evaluate(([s, y]) => document.querySelector(s as string)!.scrollTo(0, y as number), [scroller, top] as const)
    await expect(page.locator(`${screen} .peak`)).toBeVisible()
    await to(0)
    await expect.poll(() => strips(screen)).toEqual({ own: false, page: false })
    if (shots) await page.screenshot({ path: `${shots}/${name}-0.png` })
    await to(36)
    await expect.poll(() => strips(screen)).toEqual({ own: true, page: false })
    if (shots) await page.screenshot({ path: `${shots}/${name}-1.png` })
    // The words under the picture go under the page's own strip.
    const sheet = await page.locator(`${screen} .peak-sheet`).evaluate((el) => el.getBoundingClientRect().top)
    await to(36 + sheet - 20)
    await expect.poll(() => strips(screen)).toEqual({ own: false, page: true })
    if (shots) await page.screenshot({ path: `${shots}/${name}-2.png` })
    await to(0)
    await expect.poll(() => strips(screen)).toEqual({ own: false, page: false })
  }
  await check('.app', 'html', 'today')
  await tab(page, 'Plan').click()
  await check('.app', 'html', 'plan')
  await tab(page, 'Today').click()
  await startWorkout(page)
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  await check('.live-screen', '.live-screen .live-body', 'summary')
})

test('the first screen is on the mountain once the new look is out for everyone', async ({ page, request }) => {
  const newcomer = (new_look: boolean) => page.route('**/auth/config', (route) =>
    route.fulfill({ json: { mode: 'token', issuer: '', client_id: '', new_member: true, new_look } }))
  const config = async () => (await (await request.get(`${API_URL}/auth/config`)).json()) as { new_look: boolean }
  expect((await config()).new_look).toBe(false)
  await everyone(request, 'on')
  expect((await config()).new_look).toBe(true)
  await newcomer(true)
  await page.goto('/')
  await expect(page.getByTestId('welcome').locator('.peak-picture')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Training that fits you' })).toBeVisible()
  await newcomer(false)
  await page.reload()
  await expect(page.getByTestId('welcome').locator('.welcome-figure')).toBeVisible()
  await expect(page.locator('.peak-picture')).toHaveCount(0)
})

test('off: Today, Plan and the workout summary stay as they were', async ({ page, request }) => {
  await everyone(request, 'off')
  await onboard(page)
  await tab(page, 'Today').click()
  await expect(page.getByRole('heading', { name: 'Today', level: 1 })).toBeVisible()
  await expect(page.locator('.upnext')).toBeVisible()
  await startWorkout(page)
  await setDone(page)
  await page.getByRole('button', { name: 'Finish' }).click()
  const summary = page.getByTestId('live-summary')
  // The figure celebrates: arms up, then a jump (its hips leave their standing height).
  const head = summary.locator('.live-cheer .fig-head')
  await expect(head).toBeVisible()
  const ys = new Set<string>()
  for (let n = 0; n < 12; n++) { ys.add((await head.getAttribute('cy')) ?? ''); await page.waitForTimeout(250) }
  expect(ys.size).toBeGreaterThan(1)
  await summary.getByRole('button', { name: 'Save workout' }).click()
  await tab(page, 'Plan').click()
  const ridge = page.getByTestId('ridge')
  // Weeks are named by the day they start, as in the list: the last one is the list's last.
  const last = ridge.locator('.ridge-weeks button').last()
  const week = page.locator('.week-card .week-head').last()
  await expect(week.locator('.week-title')).toContainText((await last.textContent())!)
  await expect(week).toHaveAttribute('aria-expanded', 'false')
  await last.click()
  await expect(week).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByTestId('peak')).toHaveCount(0)
})
