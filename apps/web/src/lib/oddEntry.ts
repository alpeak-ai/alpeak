/** A weight or rep count that looks mistyped (14 kg typed as 140, 10 reps as 100), checked
 *  before a set is logged: the next workouts' weights are set from what is logged, so a
 *  slip of the finger would carry into them. The app only asks; the athlete's answer wins
 *  (they may really have gone that heavy). */

/** How far from what was expected a number must be to ask: a real jump in one workout
 *  stays well inside both (a first guess of 10 kg that was really 20 kg is 2x), while a
 *  slipped or doubled digit lands outside (14 -> 140 is 10x, 14 -> 41 is ~3x). */
const RATIO = 2.5
/** ...and by at least this much, so small numbers (2 kg to 5 kg) never ask. */
const MIN_KG_GAP = 10
const MIN_REPS_GAP = 10

/** Which of the two numbers looks mistyped, compared with what was expected (`was`: the
 *  same exercise's set just before, else last time's or the planned numbers), or null. Fewer
 *  reps never ask: missing reps is real life, not a typo. */
export function oddEntry(
  now: { kg: number | null; reps: number | null },
  was: { kg: number | null; reps: number | null },
): 'kg' | 'reps' | null {
  const far = (a: number, b: number, gap: number) => Math.abs(a - b) >= gap && (a >= b * RATIO || a * RATIO <= b)
  if (now.kg != null && now.kg > 0 && was.kg != null && was.kg > 0 && far(now.kg, was.kg, MIN_KG_GAP)) return 'kg'
  if (now.reps != null && was.reps != null && was.reps > 0 && now.reps > was.reps && far(now.reps, was.reps, MIN_REPS_GAP)) return 'reps'
  return null
}
