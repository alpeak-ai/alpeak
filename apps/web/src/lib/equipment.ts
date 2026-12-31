import { t } from '@lingui/core/macro'
import { formatNumber } from '../i18n'
import type { Prescription } from '../types'

const NAMES = (): Record<string, string> => ({
  barbell: t`Barbell`,
  'ez bar': t`EZ bar`,
  cable: t`Cable machine`,
  machine: t`Machine`,
  bench: t`Bench`,
  'hyperextension bench': t`Back extension bench`,
  box: t`Box`,
  chair: t`Chair`,
  bands: t`Resistance band`,
  'pull-up bar': t`Pull-up bar`,
  'low bar': t`Low bar`,
  'dip bars': t`Dip bars`,
  'weight plate': t`Weight plate`,
  'medicine ball': t`Medicine ball`,
  'exercise ball': t`Exercise ball`,
  'rings or straps': t`Rings or straps`,
  'ab wheel': t`Ab wheel`,
  sliders: t`Sliders`,
})

/** What an exercise takes, to have at hand before starting it: "2 × 12 kg dumbbells · Bench";
 *  '' when it takes nothing. `kg`: the weight of the set to come, said where a set's own words
 *  ("12 kg × 10") leave a doubt: each of two weights, or the bar with its plates. */
export function toHaveReady(p: Prescription, kg: number | null): string {
  const names = NAMES()
  const n = kg ? formatNumber(kg) : null
  return (p.equipment ?? []).flatMap((kind) => {
    if (kind === 'dumbbell') return p.one_implement ? t`1 dumbbell` : n ? t`2 × ${n} kg dumbbells` : t`2 dumbbells`
    if (kind === 'kettlebell') return p.one_implement ? t`1 kettlebell` : n ? t`2 × ${n} kg kettlebells` : t`2 kettlebells`
    if (kind === 'barbell' && n) return t`Barbell, ${n} kg in total`
    return names[kind] ?? []
  }).join(' · ')
}
