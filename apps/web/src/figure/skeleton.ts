/** A stick figure drawn from joint angles, written for this app (no outside images or
 *  models). Each movement is a few key positions; playback eases between them.
 *
 *  Coordinates: a 260 x 200 box, y grows downwards, the floor at y = FLOOR.
 *  Angles are in degrees, absolute: 0 points up, 90 points the way the figure faces
 *  (right), 180 points down, 270 points back. In a front view, 90 is the figure's left
 *  side as you look at it. */

export type Pt = [number, number]

export const FLOOR = 180
export const VIEW_W = 260
export const VIEW_H = 200
export const DEFAULT_BOX: [number, number, number, number] = [0, 0, VIEW_W, VIEW_H]

export const LEN = {
  thigh: 46,
  shin: 44,
  foot: 14,
  torso: 54,
  neck: 6,
  head: 9,
  upper: 34,
  fore: 37,
} as const

/** Half the width between hips and between shoulders, used only in front view. */
const HIP_HALF = 9
const SHOULDER_HALF = 15

/** A limb is either two absolute angles (upper part, lower part) or a point its end
 *  reaches (two-joint reach), with the middle joint bending one way (+1 or -1).
 *  `out`: an arm turned out to the side (hands on a bar across the upper back, hands behind
 *  the head). Seen from the side its elbow can look bent backwards, so the elbow-direction
 *  check leaves it alone. A leg too, when its knee opens towards the viewer.
 *  `s` (angles only): how much of each part's length shows, for a part pointing toward the
 *  viewer (arms reaching forward in a front view, out to the side in a side view). 1 = full
 *  length, 0 = pointing straight at the viewer; a negative value draws it the other way. */
export type Limb = ({ a: [number, number]; s?: [number, number] } | { to: Pt; bend: 1 | -1 }) & { out?: true }

export interface Pose {
  /** Middle of the hips. */
  hip: Pt
  /** Hips to neck. */
  torso: number
  /** How much of the torso's length shows (1 = all). */
  torsoS?: number
  /** The shoulders moved on the ribs, arms and all: how far up towards the ears, and how far
   *  forward (back when negative). */
  shoulders?: Pt
  /** Neck to head; defaults to the torso's angle. */
  head?: number
  /** N = near side (drawn in front), F = far side (drawn behind, lighter). */
  legN: Limb
  legF: Limb
  armN: Limb
  armF: Limb
  /** Ankle to toes; defaults to 90 (flat, pointing forward). */
  footN?: number
  footF?: number
}

export type Joint =
  | 'hip' | 'neck' | 'head' | 'hipN' | 'hipF' | 'shoulderN' | 'shoulderF'
  | 'kneeN' | 'ankleN' | 'toeN' | 'kneeF' | 'ankleF' | 'toeF'
  | 'elbowN' | 'handN' | 'elbowF' | 'handF'

export type Body = Record<Joint, Pt>

export type Part = 'neck' | 'thighs' | 'shins' | 'waist' | 'torso' | 'upperArms' | 'forearms'

export type Prop =
  /** Held in a hand (a ball: medicine ball, stone, sandbag). A stick, a rolled towel and a jar take both. */
  | { kind: 'dumbbell' | 'kettlebell' | 'barbell' | 'handle' | 'ball' | 'roller' | 'stick' | 'towel' | 'jar'; hand: 'N' | 'F' }
  /** A cable or band from a fixed point to a hand. `aside`: that point is this far to the
   *  body's right (its left when negative), for work done side-on to the cable. */
  | { kind: 'cable' | 'band'; from: Pt; hand: 'N' | 'F'; aside?: number }
  /** A plate under the feet (leg press). `rail`: what it slides on, from beside the seat up;
   *  the handle in the hands is then its safety. */
  | { kind: 'footplate'; rail?: [Pt, Pt] }
  /** Fixed things: a bench or box (top at y; a box goes down to the floor unless h is set), a wall (x), a bar to hang from, a post. */
  | { kind: 'bench' | 'box'; x: number; y: number; w: number; h?: number }
  | { kind: 'wall'; x: number }
  | { kind: 'bar'; at: Pt }
  /** `aside`: to the body's right by this much, such as a rail for one hand. `wide`: a rail
   *  across two posts this far to each side, such as the back of a chair. */
  | { kind: 'post'; x: number; top: number; aside?: number; wide?: number }
  | { kind: 'wheel'; at: Pt; r: number }
  | { kind: 'rail'; x: number; w: number }
  /** A flat pad between two points: a seat back, a machine pad. */
  | { kind: 'pad'; from: Pt; to: Pt; aside?: number }

