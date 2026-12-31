/** One movement ready to draw in 3D: the body at any moment, and where the camera stands so
 *  the whole movement stays in the picture however it is turned. */
import { FLOOR, loopLength, frameTime, restTime, travelled, type Movement } from './skeleton'
import { HAND, SIDES, bodyAt, lift, samples, type Lift } from './lift'
import { add, cross, mid, mul, sub, unit, type V3 } from './vec'
import { bodyParts, handParts, things } from './shapes'
import type { Renderer, View } from './gl'

export interface Scene {
  lift: Lift
  low: number
  centre: V3
  /** Points the picture has to hold: every joint through the whole loop. */
  cloud: V3[]
  /** Where the camera starts. */
  yaw: number
  /** Shown from near: only the moving part has to fit. */
  near: boolean
  /** How far from above it is seen: hands more, the way their owner sees them. */
  pitch: number
}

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
  const near = only === undefined && movement.near
  for (const t of only === undefined ? times : [only]) {
    const { j } = bodyAt(l, t)
    if (near) {
      cloud.push(...(near === 'hands' ? [j.handN, j.handF] : [j.head, j.neck, j.shoulderN, j.shoulderF, j.elbowN, j.elbowF]))
      // Sitting, with what they sit on and where the hands rest.
      if (near === 'shoulders' && movement.props) cloud.push(j.hip, j.handN, j.handF)
      continue
    }
    cloud.push(...Object.values(j))
    // Room for what the feet push and the hands hold.
    if (footplate) for (const g of [1, -1]) cloud.push(add(mid(j.ankleN, j.toeN), unit(sub(j.toeN, j.ankleN)), 21 * g))
    if (l.bar === 'across') for (const g of [1, -1]) for (const y of [-15, 15]) cloud.push(add(mid(j.handN, j.handF), [0, y, 54 * g]))
    else if (holds) for (const s of SIDES) for (const y of [-10, 14]) cloud.push(add(j[`hand${s}`], [0, y, 0]))
  }
  // Side-on to a cable: seen more from the front, with the cable out to the side.
  const cable = (movement.props ?? []).find((p) => p.kind === 'cable')
  const sideOn = cable?.kind === 'cable' && cable.aside
  if (sideOn) cloud.push([cable.from[0] - 130, FLOOR - cable.from[1], sideOn])
  const centre = (i: 0 | 2) => (Math.min(...cloud.map((p) => p[i])) + Math.max(...cloud.map((p) => p[i]))) / 2
  const front = movement.view === 'front'
  const facesWall = (movement.props ?? []).some((p) => p.kind === 'wall' && p.x > 130)
  return { lift: l, low, centre: [centre(0), 0, centre(2)], cloud, near: !!near, pitch: near === 'hands' ? 0.5 : 0.1, yaw: front ? -1.12 : sideOn ? -1 : footplate || facesWall ? 0.5 : -0.6 }
}

/** The camera for a picture `aspect` times as wide as it is high. `turns`: it stands far
 *  enough back for every side, so the figure keeps its size while a finger turns it. */
export function camera(s: Scene, yaw: number, aspect: number, dark: boolean, turns: boolean): Omit<View, 'gone'> {
  const c = Math.cos(yaw), n = Math.sin(yaw), cp = Math.cos(s.pitch), sp = Math.sin(s.pitch)
  let wide = 0, top = -1e9, bottom = 1e9
  for (const p of s.cloud) {
    const x = p[0] - s.centre[0], z = p[2] - s.centre[2]
    wide = Math.max(wide, turns ? Math.hypot(x, z) : Math.abs(x * c + z * n))
    const y = p[1] * cp + (x * n - z * c) * sp
    top = Math.max(top, y); bottom = Math.min(bottom, y)
  }
  const half = Math.max((top - bottom) / 2 + 18, (wide + 17) / aspect, s.near ? 0 : 58)
  return { centre: [s.centre[0], (top + bottom) / 2 + 1, s.centre[2]], half, yaw, pitch: s.pitch, dark, near: s.near }
}

/** Draw the movement `t` seconds in, `w` by `h` pixels. */
export function drawScene(r: Renderer, s: Scene, t: number, yaw: number, w: number, h: number, dark: boolean, turns = false): void {
  const body = bodyAt(s.lift, t)
  r.draw(w, h, bodyParts(body, s.lift), things(body, s.lift, s.low), { ...camera(s, yaw, w / h, dark, turns), gone: s.lift.movement.travel ? travelled(s.lift.movement, t) : null })
}

/** While the palms turn: is the hand at the bottom of the movement, at the top, or in between? */
export function handEnd({ lift }: Scene, t: number): 'low' | 'high' | null {
  if (!lift.movement.palms) return null
  const heights = lift.movement.frames.map((_, i) => bodyAt(lift, frameTime(lift.movement, i)).j.handN[1])
  const low = Math.min(...heights), room = Math.max(...heights) - low
  if (room < 20) return null
  const at = (bodyAt(lift, t).j.handN[1] - low) / room
  return at < 0.1 ? 'low' : at > 0.9 ? 'high' : null
}

/** The near hand up close, seen as the person does with their arms up or out in front: an
 *  overhand grip shows the back of the hand, an underhand one the fingers, whichever way the
 *  arm points. Palms facing each other are seen from a little to the side. */
export function drawGrip(r: Renderer, s: Scene, t: number, w: number, h: number, dark: boolean): void {
  const body = bodyAt(s.lift, t), m = s.lift.movement, palms = s.lift.palms?.N
  // While the palms turn or the wrist bends the viewer stays put, so it's the hand that is seen moving.
  const { j, right, hand } = m.palms || m.wrists ? bodyAt(s.lift, restTime(m)) : body
  const wrist = add(j.handN, hand.N, -HAND), reach = unit(sub(wrist, j.elbowN))
  // A wrist that bends is seen from the side, the room's way up: the hand comes up and goes down.
  const from = unit(m.wrists ? add(add(right, reach, reach[1] < -0.85 ? 0 : 0.75), [0, 1, 0], 0.45)
    : add(add(cross(right, reach), reach, -0.45), right, m.palms || palms === 'over' || palms === 'under' ? -0.4 : 1.1))
  // The bench, the seat, plates and what stands around would only hide the hand.
  const held = things(body, s.lift, s.low).filter((o) => o.shape === 'tube' ? o.size[0] < 8 : !o.stands)
  r.draw(w, h, handParts(body), held, {
    centre: m.wrists ? add(wrist, reach, 2) : add(body.j.handN, body.hand.N, -4), half: 17, yaw: Math.atan2(-from[0], from[2]), pitch: Math.asin(from[1]),
    top: m.wrists ? undefined : reach[1] < -0.85 ? mul(reach, -1) : reach, dark, gone: null,
  })
}
