import { plural, t } from '@lingui/core/macro'
import type { RoutineItem } from '../types'

/** "8 slow reps, each side", "30 s", "In your own time". */
export function dose(i: RoutineItem): string {
  if (i.own_time) return t`In your own time`
  const { reps, seconds } = i
  const one = reps ? plural(reps, { one: '# slow rep', other: '# slow reps' }) : t`${seconds} s`
  const side = i.sides ? t`${one} each side` : one
  const { rounds } = i
  return rounds > 1 ? t`${rounds} × ${side}` : side
}
