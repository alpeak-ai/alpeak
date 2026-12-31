/** The 3D figure's shapes: a body built from soft parts that melt into each other (gl.ts
 *  does the melting), and the equipment around it. Made for this app from the joints alone;
 *  no outside models. */
import { FLOOR, type Joint, type Prop, type Pt } from './skeleton'
import { HAND, PLATE, SIDES, inside, sign, smooth, type Body3, type Lift } from './lift'
import { across, add, cross, dot, len, mid, mul, sub, unit, type V3 } from './vec'

/** Parts only melt into the ones they grow from (gl.ts JOINED): a hand resting on a thigh
 *  stays a hand on a thigh. */
export const SEG = { torso: 0, armN: 1, foreN: 2, armF: 3, foreF: 4, thighN: 5, shinN: 6, thighF: 7, shinF: 8, footN: 9, footF: 10 } as const
type Seg = (typeof SEG)[keyof typeof SEG]

/** Room for this many soft parts (12 numbers each) in the shader. */
export const MAX_PARTS = 60
/** The first `shade` parts are the big ones: the ones that cast shade. Those
 *  after the first `big` are fingers, drawn with fewer points. */
export interface Parts { data: Float32Array; count: number; shade: number; big: number }

/** 0 to 1: how much of the accent colour a part carries; SHOE: a shoe. */
const SHOE = 2
const paint = (seg: Seg, colour: number) => seg + (colour === SHOE ? 0.8 : colour * 0.4)

class Builder implements Parts {
  data = new Float32Array(MAX_PARTS * 12)
  count = 0
  shade = 0
  big = 0
  private put(...n: number[]) {
    if (this.count >= MAX_PARTS) return
    this.data.set(n, this.count++ * 12)
  }
  /** A limb-like part from a to b, `ra` thick at one end and `rb` at the other. */
  cone(seg: Seg, a: V3, b: V3, ra: number, rb: number, k: number, colour = 0) {
    this.put(...a, k, ...b, 0, ra, rb, -1, paint(seg, colour))
  }
  /** An egg: `r` along the axes u, v and u x v. */
  egg(seg: Seg, c: V3, u: V3, v: V3, r: V3, k: number, colour = 0) {
    const x = unit(u), y = unit(across(v, x)), z = cross(x, y)
    // Rotation matrix (columns x, y, z) to quaternion.
    const [m00, m11, m22] = [x[0], y[1], z[2]]
    const q = [1 + m00 - m11 - m22, 1 - m00 + m11 - m22, 1 - m00 - m11 + m22, 1 + m00 + m11 + m22]
    const i = q.indexOf(Math.max(...q)), s = 0.5 / Math.sqrt(q[i])
    const quat =
      i === 0 ? [q[0] * s, (x[1] + y[0]) * s, (z[0] + x[2]) * s, (y[2] - z[1]) * s]
      : i === 1 ? [(x[1] + y[0]) * s, q[1] * s, (y[2] + z[1]) * s, (z[0] - x[2]) * s]
      : i === 2 ? [(z[0] + x[2]) * s, (y[2] + z[1]) * s, q[2] * s, (x[1] - y[0]) * s]
      : [(y[2] - z[1]) * s, (z[0] - x[2]) * s, (x[1] - y[0]) * s, q[3] * s]
    this.put(...c, k, ...quat, ...r, paint(seg, colour))
  }
  /** A hand closed around a bar: the back of the hand on one side of it, the fingertips and
   *  the thumb over them on the other, so it shows which way the palm (`inside`) faces.
   *  `close`: seen from near, with every part of the fingers. */
  grip(seg: Seg, hand: V3, reach: V3, thumb: V3, inside: V3, close = false) {
    const at = (r: number, t: number, i: number): V3 => add(add(add(hand, reach, r), thumb, t), inside, i)
    this.egg(seg, at(-1.2, 0, -1.8), reach, thumb, [4.9, 4.1, 2.1], 1.6)
    for (const t of [-3, -1, 1, 3]) {
      if (!close) { this.cone(seg, at(3.1, t, -0.6), at(0, t, 2.3), 1.3, 1, 0.35); continue }
      this.cone(seg, at(0.6, t, -3), at(2.9, t, -1.2), 1.25, 1.15, 0.45)
      this.cone(seg, at(2.9, t, -1.2), at(2.3, t, 1.7), 1.15, 1.1, 0.35)
      this.cone(seg, at(2.1, t, 1.9), at(-1, t, 2.1), 1.1, 0.95, 0.35)
    }
    if (close) this.cone(seg, at(-3, 3, -0.6), at(-1.6, 3.6, 2.6), 1.5, 1.2, 0.8)
    this.cone(seg, close ? at(-1.6, 3.6, 2.6) : at(-2.6, 3.6, 0), at(0.4, 0.8, 3.4), close ? 1.2 : 1.5, 1, 0.5)
  }
}
/** Only the forearms and hands, to be seen from near. */
export function handParts(b: Body3): Parts {
  const p = new Builder()
  for (const s of SIDES) {
    const hand = b.j[`hand${s}`], elbow = b.j[`elbow${s}`], reach = b.hand[s], seg = SEG[`fore${s}`]
    p.cone(seg, elbow, add(hand, reach, -HAND), 4.4, 2.5, 2.5)
    p.grip(seg, hand, reach, b.thumb[s], inside(b.thumb[s], reach, s), true)
  }
  p.shade = p.big = p.count
  return p
}

