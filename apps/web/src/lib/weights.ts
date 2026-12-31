import { useState } from 'react'
import { t } from '@lingui/core/macro'
import { formatNumber } from '../i18n'
import type { Prescription } from '../types'
import { useFeature } from './features'
import { isTimed } from './plan'

/** Where a swap option would start ("14 kg per dumbbell", "a 14 kg dumbbell", "67.5 kg"):
 *  its first guess, said the way the weight is picked up (`one`: a single implement). */
export function guessLabel(kg: number, per?: Prescription['load_per'], one?: boolean): string {
  const n = formatNumber(kg)
  if (one && per === 'dumbbell') return t`a ${n} kg dumbbell`
  if (one && per === 'kettlebell') return t`a ${n} kg kettlebell`
  if (per === 'dumbbell') return t`${n} kg per dumbbell`
  if (per === 'kettlebell') return t`${n} kg per kettlebell`
  if (per === 'side') return t`${n} kg per side`
  return t`${n} kg`
}

/** The unit next to a weight where there's little room: "kg each" for a pair, "kg per side"
 *  when each arm pulls its own stack, else "kg". */
export function kgUnit(p: Pick<Prescription, 'load_per' | 'one_implement'>): string {
  if (p.load_per === 'side') return t`kg per side`
  return p.load_per && !p.one_implement ? t`kg each` : t`kg`
}

/** One step up or down on the weight, as the equipment comes: the next kettlebell size,
 *  1 kg on light dumbbells and 2 kg from 10 kg, 2.5 kg on a bar, machine or cable (a small
 *  plate pair or the next pin on most stacks). Typing a weight still takes any number. */
export function weightStep(p: Prescription, kg: number): number {
  if (p.load_per === 'kettlebell') return kg < 16 ? 2 : 4
  if (p.load_per === 'dumbbell') return kg < 10 ? 1 : 2
  return 2.5
}

/** How far a "too light" or "too heavy" first set moves the sets after it: about a tenth
 *  of the weight, in whole steps, at least one step. */
export function fitStep(p: Prescription, kg: number): number {
  const step = weightStep(p, kg)
  return Math.max(step, Math.round((kg * 0.1) / step) * step)
}


/** Whether an exercise shows its weight box, on the live workout and the log screen: always
 *  on weighted work, and on bodyweight work once it has a weight or "Add weight" was tapped
 *  (it stays while the number is cleared to type another). */
export function useWeightBox() {
  const offered = useFeature('add_weight')
  const [opened, setOpened] = useState<string[]>([])
  return (p: Prescription, kg: string) => {
    const shown = !isTimed(p) && (kg !== '' || p.needs_weight === true || opened.includes(p.exercise_id))
    return {
      shown,
      canAdd: offered && !shown && !isTimed(p) && p.can_add_weight === true,
      open: () => setOpened((xs) => (xs.includes(p.exercise_id) ? xs : [...xs, p.exercise_id])),
    }
  }
}
