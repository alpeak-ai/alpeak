/** What people expect of any phone app: one step out at a time, tabs that keep their place,
 *  a page that stays put behind a sheet. */
import { expect, onboard, startWorkout, tab, test, workoutToday, setDone, type Page } from './fixtures'

test('a tab keeps its place, and tapping it again goes to its top', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 500 })
  await onboard(page)
  await tab(page, 'Plan').click()
  await expect(page.locator('.week-card').first()).toBeVisible()
  await page.evaluate(() => window.scrollTo(0, 220))
  await tab(page, 'Settings').click()
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible()
  expect(await page.evaluate(() => window.scrollY)).toBe(0)
  await tab(page, 'Plan').click()
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(220)
  await tab(page, 'Plan').click()
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0)
})

test('back from a profile section, the profile is where it was left', async ({ page }) => {
  await onboard(page)
  await page.setViewportSize({ width: 390, height: 560 })
  await tab(page, 'Profile').click()
  const top = () => page.evaluate(() => window.scrollY)
  const equipment = page.getByRole('button', { name: /^Equipment/ })
  await expect(equipment).toBeVisible()
  await equipment.evaluate((el) => el.scrollIntoView({ block: 'center' }))
  for (const back of [() => page.getByRole('button', { name: 'Back to Profile' }).click(), () => page.goBack()]) {
    const left = await top()
    expect(left).toBeGreaterThan(50)
    // Clicked where it is: Playwright's own click may scroll the page first.
    await equipment.evaluate((el: HTMLElement) => el.click())
    await expect(page).toHaveURL(/\/profile\/equipment$/)
    expect(await top()).toBe(0)
    await back()
    await expect(page).toHaveURL(/\/profile$/)
    await expect.poll(top).toBe(left)
  }
})

test('Escape leaves only the sheet on top, and the button that opened it is ready again', async ({ page }) => {
  await onboard(page)
  await workoutToday(page)
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByTestId('live-overview-open').click()
  const sheet = page.getByRole('dialog').filter({ has: page.getByTestId('live-overview') })
  await expect(sheet).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(sheet).toHaveCount(0)
  await expect(live).toBeVisible()
  await expect(live.getByTestId('live-overview-open')).toBeFocused()
})

test('a weight with a half shows whole on the live screen', async ({ page }) => {
  await onboard(page)
  await workoutToday(page)
  await startWorkout(page)
  const box = page.getByTestId('live-workout').locator('.live-stepper input').first()
  for (const width of [390, 360, 320]) {
    await page.setViewportSize({ width, height: 740 })
    await box.fill('102.5')
    expect(await box.evaluate((el) => el.scrollWidth <= el.clientWidth), `${width} px`).toBe(true)
  }

  // In French the same number is written "102,5".
  await page.evaluate(() => { localStorage.setItem('alpeak.locale', 'fr'); localStorage.setItem('alpeak.locale.picked', 'fr') })
  await page.reload()
  await page.getByRole('button', { name: /Reprendre/ }).first().click()
  await expect(box).toHaveValue('102,5')
})

test('the Android back button closes what is on top, then goes back a screen, then leaves the app', async ({ page }) => {
  await onboard(page)
  await workoutToday(page)
  // The phone shell as the app sees it (Capacitor's own bridge, with its App plugin), so the
  // back button reaches the real listener; what the app asks of the phone is written down.
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, unknown>
    let heard: ((e: unknown) => void) | undefined
    w.left = 0
    w.pressBack = (canGoBack: boolean) => heard?.({ canGoBack })
    w.CapacitorCustomPlatform = { name: 'android' }
    w.Capacitor = {
      PluginHeaders: [{ name: 'App', methods: [{ name: 'addListener', rtype: 'callback' }, { name: 'minimizeApp', rtype: 'promise' }] }],
      nativeCallback: (_plugin: string, _method: string, o: { eventName: string }, fn: (e: unknown) => void) => {
        if (o.eventName === 'backButton') heard = fn
        return o.eventName
      },
      nativePromise: async () => { w.left = (w.left as number) + 1 },
    }
  })
  const back = (canGoBack = false) => page.evaluate((c) => (window as unknown as { pressBack: (c: boolean) => void }).pressBack(c), canGoBack)
  const left = () => page.evaluate(() => (window as unknown as { left: number }).left)
  await page.reload()

  // A sheet opened from a sheet: one back per level.
  await page.getByRole('button', { name: /details$/ }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: /^How to do/ }).first().click()
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Back', exact: true })).toBeVisible()
  await back()
  await expect(page.getByRole('dialog')).toHaveCount(1)
  await expect(page.getByRole('dialog').getByRole('button', { name: 'Back', exact: true })).toHaveCount(0)
  await back()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  // The live workout is tucked away, not lost.
  await startWorkout(page)
  await page.getByTestId('live-chat').click()
  await expect(page.getByRole('button', { name: 'Back to workout' })).toBeVisible()
  await back()
  await expect(page.getByRole('button', { name: 'Back to workout' })).toHaveCount(0)
  await expect(page.getByTestId('live-workout')).toBeVisible()
  await back()
  await expect(page.getByTestId('live-workout')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Back to workout', exact: true })).toBeVisible()
  expect(await left()).toBe(0)

  // Nothing open: the tab before, then out.
  await tab(page, 'Plan').click()
  await back(true)
  await expect(page.getByRole('heading', { name: 'Today', level: 1 })).toBeVisible()
  await back()
  await expect.poll(left).toBe(1)
})

