/** How each exercise moves, as key positions of the stick figure (see skeleton.ts for the
 *  angle convention). Written for this app, by hand, from the how-to steps.
 *  e2e/figure.spec.ts checks every one with check.ts. */
import { FLOOR, angleOf, type Limb, type Movement, type Pose, type Pt } from './skeleton'

/** Ankle height with the foot flat, and where a standing figure's feet are. */
const G = FLOOR - 3
const X = 120
/** Knees bend forward: the middle joint of a reaching leg goes this way. */
const K = -1 as const

const A = (a: number, b: number): Limb => ({ a: [a, b] })
const R = (x: number, y: number, bend: 1 | -1 = K): Limb => ({ to: [x, y], bend })
/** An arm turned out to the side (see Limb in skeleton.ts). */
const OUT = (l: Limb): Limb => ({ ...l, out: true })
/** A front-view arm aimed in 3D and drawn foreshortened. Each part is [turn, drop]: turn 0
 *  points straight out to the side, 90 straight at the viewer, past 90 across the body;
 *  drop is degrees below level (negative: above). `side` -1 is the near arm (the viewer's
 *  left), 1 the far one. */
export function aim(side: 1 | -1, upper: [number, number], fore: [number, number]): Limb {
  const part = ([turn, drop]: [number, number]): [number, number] => {
    const x = side * Math.cos(rad(drop)) * Math.cos(rad(turn))
    const y = Math.sin(rad(drop))
    return [(((Math.atan2(x, -y) * 180) / Math.PI) + 360) % 360, Math.hypot(x, y)]
  }
  const [au, su] = part(upper)
  const [af, sf] = part(fore)
  return { a: [au, af], s: [su, sf] }
}
/** Both arms mirrored (see aim). */
const aimBoth = (upper: [number, number], fore: [number, number]) => ({ armN: aim(-1, upper, fore), armF: aim(1, upper, fore) })
const mixN = (a: number, b: number, s: number) => a + (b - a) * s

/** Key positions for a movement along an arc: `pose(s)` for s from 0 to 1 in `n` steps, out
 *  and back, played as one smooth stroke each way. */
function sweep(pose: (s: number) => Pose, n: number, out: number, back: number): Pick<Movement, 'frames' | 'move' | 'hold' | 'smooth'> {
  const there = Array.from({ length: n + 1 }, (_, i) => pose(i / n))
  const frames = [...there, ...there.slice(1, -1).reverse()]
  const move = frames.map((_, i) => (i < n ? out / n : back / n))
  const hold = frames.map((_, i) => (i === 0 ? 0.3 : i === n ? 0.4 : 0))
  return { frames, move, hold, smooth: true }
}

/** A fly (front view): arms nearly straight, soft fixed bend, sweeping in an arc from wide
 *  out to the sides until the hands meet in front. `start`/`end` give each part's [turn, drop]
 *  (see aim); the figure stands, or sits with `hip`/`legs`. */
function fly(start: { upper: [number, number]; fore: [number, number] }, end: { upper: [number, number]; fore: [number, number] },
  body: { hip: Pt; legN: Limb; legF: Limb } = { hip: [130, 88], legN: A(186, 180), legF: A(174, 180) }): Pick<Movement, 'frames' | 'move' | 'hold' | 'smooth' | 'ghost'> {
  const at = (a: [number, number], b: [number, number], s: number): [number, number] => [mixN(a[0], b[0], s), mixN(a[1], b[1], s)]
  return {
    ...sweep((s) => P({ hip: body.hip, torso: 0, legN: body.legN, legF: body.legF, ...aimBoth(at(start.upper, end.upper, s), at(start.fore, end.fore, s)) }), 4, 1.0, 1.4),
    // Seen from the front, arms meeting in front point at the viewer and nearly vanish, so
    // the wide start is the position that reads (faint behind, and the still picture).
    ghost: 0,
  }
}

/** Where a fly ends at chest height: hands together in front, elbows a little out. */
const FLY_CHEST = { upper: [80, 8] as [number, number], fore: [118, 20] as [number, number] }

/** Arms at an angle to the torso, so they move with it. */
const rel = (torso: number, upper: number, fore: number): Limb => A(torso + upper, torso + fore)

interface Spec {
  hip: Pt
  torso: number
  torsoS?: number
  head?: number
  legs?: Limb
  legN?: Limb
  legF?: Limb
  arms?: Limb
  armN?: Limb
  armF?: Limb
  foot?: number
  footN?: number
  footF?: number
}
function P(s: Spec): Pose {
  const pick = (one: Limb | undefined, both: Limb | undefined) => {
    const l = one ?? both
    if (!l) throw new Error('Every limb needs a position')
    return l
  }
  return {
    hip: s.hip, torso: s.torso, head: s.head, ...(s.torsoS !== undefined ? { torsoS: s.torsoS } : {}),
    legN: pick(s.legN, s.legs), legF: pick(s.legF, s.legs),
    armN: pick(s.armN, s.arms), armF: pick(s.armF, s.arms),
    footN: s.footN ?? s.foot, footF: s.footF ?? s.foot,
  }
}
const rad = (d: number) => (d * Math.PI) / 180
const along = (p: Pt, a: number, len: number): Pt => [p[0] + Math.sin(rad(a)) * len, p[1] - Math.cos(rad(a)) * len]
/** A body held straight from the ankles at angle `beta` (plank, push-up): hips and torso. */
const straight = (ankle: Pt, beta: number, knee: 1 | -1 = K) => ({ hip: along(ankle, beta, 89.6), torso: beta, legs: R(ankle[0], ankle[1], knee) })

const FEET = { legs: R(X, G) }
const HANG = A(180, 180)
const STAND = { hip: [X - 1, 88] as Pt, torso: 0, ...FEET }


/** Lying on the back, head to the left (so knees and elbows bend the right way). */
const LIE: Pt = [140, 171]
/** Seated on a chair or bench: hips, with feet flat in front. */
const SEAT: Pt = [95, 124]
const SEAT_FEET = { legs: R(135, G) }
const CHAIR = { kind: 'bench' as const, x: 62, y: 132, w: 48 }
/** Room above a standing figure for arms overhead or a bar to hang from. */
/** Floor exercises: only the bottom of the picture, so the figure isn't lost in empty space. */
const LOW: [number, number, number, number] = [0, 84, 260, 110]
/** Low-ish exercises that still reach up (arms or legs pointing at the ceiling). */
const MID: [number, number, number, number] = [0, 44, 260, 150]
const TALL: [number, number, number, number] = [-34, -70, 328, 252]

/** A walking step cycle on the spot (four key positions). */
function walk(armsSwing: boolean, torso = 2): Pose[] {
  const sw = (a: number) => (armsSwing ? A(180 + a, 180 + a * 1.4 - (a < 0 ? 25 : 0)) : HANG)
  const hip: Pt = [X, 88]
  return [
    P({ hip: [X, 90], torso, legN: R(142, G), legF: R(100, 171), footN: 75, footF: 125, armN: sw(18), armF: sw(-22) }),
    P({ hip, torso, legN: R(121, G), legF: R(122, 158), footF: 100, armN: sw(0), armF: sw(0) }),
    P({ hip: [X, 90], torso, legN: R(100, 171), legF: R(142, G), footN: 125, footF: 75, armN: sw(-22), armF: sw(18) }),
    P({ hip, torso, legN: R(122, 158), legF: R(121, G), footN: 100, armN: sw(0), armF: sw(0) }),
  ]
}
const WALK_TIMES = { move: [0.32, 0.32, 0.32, 0.32], hold: [0, 0, 0, 0] }

/** Stepping onto a box whose top is at `top`, near leg first, and back down. */
function stepUp(top: number, arms: Limb): Pose[] {
  const onBox = top - 3
  return [
    P({ hip: [100, 88], torso: 2, legN: R(101, G), legF: R(101, G), armN: arms, armF: arms }),
    P({ hip: [106, 88], torso: 10, legN: R(150, onBox), legF: R(101, G), armN: arms, armF: arms }),
    P({ hip: [135, top - 92], torso: 8, legN: R(150, onBox), legF: R(126, top - 18), footF: 110, armN: arms, armF: arms }),
    P({ hip: [148, top - 89], torso: 1, legN: R(150, onBox), legF: R(148, onBox), armN: arms, armF: arms }),
    P({ hip: [135, top - 92], torso: 8, legN: R(150, onBox), legF: R(126, top - 18), footF: 110, armN: arms, armF: arms }),
    P({ hip: [106, 88], torso: 10, legN: R(150, onBox), legF: R(101, G), armN: arms, armF: arms }),
  ]
}
const STEP_TIMES = { move: [0.9, 0.5, 0.5, 0.5, 0.5, 0.9], hold: [0.4, 0, 0, 0.4, 0, 0] }

