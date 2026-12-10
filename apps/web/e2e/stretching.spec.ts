/** Stretches built into the programme (rule mobility.stretches.v1): an athlete of 60 or
 *  over gets a few stretches at the end of every workout, inside its time, and no extra
 *  days on top of the workouts. */
import { API_URL } from './env'
import { expect, onboard, tab, test } from './fixtures'

type P = { display_name: string; why?: { rule: string }[] }
type S = { id: string; date: string; prescriptions: P[] }
type PlanShape = { id: string; blocks: { weeks: { sessions: S[]; mobility?: S[] }[] }[] }

test('an athlete of 60 or over ends each workout with stretches', async ({ page }) => {
  await onboard(page, {
    about: async (flow) => { await flow.getByRole('radio', { name: /60/ }).first().click() },
  })
  const plan: PlanShape = (await (await page.request.get(`${API_URL}/plans`)).json())[0]
  const weeks = plan.blocks.flatMap((b) => b.weeks)
  expect(weeks.flatMap((w) => w.mobility ?? [])).toHaveLength(0)
  const first = weeks.flatMap((w) => w.sessions).sort((a, b) => a.date.localeCompare(b.date))[0]
  const stretches = first.prescriptions.filter((p) => p.why?.[0]?.rule === 'mobility.stretches.v1')
  expect(stretches.length).toBeGreaterThan(0)
  // Last in the workout.
  expect(first.prescriptions.slice(-stretches.length)).toEqual(stretches)

  await page.clock.install({ time: new Date(`${first.date}T09:00:00+01:00`) })
  await page.clock.resume()
  await page.reload()
  await tab(page, 'Today').click()
  await page.getByRole('button', { name: /details$/ }).first().click()
  const sheet = page.getByRole('dialog')
  for (const p of stretches) await expect(sheet.getByText(p.display_name, { exact: true })).toBeVisible()
  if (process.env.SHOTS) {
    await sheet.getByText(stretches[0].display_name, { exact: true }).scrollIntoViewIfNeeded()
    await page.screenshot({ path: `${process.env.SHOTS}/workout-stretches-en.png` })
  }
})