export function bodyParts(b: Body3, l: Lift): Parts {
  const { j, up, front, right, low } = b
  const p = new Builder()
  const work = l.movement.work
  const K = work.includes('neck') ? 1 : 0, T = work.includes('torso') ? 1 : 0, L = work.includes('thighs') ? 1 : 0, S = work.includes('shins') ? 1 : 0
  const V = work.includes('waist') ? 1 : 0, U = work.includes('upperArms') ? 1 : 0, W = work.includes('forearms') ? 1 : 0
  const tall = len(sub(j.neck, j.hip)) / 54
  // Up the spine, which curves from the pelvis to the ribs when the body bends sideways.
  const spine = (u: number): V3 => unit(mid(low, up, smooth(4, 40, u)))
  const at = (u: number, f = 0, r = 0): V3 => {
    const k = u / 54, way = spine(u)
    const on = add(mid(j.hip, j.neck, k), sub(low, up), 27 * tall * k * (1 - k))
    return add(add(on, front, f), cross(front, way), r)
  }
  const t = SEG.torso
  // The hips stay with the legs when the chest turns.
  const beside = unit(sub(j.hipN, j.hipF)), ahead = cross(low, beside)

  const nod = unit(sub(j.head, j.neck))
  const face = unit(across(b.face, nod))
  const ear = cross(nod, face)
  const head = (u: number, f: number, r = 0): V3 => add(add(add(j.head, nod, u), face, f), ear, r)
  const props = l.movement.props ?? []
  const side = l.movement.view !== 'front'
  const limbs = SIDES.map((s) => {
    const g = sign(s)
    const hip = j[`hip${s}`], knee = j[`knee${s}`], ankle = j[`ankle${s}`], toe = j[`toe${s}`]
    const sh = j[`shoulder${s}`], elbow = j[`elbow${s}`], hand = j[`hand${s}`]
    const legDown = unit(sub(knee, hip)), shinDown = unit(sub(ankle, knee)), toes = unit(sub(toe, ankle))
    const armDown = unit(sub(elbow, sh)), wrist = add(hand, b.hand[s], -HAND), foreDown = unit(sub(wrist, elbow))
    return { s, g, hip, knee, ankle, sh, elbow, wrist, hand, legDown, shinDown, toes, armDown, foreDown, sole: unit(across(shinDown, toes)) }
  })

  // Folded at the hips, the pelvis turns part of the way with the legs, and the lower back
  // rounds between it and the ribs. `fold`: 0 standing tall, 1 bent at a right angle or more.
  const legs = unit(mid(limbs[0].legDown, limbs[1].legDown))
  const bent = Math.max(0, dot(legs, ahead)), fold = smooth(0, 1, bent)
  const turn = 0.45 * Math.atan2(bent, Math.max(-dot(legs, up), 0.2))
  const pUp = add(mul(low, Math.cos(turn)), ahead, -Math.sin(turn))
  const pFront = add(mul(ahead, Math.cos(turn)), low, Math.sin(turn))
  const pelvis = (u: number, f = 0, r = 0): V3 => add(add(add(j.hip, pUp, u), pFront, f), beside, r)

  // The big parts.
  p.egg(t, pelvis(4, -0.3), pUp, pFront, [10, 7.8, 12.6], 6)
  p.egg(t, at(9, -1 - 2.2 * fold), spine(9), front, [10, 7, 10.6], 7, Math.max(T * 0.35, V))
  p.egg(t, at(18, 0.3), spine(18), front, [14, 7.2, 10.8], 7, Math.max(T * 0.7, V))
  p.egg(t, at(36, -0.2), spine(36), front, [15.5, 8.8, 12.8], 7, Math.max(T, V * 0.3))
  p.cone(t, at(47.5, -1, -11), at(47.5, -1, 11), 5.2, 5.2, 6, T)
  p.cone(t, add(j.neck, up, -3), head(-6, -1.4), 5.6, 4.9, 4, K)
  p.egg(t, head(2.4, -0.6), nod, face, [9.6, 9.8, 7.9], 3)
  for (const { s, hip, knee, ankle, sh, elbow, wrist, legDown, toes, sole } of limbs) {
    p.cone(SEG[`thigh${s}`], add(hip, legDown, 2), knee, 8.6, 5.4, 5, L)
    p.cone(SEG[`shin${s}`], knee, ankle, 4.7, 2.9, 3, S)
    p.cone(SEG[`foot${s}`], add(add(ankle, toes, -3.4), sole, 0.2), add(add(ankle, toes, 6), sole, 0.2), 3.5, 3.4, 2, SHOE)
    p.cone(SEG[`arm${s}`], sh, elbow, 5, 3.9, 3, U)
    p.cone(SEG[`fore${s}`], elbow, wrist, 4, 2.5, 2.5, W)
  }
  p.shade = p.count

  // What gives them their shape.
  const grips: (() => void)[] = []
  for (const g of [1, -1]) {
    p.egg(t, pelvis(-0.5, -4.6, 6 * g), pUp, pFront, [8.6 + 1.6 * fold, 7, 7], 4, L * 0.8)
    // The chest and the upper back go along when the shoulders move on the ribs.
    const sh = sub(g > 0 ? j.shoulderN : j.shoulderF, j.neck), moved = add(mul(up, dot(sh, up) + 3.5), front, dot(sh, front))
    p.egg(t, add(at(41.5, 4.6, 6.2 * g), moved, 0.4), right, up, [8, 6.2, 4.2], 4, T)
    p.egg(t, add(at(34, -3.2, 9.4 * g), moved, 0.4), add(up, right, 0.18 * g), front, [12.5, 5.4, 4.8], 4, T)
    p.cone(t, at(56, -1.8, 2.4 * g), add(at(49.5, -1.2, 12.5 * g), moved), 3.1, 3.4, 5, Math.max(T * 0.6, K * 0.7))
  }
  // The head: jaw, nose and ears. No eyes or mouth: it's anyone.
  p.egg(t, head(-4.2, 2.6), add(nod, face, -0.22), face, [7, 5.6, 5.3], 4)
  p.cone(t, head(1.6, 8.6), head(-1.7, 9.5), 0.5, 1, 1.6)
  for (const g of [1, -1]) p.egg(t, head(-0.4, -0.4, 7.7 * g), nod, add(face, ear, -0.35 * g), [2.5, 1.7, 1], 1.4)
  for (const { s, g, hip, knee, ankle, sh, elbow, hand, legDown, shinDown, toes, armDown, foreDown, sole } of limbs) {
    const arm = SEG[`arm${s}`], fore = SEG[`fore${s}`], thigh = SEG[`thigh${s}`], shin = SEG[`shin${s}`]
    // Which way the kneecap points: over the toes, and out of the bend.
    const cap = unit(across(add(mul(sub(knee, mid(hip, ankle)), 0.12), toes, 0.8), legDown))
    const capLow = unit(across(add(cap, toes, 0.6), shinDown))
    p.egg(thigh, add(add(mid(hip, knee, 0.42), cap, 2.6), right, 0.6 * g), legDown, cap, [17, 6.2, 7], 4, L)
    p.egg(thigh, add(mid(hip, knee), cap, -2.8), legDown, cap, [15, 5, 6], 4, L)
    p.egg(shin, add(knee, cap, 1.2), legDown, cap, [5.4, 4.7, 4.8], 3.5, L * 0.15)
    p.egg(shin, add(mid(knee, ankle, 0.3), capLow, -2.3), shinDown, capLow, [11.5, 4.3, 4.8], 4, S)
    p.egg(SEG[`foot${s}`], add(add(ankle, toes, 10), sole, 0.8), toes, sole, [7, 2.7, 4.3], 3, SHOE)
    const bent = unit(across(add(foreDown, front, 0.25), armDown))
    p.egg(arm, add(add(sh, armDown, 2.5), right, 0.6 * g), armDown, front, [8.6, 6.3, 6.1], 5, Math.max(U, T * 0.5))
    p.egg(arm, add(mid(sh, elbow, 0.56), bent, 1.7), armDown, bent, [10.5, 3.8, 4], 3, U)
    p.egg(arm, add(mid(sh, elbow, 0.5), bent, -2), armDown, bent, [12, 3.8, 4.3], 3, U)
    p.egg(fore, mid(elbow, hand, 0.27), foreDown, bent, [10, 4.2, 4.5], 3, W)
    // Hands: closed around what they hold, flat on the floor or a wall, or open.
    const next = (x: number) => side && Math.abs(hand[0] + 130 - x) < 9
    const empty = l.oneArm ? s === 'F' : !l.onBar && !l.together && !l.oneInTwo && props.some((q) => 'hand' in q) && !props.some((q) => 'hand' in q && q.hand === s)
    const holds = (l.fists && !empty && !(l.movement.grasp && b.grasp < 0.5)) || props.some((q) => q.kind === 'post' && next(q.x))
    const wall = !holds && props.some((q) => q.kind === 'wall' && (next(q.x) || next(q.x + 8)))
    // 0 to 1: how flat it lies. It bends at the wrist as it comes down to the floor.
    const flat = holds ? 0 : wall ? 1 : (1 - smooth(7, 13, hand[1])) * smooth(0.2, 0.5, -foreDown[1])
    const on: V3 = Math.hypot(up[0], up[2]) > 0.5 ? up : front
    const reach = unit(mid(b.hand[s], wall ? Y : unit([on[0], 0, on[2]]), flat))
    const thumb = unit(across(add(mul(b.thumb[s], 1 - flat), right, -g * flat), reach))
    const palm = add(hand, reach, -0.6 + 2.1 * flat)
    if (flat) p.cone(fore, add(hand, foreDown, -6), hand, 2.4, 2.2, 2)
    if (holds) { grips.push(() => p.grip(fore, hand, reach, thumb, inside(thumb, reach, s))); continue }
    p.egg(fore, palm, reach, thumb, [4.6, 3.6, 2.5], 2)
    const shut = b.grasp, curl = mul(inside(thumb, reach, s), 2.6 * shut)
    p.egg(fore, add(add(add(palm, reach, 5 - 3.6 * shut), thumb, -0.4), curl), reach, thumb, [4.8 - 2 * shut, 3 + 0.4 * shut, 1.6 + 0.8 * shut], 1.2)
    p.cone(fore, add(add(palm, reach, -1.4), thumb, 2.6), add(add(palm, reach, 3.4), thumb, 4.8), 1.5, 1.1, 0.8)
  }
  p.big = p.count
  for (const grip of grips) grip()
  return p
}