test('on iPhone a swipe from the left edge closes what is on top, and nothing else does', async ({ page }) => {
  await onboard(page)
  await workoutToday(page)
  await page.addInitScript(() => { (window as unknown as Record<string, unknown>).CapacitorCustomPlatform = { name: 'ios' } })
  await page.reload()
  const swipe = (x: number, toX: number, toY = 300) => page.evaluate(([x, toX, toY]) => {
    const touch = (cx: number, cy: number) => new Touch({ identifier: 1, target: document.body, clientX: cx, clientY: cy })
    const a = touch(x, 300)
    const b = touch(toX, toY)
    document.body.dispatchEvent(new TouchEvent('touchstart', { bubbles: true, touches: [a], changedTouches: [a] }))
    document.body.dispatchEvent(new TouchEvent('touchend', { bubbles: true, touches: [], changedTouches: [b] }))
  }, [x, toX, toY])

  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await live.getByTestId('live-overview-open').click()
  const sheet = page.getByRole('dialog').filter({ has: page.getByTestId('live-overview') })
  await expect(sheet).toBeVisible()
  // Across the middle, a short pull, or mostly down: not back.
  await swipe(150, 330)
  await swipe(5, 40)
  await swipe(5, 90, 500)
  await expect(sheet).not.toHaveClass(/leaving/)
  await expect(sheet).toBeVisible()
  await swipe(5, 180)
  await expect(sheet).toHaveCount(0)
  await expect(live).toBeVisible()
  // The workout is tucked away, not lost; then nothing is open and a swipe does nothing.
  await swipe(5, 180)
  await expect(live).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Back to workout', exact: true })).toBeVisible()
  await swipe(5, 180)
  await expect(page.getByRole('heading', { name: 'Today', level: 1 })).toBeVisible()
})

for (const platform of ['ios', 'android']) test(`the ${platform} app keeps the screen on, plays the workout sounds and shows the rest on the lock screen`, async ({ page }) => {
  await onboard(page)
  await workoutToday(page)
  await page.addInitScript((name) => {
    const w = window as unknown as Record<string, unknown>
    const asked: { method: string; options: unknown }[] = []
    w.asked = asked
    w.CapacitorCustomPlatform = { name }
    w.Capacitor = {
      PluginHeaders: [{ name: 'WorkoutPhone', methods: [{ name: 'keepAwake', rtype: 'promise' }, { name: 'play', rtype: 'promise' }, { name: 'showRest', rtype: 'promise' }, { name: 'endRest', rtype: 'promise' }] }],
      nativePromise: async (plugin: string, method: string, options: unknown) => { if (plugin === 'WorkoutPhone') asked.push({ method, options }) },
    }
  }, platform)
  await page.reload()
  const asked = (method: string) => page.evaluate((m) => (window as unknown as { asked: { method: string; options: unknown }[] }).asked
    .filter((x) => x.method === m).map((x) => x.options), method)

  await startWorkout(page)
  await expect.poll(() => asked('keepAwake')).toEqual([{ on: true }])

  // The rest goes on the lock screen with the set that comes next, and leaves with it.
  const live = page.getByTestId('live-workout')
  const name = await live.locator('.live-name').innerText()
  await setDone(page)
  await expect.poll(async () => (await asked('showRest')).at(-1)).toMatchObject({ rest: 'Rest', go: 'Go', name: name.trim(), detail: expect.stringMatching(/^Set 2 of \d+ · /), channel: 'Rest timer', alert: true, sound: true })
  await page.getByTestId('live-rest').getByRole('button', { name: 'Start next set' }).click()
  await expect.poll(async () => (await asked('endRest')).length).toBe(1)
  await page.getByTestId('live-workout').getByRole('button', { name: 'Close' }).first().click()
  await expect.poll(() => asked('keepAwake')).toEqual([{ on: true }, { on: false }])

  // Turned off and on again: one tick, so they hear how loud it is.
  await tab(page, 'Settings').click()
  const setting = page.getByTestId('workout-sounds')
  await setting.click()
  await setting.click()
  await expect.poll(() => asked('play')).toEqual([{ tones: [{ freq: 880, ms: 90, delay: 0 }] }])
})

