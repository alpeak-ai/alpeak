/** Logging a workout by hand: done as prescribed, with numbers, and undoing a log. */
import { expect, onboard, tab, test, type Page } from './fixtures'

test.beforeEach(async ({ page }) => {
  await onboard(page)
  await tab(page, 'Plan').click()
})

/** The plan header's "n of m workouts done". */
async function doneCount(page: Page): Promise<number> {
  const header = page.getByText(/^\d+ of \d+ workouts done$/)
  await expect(header).toBeVisible()
  return Number((await header.textContent())!.match(/(\d+) of/)![1])
}

async function openFirstSession(page: Page) {
  await page.getByRole('button', { name: /\d+ exercises · \d+ sets/ }).first().click()
}

test('"Done as prescribed" marks the workout done', async ({ page }) => {
  expect(await doneCount(page)).toBe(0)
  await openFirstSession(page)
  await page.getByRole('button', { name: 'Workout actions' }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Done as prescribed' }).click()
  await expect.poll(() => doneCount(page)).toBe(1)
  await page.reload()
  await expect.poll(() => doneCount(page)).toBe(1)
})

test('a workout logged afterwards goes one exercise at a time, filled in, and is kept', async ({ page }) => {
  await openFirstSession(page)
  await page.getByRole('button', { name: /^(Log|Already did it\? Log it)$/ }).first().click()
  const review = page.getByTestId('log-review')
  // Filled in: the first weighted lift starts from the workout's first guess, as live.
  const kg = review.getByRole('textbox', { name: / kg$/ })
  await expect(kg).toBeVisible()
  expect(await kg.inputValue()).toMatch(/^\d/)
  const exercise = (await kg.getAttribute('aria-label'))!.replace(/ kg$/, '')
  await kg.fill('42.5')
  await review.getByTestId('log-feel').getByRole('radio', { name: 'About right' }).click()
  // The next exercise wasn't done: skipped, and why.
  await review.getByRole('button', { name: 'Next' }).click()
  const second = (await review.getByRole('heading', { level: 1 }).textContent())!
  await review.getByRole('button', { name: 'Skipped it' }).click()
  await review.getByTestId('log-why').getByRole('radio', { name: 'Equipment taken' }).click()
  // The rest as planned: saved from the top.
  await review.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(review).toHaveCount(0)
  await expect.poll(() => doneCount(page)).toBe(1)

  // Reopen: the numbers came back from the server.
  await page.reload()
  await openFirstSession(page)
  await page.getByRole('button', { name: 'Workout actions' }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Edit log' }).click()
  await expect(review.getByRole('textbox', { name: `${exercise} kg` })).toHaveValue('42.5')
  await expect(review.getByTestId('log-feel').getByRole('radio', { name: 'About right' })).toHaveAttribute('aria-checked', 'true')
  await review.getByRole('button', { name: 'Next' }).click()
  await expect(review.getByRole('heading', { level: 1 })).toHaveText(second)
  await expect(review.getByTestId('log-why').getByRole('radio', { name: 'Equipment taken' })).toHaveAttribute('aria-checked', 'true')
  await review.getByRole('button', { name: 'Close' }).click()

  // Delete the log: the planned workout goes back to planned.
  await page.getByRole('button', { name: 'Workout actions' }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: /^Delete (log|workout)$/ }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete', exact: true }).click()
  await expect.poll(() => doneCount(page)).toBe(0)
})

test('done as planned is a few taps: Next through, then Save workout', async ({ page }) => {
  await openFirstSession(page)
  await page.getByRole('button', { name: /^(Log|Already did it\? Log it)$/ }).first().click()
  const review = page.getByTestId('log-review')
  const n = await review.getByRole('group', { name: 'Exercises' }).getByRole('button').count()
  for (let i = 1; i < n; i++) await review.getByRole('button', { name: 'Next' }).click()
  await review.getByRole('button', { name: 'Save workout' }).click()
  await expect(review).toHaveCount(0)
  await expect.poll(() => doneCount(page)).toBe(1)
})

test('liked it or not: one tap each, kept, and a thumbs down leaves the workouts ahead (with Undo)', async ({ page }) => {
  await openFirstSession(page)
  await page.getByRole('button', { name: /^(Log|Already did it\? Log it)$/ }).first().click()
  const review = page.getByTestId('log-review')
  const first = (await review.getByRole('heading', { level: 1 }).textContent())!
  const like = review.getByTestId('log-like')
  await like.getByRole('radio', { name: 'Not for me' }).click()
  await expect(like.getByRole('radio', { name: 'Not for me' })).toHaveAttribute('aria-checked', 'true')
  // Tap again takes it back; then a thumbs down for real.
  await like.getByRole('radio', { name: 'Not for me' }).click()
  await expect(like.getByRole('radio', { name: 'Not for me' })).toHaveAttribute('aria-checked', 'false')
  await like.getByRole('radio', { name: 'Not for me' }).click()
  await review.getByRole('button', { name: 'Next' }).click()
  await review.getByTestId('log-like').getByRole('radio', { name: 'Liked it' }).click()
  await review.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(review).toHaveCount(0)
  // The workouts ahead swap it, said in one line with Undo.
  await expect(page.getByText(new RegExp(`in place of ${first}\\.`))).toBeVisible()
  await expect(page.getByRole('button', { name: 'Undo' })).toBeVisible()

  // Reopened, both answers are there.
  await page.reload()
  await openFirstSession(page)
  await page.getByRole('button', { name: 'Workout actions' }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Edit log' }).click()
  await expect(review.getByTestId('log-like').getByRole('radio', { name: 'Not for me' })).toHaveAttribute('aria-checked', 'true')
  await review.getByRole('button', { name: 'Next' }).click()
  await expect(review.getByTestId('log-like').getByRole('radio', { name: 'Liked it' })).toHaveAttribute('aria-checked', 'true')
})

test('a number that looks mistyped asks before the log moves on or saves', async ({ page }) => {
  await openFirstSession(page)
  await page.getByRole('button', { name: /^(Log|Already did it\? Log it)$/ }).first().click()
  const review = page.getByTestId('log-review')
  // The first exercise counted in reps (timed ones count seconds).
  const reps = review.getByRole('textbox', { name: / reps$/ })
  for (let i = 0; i < 8 && !(await reps.isVisible()); i++) await review.getByRole('button', { name: 'Next' }).click()
  await expect(reps).toBeVisible()
  const planned = Number(await reps.inputValue())
  const name = (await review.getByRole('heading', { level: 1 }).textContent())!
  await reps.fill(String(planned * 10))
  await review.getByRole('button', { name: 'Next' }).or(review.getByRole('button', { name: 'Save workout' })).click()
  const ask = review.getByTestId('log-odd')
  await expect(ask).toContainText(`${planned * 10} reps instead of ${planned}, is that right?`)
  await expect(review.getByRole('heading', { level: 1 })).toHaveText(name)
  // Saving from the top stops on it too.
  await ask.getByRole('button', { name: 'Change the reps' }).click()
  await review.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(review.getByTestId('log-odd')).toBeVisible()
  // They said it's right: saved as typed.
  await review.getByTestId('log-odd').getByRole('button', { name: `Yes, log ${planned * 10} reps` }).click()
  await expect(review).toHaveCount(0)
  await expect.poll(() => doneCount(page)).toBe(1)
})

test('sets that were not all the same: each has its own reps and weight, kept and changed later', async ({ page }) => {
  await openFirstSession(page)
  await page.getByRole('button', { name: /^(Log|Already did it\? Log it)$/ }).first().click()
  const review = page.getByTestId('log-review')
  const kg = await review.getByRole('textbox', { name: / kg$/ }).inputValue()
  await review.getByRole('button', { name: 'Edit each set' }).click()
  const set = (n: number) => review.getByRole('group', { name: `Set ${n}`, exact: true })
  const planned = await review.getByTestId('log-each-set').getByRole('group').count()
  // Filled in from the numbers for all of them.
  await expect(set(2).getByRole('textbox', { name: 'kg' })).toHaveValue(kg)
  await set(1).getByRole('textbox', { name: 'reps' }).fill('9')
  await set(1).getByRole('textbox', { name: 'kg' }).fill('12.5')
  await set(2).getByRole('textbox', { name: 'reps' }).fill('7')
  await set(2).getByRole('textbox', { name: 'kg' }).fill('14')
  await review.getByRole('button', { name: 'Add a set' }).click()
  await expect(set(planned + 1)).toBeVisible()
  for (let n = planned + 1; n > 2; n--) await review.getByRole('button', { name: `Remove set ${n}` }).click()
  await review.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(review).toHaveCount(0)

  // Gone back to: the same sets, to change one of them.
  const reopen = async () => {
    await page.reload()
    await openFirstSession(page)
    await page.getByRole('button', { name: 'Workout actions' }).first().click()
    await page.getByRole('dialog').getByRole('button', { name: 'Edit log' }).click()
  }
  await reopen()
  await expect(set(3)).toHaveCount(0)
  await expect(set(1).getByRole('textbox', { name: 'reps' })).toHaveValue('9')
  await expect(set(1).getByRole('textbox', { name: 'kg' })).toHaveValue('12.5')
  await expect(set(2).getByRole('textbox', { name: 'reps' })).toHaveValue('7')
  await set(2).getByRole('textbox', { name: 'reps' }).fill('6')
  await review.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(review).toHaveCount(0)
  await reopen()
  await expect(set(1).getByRole('textbox', { name: 'reps' })).toHaveValue('9')
  await expect(set(2).getByRole('textbox', { name: 'reps' })).toHaveValue('6')
  // A number far off asks about that set.
  await set(2).getByRole('textbox', { name: 'reps' }).fill('60')
  await review.getByRole('button', { name: 'Save', exact: true }).click()
  await review.getByTestId('log-odd').getByRole('button', { name: 'Change the reps' }).click()
  await expect(set(2).getByRole('textbox', { name: 'reps' })).toBeFocused()
})