/** Hard things: drawn with their own shapes, no melting. `size` is half-lengths along the
 *  axes (a tube: its radius, twice, then half its length; a ring: radius, tube radius). */
export interface Thing {
  shape: 'box' | 'tube' | 'ball' | 'ring'
  at: V3
  axes: [V3, V3, V3]
  size: V3
  look: 'metal' | 'pad' | 'band'
  /** Stands on the floor: goes see-through when it is between the viewer and the body.
   *  `wide`: how far to the side it still covers the body. */
  stands?: { wide: number }
}

const X: V3 = [1, 0, 0], Y: V3 = [0, 1, 0], Z: V3 = [0, 0, 1]
function tube(a: V3, b: V3, r: number, look: Thing['look'] = 'metal'): Thing {
  const z = unit(sub(b, a)), x = unit(across(Math.abs(z[1]) > 0.8 ? X : Y, z))
  return { shape: 'tube', at: mid(a, b), axes: [x, cross(z, x), z], size: [r, r, len(sub(b, a)) / 2], look }
}
const disc = (c: V3, axis: V3, r: number, half: number) => tube(add(c, axis, -half), add(c, axis, half), r)
const box = (at: V3, size: V3, look: Thing['look'] = 'pad', axes: Thing['axes'] = [X, Y, Z]): Thing => ({ shape: 'box', at, axes, size, look })

