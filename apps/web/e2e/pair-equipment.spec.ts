/** Two exercises done back to back: what both take is said in the rest before them, while
 *  there is time to fetch it, and no more once they have begun. */
import { API_URL } from './env'
import { expect, onboard, onWorkoutDay, setDone, skipLighter, startWorkout, test, type Page } from './fixtures'

type Rx = { exercise_id: string; display_name: string; superset_group?: string | null; equipment?: string[]; sets: number }
type Workout = { id: string; date: string; prescriptions: Rx[] }

const pairAt = (w: Workout) => w.prescriptions.findIndex((p, k, all) => k > 0 && !!p.superset_group && all[k + 1]?.superset_group === p.superset_group
  && [p, all[k + 1]].every((x) => x.equipment?.length))

/** The first workout of the plan with a pair that takes equipment, on its day. */
async function onPairDay(page: Page): Promise<{ workout: Workout; at: number }> {
  const [plan] = await (await page.request.get(`${API_URL}/plans`)).json()
  const all: Workout[] = plan.blocks.flatMap((b: { weeks: { sessions: Workout[] }[] }) => b.weeks.flatMap((w) => w.sessions))
  const workout = all.sort((a, b) => a.date.localeCompare(b.date)).find((w) => pairAt(w) > 0)!
  expect(workout, 'a workout with two exercises back to back').toBeTruthy()
  await onWorkoutDay(page, plan, workout.date)
  return { workout, at: pairAt(workout) }
}

/** Every set of the exercise before the pair, up to the rest that leads into it. */
async function restBeforePair(page: Page, workout: Workout, at: number) {
  await startWorkout(page)
  await page.getByTestId('live-workout').getByRole('group', { name: 'Exercises' }).getByRole('button').nth(at - 1).click()
  await skipLighter(page)
  const rest = page.getByTestId('live-rest')
  for (let k = 0; k < workout.prescriptions[at - 1].sets; k++) {
    await setDone(page)
    await expect(rest).toBeVisible()
    if (k < workout.prescriptions[at - 1].sets - 1) await rest.getByRole('button', { name: 'Start next set' }).click()
  }
  return rest
}

test('the rest before two exercises back to back says what both take', async ({ page }) => {
  await onboard(page)
  await page.request.put(`${API_URL}/debug/features/pair_equipment`, { data: { mode: 'on' } })
  const { workout, at } = await onPairDay(page)
  const [a, b] = [workout.prescriptions[at], workout.prescriptions[at + 1]]
  const rest = await restBeforePair(page, workout, at)

  const partner = rest.getByTestId('live-next-partner')
  await expect(rest.getByTestId('live-next')).toContainText(a.display_name)
  await expect(partner).toContainText(b.display_name)
  await expect(partner).toBeInViewport({ ratio: 1 })
  const words: Record<string, RegExp> = { dumbbell: /dumbbell/, kettlebell: /kettlebell/, barbell: /Barbell/, cable: /Cable machine/, machine: /Machine/, bench: /Bench/, 'pull-up bar': /Pull-up bar/ }
  for (const [card, x] of [[rest.getByTestId('live-next'), a], [partner, b]] as const) {
    for (const k of x.equipment!) if (words[k]) await expect(card).toContainText(words[k])
  }
  await rest.getByRole('button', { name: 'Start next set' }).click()
  await skipLighter(page)

  // Not once they have begun: both are in hand.
  await setDone(page)
  await expect(page.getByTestId('live-next-partner')).toHaveCount(0)
})

test('switched off, the rest before them shows only the next exercise', async ({ page }) => {
  await onboard(page)
  await page.request.put(`${API_URL}/debug/features/pair_equipment`, { data: { mode: 'off' } })
  const { workout, at } = await onPairDay(page)
  const rest = await restBeforePair(page, workout, at)
  await expect(rest.getByTestId('live-next')).toContainText(workout.prescriptions[at].display_name)
  await expect(rest.getByTestId('live-next-partner')).toHaveCount(0)
})
