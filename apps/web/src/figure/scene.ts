/** One movement ready to draw in 3D: the body at any moment, and where the camera stands so
 *  the whole movement stays in the picture however it is turned. */
import { FLOOR, loopLength, travelled, type Movement } from './skeleton'
import { SIDES, add, bodyAt, lift, mid, samples, sub, unit, type Lift, type V3 } from './lift'
import { bodyParts, things } from './shapes'
import type { Renderer, View } from './gl'

export interface Scene {
  lift: Lift
  low: number
  centre: V3
  /** Points the picture has to hold: every joint through the whole loop. */
  cloud: V3[]
  /** Where the camera starts. */
  yaw: number
}

export const PITCH = 0.1

/** `only`: a still of that one moment, so the camera can come as close as it allows. */
export function scene(id: string, movement: Movement, second?: Movement, only?: number): Scene {
  const l = lift(id, movement, second)
  const cloud: V3[] = []
  let low = 99
  const holds = (movement.props ?? []).some((p) => 'hand' in p)
  // The plate faces the feet: seen from the head's side, it doesn't hide them.
  const footplate = (movement.props ?? []).find((p) => p.kind === 'footplate')
  const rail = footplate?.kind === 'footplate' && footplate.rail?.[1]
  if (rail) cloud.push([rail[0] - 130, FLOOR - rail[1], 0])
  const times = loopLength(movement) ? samples(movement, 10) : [0]
  for (const t of times) {
    const { j } = bodyAt(l, t)
    for (const s of SIDES) low = Math.min(low, j[`hand${s}`][1])
  }
  for (const t of only === undefined ? times : [only]) {
    const { j } = bodyAt(l, t)
    cloud.push(...Object.values(j))
    // Room for what the feet push and the hands hold.
    if (footplate) for (const g of [1, -1]) cloud.push(add(mid(j.ankleN, j.toeN), unit(sub(j.toeN, j.ankleN)), 21 * g))
    if (l.bar === 'across') for (const g of [1, -1]) for (const y of [-15, 15]) cloud.push(add(mid(j.handN, j.handF), [0, y, 54 * g]))
    else if (holds) for (const s of SIDES) for (const y of [-10, 14]) cloud.push(add(j[`hand${s}`], [0, y, 0]))
  }
  const centre = (i: 0 | 2) => (Math.min(...cloud.map((p) => p[i])) + Math.max(...cloud.map((p) => p[i]))) / 2
  const front = movement.view === 'front'
  const facesWall = (movement.props ?? []).some((p) => p.kind === 'wall' && p.x > 130)
  return { lift: l, low, centre: [centre(0), 0, centre(2)], cloud, yaw: front ? -1.12 : footplate || facesWall ? 0.5 : -0.6 }
}

/** The camera for a picture `aspect` times as wide as it is high. `turns`: it stands far
 *  enough back for every side, so the figure keeps its size while a finger turns it. */
export function camera(s: Scene, yaw: number, aspect: number, dark: boolean, turns: boolean): Omit<View, 'gone'> {
  const c = Math.cos(yaw), n = Math.sin(yaw), cp = Math.cos(PITCH), sp = Math.sin(PITCH)
  let wide = 0, top = -1e9, bottom = 1e9
  for (const p of s.cloud) {
    const x = p[0] - s.centre[0], z = p[2] - s.centre[2]
    wide = Math.max(wide, turns ? Math.hypot(x, z) : Math.abs(x * c + z * n))
    const y = p[1] * cp + (x * n - z * c) * sp
    top = Math.max(top, y); bottom = Math.min(bottom, y)
  }
  const half = Math.max((top - bottom) / 2 + 18, (wide + 17) / aspect, 58)
  return { centre: [s.centre[0], (top + bottom) / 2 + 1, s.centre[2]], half, yaw, pitch: PITCH, dark }
}

/** Draw the movement `t` seconds in, `w` by `h` pixels. */
export function drawScene(r: Renderer, s: Scene, t: number, yaw: number, w: number, h: number, dark: boolean, turns = false): void {
  const body = bodyAt(s.lift, t)
  r.draw(w, h, bodyParts(body, s.lift), things(body, s.lift, s.low), { ...camera(s, yaw, w / h, dark, turns), gone: s.lift.movement.travel ? travelled(s.lift.movement, t) : null })
}
