/** The figure celebrating at the end of a workout: arms up, then a little jump, again and
 *  again while the summary is open. Front view; see skeleton.ts for the angle convention. */
import type { Limb, Movement, Pose, Pt } from './skeleton'

const A = (a: number, b: number): Limb => ({ a: [a, b] })
const at = (hip: Pt, legN: Limb, legF: Limb, armN: Limb, armF: Limb): Pose =>
  ({ hip, torso: 0, legN, legF, armN, armF })

const STRAIGHT_N = A(184, 180)
const STRAIGHT_F = A(176, 180)
const ARMS_UP_N = A(322, 334)
const ARMS_UP_F = A(38, 26)

export const CHEER: Movement = {
  view: 'front',
  box: [-34, -70, 328, 252],
  work: [],
  ghost: null,
  // Arms up and held, a dip, the jump, and back down into arms up.
  hold: [2.0, 0, 0.05, 0],
  move: [0.3, 0.28, 0.2, 0.26],
  frames: [
    at([130, 88], STRAIGHT_N, STRAIGHT_F, ARMS_UP_N, ARMS_UP_F),
    at([130, 88], STRAIGHT_N, STRAIGHT_F, A(316, 330), A(44, 30)),
    at([130, 99], A(200, 166), A(160, 194), A(204, 192), A(156, 168)),
    at([130, 70], A(182, 182), A(178, 178), A(328, 340), A(32, 20)),
  ],
}
