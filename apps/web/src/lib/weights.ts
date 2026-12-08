import type { Prescription } from '../types'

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