/** Lunge: `front` foot planted at x `fx`, the other foot back on its toes at `bx`. */
function lunge(hipX: number, fx: number, bx: number, front: 'N' | 'F', arms: Limb): Pose {
  const f = R(fx, G), b = R(bx, 166)
  return front === 'N'
    ? P({ hip: [hipX, 128], torso: 2, legN: f, legF: b, footF: 128, arms })
    : P({ hip: [hipX, 128], torso: 2, legN: b, legF: f, footN: 128, arms })
}
/** Standing with feet at x; optionally one foot lifted to a point. */
function standAt(x: number, arms: Limb, lift?: { leg: 'N' | 'F'; to: Pt }): Pose {
  const down = R(x, G)
  const up = lift ? R(lift.to[0], lift.to[1]) : down
  return P({
    hip: [x - 1, 88], torso: 0, arms,
    legN: lift?.leg === 'N' ? up : down, legF: lift?.leg === 'F' ? up : down,
    footN: lift?.leg === 'N' ? 100 : undefined, footF: lift?.leg === 'F' ? 100 : undefined,
  })
}
/** Push-up from the knees, body at angle `beta`; hands stay on the floor. */
const kneelPush = (beta: number) =>
  P({ hip: along([70, 174], beta, 46), torso: beta, legs: A(beta + 180, 285), foot: 270, arms: R(143, G, 1) })
/** Points round a circle (pedals, handles): each step gives the near and the far point,
 *  half a turn apart. */
function circle(c: Pt, r: number, n: number): [Pt, Pt][] {
  return Array.from({ length: n }, (_, i) => {
    const a = (i / n) * 2 * Math.PI
    return [[c[0] + r * Math.cos(a), c[1] + r * Math.sin(a)], [c[0] - r * Math.cos(a), c[1] - r * Math.sin(a)]] as [Pt, Pt]
  })
}
const ON_HIPS = (t: number) => rel(t, 215, 130)