/** Which way the palms are turned on what they hold (3D figure). On a bar, `over`: thumbs
 *  towards each other, `under`: thumbs away from each other; `neutral`: palms facing each
 *  other. Arms opening to the sides: `fly`, thumbs towards the head, `raise`, thumbs ahead.
 *  `down` and `open`: palms towards the feet, or the way the chest faces, wherever the arms go. */
export type Palm = 'over' | 'under' | 'neutral' | 'fly' | 'raise' | 'down' | 'open'

export interface Movement {
  view?: 'side' | 'front'
  /** Degrees the whole drawing is turned: a front view turned 90 (or -90) is the body seen
   *  from above, lying or bent over, head pointing the way it does in the side view. */
  turn?: number
  /** The part of the drawing shown: x, y, width, height. Defaults to DEFAULT_BOX; a taller
   *  box (arms overhead) is scaled down to fit the same frame. */
  box?: [number, number, number, number]
  frames: Pose[]
  /** Seconds to move from frame i to the next one (the last moves back to the first). */
  move?: number[]
  /** Seconds to stay on frame i. */
  hold?: number[]
  props?: Prop[]
  /** Body parts drawn in the accent colour: where the athlete should feel it. */
  work: Part[]
  /** Only the head and shoulders, or only the hands, move: shown from near in 3D, or it hardly shows. */
  near?: 'shoulders' | 'hands'
  /** Joints that must not move at all (feet on the floor, hands on a bar). Tested. */
  planted?: Joint[]
  /** Frame drawn faintly behind the figure to show where the movement goes. */
  ghost?: number | null
  /** Pass through frames with no hold instead of slowing down at each one: one smooth
   *  stroke from one held frame to the next (for arcs drawn with several key positions). */
  smooth?: true
  /** Goes somewhere (walks, carries, sprints): how far the body gets over the floor from
   *  frame i to the next one, backwards when negative. The picture moves along with the
   *  figure and the floor passes under it, so a foot that is down slides back in the frames
   *  by as much as the body moves on. Tested. */
  travel?: number[]
  /** The palms turn during the exercise: which way they face on each frame. Without it they
   *  stay as the exercise is held (lift.ts `palmOf`). */
  palms?: Palm[]
  /** Only the wrists work: how far the hands bend on each frame, in degrees, towards the
   *  palm (away from it when negative). `roll`: the hands take turns, around a bar that stays
   *  where it is. */
  wrists?: number[]
  roll?: true
  /** Arms crossed on the chest, each hand near the other shoulder. */
  crossed?: true
  /** The hands close: how far on each frame, from open (0) to a fist (1). */
  grasp?: number[]
  /** The chest or the head turns on the body's own axis, the near hand turns a jar's lid, or both
   *  hands turn a plate held out like a steering wheel:
   *  how far on each frame, in degrees, to the body's right (the near side; to its left when
   *  negative). Shown by the 3D figure only. */
  turns?: { chest?: number[]; head?: number[]; lid?: number[]; wheel?: number[] }
}

