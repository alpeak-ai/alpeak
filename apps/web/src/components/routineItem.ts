import { plural, t } from '@lingui/core/macro'
import { smaller, type Movement } from '../figure/skeleton'
import type { RoutineItem } from '../types'

/** How far the gentle version goes, for the ones whose words say to go less far: the picture
 *  must not show more than the words ask. */
const LESS_FAR: Record<string, number> = {
  wall_slide: 0.15, shoulder_rolls: 0.6, seated_trunk_turns: 0.5, reach_table: 0.6, seated_chest_opener: 0.5,
  neck_turns: 0.5, standing_side_bend: 0.5, seated_side_bend: 0.5, supported_squat: 0.4, butt_lift_bridge: 0.5,
  look_turn: 0.5, sit_tall: 0.5,
}

/** The figure of an exercise as they do it today. */
export const shownAs = (i: RoutineItem, m: Movement): Movement =>
  i.gentle && LESS_FAR[i.exercise_id] ? smaller(m, LESS_FAR[i.exercise_id]) : m

/** "8 slow reps, each side", "30 s", "In your own time". */
export function dose(i: RoutineItem): string {
  if (i.own_time) return t`In your own time`
  const { reps, seconds } = i
  const one = reps ? plural(reps, { one: '# slow rep', other: '# slow reps' }) : t`${seconds} s`
  const side = i.sides ? t`${one} each side` : one
  const { rounds } = i
  return rounds > 1 ? t`${rounds} × ${side}` : side
}
