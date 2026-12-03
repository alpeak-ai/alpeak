/** The moving figures on exercise how-tos (src/figure): every movement passes the body
 *  checks (knees bend one way, nothing goes through the floor, planted feet stay put), and
 *  every usual exercise either has a figure or says why not. Runs without the browser. */
import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'

import { problems } from '../src/figure/check'
import { MOVEMENTS, NO_FIGURE } from '../src/figure/movements'

const curated = JSON.parse(readFileSync(new URL('../../../packages/exercise-db/curated_exercises.json', import.meta.url), 'utf8')) as { id: string }[]
const known = new Set(
  (JSON.parse(readFileSync(new URL('../../../packages/exercise-db/seed_exercises.json', import.meta.url), 'utf8')) as { id: string }[]).map((e) => e.id),
)

test('every figure moves like a body can', () => {
  const found = Object.fromEntries(Object.entries(MOVEMENTS).map(([id, m]) => [id, problems(m)]).filter(([, p]) => p.length))
  expect(found).toEqual({})
})

test('every usual exercise has a figure or a reason it has none', () => {
  const missing = curated.map((e) => e.id).filter((id) => !(id in MOVEMENTS) && !(id in NO_FIGURE))
  expect(missing).toEqual([])
  const both = Object.keys(NO_FIGURE).filter((id) => id in MOVEMENTS)
  expect(both).toEqual([])
})

test('figures are only for exercises that exist', () => {
  expect(Object.keys(MOVEMENTS).filter((id) => !known.has(id))).toEqual([])
})