export const MOVEMENTS: Record<string, Movement> = {
  barbell_back_squat: {
    work: ['thighs'],
    planted: ['ankleN', 'toeN'],
    props: [{ kind: 'barbell', hand: 'N' }],
    move: [1.4, 1.1], hold: [0.5, 0.3],
    frames: [
      P({ ...STAND, torso: 3, arms: OUT(rel(3, 200, 345)) }),
      P({ hip: [93, 140], torso: 45, ...FEET, arms: OUT(rel(45, 200, 345)) }),
    ],
  },
  goblet_squat: {
    work: ['thighs'],
    planted: ['ankleN', 'toeN'],
    props: [{ kind: 'kettlebell', hand: 'N' }],
    move: [1.4, 1.1], hold: [0.5, 0.3],
    frames: [
      P({ ...STAND, arms: rel(0, 165, 15) }),
      P({ hip: [97, 141], torso: 26, ...FEET, arms: rel(26, 160, 10) }),
    ],
  },
  romanian_deadlift: {
    work: ['thighs'],
    planted: ['ankleN', 'toeN'],
    props: [{ kind: 'barbell', hand: 'N' }],
    move: [1.6, 1.1], hold: [0.5, 0.3],
    frames: [
      P({ ...STAND, arms: A(178, 178) }),
      P({ hip: [86, 99], torso: 70, ...FEET, arms: A(187, 187) }),
    ],
  },
  conventional_deadlift: {
    work: ['thighs', 'torso'],
    planted: ['ankleN', 'toeN'],
    props: [{ kind: 'barbell', hand: 'N' }],
    move: [1.3, 1.5], hold: [0.5, 0.6],
    ghost: 1,
    frames: [
      P({ hip: [92, 122], torso: 60, ...FEET, arms: A(186, 186) }),
      P({ ...STAND, arms: A(178, 178) }),
    ],
  },
  push_up: {
    box: LOW,
    work: ['torso', 'upperArms'],
    planted: ['toeN', 'handN'],
    move: [1.3, 1.0], hold: [0.4, 0.3],
    frames: [
      P({ ...straight([46, 166], 66), foot: 165, arms: R(177, G, 1) }),
      P({ ...straight([46, 166], 84), foot: 165, arms: R(177, G, 1) }),
    ],
  },
  leg_press: {
    box: MID,
    work: ['thighs'],
    props: [{ kind: 'pad', from: [96, 159], to: [48, 129] }, { kind: 'post', x: 76, top: 150 }, { kind: 'footplate' }],
    move: [1.3, 1.1], hold: [0.4, 0.4],
    frames: [
      P({ hip: [100, 150], torso: -58, legs: R(157, 84), foot: -45, arms: A(150, 112) }),
      P({ hip: [100, 150], torso: -58, legs: R(128, 112), foot: -45, arms: A(150, 112) }),
    ],
  },
  bulgarian_split_squat: {
    work: ['thighs'],
    planted: ['ankleN', 'ankleF'],
    props: [{ kind: 'bench', x: 34, y: 146, w: 54 }, { kind: 'dumbbell', hand: 'N' }],
    move: [1.3, 1.1], hold: [0.4, 0.3],
    frames: [
      P({ hip: [117, 93], torso: 3, legN: R(146, G), legF: R(70, 139), footF: 240, arms: HANG }),
      P({ hip: [111, 128], torso: 8, legN: R(146, G), legF: R(70, 139), footF: 240, arms: HANG }),
    ],
  },
  bodyweight_bulgarian_split_squat: {
    work: ['thighs'],
    planted: ['ankleN', 'ankleF'],
    props: [{ kind: 'bench', x: 34, y: 146, w: 54 }],
    move: [1.3, 1.1], hold: [0.4, 0.3],
    frames: [
      P({ hip: [117, 93], torso: 3, legN: R(146, G), legF: R(70, 139), footF: 240, arms: ON_HIPS(3) }),
      P({ hip: [111, 128], torso: 8, legN: R(146, G), legF: R(70, 139), footF: 240, arms: ON_HIPS(8) }),
    ],
  },
  hip_thrust: {
    box: LOW,
    work: ['thighs'],
    planted: ['ankleN'],
    props: [{ kind: 'bench', x: 14, y: 141, w: 54 }, { kind: 'barbell', hand: 'N' }],
    move: [1.0, 1.3], hold: [0.3, 0.6],
    frames: [
      P({ hip: [103, 167], torso: angleOf([103, 167], [62, 133]), legs: R(144, G), arms: R(108, 156, 1) }),
      P({ hip: [116, 133], torso: -90, legs: R(144, G), arms: R(121, 122, 1) }),
    ],
  },
  back_extension: {
    work: ['torso', 'thighs'],
    props: [{ kind: 'pad', from: [134, 115], to: [116, 133] }, { kind: 'post', x: 112, top: 134 }],
    move: [1.4, 1.2], hold: [0.4, 0.4],
    frames: [
      P({ hip: [125, 105], torso: 45, legs: A(225, 225), foot: 135, arms: rel(45, 150, 20) }),
      P({ hip: [125, 105], torso: 150, legs: A(225, 225), foot: 135, arms: rel(150, 150, 20) }),
    ],
  },
  kettlebell_swing: {
    work: ['thighs'],
    planted: ['ankleN'],
    props: [{ kind: 'kettlebell', hand: 'N' }],
    move: [0.55, 0.65], hold: [0.08, 0.15],
    frames: [
      P({ hip: [91, 100], torso: 68, ...FEET, arms: A(198, 202) }),
      P({ ...STAND, torso: -3, arms: A(88, 90) }),
    ],
  },
  barbell_bench_press: {
    box: MID,
    work: ['torso', 'upperArms'],
    planted: ['ankleN'],
    props: [{ kind: 'bench', x: 58, y: 140, w: 118 }, { kind: 'barbell', hand: 'N' }],
    move: [1.3, 1.0], hold: [0.4, 0.3],
    frames: [
      P({ hip: [149, 133], torso: 270, legs: R(184, G), arms: R(100, 63, 1) }),
      P({ hip: [149, 133], torso: 270, legs: R(184, G), arms: R(106, 118, 1) }),
    ],
  },
  dumbbell_bench_press: {
    box: MID,
    work: ['torso', 'upperArms'],
    planted: ['ankleN'],
    props: [{ kind: 'bench', x: 58, y: 140, w: 118 }, { kind: 'dumbbell', hand: 'N' }],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    ghost: 0,
    frames: [
      P({ hip: [149, 133], torso: 270, legs: R(184, G), arms: R(100, 63, 1) }),
      P({ hip: [149, 133], torso: 270, legs: R(184, G), arms: R(104, 124, 1) }),
    ],
  },
  machine_chest_press: {
    work: ['torso', 'upperArms'],
    props: [{ kind: 'box', x: 70, y: 142, w: 40 }, { kind: 'pad', from: [88, 140], to: [81, 82] }, { kind: 'handle', hand: 'N' }],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [98, 135], torso: -6, legs: R(140, G), arms: R(127, 90, 1) }),
      P({ hip: [98, 135], torso: -6, legs: R(140, G), arms: R(160, 88, 1) }),
    ],
  },
  cable_fly: {
    view: 'front',
    work: ['torso'],
    props: [
      { kind: 'post', x: 18, top: 12 }, { kind: 'post', x: 242, top: 12 },
      { kind: 'cable', from: [18, 36], hand: 'N' }, { kind: 'cable', from: [242, 36], hand: 'F' },
      { kind: 'handle', hand: 'N' }, { kind: 'handle', hand: 'F' },
    ],
    // Pulleys at shoulder height: hands start wide in line with the cables and meet in front of the chest.
    ...fly({ upper: [-12, 10], fore: [0, 6] }, FLY_CHEST),
  },
  overhead_press: {
    box: TALL,
    work: ['upperArms'],
    planted: ['ankleN'],
    props: [{ kind: 'barbell', hand: 'N' }],
    move: [1.0, 1.3], hold: [0.4, 0.3],
    frames: [
      P({ ...STAND, head: -6, arms: R(131, 30, 1) }),
      P({ ...STAND, arms: R(121, -36, 1) }),
    ],
  },
  dumbbell_shoulder_press: {
    box: TALL,
    work: ['upperArms'],
    planted: ['ankleN'],
    props: [{ kind: 'dumbbell', hand: 'N' }],
    move: [1.0, 1.3], hold: [0.4, 0.3],
    frames: [
      P({ ...STAND, arms: R(131, 31, 1) }),
      P({ ...STAND, arms: R(121, -36, 1) }),
    ],
  },
  lateral_raise: {
    view: 'front',
    work: ['upperArms'],
    props: [{ kind: 'dumbbell', hand: 'N' }, { kind: 'dumbbell', hand: 'F' }],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), armN: A(190, 186), armF: A(170, 174) }),
      P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), armN: A(268, 258), armF: A(92, 102) }),
    ],
  },
  barbell_row: {
    work: ['torso', 'upperArms'],
    planted: ['ankleN'],
    props: [{ kind: 'barbell', hand: 'N' }],
    move: [0.9, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ hip: [88, 100], torso: 72, ...FEET, arms: R(133, 153, 1) }),
      P({ hip: [88, 100], torso: 72, ...FEET, arms: R(117, 103, 1) }),
    ],
  },
  seated_cable_row: {
    box: MID,
    work: ['torso', 'upperArms'],
    props: [
      { kind: 'box', x: 62, y: 151, w: 50 }, { kind: 'pad', from: [178, 126], to: [178, 162] },
      { kind: 'post', x: 232, top: 96 }, { kind: 'cable', from: [230, 106], hand: 'N' }, { kind: 'handle', hand: 'N' },
    ],
    move: [0.9, 1.3], hold: [0.3, 0.4],
    ghost: 1,
    frames: [
      P({ hip: [90, 145], torso: 4, legs: R(168, 140), foot: 10, arms: R(160, 106, 1) }),
      P({ hip: [90, 145], torso: -4, legs: R(168, 140), foot: 10, arms: R(110, 118, 1) }),
    ],
  },
  chest_supported_db_row: {
    work: ['torso', 'upperArms'],
    planted: ['ankleN'],
    props: [{ kind: 'pad', from: [100, 133], to: [146, 96] }, { kind: 'post', x: 118, top: 118 }, { kind: 'dumbbell', hand: 'N' }],
    move: [0.9, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ hip: [95, 121], torso: 50, legs: R(70, G), arms: R(137, 155, 1) }),
      P({ hip: [95, 121], torso: 50, legs: R(70, G), arms: R(118, 116, 1) }),
    ],
  },
  seated_machine_row: {
    work: ['torso', 'upperArms'],
    props: [{ kind: 'box', x: 74, y: 145, w: 40 }, { kind: 'pad', from: [129, 96], to: [129, 128] }, { kind: 'handle', hand: 'N' }],
    move: [0.9, 1.2], hold: [0.3, 0.4],
    ghost: 1,
    frames: [
      P({ hip: [95, 138], torso: 4, legs: R(136, G), arms: R(166, 92, 1) }),
      P({ hip: [95, 138], torso: 4, legs: R(136, G), arms: R(126, 98, 1) }),
    ],
  },
  inverted_row: {
    box: [0, 76, 260, 118],
    work: ['torso', 'upperArms'],
    planted: ['ankleN', 'handN'],
    props: [{ kind: 'bar', at: [92, 100] }],
    move: [0.9, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ ...straight([200, 172], 275), foot: 0, arms: R(92, 100, 1) }),
      P({ ...straight([200, 172], 300), foot: 0, arms: R(92, 100, 1) }),
    ],
  },
  pull_up: {
    box: TALL,
    work: ['torso', 'upperArms'],
    planted: ['handN'],
    props: [{ kind: 'bar', at: [122, -40] }],
    move: [1.0, 1.3], hold: [0.4, 0.3],
    frames: [
      P({ hip: [118, 84], torso: 2, legs: A(186, 225), arms: R(122, -40, 1) }),
      P({ hip: [116, 34], torso: 6, legs: A(186, 225), arms: R(122, -40, 1) }),
    ],
  },
  lat_pulldown: {
    box: [-10, -18, 280, 216],
    work: ['torso', 'upperArms'],
    props: [
      { kind: 'box', x: 78, y: 146, w: 40 }, { kind: 'pad', from: [108, 129], to: [128, 127] },
      { kind: 'cable', from: [102, -18], hand: 'N' }, { kind: 'handle', hand: 'N' },
    ],
    move: [0.9, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [100, 140], torso: -4, legs: R(140, G), arms: R(102, 18, 1) }),
      P({ hip: [100, 140], torso: -12, legs: R(140, G), arms: R(106, 86, 1) }),
    ],
  },
  walking_lunge: {
    work: ['thighs'],
    props: [{ kind: 'dumbbell', hand: 'N' }],
    move: [0.5, 0.9, 1.0, 0.5, 0.5, 0.9, 1.0, 0.5], hold: [0.3, 0, 0.3, 0, 0.3, 0, 0.3, 0],
    ghost: null,
    frames: [
      standAt(X, HANG),
      standAt(X, HANG, { leg: 'N', to: [142, 158] }),
      lunge(138, 162, 124, 'N', HANG),
      standAt(X, HANG, { leg: 'N', to: [142, 158] }),
      standAt(X, HANG),
      standAt(X, HANG, { leg: 'F', to: [142, 158] }),
      lunge(138, 162, 124, 'F', HANG),
      standAt(X, HANG, { leg: 'F', to: [142, 158] }),
    ],
  },
  reverse_lunge: {
    work: ['thighs'],
    props: [{ kind: 'dumbbell', hand: 'N' }],
    move: [0.5, 0.9, 1.0, 0.5, 0.5, 0.9, 1.0, 0.5], hold: [0.3, 0, 0.3, 0, 0.3, 0, 0.3, 0],
    ghost: null,
    frames: [
      standAt(X, HANG),
      standAt(X, HANG, { leg: 'F', to: [100, 160] }),
      lunge(96, X, 48, 'N', HANG),
      standAt(X, HANG, { leg: 'F', to: [100, 160] }),
      standAt(X, HANG),
      standAt(X, HANG, { leg: 'N', to: [100, 160] }),
      lunge(96, X, 48, 'F', HANG),
      standAt(X, HANG, { leg: 'N', to: [100, 160] }),
    ],
  },
  step_up: {
    box: [-20, -48, 300, 231],
    work: ['thighs'],
    props: [{ kind: 'box', x: 134, y: 140, w: 62 }, { kind: 'dumbbell', hand: 'N' }],
    ...STEP_TIMES,
    ghost: null,
    frames: stepUp(140, HANG),
  },
  farmers_carry: {
    work: ['forearms', 'torso'],
    props: [{ kind: 'dumbbell', hand: 'N' }],
    ...WALK_TIMES,
    ghost: null,
    frames: walk(false),
  },
  plank: {
    box: LOW,
    work: ['torso'],
    frames: [P({ ...straight([40, 166], 80.4), foot: 165, arms: A(180, 90) })],
  },
  hanging_leg_raise: {
    box: TALL,
    work: ['torso', 'thighs'],
    planted: ['handN'],
    props: [{ kind: 'bar', at: [122, -40] }],
    move: [1.1, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [119, 83], torso: 2, legs: A(182, 182), arms: R(122, -40, 1) }),
      P({ hip: [116, 83], torso: -6, legs: A(88, 88), arms: R(122, -40, 1) }),
    ],
  },
  cable_crunch: {
    box: MID,
    work: ['torso'],
    props: [{ kind: 'post', x: 238, top: 6 }, { kind: 'cable', from: [236, 18], hand: 'N' }],
    move: [1.1, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [100, 130], torso: 10, legs: A(180, 270), foot: 270, arms: rel(10, 120, -30) }),
      P({ hip: [100, 130], torso: 112, legs: A(180, 270), foot: 270, arms: rel(112, 120, -30) }),
    ],
  },
  dumbbell_curl: {
    work: ['forearms', 'upperArms'],
    planted: ['ankleN', 'elbowN'],
    props: [{ kind: 'dumbbell', hand: 'N' }],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [P({ ...STAND, arms: A(178, 178) }), P({ ...STAND, arms: A(178, 22) })],
  },
  triceps_pushdown: {
    work: ['upperArms'],
    planted: ['ankleN', 'elbowN'],
    props: [{ kind: 'post', x: 210, top: 4 }, { kind: 'cable', from: [207, 14], hand: 'N' }, { kind: 'handle', hand: 'N' }],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    ghost: 1,
    frames: [P({ ...STAND, torso: 6, arms: A(172, 40) }), P({ ...STAND, torso: 6, arms: A(172, 172) })],
  },
  face_pull: {
    box: [-10, -16, 280, 216],
    work: ['upperArms', 'torso'],
    planted: ['ankleN'],
    props: [{ kind: 'post', x: 222, top: 6 }, { kind: 'cable', from: [219, 30], hand: 'N' }],
    move: [0.9, 1.3], hold: [0.3, 0.4],
    ghost: 1,
    frames: [P({ ...STAND, torso: -3, arms: A(86, 88) }), P({ ...STAND, torso: -3, arms: A(98, -28) })],
  },
  standing_calf_raise: {
    box: [-10, -28, 280, 216],
    work: ['shins'],
    planted: ['toeN'],
    props: [{ kind: 'box', x: 112, y: 160, w: 60 }],
    move: [0.45, 0.45, 0.6, 0.6], hold: [0.5, 0, 0.5, 0],
    ghost: 2,
    frames: [
      P({ hip: [107, 73], torso: 0, legs: R(106.8, 161.8), foot: 70, arms: HANG }),
      P({ hip: [107, 66], torso: 0, legs: R(106.1, 155.2), foot: 97.5, arms: HANG }),
      P({ hip: [108, 60], torso: 0, legs: R(108.5, 149), foot: 125, arms: HANG }),
      P({ hip: [107, 66], torso: 0, legs: R(106.1, 155.2), foot: 97.5, arms: HANG }),
    ],
  },
  dead_bug: {
    box: LOW,
    work: ['torso'],
    move: [1.2, 1.0, 1.2, 1.0], hold: [0.3, 0.4, 0.3, 0.4],
    ghost: null,
    frames: [
      P({ hip: LIE, torso: 270, legs: A(0, 90), arms: A(0, 0) }),
      P({ hip: LIE, torso: 270, legN: A(0, 90), legF: A(96, 96), armN: A(-82, -82), armF: A(0, 0) }),
      P({ hip: LIE, torso: 270, legs: A(0, 90), arms: A(0, 0) }),
      P({ hip: LIE, torso: 270, legN: A(96, 96), legF: A(0, 90), armN: A(0, 0), armF: A(-82, -82) }),
    ],
  },
  reverse_crunch: {
    box: LOW,
    work: ['torso'],
    move: [1.1, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: LIE, torso: 270, legs: A(30, 125), arms: A(90, 90) }),
      P({ hip: [124, 160], torso: 262, legs: A(-25, 70), arms: A(98, 90) }),
    ],
  },
  mountain_climbers: {
    box: LOW,
    work: ['torso', 'thighs'],
    planted: ['handN'],
    move: [0.35, 0.35], hold: [0.05, 0.05],
    ghost: null,
    frames: [
      P({ hip: [100, 124], torso: 70, legN: R(122, 158), legF: R(24, 166), footN: 150, footF: 165, arms: R(151, G, 1) }),
      P({ hip: [100, 124], torso: 70, legN: R(24, 166), legF: R(122, 158), footN: 165, footF: 150, arms: R(151, G, 1) }),
    ],
  },
  flutter_kicks: {
    box: LOW,
    work: ['torso', 'thighs'],
    move: [0.35, 0.35], hold: [0.02, 0.02],
    ghost: null,
    frames: [
      P({ hip: LIE, torso: 270, legN: A(76, 76), legF: A(92, 92), foot: 10, arms: A(92, 92) }),
      P({ hip: LIE, torso: 270, legN: A(92, 92), legF: A(76, 76), foot: 10, arms: A(92, 92) }),
    ],
  },
  lying_leg_raise: {
    box: MID,
    work: ['torso', 'thighs'],
    move: [1.2, 1.5], hold: [0.3, 0.4],
    frames: [
      P({ hip: LIE, torso: 270, legs: A(84, 84), foot: 10, arms: A(92, 92) }),
      P({ hip: LIE, torso: 270, legs: A(2, 2), foot: 270, arms: A(92, 92) }),
    ],
  },
  side_plank: {
    box: MID,
    work: ['torso'],
    frames: [P({ ...straight([40, 168], 74), foot: 150, armN: A(180, 90), armF: A(0, 0) })],
  },
  hollow_body_hold: {
    box: LOW,
    work: ['torso'],
    frames: [P({ hip: LIE, torso: 288, legs: A(76, 76), foot: 60, arms: A(282, 282) })],
  },
  bicycle_crunch: {
    box: LOW,
    work: ['torso'],
    move: [0.7, 0.7], hold: [0.15, 0.15],
    ghost: null,
    frames: [
      P({ hip: LIE, torso: 300, legN: A(25, 120), legF: A(80, 80), arms: OUT(rel(300, 30, 170)) }),
      P({ hip: LIE, torso: 300, legN: A(80, 80), legF: A(25, 120), arms: OUT(rel(300, 30, 170)) }),
    ],
  },
  v_up: {
    box: MID,
    work: ['torso', 'thighs'],
    move: [0.9, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: LIE, torso: 270, legs: A(88, 88), foot: 10, arms: A(276, 276) }),
      P({ hip: [140, 168], torso: 320, legs: A(42, 42), foot: 60, arms: A(390, 392) }),
    ],
  },
  single_leg_balance: {
    work: ['shins', 'thighs'],
    frames: [P({ ...STAND, legF: A(186, 245), footF: 160, armN: A(196, 190), armF: A(165, 170) })],
  },
  wall_push_up: {
    work: ['torso', 'upperArms'],
    planted: ['ankleN', 'handN'],
    props: [{ kind: 'wall', x: 200 }],
    move: [1.1, 1.0], hold: [0.3, 0.3],
    frames: [
      P({ ...straight([90, G], 15.7), arms: R(199, 47, 1) }),
      P({ ...straight([90, G], 30), arms: R(199, 47, 1) }),
    ],
  },
  kneeling_push_up: {
    box: LOW,
    work: ['torso', 'upperArms'],
    planted: ['kneeN', 'handN'],
    move: [0.6, 0.6, 0.5, 0.5], hold: [0.3, 0, 0.3, 0],
    ghost: 2,
    frames: [kneelPush(47), kneelPush(62), kneelPush(77), kneelPush(62)],
  },
  sit_to_stand: {
    work: ['thighs'],
    planted: ['ankleN'],
    props: [CHAIR],
    move: [0.7, 0.9, 1.0, 0.9], hold: [0.4, 0, 0.5, 0],
    ghost: null,
    frames: [
      P({ hip: [88, 124], torso: 4, legs: R(128, G), arms: rel(4, 150, 100) }),
      P({ hip: [94, 122], torso: 36, legs: R(128, G), arms: rel(36, 150, 100) }),
      P({ hip: [127, 88], torso: 1, legs: R(128, G), arms: rel(1, 150, 100) }),
      P({ hip: [98, 116], torso: 30, legs: R(128, G), arms: rel(30, 150, 100) }),
    ],
  },
  supported_squat: {
    work: ['thighs'],
    planted: ['ankleN', 'handN'],
    props: [{ kind: 'post', x: 165, top: 90 }],
    move: [1.3, 1.1], hold: [0.4, 0.3],
    frames: [
      P({ ...STAND, arms: R(160, 90, 1) }),
      P({ hip: [94, 132], torso: 30, ...FEET, arms: R(160, 90, 1) }),
    ],
  },
  wall_sit: {
    work: ['thighs'],
    props: [{ kind: 'wall', x: 58 }],
    frames: [P({ hip: [74, 134], torso: 0, legs: R(120, G), arms: rel(0, 172, 140) })],
  },
  low_step_up: {
    box: [-12, -30, 284, 218],
    work: ['thighs'],
    props: [{ kind: 'box', x: 134, y: 156, w: 70 }],
    ...STEP_TIMES,
    ghost: null,
    frames: stepUp(156, HANG),
  },
  doorway_row: {
    work: ['torso', 'upperArms'],
    planted: ['ankleN', 'handN'],
    props: [{ kind: 'post', x: 188, top: 12 }],
    move: [0.9, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ ...straight([150, G], -10), arms: R(182, 72, 1) }),
      P({ ...straight([150, G], 2), arms: R(182, 72, 1) }),
    ],
  },
  band_row: {
    box: LOW,
    work: ['torso', 'upperArms'],
    props: [{ kind: 'band', from: [160, 166], hand: 'N' }],
    move: [0.9, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ hip: [70, 168], torso: 15, legs: A(92, 92), foot: 0, arms: R(150, 133, 1) }),
      P({ hip: [70, 168], torso: -6, legs: A(92, 92), foot: 0, arms: R(80, 145, 1) }),
    ],
  },
  supported_calf_raise: {
    work: ['shins'],
    planted: ['toeN', 'handN'],
    props: [{ kind: 'post', x: 151, top: 80 }],
    move: [0.9, 1.2], hold: [0.5, 0.4],
    frames: [
      P({ hip: [X, 88], torso: 0, legs: R(X, G), arms: R(146, 78, 1) }),
      P({ hip: [121, 80], torso: 0, legs: R(122.5, 169), foot: 125, arms: R(146, 78, 1) }),
    ],
  },
  standing_hip_abduction: {
    view: 'front',
    work: ['thighs'],
    move: [0.9, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ hip: [130, 88], torso: 0, legN: A(182, 180), legF: A(178, 180), armN: A(190, 184), armF: A(170, 176) }),
      P({ hip: [132, 88], torso: 3, legN: A(212, 212), legF: A(178, 180), armN: A(195, 186), armF: A(170, 176) }),
    ],
  },
  bird_dog: {
    box: LOW,
    work: ['torso', 'thighs'],
    move: [1.1, 1.0, 1.1, 1.0], hold: [0.3, 0.6, 0.3, 0.6],
    ghost: null,
    frames: [
      P({ hip: [105, 128], torso: 66, legs: A(180, 270), foot: 270, arms: A(180, 180) }),
      P({ hip: [105, 128], torso: 66, legN: A(180, 270), legF: A(262, 266), footN: 270, footF: 360, armN: A(180, 180), armF: A(78, 80) }),
      P({ hip: [105, 128], torso: 66, legs: A(180, 270), foot: 270, arms: A(180, 180) }),
      P({ hip: [105, 128], torso: 66, legN: A(262, 266), legF: A(180, 270), footN: 360, footF: 270, armN: A(78, 80), armF: A(180, 180) }),
    ],
  },
  tandem_stance: {
    work: ['shins'],
    frames: [P({ hip: [X, 88], torso: 0, legN: R(128, G), legF: R(113, G), armN: A(192, 186), armF: A(168, 174) })],
  },
  heel_to_toe_walk: {
    work: ['shins'],
    move: [0.6, 0.6, 0.6, 0.6], hold: [0.3, 0, 0.3, 0],
    ghost: null,
    frames: [
      P({ hip: [X, 88], torso: 0, legN: R(128, G), legF: R(113, G), armN: A(192, 186), armF: A(168, 174) }),
      P({ hip: [X, 87], torso: 0, legN: R(121, G), legF: R(124, 162), footF: 100, armN: A(192, 186), armF: A(168, 174) }),
      P({ hip: [X, 88], torso: 0, legN: R(113, G), legF: R(128, G), armN: A(192, 186), armF: A(168, 174) }),
      P({ hip: [X, 87], torso: 0, legN: R(124, 162), legF: R(121, G), footN: 100, armN: A(192, 186), armF: A(168, 174) }),
    ],
  },
  single_leg_balance_reach: {
    work: ['shins', 'thighs'],
    planted: ['ankleN'],
    move: [0.8, 0.8, 0.8, 0.8], hold: [0.1, 0.4, 0.1, 0.4],
    ghost: null,
    frames: [
      P({ hip: [118, 90], torso: 2, legN: R(X, G), legF: R(122, 160), footF: 100, arms: A(185, 182) }),
      P({ hip: [110, 104], torso: 12, legN: R(X, G), legF: R(162, 174), footF: 90, arms: A(185, 182) }),
      P({ hip: [118, 90], torso: 2, legN: R(X, G), legF: R(122, 160), footF: 100, arms: A(185, 182) }),
      P({ hip: [124, 102], torso: -6, legN: R(X, G), legF: R(72, 172), footF: 110, arms: A(185, 182) }),
    ],
  },
  heel_slide: {
    box: LOW,
    work: ['torso'],
    move: [1.4, 1.2, 1.4, 1.2], hold: [0.3, 0.3, 0.3, 0.3],
    ghost: null,
    frames: [
      P({ hip: LIE, torso: 270, legs: R(170, 172), arms: A(92, 92) }),
      P({ hip: LIE, torso: 270, legN: R(218, 172), legF: R(170, 172), arms: A(92, 92) }),
      P({ hip: LIE, torso: 270, legs: R(170, 172), arms: A(92, 92) }),
      P({ hip: LIE, torso: 270, legN: R(170, 172), legF: R(218, 172), arms: A(92, 92) }),
    ],
  },
  brisk_walk: { work: ['thighs', 'shins'], ...WALK_TIMES, ghost: null, frames: walk(true) },
  incline_treadmill_walk: {
    work: ['thighs', 'shins'],
    props: [{ kind: 'post', x: 200, top: 70 }, { kind: 'rail', x: 70, w: 140 }],
    ...WALK_TIMES,
    ghost: null,
    frames: walk(true, 5),
  },
  marching_in_place: {
    work: ['thighs'],
    move: [0.45, 0.45, 0.45, 0.45], hold: [0.05, 0.05, 0.05, 0.05],
    ghost: null,
    frames: [
      P({ hip: [X, 87], torso: 0, legN: A(95, 175), legF: A(180, 180), armN: A(196, 200), armF: A(160, 120) }),
      P({ hip: [X, 87], torso: 0, legs: A(180, 180), arms: A(180, 180) }),
      P({ hip: [X, 87], torso: 0, legN: A(180, 180), legF: A(95, 175), armN: A(160, 120), armF: A(196, 200) }),
      P({ hip: [X, 87], torso: 0, legs: A(180, 180), arms: A(180, 180) }),
    ],
  },
  bodyweight_good_morning: {
    work: ['thighs'],
    planted: ['ankleN', 'toeN'],
    move: [1.5, 1.1], hold: [0.4, 0.3],
    frames: [
      P({ ...STAND, arms: ON_HIPS(0) }),
      P({ hip: [88, 97], torso: 72, ...FEET, arms: ON_HIPS(72) }),
    ],
  },
  seated_punches: {
    work: ['upperArms', 'torso'],
    props: [CHAIR],
    move: [0.3, 0.3], hold: [0.08, 0.08],
    ghost: null,
    frames: [
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, armN: A(86, 89), armF: A(150, 10) }),
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, armN: A(150, 10), armF: A(86, 89) }),
    ],
  },
  seated_band_chest_press: {
    work: ['torso', 'upperArms'],
    props: [CHAIR, { kind: 'band', from: [86, 74], hand: 'N' }],
    move: [1.0, 1.2], hold: [0.3, 0.4],
    ghost: 1,
    frames: [
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: R(118, 80, 1) }),
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: R(163, 74, 1) }),
    ],
  },
  stationary_bike: {
    work: ['thighs'],
    props: [
      { kind: 'wheel', at: [150, 152], r: 16 }, { kind: 'post', x: 104, top: 106 },
      { kind: 'pad', from: [92, 102], to: [116, 102] }, { kind: 'pad', from: [162, 176], to: [172, 84] },
    ],
    move: Array(8).fill(0.16), hold: Array(8).fill(0),
    ghost: null,
    frames: circle([150, 152], 16, 8).map(([n, f]) =>
      P({ hip: [106, 96], torso: 28, legN: R(n[0], n[1]), legF: R(f[0], f[1]), arms: R(171, 84, 1) })),
  },
  rowing_machine: {
    box: LOW,
    work: ['thighs', 'torso', 'upperArms'],
    props: [
      { kind: 'rail', x: 26, w: 190 }, { kind: 'wheel', at: [214, 150], r: 15 },
      { kind: 'pad', from: [186, 150], to: [192, 172] }, { kind: 'cable', from: [205, 146], hand: 'N' }, { kind: 'handle', hand: 'N' },
    ],
    move: [0.7, 0.45, 0.6, 0.9], hold: [0.1, 0, 0.2, 0],
    ghost: null,
    frames: [
      P({ hip: [118, 166], torso: 30, legs: R(180, 160), foot: 20, arms: R(178, 128, 1) }),
      P({ hip: [94, 166], torso: 20, legs: R(180, 160), foot: 20, arms: R(160, 124, 1) }),
      P({ hip: [94, 166], torso: -18, legs: R(180, 160), foot: 20, arms: R(102, 132, 1) }),
      P({ hip: [104, 166], torso: 24, legs: R(180, 160), foot: 20, arms: R(165, 124, 1) }),
    ],
  },
  arm_ergometer: {
    work: ['upperArms', 'torso'],
    props: [CHAIR, { kind: 'post', x: 150, top: 76 }, { kind: 'wheel', at: [150, 74], r: 10 }],
    move: Array(8).fill(0.2), hold: Array(8).fill(0),
    ghost: null,
    frames: circle([150, 74], 10, 8).map(([n, f]) => P({ hip: SEAT, torso: 0, ...SEAT_FEET, armN: R(n[0], n[1], 1), armF: R(f[0], f[1], 1) })),
  },
  leg_swings: {
    work: ['thighs'],
    planted: ['ankleF', 'handF'],
    props: [{ kind: 'post', x: 151, top: 80 }],
    move: [0.35, 0.35, 0.35, 0.35], hold: [0.05, 0, 0.05, 0],
    ghost: null,
    frames: [
      P({ hip: [X, 88], torso: 0, legN: A(132, 142), legF: R(X, G), armN: ON_HIPS(0), armF: R(146, 84, 1) }),
      P({ hip: [X, 88], torso: 1, legN: A(178, 200), legF: R(X, G), armN: ON_HIPS(1), armF: R(146, 84, 1) }),
      P({ hip: [X, 88], torso: 2, legN: A(212, 214), legF: R(X, G), footN: 120, armN: ON_HIPS(2), armF: R(146, 84, 1) }),
      P({ hip: [X, 88], torso: 1, legN: A(178, 200), legF: R(X, G), armN: ON_HIPS(1), armF: R(146, 84, 1) }),
    ],
  },
  walkout: {
    work: ['thighs', 'torso', 'upperArms'],
    move: [0.9, 0.7, 0.7, 0.7, 0.7, 0.9], hold: [0.3, 0.1, 0, 0.5, 0, 0.1],
    ghost: null,
    frames: [
      P({ hip: [69, 88], torso: 0, legs: R(70, G), arms: R(78, 94, 1) }),
      P({ hip: [60, 98], torso: 150, legs: R(70, G), arms: R(100, G, 1) }),
      P({ hip: [74, 114], torso: 108, legs: R(70, G), arms: R(152, G, 1) }),
      P({ ...straight([70, 166], 70), foot: 165, arms: R(205, G, 1) }),
      P({ hip: [74, 114], torso: 108, legs: R(70, G), arms: R(152, G, 1) }),
      P({ hip: [60, 98], torso: 150, legs: R(70, G), arms: R(100, G, 1) }),
    ],
  },
  rock_backs: {
    box: LOW,
    work: ['thighs', 'torso'],
    planted: ['handN'],
    move: [1.1, 1.0], hold: [0.3, 0.6],
    frames: [
      P({ hip: [105, 128], torso: 66, legs: A(180, 270), foot: 270, arms: R(154, G, 1) }),
      P({ hip: [65, 151], torso: 80, legs: A(120, 270), foot: 270, arms: R(154, G, 1) }),
    ],
  },
  ankle_rocks: {
    box: MID,
    work: ['shins'],
    planted: ['ankleN', 'kneeF'],
    move: [1.0, 1.0], hold: [0.3, 0.5],
    frames: [
      P({ hip: [100, 130], torso: 2, legN: R(140, G), legF: A(180, 270), footF: 270, arms: ON_HIPS(2) }),
      P({ hip: [112, 132], torso: 4, legN: R(140, G), legF: A(195, 270), footF: 270, arms: ON_HIPS(4) }),
    ],
  },
  lunge_and_reach: {
    work: ['thighs', 'torso'],
    move: [0.9, 0.9, 0.6, 0.6, 0.6, 0.6, 0.9], hold: [0.2, 0.4, 0, 0.5, 0, 0.2, 0.2],
    ghost: null,
    frames: [
      P({ hip: [X - 1, 88], torso: 0, legs: R(X, G), arms: R(128, 94, 1) }),
      P({ hip: [110, 140], torso: 60, legN: R(150, G), legF: R(28, 166), footF: 128, arms: R(160, G, 1) }),
      P({ hip: [110, 142], torso: 74, legN: R(150, G), legF: R(28, 166), footF: 128, armN: R(152, 175, 1), armF: R(165, G, 1) }),
      P({ hip: [110, 140], torso: 60, legN: R(150, G), legF: R(28, 166), footF: 128, armN: R(214, 100, 1), armF: R(160, G, 1) }),
      P({ hip: [110, 140], torso: 60, legN: R(150, G), legF: R(28, 166), footF: 128, armN: R(166, 44, 1), armF: R(160, G, 1) }),
      P({ hip: [110, 140], torso: 60, legN: R(150, G), legF: R(28, 166), footF: 128, armN: R(214, 100, 1), armF: R(160, G, 1) }),
      P({ hip: [110, 140], torso: 60, legN: R(150, G), legF: R(28, 166), footF: 128, arms: R(160, G, 1) }),
    ],
  },
  // ---- Stretches and mobility moves (mobility sessions). Holds: two key positions a
  // breath apart, so the figure eases into the stretch and back a little.
  kneeling_hip_flexor_stretch: {
    box: MID,
    work: ['thighs'],
    planted: ['ankleN', 'kneeF'],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: [96, 132], torso: 0, legN: R(146, G), legF: R(42, 176), footF: 270, arms: ON_HIPS(0) }),
      P({ hip: [106, 135], torso: 0, legN: R(146, G), legF: R(42, 176), footF: 270, arms: ON_HIPS(0) }),
    ],
  },
  standing_hip_flexor_stretch: {
    work: ['thighs'],
    planted: ['ankleN', 'toeF'],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: [114, 108], torso: 0, legN: R(152, G), legF: R(52, 166), footF: 128, arms: ON_HIPS(0) }),
      P({ hip: [118, 112], torso: 0, legN: R(152, G), legF: R(52, 166), footF: 128, arms: ON_HIPS(0) }),
    ],
  },
  lying_figure_four_stretch: {
    box: MID,
    work: ['thighs'],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: LIE, torso: 270, legN: A(-10, 80), legF: R(132, 127), armN: R(150, 141, 1), armF: R(150, 141, 1) }),
      P({ hip: LIE, torso: 270, legN: A(-24, 70), legF: R(122, 130), armN: R(147, 144, 1), armF: R(147, 144, 1) }),
    ],
  },
  seated_figure_four_stretch: {
    work: ['thighs'],
    planted: ['ankleN'],
    props: [CHAIR],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: SEAT, torso: 4, legN: R(135, G), legF: R(140, 124), arms: rel(4, 150, 110) }),
      P({ hip: SEAT, torso: 30, legN: R(135, G), legF: R(140, 124), arms: rel(30, 150, 110) }),
    ],
  },
  lying_hamstring_stretch: {
    box: MID,
    work: ['thighs'],
    move: [1.6, 2.0], hold: [0.5, 1.4],
    frames: [
      P({ hip: LIE, torso: 270, legN: A(-4, 84), legF: R(178, G), armN: R(138, 138, 1), armF: R(138, 138, 1) }),
      P({ hip: LIE, torso: 270, legN: A(-6, -6), legF: R(178, G), armN: R(136, 138, 1), armF: R(136, 138, 1) }),
    ],
  },
  seated_hamstring_stretch: {
    work: ['thighs'],
    planted: ['ankleN', 'ankleF'],
    props: [CHAIR],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: SEAT, torso: 4, legN: R(166, G), legF: R(132, G), footN: 30, arms: rel(4, 160, 130) }),
      P({ hip: SEAT, torso: 34, legN: R(166, G), legF: R(132, G), footN: 30, arms: rel(34, 160, 140) }),
    ],
  },
  downward_dog: {
    box: MID,
    work: ['thighs', 'shins'],
    planted: ['handN'],
    move: [1.8, 1.8], hold: [0.6, 1.4],
    frames: [
      P({ hip: [112, 104], torso: 236, legs: R(160, 172), foot: 120, arms: R(46, 176, 1) }),
      P({ hip: [118, 98], torso: 232, legs: R(161, G), foot: 98, arms: R(46, 176, 1) }),
    ],
  },
  wall_calf_stretch: {
    work: ['shins'],
    planted: ['ankleN', 'ankleF', 'handN'],
    props: [{ kind: 'wall', x: 200 }],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: [118, 96], torso: 16, legN: R(152, G), legF: R(84, G), arms: R(199, 70, 1) }),
      P({ hip: [126, 98], torso: 22, legN: R(152, G), legF: R(84, G), arms: R(199, 70, 1) }),
    ],
  },
  standing_quad_stretch: {
    work: ['thighs'],
    planted: ['ankleN', 'handN'],
    props: [{ kind: 'wall', x: 164 }],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: [X - 1, 88], torso: 0, legN: R(X, G), legF: A(182, 345), footF: 300, armN: R(160, 88, 1), armF: R(112, 104, 1) }),
      P({ hip: [X - 1, 88], torso: 2, legN: R(X, G), legF: A(188, 352), footF: 305, armN: R(160, 88, 1), armF: R(112, 102, 1) }),
    ],
  },
  doorway_chest_stretch: {
    box: TALL,
    work: ['torso', 'upperArms'],
    planted: ['handN'],
    props: [{ kind: 'post', x: 92, top: -30 }],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: [124, 88], torso: 0, legs: R(124, G), armN: R(94, -2, 1), armF: HANG }),
      P({ hip: [134, 88], torso: 2, legN: R(150, G), legF: R(124, G), armN: R(94, -2, 1), armF: HANG }),
    ],
  },
  seated_chest_opener: {
    work: ['torso'],
    planted: ['handN'],
    props: [CHAIR],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: SEAT, torso: 2, ...SEAT_FEET, arms: R(76, 130, 1) }),
      P({ hip: [96, 124], torso: -4, head: -10, ...SEAT_FEET, arms: R(76, 130, 1) }),
    ],
  },
  childs_pose: {
    box: LOW,
    work: ['torso'],
    frames: [P({ hip: [64, 153], torso: 108, legs: A(120, 270), foot: 270, arms: A(95, 95) })],
  },
  cobra: {
    box: LOW,
    work: ['torso'],
    planted: ['handN', 'ankleN'],
    move: [1.8, 1.8], hold: [0.5, 1.2],
    frames: [
      P({ hip: [110, 174], torso: 84, head: 78, legs: A(272, 272), foot: 270, arms: R(152, 176, 1) }),
      P({ hip: [110, 174], torso: 58, head: 50, legs: A(272, 272), foot: 270, arms: R(152, 176, 1) }),
    ],
  },
  knee_hug: {
    box: MID,
    work: ['torso'],
    move: [1.6, 1.6], hold: [0.4, 1.0],
    frames: [
      P({ hip: LIE, torso: 270, legs: A(-4, 84), arms: R(144, 132, 1) }),
      P({ hip: LIE, torso: 270, legs: A(-22, 70), arms: R(130, 134, 1) }),
    ],
  },
  standing_side_bend: {
    view: 'front',
    box: TALL,
    work: ['torso'],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: [130, 85], torso: 0, legN: A(186, 180), legF: A(174, 180), armN: A(-4, 2), armF: A(172, 176) }),
      P({ hip: [128, 85], torso: 16, legN: A(186, 180), legF: A(174, 180), armN: A(28, 52), armF: A(168, 172) }),
    ],
  },
  seated_side_bend: {
    view: 'front',
    box: TALL,
    work: ['torso'],
    props: [{ kind: 'bench', x: 104, y: 132, w: 52 }],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: [130, 119], torso: 0, legN: { a: [184, 180], s: [0.25, 1] }, legF: { a: [176, 180], s: [0.25, 1] }, armN: A(-4, 2), armF: A(172, 176) }),
      P({ hip: [130, 119], torso: 16, legN: { a: [184, 180], s: [0.25, 1] }, legF: { a: [176, 180], s: [0.25, 1] }, armN: A(28, 52), armF: A(168, 172) }),
    ],
  },
  butterfly_stretch: {
    view: 'front',
    box: MID,
    work: ['thighs'],
    planted: ['ankleN', 'ankleF'],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: [130, 158], torso: 0, legN: R(122, 175, 1), legF: R(138, 175, -1), armN: R(124, 170, 1), armF: R(136, 170, -1) }),
      P({ hip: [130, 158], torso: 8, legN: R(122, 175, 1), legF: R(138, 175, -1), armN: R(124, 170, 1), armF: R(136, 170, -1) }),
    ],
  },
  neck_side_stretch: {
    view: 'front',
    work: ['torso'],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), armN: A(184, 182), armF: A(176, 178) }),
      P({ hip: [130, 88], torso: 0, head: -30, legN: A(184, 180), legF: A(176, 180), armN: A(184, 182), armF: A(176, 178) }),
    ],
  },
  deep_squat_hold: {
    work: ['thighs'],
    planted: ['ankleN', 'handN'],
    props: [{ kind: 'post', x: 170, top: 90 }],
    move: [2.0, 2.0], hold: [0.6, 1.4],
    frames: [
      P({ hip: [100, 150], torso: 24, ...FEET, arms: R(168, 116, 1) }),
      P({ hip: [98, 156], torso: 20, ...FEET, arms: R(168, 116, 1) }),
    ],
  },
  belly_breathing: {
    box: MID,
    work: ['torso'],
    frames: [P({ hip: LIE, torso: 270, legs: R(178, G), arms: A(92, 92) })],
  },
  // Short hard efforts (cardio.hard_efforts.v1): low-impact moves first, jumping versions
  // for those who ask for them.
  step_jacks: {
    view: 'front',
    box: TALL,
    work: ['thighs', 'upperArms'],
    move: [0.35, 0.35, 0.35, 0.35], hold: [0.05, 0.05, 0.05, 0.05],
    ghost: null,
    frames: [
      P({ hip: [130, 88], torso: 0, legN: R(120, G, 1), legF: R(140, G, -1), armN: A(190, 186), armF: A(170, 174) }),
      P({ hip: [127, 90], torso: -2, legN: R(100, G, 1), legF: R(136, G, -1), armN: A(330, 340), armF: A(30, 20) }),
      P({ hip: [130, 88], torso: 0, legN: R(120, G, 1), legF: R(140, G, -1), armN: A(190, 186), armF: A(170, 174) }),
      P({ hip: [133, 90], torso: 2, legN: R(124, G, 1), legF: R(160, G, -1), armN: A(330, 340), armF: A(30, 20) }),
    ],
  },
  jumping_jacks: {
    view: 'front',
    box: TALL,
    work: ['thighs', 'upperArms'],
    move: [0.3, 0.3], hold: [0.04, 0.04],
    ghost: null,
    frames: [
      P({ hip: [130, 88], torso: 0, legN: R(120, G, 1), legF: R(140, G, -1), armN: A(190, 186), armF: A(170, 174) }),
      P({ hip: [130, 91], torso: 0, legN: R(100, G, 1), legF: R(160, G, -1), armN: A(330, 340), armF: A(30, 20) }),
    ],
  },
  shadow_boxing: {
    work: ['upperArms', 'torso'],
    planted: ['ankleN', 'ankleF'],
    move: [0.25, 0.25], hold: [0.1, 0.1],
    ghost: null,
    frames: [
      P({ hip: [121, 92], torso: 6, legN: R(142, G), legF: R(100, 170), footF: 120, armN: R(195, 38, 1), armF: R(142, 52, 1) }),
      P({ hip: [121, 92], torso: 6, legN: R(142, G), legF: R(100, 170), footF: 120, armN: R(142, 52, 1), armF: R(195, 38, 1) }),
    ],
  },
  skater_steps: {
    view: 'front',
    work: ['thighs'],
    move: [0.55, 0.55], hold: [0.15, 0.15],
    ghost: null,
    frames: [
      P({ hip: [104, 104], torso: -10, legN: R(96, G, 1), legF: R(122, 166, -1), footF: 100, armN: A(150, 140), armF: A(160, 150) }),
      P({ hip: [156, 104], torso: 10, legN: R(138, 166, 1), legF: R(164, G, -1), armN: A(200, 210), armF: A(210, 220) }),
    ],
  },
  step_back_burpee: {
    work: ['thighs', 'torso', 'upperArms'],
    move: [0.6, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3, 0.6], hold: [0.2, 0.1, 0, 0.1, 0, 0.25, 0, 0.1, 0, 0.1],
    ghost: null,
    frames: [
      P({ hip: [149, 88], torso: 0, legs: R(150, G), arms: R(156, 100, 1) }),
      P({ hip: [118, 146], torso: 58, legs: R(150, G), arms: R(177, G, 1) }),
      P({ hip: [124, 128], torso: 70, legN: R(150, G), legF: R(100, 150), footF: 150, arms: R(177, G, 1) }),
      P({ hip: [124, 126], torso: 70, legN: R(150, G), legF: R(46, 166), footF: 165, arms: R(177, G, 1) }),
      P({ hip: [124, 124], torso: 70, legN: R(100, 150), legF: R(46, 166), footN: 150, footF: 165, arms: R(177, G, 1) }),
      P({ ...straight([46, 166], 66), foot: 165, arms: R(177, G, 1) }),
      P({ hip: [124, 124], torso: 70, legN: R(100, 150), legF: R(46, 166), footN: 150, footF: 165, arms: R(177, G, 1) }),
      P({ hip: [124, 126], torso: 70, legN: R(150, G), legF: R(46, 166), footF: 165, arms: R(177, G, 1) }),
      P({ hip: [124, 128], torso: 70, legN: R(150, G), legF: R(100, 150), footF: 150, arms: R(177, G, 1) }),
      P({ hip: [118, 146], torso: 58, legs: R(150, G), arms: R(177, G, 1) }),
    ],
  },
  burpee: {
    box: TALL,
    work: ['thighs', 'torso', 'upperArms'],
    move: [0.25, 0.25, 0.25, 0.25, 0.3, 0.3, 0.3, 0.3], hold: [0.05, 0, 0.1, 0, 0, 0, 0.05, 0],
    ghost: null,
    frames: [
      P({ hip: [118, 146], torso: 58, legs: R(150, G), arms: R(177, G, 1) }),
      P({ hip: [124, 126], torso: 70, legs: R(100, 150), foot: 150, arms: R(177, G, 1) }),
      P({ ...straight([46, 166], 66), foot: 165, arms: R(177, G, 1) }),
      P({ hip: [124, 126], torso: 70, legs: R(100, 150), foot: 150, arms: R(177, G, 1) }),
      P({ hip: [118, 146], torso: 58, legs: R(150, G), arms: R(177, G, 1) }),
      P({ hip: [143, 100], torso: 15, legs: R(150, G), arms: R(190, 64, 1) }),
      P({ hip: [149, 76], torso: 0, legs: R(150, 166), foot: 140, arms: R(151, -44, 1) }),
      P({ hip: [146, 92], torso: 8, legs: R(150, G), arms: R(192, 64, 1) }),
    ],
  },
}