/** A real finger on the glass: down at `from`, across in steps, up at `to`. */
async function finger(page: Page, from: [number, number], to: [number, number], held?: () => Promise<void>) {
  const cdp = await page.context().newCDPSession(page)
  const at = (type: 'touchStart' | 'touchMove' | 'touchEnd', points: [number, number][]) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints: points.map(([x, y]) => ({ x, y })) })
  await at('touchStart', [from])
  for (let i = 1; i <= 8; i++) await at('touchMove', [[from[0] + ((to[0] - from[0]) * i) / 8, from[1] + ((to[1] - from[1]) * i) / 8]])
  await held?.()
  await at('touchEnd', [])
}

test('a swipe across the page goes to the tab beside it, and only that', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 740 })
  await onboard(page)
  const open = (name: Parameters<typeof tab>[1]) => expect(tab(page, name)).toHaveAttribute('aria-current', 'page')
  const left = () => finger(page, [330, 400], [90, 410])
  const right = () => finger(page, [60, 400], [300, 410])

  // Nothing before Today; then each tab in turn, and nothing after Settings.
  // The page barely gives, and the screen never gets wider than the phone.
  await finger(page, [60, 400], [300, 410], async () => {
    await expect(page.locator('[data-page=today]')).toHaveCSS('translate', '24px')
    expect(await page.evaluate(() => [window.innerWidth, document.documentElement.scrollWidth])).toEqual([390, 390])
  })
  await open('Today')
  // The next page comes in right beside this one, already drawn, under the finger and after it.
  const seams = () => page.evaluate(async () => {
    const out: string[] = []
    for (let i = 0; i < 40; i++) {
      await new Promise(requestAnimationFrame)
      const [today, plan] = ['today', 'plan'].map((t) => document.querySelector(`[data-page=${t}]`))
      if (!today || !plan) continue
      const gap = plan.getBoundingClientRect().left - today.getBoundingClientRect().right
      const seen = getComputedStyle(plan.querySelector('.screen')!).opacity
      if (Math.abs(gap) > 1 || seen !== '1') out.push(`gap ${gap}, opacity ${seen}`)
    }
    return out
  })
  let after: Promise<string[]> | undefined
  await finger(page, [330, 400], [130, 410], async () => {
    await expect(page.locator('[data-page=plan]')).toHaveCSS('translate', '190px')
    after = seams()
  })
  expect(await after).toEqual([])
  await open('Plan')
  await expect(page.locator('[data-page]').filter({ visible: true })).toHaveCount(1)
  await right()
  for (const name of ['Plan', 'Coach', 'Profile', 'Settings', 'Settings'] as const) { await left(); await open(name) }
  await expect(page).toHaveURL(/\/settings$/)
  for (const name of ['Profile', 'Coach', 'Plan'] as const) { await right(); await open(name) }

  // Up and down scrolls the page, even when the finger drifts; a short pull comes back.
  await finger(page, [200, 600], [150, 300])
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(100)
  await open('Plan')
  await finger(page, [200, 400], [175, 400])
  await open('Plan')
  // From the edge of the screen the phone goes back: not ours.
  await finger(page, [5, 400], [300, 400])
  await open('Plan')
  await expect(page.locator('[data-page=plan]')).toHaveCSS('translate', 'none')

  // Over a sheet the tabs underneath stay put, and so does a page deeper in a tab.
  await page.locator('.main').getByRole('button', { name: 'Plan actions' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await left()
  await expect(page.getByRole('dialog')).toBeVisible()
  await expect(page).toHaveURL(/\/plan$/)
  await page.goto('/profile/training')
  await expect(page.getByRole('button', { name: 'Back' })).toBeVisible()
  await right()
  await expect(page).toHaveURL(/\/profile\/training$/)
})

test('after a swipe away from the Coach tab, the chat still opens over the workout', async ({ page }) => {
  await onboard(page)
  await workoutToday(page)
  await tab(page, 'Coach').click()
  await finger(page, [60, 300], [340, 310])
  await expect(tab(page, 'Plan')).toHaveAttribute('aria-current', 'page')
  await expect(page.locator('.beside')).toHaveCount(0)
  await tab(page, 'Today').click()
  await startWorkout(page)
  await page.getByTestId('live-chat').click()
  // On the screen, not only in the page: it used to open a screen's width to the side.
  await expect(page.getByRole('button', { name: 'Back to workout' })).toBeInViewport({ ratio: 1 })
  await expect(page.getByRole('textbox', { name: 'Message' })).toBeInViewport({ ratio: 1 })
})
