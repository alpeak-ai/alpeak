/** The moving figures on exercise how-tos (src/figure): every movement passes the body
 *  checks (knees bend one way, nothing goes through the floor, planted feet stay put), and
 *  every usual exercise either has a figure or says why not. Most of the rest of the
 *  catalog gets a variant (variants.ts); the others show the written steps only. Runs without the browser. */
import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'

import { problems } from '../src/figure/check'
import { bodyAt, len, lift, samples, sub } from '../src/figure/lift'
import { MOVEMENTS } from '../src/figure/movements'
import { loopLength, type Palm } from '../src/figure/skeleton'
import { FIGURES, NO_FIGURE, SECOND_ANGLE, VARIANTS } from '../src/figure/variants'

const curated = JSON.parse(readFileSync(new URL('../../../packages/exercise-db/curated_exercises.json', import.meta.url), 'utf8')) as { id: string }[]
const catalog = JSON.parse(readFileSync(new URL('../../../packages/exercise-db/seed_exercises.json', import.meta.url), 'utf8')) as { id: string; category: string; instructions: string[]; grip: string | null }[]
const known = new Set(catalog.map((e) => e.id))

test('every figure moves like a body can', () => {
  const found = Object.fromEntries(Object.entries(FIGURES).map(([id, m]) => [id, problems(m)]).filter(([, p]) => p.length))
  expect(found).toEqual({})
})

test('every usual exercise has a figure or a reason it has none', () => {
  const missing = curated.map((e) => e.id).filter((id) => !(id in FIGURES) && !(id in NO_FIGURE))
  expect(missing).toEqual([])
  const both = Object.keys(NO_FIGURE).filter((id) => id in FIGURES)
  expect(both).toEqual([])
})

test('an exercise with a set to do has a figure to follow', () => {
  // Mobility, warm-ups and easy cardio are chosen by their figures or need none.
  const without = catalog.filter((e) => !(e.id in FIGURES) && ['strength', 'plyometrics'].includes(e.category)).map((e) => e.id)
  expect(without).toEqual(['finger_curls'])
})

test('side-on to a cable, both hands press the one handle straight out', () => {
  const m = FIGURES.pallof_press, l = lift('pallof_press', m)
  const near = bodyAt(l, 0).j, out = bodyAt(l, m.hold![0] + m.move![0]).j
  expect(out.handN[0] - near.handN[0]).toBeGreaterThan(40)
  // Together, in front of the middle of the chest, all the way.
  for (const j of [near, out]) {
    expect(j.handN[2] - j.handF[2]).toBeLessThan(12)
    expect(Math.abs(j.handN[2] + j.handF[2])).toBeLessThan(1)
  }
})

test('a twist turns the chest to both sides', () => {
  const m = FIGURES.russian_twist, l = lift('russian_twist', m)
  const sides = samples(m, 24).map((t) => bodyAt(l, t).j.handN[2])
  expect(Math.max(...sides)).toBeGreaterThan(20)
  expect(Math.min(...sides)).toBeLessThan(-15)
})

test('an exercise that goes somewhere has a figure that does too', () => {
  // These step out to the sides, which their front and side views can't travel along.
  const sideways = ['carioca_quick_step', 'monster_walk']
  const goes = catalog.filter((e) => e.id in FIGURES && /distance( or time)? set|keep walking|crawl forward/i.test(e.instructions.join(' '))).map((e) => e.id)
  expect(goes).toContain('bodyweight_walking_lunge')
  expect(goes.filter((id) => !FIGURES[id].travel && !sideways.includes(id))).toEqual([])
})

test('figures are only for exercises that exist', () => {
  expect(Object.keys(FIGURES).filter((id) => !known.has(id))).toEqual([])
})

test('a variant never replaces a hand-drawn figure', () => {
  expect(Object.keys(VARIANTS).filter((id) => id in MOVEMENTS)).toEqual([])
})

test('a second angle moves like a body can and stays in step with its main figure', () => {
  const found = Object.fromEntries(Object.entries(SECOND_ANGLE).map(([id, m]) => {
    const main = FIGURES[id]
    const timing = !main ? ['no main figure'] : m.frames.length !== main.frames.length || String(m.move) !== String(main.move) || String(m.hold) !== String(main.hold) ? ['timing differs from the main figure'] : []
    return [id, [...problems(m), ...timing]]
  }).filter(([, p]) => p.length))
  expect(found).toEqual({})
})

/** How the figure may hold on for each grip the how-to puts in words (packages/exercise-db/grips.py). */
const HOLDS: [RegExp, Palm[]][] = [
  [/^over_|^palms?_(forward|feet|legs|down)$/, ['over', 'down']],
  [/^under_|^palms?_(up|curl|you|head)$/, ['under', 'open']],
  // Arms opening to the sides keep the palms facing each other, or the body.
  [/^palms?_(together|in|side)$/, ['neutral', 'fly', 'raise']],
]

