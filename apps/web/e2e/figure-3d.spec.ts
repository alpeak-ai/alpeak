/** The 3D figure (switch new_look): still in the workout list, moving and turned with a
 *  finger in a how-to and during a set, where a drag never counts as a tap. Off, or on a
 *  device too slow for it: the stick figure. The browser here draws without a graphics
 *  chip, so the tests ask for 3D by name (`alpeak.figures`). */
import type { APIRequestContext, Locator } from '@playwright/test'

import { API_URL } from './env'
import { expect, onboard, skipLighter, startWorkout, tab, test, workoutToday, type Page } from './fixtures'
import { HAND, bodyAt, lift, samples } from '../src/figure/lift'
import { add, len, sub, type V3 } from '../src/figure/vec'
import { camera, scene } from '../src/figure/scene'
import { FIGURES, SECOND_ANGLE } from '../src/figure/variants'

const everyone = async (request: APIRequestContext, mode: 'on' | 'off' | null) =>
  expect((await request.put(`${API_URL}/debug/features/new_look`, { data: { mode } })).ok()).toBeTruthy()

test.afterEach(async ({ request }) => everyone(request, null))

async function open(page: Page, figures: 'solid' | 'flat') {
  await page.addInitScript((f) => localStorage.setItem('alpeak.figures', f), figures)
  await onboard(page)
  await tab(page, 'Today').click()
}

const picture = (canvas: Locator) => canvas.evaluate((c) => (c as HTMLCanvasElement).toDataURL())
/** Something is drawn on it. */
const drawn = (canvas: Locator) => expect.poll(() => canvas.evaluate((c) => {
  const { width, height } = c as HTMLCanvasElement
  return width > 0 && (c as HTMLCanvasElement).getContext('2d')!.getImageData(0, 0, width, height).data.some((x) => x > 0)
}), { timeout: 15_000 }).toBe(true)

async function drag(page: Page, on: Locator, dx: number) {
  const b = (await on.boundingBox())!
  const x = b.x + b.width / 2, y = b.y + b.height / 2
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x + dx, y, { steps: 4 })
  await page.mouse.up()
}

test('the list shows stills, and a how-to turns under the finger', async ({ page, request }) => {
  test.slow()
  await everyone(request, 'on')
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await open(page, 'solid')
  await page.getByRole('button', { name: /details$/ }).first().click()
  const row = page.getByRole('dialog').getByRole('button', { name: /^How to do / }).filter({ has: page.locator('canvas') }).first()
  await drawn(row.locator('canvas'))
  // Nothing lifted yet: the weights are first guesses.
  await expect(page.locator('.wo-kg').first()).toHaveText(/^~\d+(\.\d+)? kg( each)?$/)
  await row.click()

  const figure = page.getByTestId('how-to-figure')
  const canvas = figure.locator('canvas')
  await drawn(canvas)
  // Less motion asked for: it waits, and stays where a finger leaves it.
  await expect(figure.getByRole('button', { name: 'Play' })).toBeVisible()
  const before = await picture(canvas)
  await drag(page, canvas, 90)
  await expect.poll(() => picture(canvas)).not.toBe(before)
  const turned = await picture(canvas)
  await figure.getByRole('button', { name: 'Play' }).click()
  await expect(figure.getByRole('button', { name: 'Pause' })).toBeVisible()
  // Without a graphics chip a frame takes a second or more, and it holds still before it moves.
  await expect.poll(() => picture(canvas), { timeout: 15_000 }).not.toBe(turned)
})

test('during a set a drag turns the figure, and a tap opens the how-to', async ({ page, request }) => {
  test.slow()
  await everyone(request, 'on')
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await open(page, 'solid')
  await workoutToday(page)
  await startWorkout(page)
  await skipLighter(page)
  const canvas = page.getByTestId('live-workout').locator('.live-fig canvas')
  await drawn(canvas)
  const before = await picture(canvas)
  await drag(page, canvas, 90)
  await expect.poll(() => picture(canvas)).not.toBe(before)
  await expect(page.getByTestId('how-to')).toHaveCount(0)
  await canvas.click()
  await expect(page.getByTestId('how-to')).toBeVisible()
})

test('a device that cannot draw it keeps the stick figure', async ({ page, request }) => {
  await everyone(request, 'on')
  await open(page, 'flat')
  await page.getByRole('button', { name: /details$/ }).first().click()
  const row = page.getByRole('dialog').getByRole('button', { name: /^How to do / }).filter({ has: page.locator('svg.fig-thumb') }).first()
  await row.click()
  await expect(page.getByTestId('how-to-figure').locator('.fig-head').first()).toBeVisible()
})

test('off: the stick figure, and the screens as they were', async ({ page, request }) => {
  await everyone(request, 'off')
  await open(page, 'solid')
  await page.getByRole('button', { name: /details$/ }).first().click()
  await expect(page.locator('svg.fig-thumb').first()).toBeVisible()
  await expect(page.locator('.sheet.look, canvas')).toHaveCount(0)
})

test('every movement stands up in 3D: limbs keep their length, nothing goes through the floor', () => {
  const found: Record<string, string[]> = {}
  for (const [id, m] of Object.entries(FIGURES)) {
    const l = lift(id, m, SECOND_ANGLE[id])
    const limbs: Record<string, number[]> = {}
    const wrong = new Set<string>()
    for (const t of samples(m, 6)) {
      const { j, hand } = bodyAt(l, t)
      for (const [k, p] of Object.entries(j) as [string, V3][]) {
        if (!p.every(Number.isFinite)) wrong.add(`${k} is nowhere`)
        else if (p[1] < -3) wrong.add(`${k} is under the floor`)
      }
      for (const s of ['N', 'F'] as const) {
        for (const [a, b] of [['shoulder', 'elbow'], ['elbow', 'hand'], ['hip', 'knee'], ['knee', 'ankle']] as const) {
          // The hand bends at the wrist, so the forearm ends there.
          const end = b === 'hand' ? add(j[`hand${s}`], hand[s], -HAND) : j[`${b}${s}`];
          (limbs[`${a} to ${b} ${s}`] ??= []).push(len(sub(j[`${a}${s}`], end)))
        }
      }
    }
    for (const [k, xs] of Object.entries(limbs)) if (Math.max(...xs) - Math.min(...xs) > 1.5) wrong.add(`${k} changes length`)
    if (wrong.size) found[id] = [...wrong]
  }
  expect(found).toEqual({})
})

test('a figure that moves is seen to move', () => {
  // Held in place: that's the exercise.
  const HELD = ['standing_quad_stretch', 'wall_push_hold']
  // The largest move of any joint, as a part of the picture's height.
  const shown = Object.entries(FIGURES).filter(([, m]) => m.frames.length > 1 && !m.turns && !m.wrists && !m.grasp && !m.palms).map(([id, m]) => {
    const s = scene(id, m, SECOND_ANGLE[id]), bodies = samples(m, 12).map((t) => bodyAt(s.lift, t).j)
    const joints = Object.keys(bodies[0]) as (keyof (typeof bodies)[0])[]
    const far = Math.max(...joints.flatMap((k) => bodies.flatMap((a) => bodies.map((b) => Math.hypot(a[k][0] - b[k][0], a[k][1] - b[k][1], a[k][2] - b[k][2])))))
    return { id, part: far / (2 * camera(s, s.yaw, 1, false, true).half) }
  })
  expect(shown.filter((f) => f.part < 0.03).map((f) => f.id).sort()).toEqual(HELD)
})
