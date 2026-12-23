/** The moving figures on exercise how-tos (src/figure): every movement passes the body
 *  checks (knees bend one way, nothing goes through the floor, planted feet stay put), and
 *  every usual exercise either has a figure or says why not. Most of the rest of the
 *  catalog gets a variant (variants.ts); the others show the written steps only. Runs without the browser. */
import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'

import { problems } from '../src/figure/check'
import { MOVEMENTS } from '../src/figure/movements'
import { FIGURES, NO_FIGURE, SECOND_ANGLE, VARIANTS } from '../src/figure/variants'

const curated = JSON.parse(readFileSync(new URL('../../../packages/exercise-db/curated_exercises.json', import.meta.url), 'utf8')) as { id: string }[]
const catalog = JSON.parse(readFileSync(new URL('../../../packages/exercise-db/seed_exercises.json', import.meta.url), 'utf8')) as { id: string; instructions: string[] }[]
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