const rad = (d: number) => (d * Math.PI) / 180
/** Centre a `turn`ed drawing turns around, and where a point of it ends up on screen. */
export const TURN_CENTER: Pt = [DEFAULT_BOX[0] + DEFAULT_BOX[2] / 2, DEFAULT_BOX[1] + DEFAULT_BOX[3] / 2]
export function turnPoint(p: Pt, turn: number): Pt {
  const [cx, cy] = TURN_CENTER, c = Math.cos(rad(turn)), s = Math.sin(rad(turn))
  return [cx + (p[0] - cx) * c - (p[1] - cy) * s, cy + (p[0] - cx) * s + (p[1] - cy) * c]
}
const dir = (a: number): Pt => [Math.sin(rad(a)), -Math.cos(rad(a))]
const add = (p: Pt, a: number, len: number): Pt => {
  const [dx, dy] = dir(a)
  return [p[0] + dx * len, p[1] + dy * len]
}
/** Angle of the line from p to q, in the convention above. */
export const angleOf = (p: Pt, q: Pt) => (Math.atan2(q[0] - p[0], -(q[1] - p[1])) * 180) / Math.PI

/** Two-joint reach: where the middle joint sits for a limb from `base` to `to`. Returns
 *  the middle and end points, and how far the end falls short (0 when it reaches). */
export function reach(base: Pt, to: Pt, l1: number, l2: number, bend: 1 | -1): { mid: Pt; end: Pt; short: number } {
  const dx = to[0] - base[0]
  const dy = to[1] - base[1]
  const dist = Math.hypot(dx, dy)
  const d = Math.min(Math.max(dist, Math.abs(l1 - l2) + 0.01), l1 + l2 - 0.01)
  const phi = Math.atan2(dy, dx)
  const alpha = Math.acos((l1 * l1 + d * d - l2 * l2) / (2 * l1 * d))
  const mid: Pt = [base[0] + l1 * Math.cos(phi + bend * alpha), base[1] + l1 * Math.sin(phi + bend * alpha)]
  const end = add(mid, angleOf(mid, to), l2)
  return { mid, end, short: Math.max(0, dist - (l1 + l2)) }
}

function limb(base: Pt, l: Limb, l1: number, l2: number): { mid: Pt; end: Pt; short: number } {
  if ('a' in l) {
    const [s1, s2] = l.s ?? [1, 1]
    const mid = add(base, l.a[0], l1 * s1)
    return { mid, end: add(mid, l.a[1], l2 * s2), short: 0 }
  }
  return reach(base, l.to, l1, l2, l.bend)
}

/** Joint positions for one pose. `short` is how far any reaching limb falls short. */
/** How far a spine bends sideways, in degrees: past that the hips tilt too. */
const MOST_BEND = 24
/** Front view: how far the trunk leans from in line with both legs, less than half each way. */
function sideBend(p: Pose): number {
  const [n, f] = [p.legN, p.legF].map((leg) => limb(p.hip, leg, LEN.thigh, LEN.shin).end)
  const off = [n, f, lerpPt(n, f, 0.5)].map((foot) => ((p.torso - angleOf(foot, p.hip) + 540) % 360) - 180)
  const least = off.every((x) => x > 0) ? Math.min(...off) : off.every((x) => x < 0) ? Math.max(...off) : 0
  return 0.9 * Math.max(-MOST_BEND, Math.min(MOST_BEND, least))
}