function fixed(p: Prop, l: Lift): Thing[] {
  const facing = l.movement.view === 'front'
  const at = (q: Pt, z = 0): V3 => (facing ? [z, FLOOR - q[1], 130 - q[0]] : [q[0] - 130, FLOOR - q[1], z])
  /** Half-lengths: along the drawing, up, and into it. */
  const size = (w: number, h: number, d: number): V3 => (facing ? [d, h, w] : [w, h, d])
  switch (p.kind) {
    case 'bench':
    case 'box': {
      const top = FLOOR - p.y, c: Pt = [p.x + p.w / 2, p.y]
      const wide = l.movement.view === 'front' ? 14 : 13
      if (p.kind === 'box' && p.h === undefined && p.w > 24 && top < 62 && !seat(l)) return [box(at([c[0], p.y + top / 2]), size(p.w / 2, top / 2, 20))]
      const thick = p.kind === 'box' && p.h !== undefined ? p.h / 2 : 3.6
      const legs = Math.max(0, (top - thick * 2) / 2)
      const out = [box(at([c[0], p.y + thick]), size(p.w / 2, thick, wide))]
      if (legs > 1) for (const e of p.w > 60 ? [-0.36, 0.36] : [0]) {
        out.push(box(at([c[0] + p.w * e, FLOOR - legs]), size(2.6, legs, 2.6), 'metal'))
        out.push(box(at([c[0] + p.w * e, FLOOR - 1.4]), size(3, 1.4, 12), 'metal'))
      }
      return out
    }
    case 'wall': {
      // As high as the hands go.
      const high = l.movement.box ? Math.max(170, FLOOR - l.movement.box[1] - 16) : 170
      return [{ ...box(at([p.x + 4, FLOOR - high / 2]), size(4, high / 2, 46)), stands: { wide: 200 } }]
    }
    case 'bar': return [tube(at(p.at, -46), at(p.at, 46), 1.7)]
    case 'post':
      if (p.wide) return [tube(at([p.x, p.top], -p.wide - 3), at([p.x, p.top], p.wide + 3), 1.8), ...[1, -1].map((g) => tube(at([p.x, p.top], p.wide! * g), at([p.x, FLOOR], p.wide! * g), 1.5))]
      return l.extra === 'dip bars' ? [] : p.aside ? [tube(at([p.x, p.top], p.aside), at([p.x, FLOOR], p.aside), 1.8)] : [box(at([p.x, (p.top + FLOOR) / 2]), size(3, (FLOOR - p.top) / 2, 3), 'metal'), box(at([p.x, FLOOR - 1.4]), size(5, 1.4, 14), 'metal')]
    case 'wheel': {
      const c = at(p.at)
      if (l.extra === 'big ball') return [{ shape: 'ball', at: c, axes: [X, Y, Z], size: [p.r, p.r, p.r], look: 'pad' }]
      return [{ shape: 'ring', at: c, axes: [X, Y, Z], size: [p.r - 1.6, 1.6, 0], look: 'metal' }, disc(c, Z, l.extra === 'bike' ? p.r - 3 : Math.min(4, p.r / 3), l.extra === 'bike' ? 1.2 : 3)]
    }
    case 'rail': return [box(at([p.x + p.w / 2, FLOOR - 3]), size(p.w / 2, 3, 6), 'metal')]
    case 'pad': {
      const a = at(p.from), b = at(p.to)
      if (p.aside) return [tube(add(a, Z, p.aside), add(b, Z, p.aside), 1.8)]
      if (l.extra === 'dip bars') return [1, -1].flatMap((g) => [tube(add(a, Z, l.grip * g), add(b, Z, l.grip * g), 1.8), ...[a, b].map((q) => tube([q[0], 0, l.grip * g], [q[0], q[1], l.grip * g], 1.8))])
      const u = unit(sub(b, a)), n: V3 = facing ? X : Z
      if (l.extra === 'bike') return Math.abs(u[1]) > 0.5 ? [tube(a, b, 2), tube(add(b, Z, -20), add(b, Z, 20), 1.5)] : [box(mid(a, b), [11, 2.4, 6.5])]
      return [box(mid(a, b), [len(sub(b, a)) / 2 + 2, 3, 13], 'pad', [u, unit(cross(n, u)), n])]
    }
    default: return []
  }
}
/** Someone sits on it: a seat on a leg, not a block. */
const seat = (l: Lift) => (l.movement.props ?? []).some((p) => (p.kind === 'pad' && !p.aside) || p.kind === 'cable')