/** Exercises with no figure, and why: the movement can't be seen from the side or front
 *  (pelvic floor, a small tilt, a twist), or a stick figure would mislead (swimming). */
export const NO_FIGURE: Record<string, string> = {
  breathing_pelvic_floor: 'an inside squeeze, nothing visible moves',
  pelvic_floor_squeezes: 'an inside squeeze, nothing visible moves',
  pelvic_tilt: 'the pelvis tilts a few degrees, too small to see',
  cat_cow: 'the spine curls, a straight body line cannot show it',
  russian_twist: 'a twist, side and front views cannot show it',
  pallof_press: 'pressing towards the viewer, side and front views cannot show it',
  side_lying_clam: 'the knee opens towards the viewer',
  easy_swim: 'any stroke is fine, a figure would suggest one',
  elliptical: 'machine shapes vary too much',
  arm_circles: 'the arms circle towards the viewer, side and front views cannot show it',
  shoulder_rolls: 'a small roll of the shoulders, too small to see',
  hip_circles: 'the hips circle towards the viewer, side and front views cannot show it',
  open_book: 'a twist, side and front views cannot show it',
  medicine_ball_full_twist: 'a twist, side and front views cannot show it',
  seated_trunk_turns: 'a twist, side and front views cannot show it',
  thread_the_needle: 'a twist, side and front views cannot show it',
  lying_spinal_twist: 'a twist, side and front views cannot show it',
  standing_forward_fold: 'folded in half with the arms hanging, a stick figure reads as a fall',
  dumbbell_flyes: 'a fly lying down: the arms open out to the sides, which a side view cannot show',
  incline_dumbbell_flyes: 'a fly lying down: the arms open out to the sides, which a side view cannot show',
  incline_dumbbell_flyes_with_a_twist: 'a fly lying down: the arms open out to the sides, which a side view cannot show',
  decline_dumbbell_flyes: 'a fly lying down: the arms open out to the sides, which a side view cannot show',
  one_arm_flat_bench_dumbbell_flye: 'a fly lying down: the arms open out to the sides, which a side view cannot show',
  flat_bench_cable_flyes: 'a fly lying down: the arms open out to the sides, which a side view cannot show',
  incline_cable_flye: 'a fly lying down: the arms open out to the sides, which a side view cannot show',
  around_the_worlds: 'the arms sweep out to the sides lying down, which a side view cannot show',
  reverse_flyes: 'bent over, the arms lift out to the sides, which neither a side nor a front view can show',
  reverse_flyes_with_external_rotation: 'bent over, the arms lift out to the sides, which neither a side nor a front view can show',
  bent_over_dumbbell_rear_delt_raise_with_head_on_bench: 'bent over, the arms lift out to the sides, which neither a side nor a front view can show',
  seated_bent_over_rear_delt_raise: 'bent over, the arms lift out to the sides, which neither a side nor a front view can show',
  dumbbell_lying_rear_lateral_raise: 'bent over, the arms lift out to the sides, which neither a side nor a front view can show',
  lying_rear_delt_raise: 'bent over, the arms lift out to the sides, which neither a side nor a front view can show',
  bent_over_low_pulley_side_lateral: 'bent over, the arms lift out to the sides, which neither a side nor a front view can show',
  cable_russian_twists: 'a twist, side and front views cannot show it',
  plate_twist: 'a twist, side and front views cannot show it',
  seated_barbell_twist: 'a twist, side and front views cannot show it',
  landmine_180_s: 'a twist, side and front views cannot show it',
  car_drivers: 'a twist, side and front views cannot show it',
  spell_caster: 'a twist, side and front views cannot show it',
  pallof_press_with_rotation: 'a twist, side and front views cannot show it',
  band_pull_apart: 'the arms open from straight in front, toward the viewer, which neither a side nor a front view can show',
  back_flyes_with_bands: 'the arms open from straight in front, toward the viewer, which neither a side nor a front view can show',
  cable_rear_delt_fly: 'the arms open from straight in front, toward the viewer, which neither a side nor a front view can show',
  sled_reverse_flye: 'the arms open from straight in front, toward the viewer, which neither a side nor a front view can show',
  reverse_machine_flyes: 'the arms open from straight in front, toward the viewer, which neither a side nor a front view can show',
  cable_wrist_curl: 'only the wrist moves, the figure has no hands',
  finger_curls: 'only the wrist moves, the figure has no hands',
  palms_down_dumbbell_wrist_curl_over_a_bench: 'only the wrist moves, the figure has no hands',
  palms_down_wrist_curl_over_a_bench: 'only the wrist moves, the figure has no hands',
  palms_up_barbell_wrist_curl_over_a_bench: 'only the wrist moves, the figure has no hands',
  palms_up_dumbbell_wrist_curl_over_a_bench: 'only the wrist moves, the figure has no hands',
  seated_dumbbell_palms_down_wrist_curl: 'only the wrist moves, the figure has no hands',
  seated_dumbbell_palms_up_wrist_curl: 'only the wrist moves, the figure has no hands',
  seated_one_arm_dumbbell_palms_down_wrist_curl: 'only the wrist moves, the figure has no hands',
  seated_one_arm_dumbbell_palms_up_wrist_curl: 'only the wrist moves, the figure has no hands',
  seated_palm_up_barbell_wrist_curl: 'only the wrist moves, the figure has no hands',
  seated_palms_down_barbell_wrist_curl: 'only the wrist moves, the figure has no hands',
  seated_two_arm_palms_up_low_pulley_wrist_curl: 'only the wrist moves, the figure has no hands',
  standing_palms_up_barbell_behind_the_back_wrist_curl: 'only the wrist moves, the figure has no hands',
  wrist_roller: 'only the wrist moves, the figure has no hands',
  wrist_rotations_with_straight_bar: 'only the wrist moves, the figure has no hands',
  dumbbell_lying_pronation: 'the forearm turns on itself, nothing visible moves',
  dumbbell_lying_supination: 'the forearm turns on itself, nothing visible moves',
}

/** Shared with variants.ts, which builds the rest of the catalog from these. */
export {
  G, X, K, A, R, OUT, rel, P, along, straight, FEET, HANG, STAND, LIE, SEAT, SEAT_FEET, CHAIR,
  LOW, MID, TALL, walk, WALK_TIMES, stepUp, STEP_TIMES, lunge, standAt, ON_HIPS, sweep, fly, aimBoth, FLY_CHEST,
}