test('the figure holds on the way the how-to says, and a bar never goes without a word on it', () => {
  const found: Record<string, string> = {}
  for (const { id, grip } of catalog) {
    const m = FIGURES[id]
    if (!m) continue
    const l = lift(id, m, SECOND_ANGLE[id]), turns = m.palms
    if (!grip) {
      const rests = m.frames.every((f) => f.armN.out) || m.view === 'front' || !m.work.some((w) => w !== 'thighs' && w !== 'shins')
      if (l.onBar && !l.oneInTwo && l.bar !== 'behind' && l.bar !== 'ahead' && !rests) found[id] = 'the how-to says nothing about the grip'
    } else if (grip.startsWith('turn_') !== !!turns) found[id] = `says ${grip}, but the palms ${turns ? 'turn' : 'stay'}`
    else if (turns) { if (turns.length !== m.frames.length) found[id] = 'palms needs one for each frame' }
    else if (grip === 'mixed') { if (l.palms?.N === l.palms?.F) found[id] = 'both hands the same way' }
    else if (!l.palms || !HOLDS.find(([key]) => key.test(grip))?.[1].includes(l.palms.N)) found[id] = `says ${grip}, holds ${l.palms?.N}`
  }
  expect(found).toEqual({})
})

test('an exercise done sitting is drawn sitting', () => {
  const found = catalog.filter((e) => e.id in FIGURES && /^Sit\b(?! or| down)/.test(e.instructions[0]) && FIGURES[e.id].frames.every((f) => f.hip[1] < 100))
  expect(found.map((e) => e.id)).toEqual([])
})

test('a wide grip is wider than the usual one, and the hands stay where they are on the bar', () => {
  const width = (id: string) => {
    const l = lift(id, FIGURES[id], SECOND_ANGLE[id])
    const all = samples(FIGURES[id], 8).map((t) => { const { j } = bodyAt(l, t); return j.handN[2] - j.handF[2] })
    expect(Math.max(...all) - Math.min(...all), id).toBeLessThan(1.5)
    return Math.min(...all)
  }
  expect(width('wide_grip_lat_pulldown')).toBeGreaterThan(width('lat_pulldown') + 12)
  expect(width('wide_grip_rear_pull_up')).toBeGreaterThan(width('pull_up') + 12)
  expect(width('wide_grip_barbell_bench_press')).toBeGreaterThan(width('barbell_bench_press') + 12)
})

test('the palms turn over in an Arnold press', () => {
  const m = FIGURES.arnold_dumbbell_press, l = lift('arnold_dumbbell_press', m)
  // The right thumb points out to the right with the palms facing you, and in at the top.
  expect(bodyAt(l, 0).thumb.N[2]).toBeGreaterThan(0.7)
  expect(bodyAt(l, m.hold![0] + m.move![0]).thumb.N[2]).toBeLessThan(-0.7)
})

test('a wrist curl lifts the weight with the wrists alone', () => {
  const curls = Object.entries(FIGURES).filter(([id, m]) => /wrist_curl/.test(id) && m.wrists)
  expect(curls.length).toBeGreaterThan(10)
  for (const [id, m] of curls) {
    const l = lift(id, m), low = bodyAt(l, 0), high = bodyAt(l, m.hold![0] + m.move![0])
    expect(high.j.handN[1], id).toBeGreaterThan(low.j.handN[1] + 1)
    expect(high.j.elbowN, id).toEqual(low.j.elbowN)
  }
})

test('a bar taken to the shoulders or overhead goes up close to the body, slowly enough to follow', () => {
  const found: Record<string, string[]> = {}
  const ids = Object.entries(FIGURES).filter(([id, m]) => /jerk|clean(?!_deadlift)|snatch(?!_deadlift)|log_lift|push_press|bradford|press_behind_neck|front_squat/.test(id) && m.props?.some((p) => p.kind === 'barbell')).map(([id]) => id)
  expect(ids).toContain('split_jerk')
  expect(ids.length).toBeGreaterThan(25)
  for (const id of ids) {
    const m = FIGURES[id], l = lift(id, m), n = 200, step = loopLength(m) / n
    let was = bodyAt(l, 0).j, away = 0, fastest = 0, inward = 99
    for (let i = 1; i <= n; i++) {
      const { j } = bodyAt(l, i * step)
      away = Math.max(away, Math.abs(j.handN[0] - j.neck[0]))
      inward = Math.min(inward, j.elbowN[2])
      for (const k of ['handN', 'elbowN'] as const) fastest = Math.max(fastest, len(sub(j[k], was[k])) / step)
      was = j
    }
    const wrong = [away > 25 && `the bar swings ${away.toFixed(0)} away`, inward < 2 && 'the arms cross', fastest > 800 && `an arm moves at ${fastest.toFixed(0)} a second`].filter((w) => w !== false)
    if (wrong.length) found[id] = wrong
  }
  expect(found).toEqual({})
})