/** Everything around the body at this moment. `low`: how high the lowest hand gets, so a
 *  bar's plates rest on the floor rather than sink into it. */
export function things(b: Body3, l: Lift, low: number): Thing[] {
  const { j, front, right } = b
  const out: Thing[] = []
  const props = l.movement.props ?? []
  const both = l.together
  const middle = mid(j.handN, j.handF)
  const has = (k: string) => props.some((p) => p.kind === k)
  for (const p of props) {
    if (p.kind === 'footplate') {
      const sole = unit(sub(j.toeN, j.ankleN)), a = mid(mid(j.ankleN, j.toeN), mid(j.ankleF, j.toeF))
      const flat: V3 = unit([sole[0], sole[1], 0]), n: V3 = [flat[1], -flat[0], 0]
      const away = dot(sub(j.ankleN, j.kneeN), n) > 0 ? n : mul(n, -1)
      out.push(box(add(a, away, 5.4), [21, 1.6, 24], 'metal', [flat, away, Z]))
      if (p.rail) out.push(...rails(p.rail, j))
      continue
    }
    if (!('hand' in p)) { out.push(...fixed(p, l).map((o) => ({ stands: { wide: 22 }, ...o }))); continue }
    // One drawn in the near hand stands for both hands when both arms do the same thing.
    const hands: Joint[] = l.oneInTwo ? [] : both && !props.some((q) => q !== p && 'hand' in q && q.kind === p.kind) ? ['handN', 'handF'] : [`hand${p.hand}`]
    const spots = hands.map((h) => {
      const s = h === 'handN' ? 'N' : 'F'
      return { at: j[h], fore: unit(sub(j[h], j[`elbow${s}`])), g: sign(s), thumb: b.thumb[s] }
    })
    if (l.oneInTwo) spots.push({ at: middle, fore: unit(sub(middle, mid(j.elbowN, j.elbowF))), g: 0, thumb: unit(across(Z, unit(sub(middle, mid(j.elbowN, j.elbowF))))) })
    switch (p.kind) {
      case 'cable':
      case 'band': {
        const facing = l.movement.view === 'front'
        // One cable for both hands, or each hand its own.
        const own = hands.length === 1
        const from: V3 = facing ? [0, FLOOR - p.from[1], 130 - p.from[0]] : [p.from[0] - 130, FLOOR - p.from[1], p.aside ?? (own ? sign(p.hand) * 14 : 0)]
        const ends = both && p.kind === 'band' ? [j.handN, j.handF] : both && !own ? [middle] : [j[`hand${p.hand}`]]
        for (const e of ends) out.push(tube(from, e, p.kind === 'band' ? 1.1 : 0.55, p.kind === 'band' ? 'band' : 'metal'))
        if (both && p.kind === 'cable' && !has('handle')) for (const e of [j.handN, j.handF]) out.push(tube(middle, e, 1.2, 'band'))
        break
      }
      case 'handle': {
        if (l.bar || l.extra === 'trap bar') break
        const plate = l.oneInTwo && !has('cable')
        if (l.movement.turns?.wheel) { out.push(disc(middle, front, PLATE, 2)); break }
        if (plate) { out.push(disc(add(middle, spots[0].fore, 2), right, PLATE, 2)); break }
        if ((has('cable') && l.together && l.onBar) || l.oneInTwo) {
          const d = unit(sub(j.handN, j.handF)), w = len(sub(j.handN, j.handF)) / 2 + 5
          if (l.longBar) { out.push(...latBar(middle, d)); break }
          out.push(tube(add(middle, d, -w), add(middle, d, w), 1.4))
          break
        }
        for (const s of spots) {
          const d = l.palms ? s.thumb : unit(across(Math.abs(s.fore[1]) > 0.75 ? front : Y, s.fore))
          out.push(tube(add(s.at, d, -6.5), add(s.at, d, 6.5), 1.6))
        }
        break
      }
      case 'roller': {
        // A bar with the weight on a cord: wound up in the first half of the loop, let down in the second.
        const d = unit(sub(j.handN, j.handF)), w = len(sub(j.handN, j.handF)) / 2 + 7, up = 1 - Math.abs(1 - 2 * b.share)
        const end = add(middle, Y, -14 - 46 * (1 - up))
        out.push(tube(add(middle, d, -w), add(middle, d, w), 1.6), tube(middle, end, 0.5), disc(add(end, Y, -2), Y, 8, 2.4))
        break
      }
      case 'dumbbell':
        for (const s of spots) {
          const d = s.g === 0 ? unit(across(s.fore, Z)) : s.thumb
          const c = s.g === 0 ? add(s.at, d, 5) : s.at
          out.push(tube(add(c, d, -8), add(c, d, 8), 1.4))
          for (const g of [1, -1]) out.push(disc(add(c, d, 9.5 * g), d, 5.6, 3.4))
        }
        break
      case 'kettlebell':
        for (const s of spots) {
          const raised = s.g === 0 ? smooth(0.1, 0.6, s.fore[1]) : smooth(0.1, 0.6, s.fore[1])
          const hang = s.fore
          const rest: V3 = s.g === 0 ? [0.15, -1, 0] : unit(add(mul(right, 0.8 * s.g), s.fore, -0.7))
          const d = unit(add(mul(hang, 1 - raised), rest, raised))
          const across1 = unit(across(s.g === 0 ? right : front, d))
          out.push({ shape: 'ball', at: add(s.at, d, 13.5), axes: [X, Y, Z], size: [8.8, 8.8, 8.8], look: 'metal' })
          out.push({ shape: 'ring', at: add(s.at, d, 4.2), axes: [across1, d, cross(across1, d)], size: [5, 1.5, 0], look: 'metal' })
        }
        break
      case 'stick':
      case 'towel': {
        const d = unit(sub(j.handN, j.handF)), end = p.kind === 'stick' ? 16 : 5
        out.push(tube(add(j.handF, d, -end), add(j.handN, d, end), p.kind === 'stick' ? 1.2 : 2.6, p.kind === 'stick' ? 'metal' : 'pad'))
        break
      }
      case 'jar': {
        // The lid under the near hand, with ridges and one bright mark that show it turning.
        const lid = add(j.handN, Y, -2.2), round = (a: number, r: number, y: number): V3 => add(lid, [Math.cos(a + b.lid) * r, y, Math.sin(a + b.lid) * r])
        const jar: V3 = [lid[0], j.handF[1] + 3, lid[2]]
        out.push(tube(add(jar, Y, -10.2), add(jar, Y, 2.8), 5.6, 'pad'), tube(jar, add(jar, Y, 5.5), 4.8, 'pad'), tube(add(lid, Y, -4), lid, 6.2))
        for (let i = 0; i < 12; i++) { const a = i * Math.PI / 6; out.push(tube(round(a, 6.2, -3.7), round(a, 6.2, -0.3), i === 2 ? 1 : 0.5, i === 2 ? 'band' : 'metal')) }
        break
      }
      case 'ball': {
        const s = spots[0]
        const c = l.oneInTwo ? middle : add(s.at, s.fore, 9)
        out.push({ shape: 'ball', at: c, axes: [X, Y, Z], size: [10, 10, 10], look: 'pad' })
      }
    }
  }
  if (l.bar) out.push(...barbell(b, l, low))
  if (l.extra === 'ab wheel') out.push(disc([middle[0], middle[1], 0], Z, Math.max(7, low), 2.4), tube([middle[0], middle[1], -13], [middle[0], middle[1], 13], 1.5))
  if (l.extra === 'trap bar') {
    // A frame around the legs, a handle on each side, plates outside.
    const y = middle[1], x = middle[0], w = Math.abs(j.handN[2]), c = (dx: number, dz: number): V3 => [x + dx, y, dz]
    for (const g of [1, -1]) {
      out.push(tube(c(-13, w * g), c(13, w * g), 1.5), tube(c(26 * g, -9), c(26 * g, 9), 1.4), tube(c(0, w * g), c(0, (w + 26) * g), 1.5))
      for (const h of [1, -1]) out.push(tube(c(13 * h, w * g), c(26 * h, 9 * g), 1.4))
      out.push(...plates(c(0, 0), Z, g * (w + 14), low))
    }
  }
  return out
}