export function solve(p: Pose, view: 'side' | 'front' = 'side'): { body: Body; short: number } {
  const neck = add(p.hip, p.torso, LEN.torso * (p.torsoS ?? 1))
  const head = add(neck, p.head ?? p.torso, LEN.neck + LEN.head)
  // Front view: hips and shoulders sit side by side. Bent sideways, the spine curves: the hips
  // stay square to the legs under them and the chest tilts further than the line between.
  const bend = view === 'front' ? sideBend(p) : 0
  const side = (pt: Pt, half: number, s: 1 | -1, tilt: number): Pt => (view === 'front' ? add(pt, p.torso + tilt + 90 * s, half) : pt)
  const hipN = side(p.hip, HIP_HALF, -1, -bend)
  const hipF = side(p.hip, HIP_HALF, 1, -bend)
  const [lift, ahead] = p.shoulders ?? [0, 0]
  const girdle = add(add(neck, p.torso, lift), p.torso + 90, view === 'front' ? 0 : ahead)
  const shoulderN = side(girdle, SHOULDER_HALF, -1, bend)
  const shoulderF = side(girdle, SHOULDER_HALF, 1, bend)
  const ln = limb(hipN, p.legN, LEN.thigh, LEN.shin)
  const lf = limb(hipF, p.legF, LEN.thigh, LEN.shin)
  const an = limb(shoulderN, p.armN, LEN.upper, LEN.fore)
  const af = limb(shoulderF, p.armF, LEN.upper, LEN.fore)
  // Front view: feet point at the viewer, so only a short stub shows, turned out a little.
  const toe = (ankle: Pt, a: number | undefined, s: 1 | -1): Pt =>
    a !== undefined ? add(ankle, a, LEN.foot) : view === 'front' ? add(ankle, s === 1 ? 100 : 260, 6) : add(ankle, 90, LEN.foot)
  const body: Body = {
    hip: p.hip, neck, head, hipN, hipF, shoulderN, shoulderF,
    kneeN: ln.mid, ankleN: ln.end, toeN: toe(ln.end, p.footN, -1),
    kneeF: lf.mid, ankleF: lf.end, toeF: toe(lf.end, p.footF, 1),
    elbowN: an.mid, handN: an.end, elbowF: af.mid, handF: af.end,
  }
  return { body, short: Math.max(ln.short, lf.short, an.short, af.short) }
}

const lerp = (a: number, b: number, t: number) => a + (b - a) * t
const lerpPt = (a: Pt, b: Pt, t: number): Pt => [lerp(a[0], b[0], t), lerp(a[1], b[1], t)]
function lerpLimb(a: Limb, b: Limb, t: number): Limb {
  const out = a.out && b.out ? { out: true as const } : {}
  if ('a' in a && 'a' in b) {
    const sa = a.s ?? [1, 1], sb = b.s ?? [1, 1]
    const s = a.s || b.s ? { s: [lerp(sa[0], sb[0], t), lerp(sa[1], sb[1], t)] as [number, number] } : {}
    return { a: [lerp(a.a[0], b.a[0], t), lerp(a.a[1], b.a[1], t)], ...s, ...out }
  }
  if ('to' in a && 'to' in b) return { to: lerpPt(a.to, b.to, t), bend: a.bend, ...out }
  throw new Error('A limb must use the same kind (angles or reach) in every frame')
}
const lerpOpt = (a: number | undefined, b: number | undefined, t: number) =>
  a === undefined && b === undefined ? undefined : lerp(a ?? 90, b ?? 90, t)

export function mix(a: Pose, b: Pose, t: number): Pose {
  return {
    hip: lerpPt(a.hip, b.hip, t),
    torso: lerp(a.torso, b.torso, t),
    ...(a.torsoS !== undefined || b.torsoS !== undefined ? { torsoS: lerp(a.torsoS ?? 1, b.torsoS ?? 1, t) } : {}),
    ...(a.shoulders || b.shoulders ? { shoulders: lerpPt(a.shoulders ?? [0, 0], b.shoulders ?? [0, 0], t) } : {}),
    head: lerp(a.head ?? a.torso, b.head ?? b.torso, t),
    legN: lerpLimb(a.legN, b.legN, t),
    legF: lerpLimb(a.legF, b.legF, t),
    armN: lerpLimb(a.armN, b.armN, t),
    armF: lerpLimb(a.armF, b.armF, t),
    footN: lerpOpt(a.footN, b.footN, t),
    footF: lerpOpt(a.footF, b.footF, t),
  }
}

const ease = (t: number) => (t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2)

export const DEFAULT_MOVE = 1.2
export const DEFAULT_HOLD = 0.3

