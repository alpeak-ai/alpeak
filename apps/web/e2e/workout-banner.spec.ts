/** The live workout tucked away with its down arrow: it goes on, as a banner at the top of
 *  every tab with what is on now and its countdown, and a tap goes back to it. */
import { API_URL, appNow } from './env'
import { expect, onboard, setDone, startWorkout, tab, test, workoutToday, type Page } from './fixtures'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await workoutToday(page)
  await page.clock.install({ time: appNow() })
  await page.clock.resume()
  await page.reload()
})

const banner = (page: Page) => page.getByTestId('live-banner')
const tuck = (page: Page) => page.getByRole('dialog').getByRole('button', { name: 'Close', exact: true }).click()

test('the banner shows the exercise, then the rest counting down, and the workout moves on', async ({ page }) => {
  await startWorkout(page)
  const live = page.getByTestId('live-workout')
  await expect(banner(page)).toHaveCount(0)
  const name = (await live.locator('.live-name').innerText()).trim()
  await tuck(page)
  await expect(banner(page)).toContainText(name)
  await expect(banner(page)).toContainText(/Set 1 of \d+/)
  await expect(banner(page).getByRole('timer')).toHaveCount(0)

  // It is still going, so its card says "back", not "resume".
  await expect(page.getByRole('button', { name: 'Back to workout', exact: true })).toBeVisible()
  // A tap goes back to the same set.
  await banner(page).click()
  await expect(live).toBeVisible()
  await expect(banner(page)).toHaveCount(0)
  await setDone(page)
  await tuck(page)
  await expect(banner(page)).toContainText(new RegExp(`Rest, then${name} · Set 2 of \\d+`))
  const left = await banner(page).getByRole('timer').innerText()
  await expect(banner(page).getByRole('timer')).not.toHaveText(left)

  // On every tab, over nothing: each page starts below it.
  for (const name of ['Plan', 'Coach', 'Profile', 'Settings', 'Today'] as const) {
    await tab(page, name).click()
    await expect(banner(page)).toBeInViewport()
    await page.evaluate(() => window.scrollTo(0, 0))
    const under = await banner(page).evaluate((el) => {
      const b = el.getBoundingClientRect()
      return [...document.querySelectorAll('main h1, main button, main .eyebrow')].filter((x) => {
        const r = x.getBoundingClientRect()
        return !el.contains(x) && x !== el && r.width > 1 && r.height > 1 && r.top < b.bottom && r.bottom > b.top && r.left < b.right && r.right > b.left
      }).map((x) => x.textContent)
    })
    expect(under, `under the banner on ${name}`).toEqual([])
  }

  // The rest runs out while tucked away: the next set is on.
  await page.clock.fastForward(10 * 60_000)
  await expect(banner(page)).toContainText(`${name}Set 2 of`)
  await banner(page).click()
  await expect(live.getByText(/^Set 2 of \d+/)).toBeVisible()
})

test('a workout paused and tucked away says so, and its countdown stands still', async ({ page }) => {
  await startWorkout(page)
  await setDone(page)
  await page.getByTestId('live-pause').click()
  await tuck(page)
  await expect(banner(page)).toContainText(/Paused.+ · Set 2 of \d+/)
  const left = await banner(page).getByRole('timer').innerText()
  await page.clock.fastForward(10 * 60_000)
  await expect(banner(page).getByRole('timer')).toHaveText(left)
  await banner(page).click()
  await page.getByTestId('live-paused').getByRole('button', { name: 'Resume', exact: true }).click()
  await tuck(page)
  await expect(banner(page)).toContainText('Rest, then')
  await expect(banner(page).getByRole('timer')).not.toHaveText(left)
})

test('a rest that asks something waits for the answer, tucked away too', async ({ page }) => {
  await startWorkout(page)
  const feel = page.getByTestId('live-feel')
  const total = Number((await page.getByTestId('live-workout').getByText(/^Set 1 of \d+/).textContent())!.match(/of (\d+)/)![1])
  for (let n = 1; n < total; n++) {
    await setDone(page)
    await page.getByRole('button', { name: 'Start next set' }).click()
  }
  await setDone(page)
  await expect(feel).toBeVisible()
  await tuck(page)
  await page.clock.fastForward(10 * 60_000)
  await expect(banner(page)).toContainText(/Set 1 of/)
  await banner(page).click()
  await expect(feel).toBeVisible()
})

test('the app closed mid-workout: the banner is back as it opens, until the workout is over', async ({ page }) => {
  await startWorkout(page)
  await page.reload()
  await expect(banner(page)).toContainText(/Set 1 of/)
  await banner(page).click()
  await page.getByTestId('live-workout').getByRole('button', { name: 'Finish' }).click()
  await page.getByRole('button', { name: 'Discard this workout' }).click()
  await expect(page.getByRole('button', { name: 'Start workout' })).toBeVisible()
  await expect(banner(page)).toHaveCount(0)
})

test('skipped from its card while tucked away: the banner goes', async ({ page }) => {
  await startWorkout(page)
  await tuck(page)
  await expect(banner(page)).toBeVisible()
  await page.getByRole('button', { name: 'Workout actions' }).first().click()
  await page.getByRole('button', { name: 'Skip workout' }).click()
  await expect(banner(page)).toHaveCount(0)
})

test('with the feature off, leaving the workout keeps it for Resume, with no banner', async ({ page }) => {
  const set = (mode: 'off' | null) => page.request.put(`${API_URL}/debug/features/workout_banner`, { data: { mode } })
  expect((await set('off')).ok()).toBeTruthy()
  try {
    await page.reload()
    await startWorkout(page)
    await tuck(page)
    await expect(page.getByRole('button', { name: 'Resume workout' })).toBeVisible()
    await expect(banner(page)).toHaveCount(0)
  } finally { await set(null) }
})