/** What a leg press slides on, and its safety: the handles beside the seat, each on a rod that
 *  runs up the rail to the catch that stops the plate. */
function rails([from, to]: [Pt, Pt], j: Body3['j']): Thing[] {
  const wide = 16
  return SIDES.flatMap((s) => {
    const z = wide * sign(s), a: V3 = [from[0] - 130, FLOOR - from[1], z], b: V3 = [to[0] - 130, FLOOR - to[1], z]
    const u = unit(sub(b, a)), foot = mid(a, b, 0.8), stop = mid(a, b, 0.42), hand = j[`hand${s}`], out: V3 = [stop[0], stop[1], hand[2]]
    return [
      tube(a, b, 1.7), tube(foot, [foot[0], 0, z], 1.7), box([foot[0], 1.4, z], [9, 1.4, 3], 'metal'),
      tube(hand, out, 1.1), box(mid(stop, out), [2.4, 3.4, Math.abs(hand[2] - z) / 2 + 2.4], 'metal', [u, unit(cross(Z, u)), Z]),
    ]
  })
}

/** A pulldown bar: long, its ends bent down, whatever the width of the hands on it. */
function latBar(c: V3, d: V3): Thing[] {
  const end = (g: number, w: number, y: number) => add(add(c, d, w * g), Y, y)
  return [tube(end(-1, 34, 0), end(1, 34, 0), 1.4), ...[1, -1].map((g) => tube(end(g, 33.6, 0.1), end(g, 50, -6), 1.4))]
}