/** Length of one full loop, in seconds. */
export function loopLength(m: Movement): number {
  if (m.frames.length < 2) return 0
  return m.frames.reduce((s, _, i) => s + (m.move?.[i] ?? DEFAULT_MOVE) + (m.hold?.[i] ?? DEFAULT_HOLD), 0)
}

/** The same movement with its loop stretched or squeezed to last `seconds`. */
export function paced(m: Movement, seconds: number): Movement {
  const by = seconds / (loopLength(m) || seconds)
  return {
    ...m,
    move: m.frames.map((_, i) => (m.move?.[i] ?? DEFAULT_MOVE) * by),
    hold: m.frames.map((_, i) => (m.hold?.[i] ?? DEFAULT_HOLD) * by),
  }
}

/** The same movement going only part of the way (0 to 1). */
export function smaller(m: Movement, part: number): Movement {
  const less = (by?: number[]) => by?.map((a) => by[0] + (a - by[0]) * part)
  return {
    ...m, frames: m.frames.map((f) => mix(m.frames[0], f, part)),
    ...(m.turns && { turns: { chest: less(m.turns.chest), head: less(m.turns.head), lid: less(m.turns.lid), wheel: less(m.turns.wheel) } }),
  }
}

/** The movement stopped where it is deepest: a stretch being held. */
export function held(m: Movement): Movement {
  return m.frames.length < 2 ? m : { ...m, frames: [poseAt(m, restTime(m))], move: undefined, hold: undefined, ghost: undefined, travel: undefined }
}

/** Where the loop is `t` seconds in: `k` of the way from frame `i` to the next one. */
export function playhead(m: Movement, t: number): { i: number; k: number } {
  const n = m.frames.length
  if (n < 2) return { i: 0, k: 0 }
  const total = loopLength(m)
  const hold = (i: number) => m.hold?.[i] ?? DEFAULT_HOLD
  const move = (i: number) => m.move?.[i] ?? DEFAULT_MOVE
  let rest = ((t % total) + total) % total
  for (let i = 0; i < n; ) {
    if (rest < hold(i)) return { i, k: 0 }
    rest -= hold(i)
    // One stroke: this move, plus (when smooth) the next ones through frames with no hold.
    let j = i, len = move(i)
    while (m.smooth && j + 1 < n && hold(j + 1) === 0) { j++; len += move(j) }
    if (rest < len) {
      let at = ease(rest / len) * len
      for (let k = i; k <= j; k++) {
        if (at < move(k) || k === j) return { i: k, k: Math.min(1, at / move(k)) }
        at -= move(k)
      }
    }
    rest -= len
    i = j + 1
  }
  return { i: 0, k: 0 }
}

/** The pose `t` seconds into the loop. */
export function poseAt(m: Movement, t: number): Pose {
  const { i, k } = playhead(m, t)
  return k ? mix(m.frames[i], m.frames[(i + 1) % m.frames.length], k) : m.frames[i]
}

/** How far over the floor the body has got after `t` seconds, loop after loop. */
export function travelled(m: Movement, t: number): number {
  if (!m.travel) return 0
  const { i, k } = playhead(m, t)
  const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0)
  return Math.floor(t / loopLength(m)) * sum(m.travel) + sum(m.travel.slice(0, i)) + m.travel[i] * k
}

/** When the loop gets to frame `n`. */
export function frameTime(m: Movement, n: number): number {
  let s = 0
  for (let i = 0; i < n; i++) s += (m.hold?.[i] ?? DEFAULT_HOLD) + (m.move?.[i] ?? DEFAULT_MOVE)
  return Math.min(s, loopLength(m))
}

/** Where to rest when not playing: the frame drawn as the ghost (the deepest one), or
 *  mid-stride, the first frame, for a figure that goes somewhere. */
export function restTime(m: Movement): number {
  if (m.frames.length < 2) return 0
  return frameTime(m, m.ghost ?? (m.travel ? 0 : 1))
}