const plates = (c: V3, dir: V3, at: number, low: number): Thing[] => {
  const r = Math.max(9, Math.min(17, low)), g = Math.sign(at)
  return [disc(add(c, dir, at), dir, r, 2), disc(add(c, dir, at + 4 * g), dir, r * 0.72, 1.6)]
}
function barbell({ j }: Body3, l: Lift, low: number): Thing[] {
  const one = l.oneArm || len(sub(j.handN, j.handF)) < 6
  const c = l.oneArm ? j.handN : mid(j.handN, j.handF)
  if (l.bar === 'behind' || l.bar === 'ahead') {
    // One end stays on the floor, the hands are near the other.
    const g = l.bar === 'ahead' ? 1 : -1, foot: V3 = [g * 105, 2, l.movement.turns?.chest ? 0 : c[2]], d = unit(sub(c, foot))
    return [tube(foot, add(c, d, 22), 1.35), ...plates(c, d, 14, l.bar === 'ahead' ? 13 : low)]
  }
  const dir = l.bar === 'along' ? X : one || (l.movement.view === 'front' && len(sub(j.handN, j.handF)) < 24) ? Z : unit(sub(j.handN, j.handF))
  return [tube(add(c, dir, -64), add(c, dir, 64), 1.35), ...plates(c, dir, 52, low), ...plates(c, dir, -52, low)]
}
