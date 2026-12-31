/** The rest of the catalog: exercises that move like one already drawn in movements.ts
 *  (an incline press, a sumo deadlift, a hammer curl), built from adjustable templates.
 *  Written for this app, like movements.ts. e2e/figure.spec.ts checks every figure. */
import { EVERYDAY } from './everyday'
import { LEN, angleOf, mix, reach, solve, type Limb, type Movement, type Palm, type Pose, type Prop, type Pt } from './skeleton'
import {
  MOVEMENTS, NO_FIGURE as CORE_NO_FIGURE,
  G, X, A, R, OUT, rel, P, straight, FEET, HANG, STAND, LIE, SEAT, SEAT_FEET, CHAIR, LOW, MID, TALL,
  lunge, LUNGE_CLEAR, sweep, fly, aim, aimBoth, FLY_CHEST, standAt, ON_HIPS, walk, WALK_ON, lungeWalk, crawl,
} from './movements'

const rad = (d: number) => (d * Math.PI) / 180
/** A point in the body's own frame: `u` along the torso from the hips, `v` out of the chest. */
const T = (hip: Pt, torso: number, u: number, v: number): Pt => [
  hip[0] + Math.sin(rad(torso)) * u + Math.sin(rad(torso + 90)) * v,
  hip[1] - Math.cos(rad(torso)) * u - Math.cos(rad(torso + 90)) * v,
]
const RB = (hip: Pt, torso: number, u: number, v: number, bend: 1 | -1 = 1): Limb => {
  const [x, y] = T(hip, torso, u, v)
  return R(x, y, bend)
}

/** Hips and thighs for a body kneeling with the knee at `knee`, thigh pointing at `thigh`. */
const fromKnee = (knee: Pt, thigh: number): Pt => T(knee, thigh + 180, 46, 0)

type Held = 'dumbbell' | 'kettlebell' | 'barbell' | 'handle' | 'ball'
const HELD = new Set(['dumbbell', 'kettlebell', 'barbell', 'handle', 'ball'])

/** A copy of a drawn movement, with some of its settings changed. */
function like(id: string, change: Partial<Omit<Movement, 'frames'>> & { pose?: (p: Pose, i: number) => Pose } = {}): Movement {
  const base = MOVEMENTS[id]
  if (!base) throw new Error(`No figure called ${id}`)
  const { pose, ...rest } = change
  return { ...base, ...rest, frames: pose ? base.frames.map(pose) : base.frames }
}
/** The same movement holding something else (or nothing, with `null`). */
function holding(id: string, kind: Held | null, extra: Prop[] = []): Movement {
  const base = MOVEMENTS[id]
  const props = (base.props ?? []).flatMap((p): Prop[] =>
    'hand' in p && HELD.has(p.kind) ? (kind ? [{ ...p, kind } as Prop] : []) : [p])
  return { ...like(id), props: [...props, ...extra] }
}
const SEATED_LOW_CABLE: Prop[] = [{ kind: 'post', x: 222, top: 120 }, { kind: 'cable', from: [218, 172], hand: 'N' }, { kind: 'handle', hand: 'N' }]
const both = (kind: Held): Prop[] => [{ kind, hand: 'N' }, { kind, hand: 'F' }] as Prop[]
const one = (kind: Held): Prop[] => [{ kind, hand: 'N' } as Prop]

/** Hands on a bar resting across the upper back. */
const BACK_BAR = (t: number) => OUT(rel(t, 200, 345))
/** Hands holding a bar across the front of the shoulders, elbows straight ahead (hands
 *  outside the shoulders, so the arm counts as turned out and the forearm looks shorter). */
const FRONT_RACK = (t: number) => OUT({ ...rel(t, 88, 243), s: [1, 0.85] })

/** Hands this far from the shoulders, elbows ahead of the bar (`back`: behind it). */
function handsAt(dx: number, dy: number, back = false): Limb {
  const { mid, end } = reach([0, 0], [dx, dy], LEN.upper, LEN.fore, back ? -1 : 1)
  return A(angleOf([0, 0], mid) + (back ? 360 : 0), angleOf(mid, end))
}
/** The arms of a press from the shoulders, or from the upper back: the weight starts there,
 *  passes the head and ends overhead, in a line rather than swinging out in front. */
type Press = Record<'low' | 'half' | 'up', Limb>
const PRESS: Press = { low: handsAt(12, -4), half: handsAt(12, -38), up: handsAt(2, -70) }
const outward = (p: Press): Press => ({ low: OUT(p.low), half: OUT(p.half), up: OUT(p.up) })
/** A bar rests on the shoulders with the elbows a little ahead of it. */
const BAR_PRESS = outward({ ...PRESS, low: A(130, -30) })
const BACK_PRESS = outward({ low: handsAt(-9, -4, true), half: handsAt(-7, -38, true), up: handsAt(2, -70, true) })

// ---------- Squats ----------

function squat(o: { arms: (t: number) => Limb; props?: Prop[]; depth?: 'full' | 'parallel'; lean?: number; box?: boolean; tall?: boolean; planted?: boolean }): Movement {
  const lean = o.lean ?? 45
  const bottom: Pt = o.depth === 'full' ? [95, 146] : [93, 140]
  return {
    box: o.tall ? TALL : undefined,
    work: ['thighs'],
    planted: ['ankleN', 'toeN'],
    props: [...(o.box ? [{ kind: 'box' as const, x: 56, y: bottom[1] + 8, w: 40 }] : []), ...(o.props ?? [])],
    move: [1.4, 1.1], hold: [0.5, o.box ? 0.5 : 0.3],
    frames: [
      P({ ...STAND, torso: 3, arms: o.arms(3) }),
      P({ hip: bottom, torso: lean, ...FEET, arms: o.arms(lean) }),
    ],
  }
}
const backSquat = (extra: Partial<Parameters<typeof squat>[0]> = {}) => squat({ arms: BACK_BAR, props: one('barbell'), ...extra })
const frontSquat = (props: Prop[] = one('barbell'), extra: Partial<Parameters<typeof squat>[0]> = {}) =>
  squat({ arms: FRONT_RACK, props, lean: 24, depth: 'full', ...extra })
const handsSquat = (arms: (t: number) => Limb, props: Prop[] = [], extra: Partial<Parameters<typeof squat>[0]> = {}) =>
  squat({ arms, props, lean: 30, ...extra })
const ARMS_FORWARD = (t: number) => A(90 - t * 0.2, 90 - t * 0.2)
const DUMBBELLS_DOWN = () => HANG
const overheadSquat = (props: Prop[]) => squat({ arms: (t) => A(-8 - t * 0.2, -8 - t * 0.2), props, lean: 20, depth: 'full', tall: true })

/** Machine hack squat: back against a sloped pad, feet on a plate in front. */
function hackSquat(): Movement {
  const t = -26
  const top: Pt = [106, 97]
  const low = T(top, t, -46, 0)
  const pose = (hip: Pt): Pose => P({ hip, torso: t, legs: R(150, 170), foot: 50, arms: rel(t, 172, 172) })
  return {
    work: ['thighs'],
    props: [{ kind: 'pad', from: T(low, t, -6, -10), to: T(top, t, 62, -10) }, { kind: 'pad', from: [140, 180], to: [166, 160] }],
    move: [1.3, 1.1], hold: [0.4, 0.3],
    frames: [pose(top), pose(low)],
  }
}

/** One-leg squat with the other leg held out in front. */
function pistol(props: Prop[] = []): Movement {
  return {
    work: ['thighs'],
    planted: ['ankleN'],
    props,
    move: [1.6, 1.2], hold: [0.4, 0.3],
    frames: [
      P({ hip: [118, 89], torso: 4, legN: R(X, G), legF: A(150, 155), footF: 70, arms: A(92, 92) }),
      P({ hip: [96, 140], torso: 40, legN: R(X, G), legF: A(92, 94), footF: 30, arms: A(86, 86) }),
    ],
  }
}

/** Split squat on the spot: front foot flat, back foot on its toes, straight down and up. */
function splitSquat(arms: Limb, props: Prop[] = []): Movement {
  const top = lunge(108, 140, 64, 'N', arms)
  return {
    work: ['thighs'],
    planted: ['ankleN', 'ankleF'],
    props,
    move: [1.2, 1.0], hold: [0.4, 0.3],
    frames: [{ ...top, hip: [104, 102] }, lunge(104, 140, 64, 'N', arms)],
  }
}

/** Jump from a squat: down, then up with the feet off the floor. */
function jumpSquat(arms: [Limb, Limb], props: Prop[] = [], tuck = false, tall = false): Movement {
  return {
    box: tall ? [-40, -76, 340, 262] : [-10, -30, 280, 216],
    work: ['thighs', 'shins'],
    props,
    move: [0.6, 0.25, 0.35, 0.4], hold: [0.2, 0.05, 0.05, 0.2],
    ghost: null,
    frames: [
      P({ ...STAND, arms: arms[0] }),
      P({ hip: [96, 132], torso: 34, ...FEET, arms: arms[1] }),
      tuck
        ? P({ hip: [X - 1, 64], torso: 6, legs: R(X + 4, 116), foot: 150, arms: A(120, 60) })
        : P({ hip: [X - 1, 64], torso: 0, legs: R(X, 154), foot: 140, arms: arms[0] }),
      P({ hip: [104, 112], torso: 18, ...FEET, arms: arms[1] }),
    ],
  }
}

/** Push press: a short dip with the bar on the shoulders, then drive it overhead. */
function pushPress(kind: Held): Movement {
  const prop = kind === 'barbell' ? one('barbell') : one(kind)
  return {
    box: TALL,
    work: ['upperArms', 'thighs'],
    planted: ['ankleN'],
    props: prop,
    move: [0.7, 0.7, 1.1], hold: [0.5, 0.15, 0.5],
    ghost: 2,
    frames: [
      P({ ...STAND, arms: R(131, 30, 1) }),
      P({ hip: [108, 106], torso: 8, ...FEET, arms: R(128, 49, 1) }),
      P({ ...STAND, arms: R(121, -36, 1) }),
    ],
  }
}

/** Thruster: front squat, then press overhead as you stand. */
function thruster(props: Prop[]): Movement {
  return {
    box: TALL,
    work: ['thighs', 'upperArms'],
    planted: ['ankleN', 'toeN'],
    props,
    move: [1.1, 0.9, 0.8], hold: [0.3, 0.1, 0.4],
    ghost: null,
    frames: [
      P({ ...STAND, torso: 3, arms: A(160, 20) }),
      P({ hip: [96, 144], torso: 26, ...FEET, arms: A(140, 15) }),
      P({ ...STAND, arms: A(-4, -4) }),
    ],
  }
}

/** Lunges on the spot: step forward, lower, push back to the start, then the other leg. */
function forwardLunge(arms: Limb, kind: Held): Movement {
  const side = (leg: 'N' | 'F') => [standAt(X, arms), standAt(X, arms, { leg, to: [154, 158] }), lunge(165, 207, 123, leg, arms, LUNGE_CLEAR), standAt(X, arms, { leg, to: [154, 158] })]
  return { work: ['thighs'], props: one(kind), move: [0.5, 0.9, 1.0, 0.5, 0.5, 0.9, 1.0, 0.5], hold: [0.3, 0, 0.3, 0, 0.3, 0, 0.3, 0], ghost: null, frames: [...side('N'), ...side('F')] }
}

// ---------- Hinges ----------

function deadlift(o: { props?: Prop[]; start?: Pt; lean?: number; arms?: number }): Movement {
  return {
    ...like('conventional_deadlift'),
    props: o.props ?? one('barbell'),
    frames: [
      P({ hip: o.start ?? [92, 122], torso: o.lean ?? 60, ...FEET, arms: A(o.arms ?? 186, o.arms ?? 186) }),
      P({ ...STAND, arms: A(178, 178) }),
    ],
  }
}
const sumo = (props: Prop[] = one('barbell')) => deadlift({ props, start: [100, 130], lean: 38, arms: 182 })
const rackPull = () => deadlift({ start: [96, 104], lean: 38, arms: 182 })
const rdl = (props: Prop[] = one('barbell')) => ({ ...like('romanian_deadlift'), props })

function goodMorning(arms: (t: number) => Limb = BACK_BAR, props: Prop[] = one('barbell')): Movement {
  return {
    work: ['thighs'],
    planted: ['ankleN', 'toeN'],
    props,
    move: [1.5, 1.1], hold: [0.4, 0.3],
    frames: [P({ ...STAND, arms: arms(0) }), P({ hip: [88, 97], torso: 72, ...FEET, arms: arms(72) })],
  }
}
function seatedGoodMorning(): Movement {
  return {
    work: ['torso', 'thighs'],
    props: [CHAIR, ...one('barbell')],
    move: [1.4, 1.1], hold: [0.4, 0.3],
    frames: [
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: BACK_BAR(0) }),
      P({ hip: SEAT, torso: 62, ...SEAT_FEET, arms: BACK_BAR(62) }),
    ],
  }
}

/** Single-leg hinge: the free leg swings back as the chest comes down. */
function oneLegDeadlift(props: Prop[]): Movement {
  return {
    work: ['thighs'],
    planted: ['ankleN'],
    props,
    move: [1.5, 1.2], hold: [0.4, 0.3],
    frames: [
      P({ hip: [118, 89], torso: 2, legN: R(X, G), legF: A(186, 186), arms: HANG }),
      P({ hip: [111, 98], torso: 78, legN: R(X, G), legF: A(258, 258), footF: 175, arms: A(182, 182) }),
    ],
  }
}

/** Glute bridge: lying on the back, feet planted, hips lift. */
function bridge(o: { props?: Prop[]; oneLeg?: boolean; bar?: boolean } = {}): Movement {
  const neck: Pt = [86, 171]
  const pose = (hip: Pt) => {
    const torso = Math.atan2(neck[0] - hip[0], -(neck[1] - hip[1])) * 180 / Math.PI
    return P({
      hip, torso, legN: R(176, G), legF: o.oneLeg ? A(30, 75) : R(176, G),
      arms: o.bar ? R(hip[0] + 12, hip[1] - 9, 1) : A(92, 92),
    })
  }
  return {
    box: LOW,
    work: ['thighs'],
    planted: ['ankleN'],
    props: o.props,
    move: [1.0, 1.2], hold: [0.3, 0.6],
    frames: [pose([139, 170]), pose([136, 143])],
  }
}

/** Swinging hinge with a cable from behind (pull-through). */
function pullThrough(): Movement {
  return {
    work: ['thighs'],
    planted: ['ankleN'],
    props: [{ kind: 'post', x: 18, top: 150 }, { kind: 'cable', from: [22, 166], hand: 'N' }, ...one('handle')],
    move: [1.3, 1.0], hold: [0.3, 0.5],
    frames: [
      P({ hip: [91, 100], torso: 68, ...FEET, arms: A(196, 200) }),
      P({ ...STAND, torso: -2, arms: A(176, 176) }),
    ],
  }
}

/** Reverse hyperextension: lying face down on a high bench, legs lift behind. */
function reverseHyper(): Movement {
  return {
    work: ['thighs', 'torso'],
    props: [{ kind: 'box', x: 120, y: 82, w: 96 }],
    move: [1.0, 1.2], hold: [0.3, 0.5],
    frames: [
      P({ hip: [116, 75], torso: 90, legs: A(184, 184), foot: 160, arms: R(208, 84, 1) }),
      P({ hip: [116, 75], torso: 90, legs: A(268, 268), foot: 250, arms: R(208, 84, 1) }),
    ],
  }
}

/** Kneeling hamstring curl: body straight from the knees, lowering forward. */
function gluteHam(): Movement {
  return {
    box: MID,
    work: ['thighs'],
    planted: ['kneeN', 'ankleN'],
    props: [{ kind: 'pad', from: [60, 176], to: [100, 176] }],
    ...sweep((s) => {
      const b = 60 * s
      return P({ hip: fromKnee([84, 176], b + 180), torso: b, legs: A(b + 180, 270), foot: 270, arms: rel(b, 170, 12) })
    }, 4, 1.8, 1.0),
  }
}

/** Lying leg curl: face down on a bench, heels come up. */
function lyingLegCurl(): Movement {
  return {
    box: MID,
    work: ['thighs'],
    planted: ['kneeN'],
    props: [{ kind: 'bench', x: 76, y: 136, w: 150 }],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [118, 129], torso: 90, legs: A(270, 270), foot: 180, arms: R(214, 150, 1) }),
      P({ hip: [118, 129], torso: 90, legs: A(270, 385), foot: 470, arms: R(214, 150, 1) }),
    ],
  }
}
/** Seated leg curl: legs out straight, heels pull down and under. */
function seatedLegCurl(): Movement {
  return {
    work: ['thighs'],
    planted: ['kneeN'],
    props: [{ kind: 'box', x: 64, y: 132, w: 48 }, { kind: 'pad', from: [70, 130], to: [62, 70] }],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [94, 124], torso: -8, legs: A(92, 92), foot: 30, arms: R(118, 126, 1) }),
      P({ hip: [94, 124], torso: -8, legs: A(92, 200), foot: 110, arms: R(118, 126, 1) }),
    ],
  }
}
/** Standing leg curl: one heel comes up behind. */
function standingLegCurl(): Movement {
  return {
    work: ['thighs'],
    planted: ['ankleN'],
    props: [{ kind: 'post', x: 168, top: 80 }],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ ...STAND, legN: R(X, G), legF: A(180, 180), arms: R(162, 84, 1) }),
      P({ ...STAND, legN: R(X, G), legF: A(176, 300), footF: 30, arms: R(162, 84, 1) }),
    ],
  }
}
/** Leg extension: seated, knees straighten. */
function legExtension(oneLeg = false): Movement {
  return {
    work: ['thighs'],
    planted: ['kneeN'],
    props: [{ kind: 'box', x: 70, y: 132, w: 44 }, { kind: 'pad', from: [76, 130], to: [70, 70] }],
    move: [1.0, 1.3], hold: [0.3, 0.5],
    frames: [
      P({ hip: [96, 124], torso: -6, legs: A(92, 180), foot: 92, arms: R(110, 128, 1) }),
      P({ hip: [96, 124], torso: -6, legN: A(92, 98), legF: oneLeg ? A(92, 180) : A(92, 98), footN: 10, footF: oneLeg ? 92 : 10, arms: R(110, 128, 1) }),
    ],
  }
}

/** Seated calf raise: knees bent under a pad, heels lift. */
function seatedCalf(props: Prop[] = []): Movement {
  return {
    work: ['shins'],
    planted: ['toeN'],
    props: [CHAIR, ...props],
    move: [0.9, 1.1], hold: [0.5, 0.4],
    frames: [
      P({ hip: SEAT, torso: 4, legs: R(135, G), foot: 90, arms: R(128, 126, 1) }),
      P({ hip: SEAT, torso: 4, legs: R(137.5, 167.5), foot: 128, arms: R(128, 116, 1) }),
    ],
  }
}
/** Calf raise on the leg press: legs straight, feet push the plate with the toes. */
function legPressCalf(): Movement {
  return {
    ...like('leg_press'),
    work: ['shins'],
    move: [0.8, 1.0], hold: [0.4, 0.4],
    frames: [
      P({ hip: [100, 150], torso: -58, legs: R(157, 84), foot: -45, arms: A(150, 112) }),
      P({ hip: [100, 150], torso: -58, legs: R(157, 84), foot: 0, arms: A(150, 112) }),
    ],
  }
}

/** Pressed overhead standing. */
const standingPress = (kind: Held | null = 'dumbbell'): Movement => ({
  box: TALL, work: ['upperArms'], planted: ['ankleN'], props: kind ? one(kind) : [], move: [1.0, 1.3], hold: [0.4, 0.3],
  frames: [P({ ...STAND, arms: R(131, 31, 1) }), P({ ...STAND, arms: R(121, -36, 1) })],
})

// ---------- Presses on a bench ----------

/** Lying on a bench tilted `tilt` degrees (head up when positive, down when negative). */
function onBench(tilt: number) {
  const torso = 270 + tilt
  if (tilt >= 0) {
    const hip: Pt = [149, 133]
    const props: Prop[] = tilt === 0
      ? [{ kind: 'bench', x: 58, y: 140, w: 118 }]
      : [{ kind: 'bench', x: 128, y: 140, w: 52 }, { kind: 'pad', from: T(hip, torso, 4, -9), to: T(hip, torso, 62, -9) }, { kind: 'post', x: T(hip, torso, 40, -9)[0], top: T(hip, torso, 40, -9)[1] }]
    return { hip, torso, legs: R(184, G), props }
  }
  const hip: Pt = [150, 116]
  return {
    hip, torso, legs: A(55, 170) as Limb,
    props: [
      { kind: 'pad', from: T(hip, torso, -10, -9), to: T(hip, torso, 62, -9) },
      { kind: 'post', x: T(hip, torso, 20, -9)[0], top: T(hip, torso, 20, -9)[1] },
      { kind: 'bar', at: [184, 150] },
    ] as Prop[],
  }
}
function benchPress(tilt: number, kind: Held): Movement {
  const b = onBench(tilt)
  const box: Movement['box'] = tilt > 0 ? [0, 0, 260, 196] : MID
  return {
    box,
    work: ['torso', 'upperArms'],
    planted: tilt >= 0 ? ['ankleN'] : [],
    props: [...b.props, ...one(kind)],
    move: [1.3, 1.0], hold: [0.4, 0.3],
    frames: [
      P({ hip: b.hip, torso: b.torso, legs: b.legs, arms: RB(b.hip, b.torso, 49, 70) }),
      P({ hip: b.hip, torso: b.torso, legs: b.legs, arms: RB(b.hip, b.torso, 43, 15) }),
    ],
  }
}
/** Lying back on an incline, straight arms pull a bar from overhead down to the thighs. */
function inclinePushdown(): Movement {
  const b = onBench(30), at = (a: number) => P({ hip: b.hip, torso: b.torso, legs: b.legs, arms: rel(b.torso, a, a - 4) })
  return {
    box: TALL, work: ['torso', 'upperArms'], planted: ['ankleN'], props: [{ kind: 'post', x: 16, top: 0 }, { kind: 'cable', from: [20, 8], hand: 'N' }, ...b.props, ...one('handle')],
    move: [1.2, 1.4], hold: [0.3, 0.4], frames: [at(30), at(150)],
  }
}
/** Pullover: arms from over the chest to behind the head. */
function pullover(kind: Held, bent: boolean, tilt = 0): Movement {
  const b = onBench(tilt)
  const fold = bent ? 30 : 4
  return {
    box: MID,
    work: ['torso', 'upperArms'],
    planted: ['ankleN'],
    props: [...b.props, ...one(kind)],
    move: [1.4, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ hip: b.hip, torso: b.torso, legs: b.legs, arms: rel(b.torso, 88 - tilt, 88 - tilt - fold) }),
      P({ hip: b.hip, torso: b.torso, legs: b.legs, arms: rel(b.torso, 8, 8 - fold) }),
    ],
  }
}
/** Lying triceps extension: upper arms still, forearms fold towards the head. */
function skullCrusher(tilt: number, kind: Held | 'cable'): Movement {
  const b = onBench(tilt)
  const props: Prop[] = kind === 'cable'
    ? [{ kind: 'post', x: 24, top: 120 }, { kind: 'cable', from: [28, 130], hand: 'N' }, ...one('handle')]
    : one(kind)
  return {
    box: tilt > 0 ? [0, 0, 260, 196] : MID,
    work: ['upperArms'],
    planted: ['elbowN', ...(tilt >= 0 ? ['ankleN' as const] : [])],
    props: [...b.props, ...props],
    move: [1.2, 1.0], hold: [0.3, 0.4],
    ghost: 1,
    frames: [
      P({ hip: b.hip, torso: b.torso, legs: b.legs, arms: rel(b.torso, 80, 84) }),
      P({ hip: b.hip, torso: b.torso, legs: b.legs, arms: rel(b.torso, 80, -50) }),
    ],
  }
}

/** Press lying on the floor: elbows touch the floor at the bottom. */
function floorPress(kind: Held): Movement {
  return {
    box: LOW,
    work: ['torso', 'upperArms'],
    planted: ['ankleN'],
    props: one(kind),
    move: [1.2, 1.0], hold: [0.4, 0.4],
    frames: [
      P({ hip: LIE, torso: 270, legs: R(184, G), arms: RB(LIE, 270, 49, 70) }),
      P({ hip: LIE, torso: 270, legs: R(184, G), arms: RB(LIE, 270, 30, 30) }),
    ],
  }
}

/** Push-up with the feet up on a box (decline) or the hands on one (incline). */
function pushUpOn(where: 'feet' | 'hands'): Movement {
  if (where === 'hands') {
    return {
      work: ['torso', 'upperArms'],
      planted: ['toeN', 'handN'],
      props: [{ kind: 'bench', x: 170, y: 132, w: 50 }],
      move: [1.2, 1.0], hold: [0.4, 0.3],
      frames: [
        P({ ...straight([40, 168], 48), foot: 155, arms: R(186, 128, 1) }),
        P({ ...straight([40, 168], 62), foot: 155, arms: R(186, 128, 1) }),
      ],
    }
  }
  return {
    box: MID,
    work: ['torso', 'upperArms'],
    planted: ['toeN', 'handN'],
    props: [{ kind: 'box', x: 10, y: 105, w: 44 }],
    move: [1.3, 1.0], hold: [0.4, 0.3],
    frames: [
      P({ ...straight([40, 92], 96), foot: 165, arms: R(183, G, 1) }),
      P({ ...straight([40, 92], 110), foot: 165, arms: R(183, G, 1) }),
    ],
  }
}

/** Dips between parallel bars; `lean` tips the chest forward. */
function dip(lean: number): Movement {
  return {
    box: [-10, -30, 280, 214],
    work: lean > 15 ? ['torso', 'upperArms'] : ['upperArms'],
    planted: ['handN'],
    props: [{ kind: 'pad', from: [100, 75], to: [176, 75] }, { kind: 'post', x: 168, top: 75 }],
    move: [1.2, 1.0], hold: [0.3, 0.4],
    frames: [
      P({ hip: [124, 54], torso: 2 + lean * 0.3, legs: A(186, 230), foot: 150, arms: R(133, 70, 1) }),
      P({ hip: [120, 90], torso: lean, legs: A(176, 230), foot: 150, arms: R(133, 70, 1) }),
    ],
  }
}
/** Bench dip: hands on a bench behind, feet out in front. */
function benchDip(): Movement {
  return {
    work: ['upperArms'],
    planted: ['handN', 'ankleN'],
    props: [{ kind: 'bench', x: 34, y: 120, w: 58 }],
    move: [1.2, 1.0], hold: [0.3, 0.4],
    frames: [
      P({ hip: [96, 108], torso: 0, legs: R(152, G), arms: R(78, 118, 1) }),
      P({ hip: [98, 140], torso: 6, legs: R(152, G), arms: R(78, 118, 1) }),
    ],
  }
}

/** Standing press forward with a cable or band from behind. */
function standingChestPress(kind: 'cable' | 'band' | 'plate'): Movement {
  const props: Prop[] = kind === 'plate'
    ? one('handle')
    : [{ kind: 'post', x: 22, top: 30 }, { kind, from: [26, 60], hand: 'N' }, ...(kind === 'cable' ? one('handle') : [])]
  return {
    work: ['torso', 'upperArms'],
    planted: ['ankleN'],
    props,
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [X + 4, 90], torso: 6, legN: R(140, G), legF: R(104, G), arms: RB([X + 4, 90], 6, 50, 14) }),
      P({ hip: [X + 4, 90], torso: 6, legN: R(140, G), legF: R(104, G), arms: RB([X + 4, 90], 6, 52, 69) }),
    ],
  }
}

// ---------- Cable fly / crossover (front view) ----------

const POSTS: Prop[] = [{ kind: 'post', x: 18, top: 12 }, { kind: 'post', x: 242, top: 12 }]
const cables = (y: number): Prop[] => [
  ...POSTS,
  { kind: 'cable', from: [18, y], hand: 'N' }, { kind: 'cable', from: [242, y], hand: 'F' },
  { kind: 'handle', hand: 'N' }, { kind: 'handle', hand: 'F' },
]
/** Crossovers: the same arc as the cable fly, from pulleys set high (hands sweep down to meet
 *  in front of the hips) or low (hands sweep up to meet in front of the upper chest). */
function crossover(from: 'high' | 'low'): Movement {
  return from === 'high'
    ? { view: 'front', work: ['torso'], props: cables(16), ...fly({ upper: [-8, -22], fore: [0, -18] }, { upper: [85, 45], fore: [130, 60] }) }
    : { view: 'front', work: ['torso'], props: cables(166), ...fly({ upper: [0, 72], fore: [10, 68] }, { upper: [80, 20], fore: [120, 0] }) }
}
/** One arm from a high pulley, down and across the body to the opposite hip. */
function singleArmCrossover(): Movement {
  const legs = { legN: A(186, 180), legF: A(174, 180) }
  const armF = A(170, 174)
  const at = (a: number, b: number, s: number) => a + (b - a) * s
  return {
    view: 'front',
    work: ['torso'],
    props: [POSTS[0], { kind: 'cable', from: [18, 16], hand: 'N' }, { kind: 'handle', hand: 'N' }],
    ...sweep((s) => P({ hip: [130, 88], torso: 0, ...legs, armF, armN: aim(-1, [at(-8, 110, s), at(-22, 50, s)], [at(0, 135, s), at(-18, 60, s)]) }), 4, 1.0, 1.4),
    ghost: 0,
  }
}
/** Iron cross: arms stay out to the sides and sweep down in a wide arc, no closer than the body. */
function ironCross(): Movement {
  return { view: 'front', work: ['torso', 'upperArms'], props: cables(16), ...fly({ upper: [0, -24], fore: [8, -22] }, { upper: [0, 72], fore: [8, 74] }) }
}
/** Butterfly machine: seated, the same arc as the cable fly at chest height. */
function butterfly(): Movement {
  const thigh = (a: number): Limb => ({ a: [a, 180], s: [0.35, 1] })
  return {
    view: 'front',
    work: ['torso'],
    props: [{ kind: 'box', x: 106, y: 120, w: 48 }, { kind: 'handle', hand: 'N' }, { kind: 'handle', hand: 'F' }],
    planted: ['hip', 'ankleN', 'ankleF'],
    ...fly({ upper: [-12, 10], fore: [0, 6] }, FLY_CHEST, { hip: [130, 119], legN: thigh(210), legF: thigh(150) }),
  }
}

// ---------- Rows and pulls ----------

const row = (kind: Held) => holding('barbell_row', kind)
/** One-arm row with a knee and hand on a bench. */
function benchRow(kind: Held): Movement {
  return {
    work: ['torso', 'upperArms'],
    planted: ['ankleN', 'handF'],
    props: [{ kind: 'bench', x: 92, y: 132, w: 96 }, ...one(kind)],
    move: [0.9, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ hip: [104, 98], torso: 82, legN: R(80, G), legF: R(150, 128), footF: 270, armF: R(176, 128, 1), armN: R(150, 160, 1) }),
      P({ hip: [104, 98], torso: 82, legN: R(80, G), legF: R(150, 128), footF: 270, armF: R(176, 128, 1), armN: R(128, 112, 1) }),
    ],
  }
}
/** Upright row (front view): hands rise up the body, elbows lead. */
function uprightRow(props: Prop[]): Movement {
  return {
    view: 'front',
    work: ['upperArms'],
    props,
    move: [1.0, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), armN: R(123, 104, 1), armF: R(137, 104, -1) }),
      P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), armN: R(124, 44, 1), armF: R(136, 44, -1) }),
    ],
  }
}
/** The same with one hand, the other arm hanging. */
function oneArmUprightRow(props: Prop[]): Movement {
  const m = uprightRow(props)
  return { ...m, frames: m.frames.map((f) => ({ ...f, armF: A(172, 176) })) }
}
/** Straight-arm pulldown: arms stay long, sweeping from overhead to the thighs. */
function straightArmPulldown(): Movement {
  return {
    box: [-10, -20, 280, 216],
    work: ['torso'],
    planted: ['ankleN'],
    props: [{ kind: 'post', x: 222, top: -16 }, { kind: 'cable', from: [219, -6], hand: 'N' }, ...one('handle')],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    ghost: 1,
    frames: [
      P({ hip: [110, 90], torso: 22, ...FEET, arms: A(40, 42) }),
      P({ hip: [110, 90], torso: 22, ...FEET, arms: A(168, 168) }),
    ],
  }
}

// ---------- Shoulders ----------

/** Sitting on the floor, one arm presses while the other hand rests on the thigh. */
function floorSeatedPress(): Movement {
  const at = (x: number, y: number) => P({ hip: [95, 171], torso: 0, legs: A(90, 90), foot: 10, armN: R(x, y, 1), armF: R(118, 160, 1) })
  return { work: ['upperArms'], props: one('kettlebell'), move: [1.0, 1.3], hold: [0.4, 0.3], frames: [at(107, 113), at(97, 47)] }
}
/** Seated overhead press, back against a pad. */
function seatedPress(props: Prop[], pad = true): Movement {
  return {
    box: [-10, -20, 280, 216],
    work: ['upperArms'],
    props: [CHAIR, ...(pad ? [{ kind: 'pad' as const, from: [76, 128] as Pt, to: [72, 70] as Pt }] : []), ...props],
    move: [1.0, 1.3], hold: [0.4, 0.3],
    frames: [
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: R(107, 66, 1) }),
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: R(97, 0, 1) }),
    ],
  }
}
/** Front raise: straight arms lift forward to shoulder height (or overhead). */
function frontRaise(props: Prop[], overhead = false): Movement {
  return {
    box: overhead ? TALL : undefined,
    work: ['upperArms'],
    planted: ['ankleN'],
    props,
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [P({ ...STAND, arms: A(176, 176) }), P({ ...STAND, arms: overhead ? A(-4, -4) : A(88, 88) })],
  }
}
/** Side bend (front view): the torso tips to one side and back. */
function sideBend(hold: 'dumbbell' | 'barbell' | 'cable'): Movement {
  const pose = (t: number) => {
    const at = (u: number, v: number): Pt => T(FRONT_STAND.hip, t, u, v)
    const onHip = R(...at(9, 20), -1)
    const [armN, armF] = hold === 'barbell' ? [OUT(A(t + 200, t + 345)), OUT(A(t + 160, t + 15))] : hold === 'cable' ? [A(t * 1.5 - 8, t * 1.5 - 4), onHip] : [A(186 + t / 2, 184 + t / 2), onHip]
    return P({ ...FRONT_STAND, torso: t, armN, armF })
  }
  return {
    view: 'front', box: hold === 'cable' ? TALL : undefined, work: ['waist'],
    props: hold === 'cable' ? [{ kind: 'post', x: 36, top: -26 }, { kind: 'cable', from: [40, -20], hand: 'N' }, ...one('handle')] : one(hold),
    move: hold === 'barbell' ? [1.2, 1.2, 1.2, 1.2] : [1.2, 1.2], hold: hold === 'barbell' ? [0.2, 0.3, 0.2, 0.3] : [0.3, 0.3],
    frames: hold === 'barbell' ? [pose(0), pose(-22), pose(0), pose(22)] : [pose(0), pose(hold === 'cable' ? 22 : -22)],
  }
}

// ---------- Arms ----------

const curl = (props: Prop[]) => ({ ...like('dumbbell_curl'), props })
/** Seated curl on a bench. */
function seatedCurl(props: Prop[]): Movement {
  return {
    work: ['forearms', 'upperArms'],
    planted: ['elbowN'],
    props: [CHAIR, ...props],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: A(178, 178) }),
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: A(178, 22) }),
    ],
  }
}
/** Curl sitting back on an incline bench: arms hang behind the body. */
function inclineCurl(props: Prop[]): Movement {
  return {
    work: ['forearms', 'upperArms'],
    planted: ['elbowN'],
    props: [CHAIR, { kind: 'pad', from: [84, 128], to: [56, 74] }, ...props],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: SEAT, torso: -28, ...SEAT_FEET, arms: A(182, 182) }),
      P({ hip: SEAT, torso: -28, ...SEAT_FEET, arms: A(182, 36) }),
    ],
  }
}
/** Preacher curl: upper arm rests on a sloped pad. */
function preacherCurl(props: Prop[]): Movement {
  return {
    work: ['forearms', 'upperArms'],
    planted: ['elbowN'],
    props: [CHAIR, { kind: 'pad', from: [106, 80], to: [128, 106] }, { kind: 'post', x: 130, top: 106 }, ...props],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: SEAT, torso: 12, ...SEAT_FEET, arms: A(140, 128) }),
      P({ hip: SEAT, torso: 12, ...SEAT_FEET, arms: A(140, -12) }),
    ],
  }
}
/** Up with the palms up, turned over at the top, down with the palms down. */
function zottman(m: Movement): Movement {
  const [low, high] = m.frames
  return { ...m, frames: [low, high, high, low], move: [1.0, 0.7, 1.6, 0.7], hold: [0.2, 0.1, 0.2, 0.1], ghost: 1, palms: ['under', 'under', 'over', 'over'] }
}
/** Lying face down, forearms resting on the bench ahead: they only turn over, and back. */
function forearmTurn(palms: [Palm, Palm]): Movement {
  const lying = P({ hip: [84, 131], torso: 86, legs: R(-4, 136), foot: 200, arms: A(104, 90) })
  return { box: [-20, 0, 280, 196], work: ['forearms'], props: [{ kind: 'bench', x: -8, y: 140, w: 224 }, ...one('dumbbell')], move: [1.2, 1.4], hold: [0.4, 0.4], ghost: null, frames: [lying, lying], palms }
}
/** Only the wrists move: forearms along the thighs, along a bench knelt at, or arms hanging
 *  behind the back. `down`: palms down, the back of the hand comes up. */
function wristCurl(props: Prop[], where: 'thighs' | 'bench' | 'behind' = 'thighs', down = false): Movement {
  const [set, pose] = {
    thighs: [[CHAIR], P({ hip: SEAT, torso: 48, head: 62, ...SEAT_FEET, arms: A(214, 97) })],
    bench: [[{ kind: 'bench' as const, x: 96, y: 130, w: 40 }], P({ hip: fromKnee([92, 176], 180), torso: 48, head: 60, legs: R(48, 176, -1), foot: 270, arms: A(200, 90) })],
    behind: [[], P({ ...STAND, arms: A(192, 192) })],
  }[where] as [Prop[], Pose]
  return { work: ['forearms'], props: [...set, ...props], move: [0.9, 1.2], hold: [0.3, 0.4], ghost: null, frames: [pose, pose], wrists: down ? [40, -45] : [-35, 50] }
}
/** The hands take turns rolling a bar held out in front. */
function wristRoll(props: Prop[], arms: Limb, turns = 2): Movement {
  const pose = P({ ...STAND, arms }), all = Array.from({ length: turns }, () => [40, -40]).flat()
  return { work: ['forearms'], props, move: all.map(() => 0.7), hold: all.map(() => 0.1), ghost: null, frames: all.map(() => pose), wrists: all, roll: true }
}
/** Curl with the chest on an incline bench, arms hanging straight down. */
function spiderCurl(props: Prop[]): Movement {
  return {
    work: ['forearms', 'upperArms'],
    planted: ['elbowN', 'ankleN'],
    props: [{ kind: 'pad', from: [100, 133], to: [146, 96] }, { kind: 'post', x: 118, top: 118 }, ...props],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [95, 121], torso: 50, legs: R(70, G), arms: A(180, 180) }),
      P({ hip: [95, 121], torso: 50, legs: R(70, G), arms: A(180, 40) }),
    ],
  }
}
/** Concentration curl: seated, leaning forward, elbow braced on the inner thigh. */
function concentrationCurl(props: Prop[]): Movement {
  return {
    work: ['forearms', 'upperArms'],
    planted: ['elbowN'],
    props: [CHAIR, ...props],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: SEAT, torso: 34, legs: R(150, G), armN: A(172, 176), armF: rel(34, 150, 120) }),
      P({ hip: SEAT, torso: 34, legs: R(150, G), armN: A(172, 20), armF: rel(34, 150, 120) }),
    ],
  }
}
/** Overhead triceps extension: elbows point up, forearms fold behind the head. */
function overheadExtension(props: Prop[], seated = false): Movement {
  const base = seated ? { hip: SEAT, torso: 0, ...SEAT_FEET } : { ...STAND }
  return {
    box: seated ? [-10, -20, 280, 216] : TALL,
    work: ['upperArms'],
    planted: ['elbowN'],
    props: seated ? [CHAIR, ...props] : props,
    move: [1.2, 1.0], hold: [0.3, 0.4],
    ghost: 1,
    frames: [P({ ...base, arms: A(-6, -4) }), P({ ...base, arms: A(-6, -150) })],
  }
}
/** Kickback: bent over, upper arm along the body, forearm swings back. */
function kickback(props: Prop[], seated = false): Movement {
  const base = seated ? { hip: SEAT, torso: 62, ...SEAT_FEET } : { hip: [88, 100] as Pt, torso: 72, ...FEET }
  const t = base.torso
  return {
    work: ['upperArms'],
    planted: ['elbowN'],
    props: seated ? [CHAIR, ...props] : props,
    move: [0.9, 1.2], hold: [0.4, 0.3],
    frames: [P({ ...base, arms: A(t + 170, 180) }), P({ ...base, arms: A(t + 170, t + 170) })],
  }
}

// ---------- Calves ----------

const calfRaise = (arms: Limb, props: Prop[]) => ({
  ...like('standing_calf_raise', { pose: (p) => ({ ...p, armN: arms, armF: arms }) }),
  props: [{ kind: 'box' as const, x: 112, y: 160, w: 60 }, ...props],
})

// ---------- Core ----------

/** Crunch: lying, knees bent, shoulders curl up off the floor. */
function crunch(armsUp = false, props: Prop[] = []): Movement {
  const arms = (t: number) => armsUp ? rel(t, 4, 4) : rel(t, 150, 120)
  return {
    box: LOW,
    work: ['waist'],
    planted: ['ankleN'],
    props,
    move: [0.9, 1.1], hold: [0.3, 0.4],
    frames: [
      P({ hip: LIE, torso: 270, legs: R(180, G), arms: arms(270) }),
      P({ hip: LIE, torso: 300, legs: R(180, G), arms: arms(300) }),
    ],
  }
}
/** Sit-up: all the way up to sitting. */
function sitUp(props: Prop[] = [], arms: (t: number) => Limb = (t) => rel(t, 150, 120)): Movement {
  return {
    box: MID,
    work: ['waist'],
    planted: ['ankleN'],
    props,
    move: [1.2, 1.2], hold: [0.3, 0.3],
    frames: [
      P({ hip: LIE, torso: 270, legs: R(180, G), arms: arms(270) }),
      P({ hip: LIE, torso: 352, legs: R(180, G), arms: arms(352) }),
    ],
  }
}
/** Ab wheel rollout from the knees. */
function rollout(): Movement {
  return {
    box: LOW,
    work: ['waist'],
    planted: ['kneeN'],
    props: one('barbell'),
    ...sweep((s) => {
      const th = 180 + 40 * s
      return P({ hip: fromKnee([72, 176], th), torso: 65 + 15 * s, legs: A(th, 270), foot: 270, arms: R(130 + 70 * s, 167, 1) })
    }, 4, 1.6, 1.3),
  }
}
/** Seated knee tuck on the edge of a bench. */
function kneeTuck(on: 'bench' | 'floor' = 'bench'): Movement {
  if (on === 'floor') {
    const hip: Pt = [100, 171], arms = R(58, 176, 1)
    return {
      box: LOW, work: ['waist', 'thighs'], move: [0.9, 1.1], hold: [0.3, 0.3],
      frames: [P({ hip, torso: -30, legs: A(82, 86), foot: 20, arms }), P({ hip, torso: -12, legs: A(28, 142), foot: 110, arms })],
    }
  }
  return {
    work: ['waist', 'thighs'],
    props: [CHAIR],
    move: [0.9, 1.1], hold: [0.3, 0.3],
    frames: [
      P({ hip: SEAT, torso: -36, legs: A(110, 120), foot: 100, arms: R(78, 132, 1) }),
      P({ hip: SEAT, torso: -16, legs: A(30, 150), foot: 120, arms: R(78, 132, 1) }),
    ],
  }
}
/** Medicine ball slam: reach overhead, slam down to the floor. */
function slam(): Movement {
  return {
    box: TALL,
    work: ['waist', 'upperArms'],
    props: one('ball'),
    planted: ['ankleN'],
    move: [0.35, 0.8], hold: [0.1, 0.3],
    ghost: null,
    frames: [
      P({ ...STAND, torso: -4, arms: A(-8, -6) }),
      P({ hip: [94, 120], torso: 60, ...FEET, arms: A(164, 166) }),
    ],
  }
}
/** Standing cable crunch: facing away from a high cable, curl down. */
function standingCableCrunch(): Movement {
  return {
    box: [-10, -16, 280, 216],
    work: ['waist'],
    planted: ['ankleN'],
    props: [{ kind: 'post', x: 26, top: -10 }, { kind: 'cable', from: [30, 0], hand: 'N' }],
    move: [1.0, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ ...STAND, arms: rel(0, 120, -30) }),
      P({ hip: [110, 92], torso: 58, ...FEET, arms: rel(58, 120, -30) }),
    ],
  }
}
/** Glute kickback on hands and knees: one leg pushes back and up. */
function quadrupedKickback(): Movement {
  const bd = MOVEMENTS.bird_dog.frames[0]
  return {
    box: LOW,
    work: ['thighs'],
    move: [0.9, 1.1], hold: [0.3, 0.5],
    frames: [bd, { ...bd, legF: A(262, 352), footF: 262 }],
  }
}
/** Standing kickback: one straight leg moves back from the hip. */
function standingKickback(props: Prop[]): Movement {
  return {
    work: ['thighs'],
    planted: ['ankleN'],
    props: [{ kind: 'post', x: 170, top: 80 }, ...props],
    move: [0.9, 1.1], hold: [0.3, 0.5],
    frames: [
      P({ hip: [118, 89], torso: 6, legN: R(X, G), legF: A(180, 180), arms: R(164, 84, 1) }),
      P({ hip: [118, 89], torso: 14, legN: R(X, G), legF: A(212, 212), footF: 120, arms: R(164, 84, 1) }),
    ],
  }
}

/** Lying on one side, seen from the front: the top elbow and the hip come towards each other. */
function sideCrunch(legs: Limb, up: Limb = legs): Movement {
  const at = (torso: number, leg: Limb) => {
    const hip: Pt = [130, 160], [x, y] = T(hip, torso, 68, 9)
    return P({ hip, torso, legs: leg, armN: A(torso - 5, torso + 130), armF: OUT(R(x, y, 1)) })
  }
  return { view: 'front', box: MID, work: ['waist'], move: [1.0, 1.2], hold: [0.3, 0.4], frames: [at(270, legs), at(296, up)] }
}
/** Lying sideways over a ball, a weight at the chest: the upper body lifts sideways. */
function ballSideBend(): Movement {
  const at = (torso: number) => {
    const hip: Pt = [120, 116], hand = T(hip, torso, 38, 0)
    return P({ hip, torso, legN: A(122, 122), legF: A(132, 132), armN: R(hand[0], hand[1], 1), armF: R(hand[0], hand[1], -1) })
  }
  return { view: 'front', work: ['waist'], props: [{ kind: 'wheel', at: [108, 153], r: 26 }, ...one('dumbbell')], move: [1.0, 1.2], hold: [0.3, 0.4], frames: [at(256), at(300)] }
}
/** On one side against an incline: the top arm goes up to point at the ceiling. */
function sideIncline(): Movement {
  const hip: Pt = [150, 118], torso = 298, pad = (u: number) => T(hip, torso, u, -20)
  return {
    view: 'front', box: [0, 0, 260, 196], work: ['upperArms'],
    props: [{ kind: 'pad', from: pad(-6), to: pad(76) }, { kind: 'post', x: pad(44)[0], top: pad(44)[1] }, { kind: 'dumbbell', hand: 'F' }],
    ...sweep((s) => P({ hip, torso, legN: A(118, 118), legF: A(118, 118), armN: rel(torso, -5, 130), armF: A(96 - 96 * s, 96 - 96 * s) }), 3, 1.1, 1.2),
  }
}

// ---------- Arms opening toward the viewer (flyes, rear delts, rotations) ----------

/** Shoulder rotation with the elbow at the side (front view): the forearm points at the
 *  viewer and swings across the stomach (`in`) or out to the side. */
function rotation(dir: 'in' | 'out', props: Prop[] = [], twoArms = false): Movement {
  const [a, b] = dir === 'in' ? [10, 125] : [125, 10]
  const arm = (t: number, side: 1 | -1 = -1) => aim(side, [0, 88], [t, 4])
  return {
    view: 'front',
    work: ['upperArms'],
    props,
    move: [1.0, 1.2], hold: [0.3, 0.4],
    frames: [a, b].map((t) => P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), armN: arm(t), armF: twoArms ? arm(t, 1) : A(172, 176) })),
    ghost: dir === 'in' ? 0 : 1,
  }
}
/** Lying on one side, seen from the front: hips and shoulders stack, knees bent toward the
 *  viewer. `top` is the upper arm's position (the far arm is the top one). */
function sideLying(top: (s: number) => Limb, props: Prop[] = [], bench = false): Movement {
  const hip: Pt = [150, bench ? 112 : 148]
  const legs = { legN: A(90, 90), legF: A(90, 90) }
  return {
    view: 'front',
    box: bench ? [0, 0, 260, 196] : MID,
    work: ['upperArms'],
    props: [...(bench ? [{ kind: 'bench' as const, x: 60, y: 128, w: 140 }] : []), ...props],
    ...sweep((s) => P({ hip, torso: 270, head: 270, ...legs, armN: A(265, 40), armF: top(s) }), 3, 1.1, 1.2),
  }
}

// ---------- Shrugs ----------

/** Shrug (front view): arms hang, the shoulders lift toward the ears. */
function shrug(props: Prop[] = both('handle')): Movement {
  const arms = { armN: A(186, 182), armF: A(174, 178) }
  return {
    view: 'front',
    work: ['torso'],
    props,
    move: [0.7, 1.0], hold: [0.2, 0.6],
    frames: [0, 11].map((up) => P({ hip: [130, 88], torso: 0, shoulders: [up, 0], legN: A(184, 180), legF: A(176, 180), ...arms })),
  }
}

// ---------- Twists (the chest turns over still hips) ----------

const FLOOR_SEAT: Pt = [104, 170]
/** Sitting on the floor leaning back, hands (and what they hold) in front of the chest. */
const LEANING = P({ hip: FLOOR_SEAT, torso: 328, head: 340, legs: R(158, G), arms: RB(FLOOR_SEAT, 328, 32, 32) })
/** To one side, through the middle and to the other. `middle`: the pose halfway, when the
 *  hands go over an arc. */
function twist(side: Pose, by: number, o: Partial<Movement> = {}, middle = side): Movement {
  return {
    work: ['waist'], move: [0.8, 0.8, 0.8, 0.8], hold: [0, 0.3, 0, 0.3], smooth: true, ghost: 1,
    frames: [middle, side, middle, side], turns: { chest: [0, by, 0, -by] }, ...o,
  }
}
/** Side-on to a cable (on the body's left) at the height of the hands, both hands on its handle. */
const sideCable = (x: number, y: number): Prop[] => [
  { kind: 'post', x, top: y - 34, aside: -105 }, { kind: 'cable', from: [x, y], hand: 'N', aside: -105 }, { kind: 'handle', hand: 'N' }]
/** Pressed straight out from the chest while the cable pulls to the side; `turn`: then the chest turns away from it. */
function pallofPress(turn = 0): Movement {
  const near = P({ ...STAND, arms: R(135, 50, 1) }), out = P({ ...STAND, arms: R(186, 48, 1) })
  return {
    work: ['waist'], planted: ['ankleN', 'toeN'], props: sideCable(X, 48), ghost: 1,
    ...(turn ? { frames: [near, out, out, out], move: [1, 0.9, 0.9, 1.1], hold: [0.3, 0.2, 0.4, 0.2], turns: { chest: [0, 0, turn, 0] } }
      : { frames: [near, out], move: [1.1, 1.2], hold: [0.4, 1.2] }),
  }
}
/** Lying on one side, knees bent, heels together: the top knee opens. */
function clam(): Movement {
  const leg = (thigh: number, shin: number, s: number): Limb => OUT({ a: [thigh, shin], s: [s, s] })
  return {
    box: MID, work: ['thighs'], planted: ['ankleF'], move: [1.1, 1.3], hold: [0.3, 0.5],
    frames: [leg(270, 270, 0.7), leg(306, 234, 0.865)].map((legN) =>
      P({ hip: [116, 163], torso: 90, legN, legF: leg(270, 270, 0.7), foot: 270, armN: OUT(A(50, 110)), armF: OUT(A(90, 90)) })),
  }
}

// ---------- Chops and swings (the hands travel from side to side) ----------

const STANDING_WIDE = { hip: [130, 90] as Pt, legN: R(114, G), legF: R(146, G) }
/** Both hands on a cable from the side, from high on that side to low on the other (or `up`),
 *  the arms long and the chest turning with them. */
function chop(up = false, kneel = false): Movement {
  const body = kneel ? { hip: fromKnee([X, 176], 180), torso: 4, legs: R(76, G, -1), foot: 270 } : { ...STAND, torso: 4 }
  const down = body.hip[1] - 88, high = P({ ...body, arms: R(174, 10 + down, 1) }), low = P({ ...body, arms: R(152, 92 + down, 1) })
  return {
    work: ['waist'], box: TALL, planted: ['ankleN'],
    props: sideCable(X, up ? 160 : 4), move: [1.1, 1.3], hold: [0.3, 0.4],
    frames: up ? [low, high] : [high, low], turns: { chest: [-40, 40] },
  }
}
/** Arc overhead from one side to the other with straight arms (pirate ships, halo-free swings). */
function arcOverhead(props: Prop[]): Movement {
  return {
    view: 'front',
    box: TALL,
    work: ['upperArms', 'torso'],
    props,
    ...sweep((s) => {
      // The trunk bends along with the arms.
      const a = rad(-60 + 120 * s), torso = -20 + 40 * s, [x, y] = T(STANDING_WIDE.hip, torso, 54, 0)
      const p: Pt = [x + Math.sin(a) * 56, y - Math.cos(a) * 56]
      return P({ ...STANDING_WIDE, torso, armN: R(p[0], p[1], 1), armF: R(p[0], p[1], -1) })
    }, 4, 1.0, 1.0),
  }
}
/** Windmill (front view): one arm stays pointing at the ceiling while the hips push out and
 *  the body folds sideways until the other hand reaches the floor. */
function windmill(props: Prop[]): Movement {
  return {
    view: 'front',
    box: TALL,
    work: ['waist'],
    planted: ['ankleN', 'ankleF'],
    props,
    move: [1.6, 1.3], hold: [0.4, 0.4],
    frames: [
      P({ hip: [130, 88.4], torso: 0, legN: R(108, G, -1), legF: R(152, G), armN: A(188, 184), armF: A(0, 0) }),
      P({ hip: [140, 93.5], torso: -64, legN: R(108, G, -1), legF: R(152, G), armN: A(186, 184), armF: A(4, 2) }),
    ],
  }
}

// ---------- Core, more ----------

/** Seated crunch machine (or on a ball with a cable): curl the chest down toward the hips. */
function seatedCrunch(props: Prop[] = [CHAIR]): Movement {
  return {
    work: ['waist'],
    props,
    move: [1.0, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ hip: SEAT, torso: -4, ...SEAT_FEET, arms: rel(-4, 160, 30) }),
      P({ hip: SEAT, torso: 38, head: 50, ...SEAT_FEET, arms: rel(38, 160, 30) }),
    ],
  }
}
/** Crunch with the hands behind the head, the shoulders lifting (and turning, for oblique ones). */
function crunchHandsHead(props: Prop[] = []): Movement {
  return {
    ...crunch(false, props),
    frames: [
      P({ hip: LIE, torso: 270, legs: R(180, G), arms: OUT(rel(270, 40, 170)) }),
      P({ hip: LIE, torso: 302, legs: R(180, G), arms: OUT(rel(302, 40, 170)) }),
    ],
  }
}
/** Lying heel touch: shoulders just off the floor, one hand slides down toward the heel. */
function heelTouch(): Movement {
  return {
    box: LOW,
    work: ['waist'],
    planted: ['ankleN'],
    move: [0.7, 0.7], hold: [0.2, 0.2],
    frames: [
      P({ hip: LIE, torso: 288, legs: R(180, G), arms: R(150, 166, 1) }),
      P({ hip: LIE, torso: 292, legs: R(180, G), armN: R(158, 166, 1), armF: R(150, 166, 1) }),
    ],
  }
}
/** Curl up from lying with the knees pulled in and the arms wrapping round them. */
function cocoon(): Movement {
  return {
    box: MID,
    work: ['waist'],
    move: [1.0, 1.2], hold: [0.3, 0.3],
    frames: [
      P({ hip: LIE, torso: 270, legs: A(90, 90), arms: A(270, 270) }),
      P({ hip: [142, 168], torso: 330, legs: A(15, 150), foot: 150, arms: rel(330, 120, 80) }),
    ],
  }
}
/** Head at the top of a sloped bench, holding on behind it: knees and hips come up. */
function declineReverseCrunch(): Movement {
  const b = onBench(20), hands = T(b.hip, b.torso, 88, 2)
  const at = (hip: Pt, torso: number, thigh: number, shin: number) => P({ hip, torso, legs: A(thigh, shin), arms: OUT(R(...hands, 1)) })
  return {
    box: [0, 20, 260, 176], work: ['waist'], props: b.props.filter((p) => p.kind !== 'bench'), move: [1.1, 1.3], hold: [0.3, 0.4],
    frames: [at(b.hip, b.torso, 60, 150), at(T(b.hip, b.torso, 6, 12), b.torso - 12, -10, 85)],
  }
}
/** Crunch on a decline bench, feet hooked at the top. */
function declineCrunch(): Movement {
  const b = onBench(-18)
  return {
    box: MID,
    work: ['waist'],
    props: b.props,
    move: [1.0, 1.2], hold: [0.3, 0.3],
    frames: [
      P({ hip: b.hip, torso: b.torso, legs: b.legs, arms: OUT(rel(b.torso, 40, 170)) }),
      P({ hip: b.hip, torso: b.torso + 40, legs: b.legs, arms: OUT(rel(b.torso + 40, 40, 170)) }),
    ],
  }
}
/** Lying with the legs straight up: the hips lift, feet pushing toward the ceiling. */
function legsUpLift(): Movement {
  return {
    box: MID,
    work: ['waist'],
    move: [0.8, 1.1], hold: [0.2, 0.4],
    frames: [
      P({ hip: LIE, torso: 270, legs: A(4, 4), foot: 90, arms: A(90, 90) }),
      P({ hip: [140, 160], torso: 258, legs: A(-6, -6), foot: 80, arms: A(96, 90) }),
    ],
  }
}
/** Plank on the forearms, then: hips up high (butt-ups), or up onto the hands (body-ups). */
function forearmPlank(to: 'hips' | 'hands'): Movement {
  const low = P({ ...straight([40, 166], 80.4), foot: 165, arms: R(215, 174, 1) })
  const toP = to === 'hips'
    ? P({ hip: [110, 110], torso: 115, legs: R(40, 166), foot: 165, arms: R(215, 174, 1) })
    : P({ ...straight([40, 166], 68), foot: 165, arms: R(173, G, 1) })
  return { box: LOW, work: ['waist'], planted: ['toeN'], move: [1.0, 1.0], hold: [0.3, 0.3], frames: [low, toP] }
}
/** In a push-up position with the shins on a ball or in straps: knees pull in to the chest. */
function pullIn(props: Prop[]): Movement {
  return {
    box: LOW,
    work: ['waist'],
    planted: ['handN'],
    props,
    move: [0.9, 1.1], hold: [0.3, 0.3],
    frames: [
      P({ ...straight([40, 140], 78), foot: 160, arms: R(165, G, 1) }),
      P({ hip: [128, 100], torso: 100, legs: R(76, 146), foot: 160, arms: R(165, G, 1) }),
    ],
  }
}
/** Walking side steps with a band round the legs (front view), knees soft. */
function sideSteps(): Movement {
  return {
    view: 'front',
    work: ['thighs'],
    move: [0.5, 0.5], hold: [0.1, 0.1],
    ghost: null,
    frames: [
      P({ hip: [124, 96], torso: 0, legN: R(110, G), legF: R(138, G), armN: A(190, 184), armF: A(170, 176) }),
      P({ hip: [136, 96], torso: 0, legN: R(110, G), legF: R(162, G), armN: A(190, 184), armF: A(170, 176) }),
    ],
  }
}
/** Seated hip machine (front view): the knees open apart, or squeeze together. */
function hipMachine(open: boolean): Movement {
  const thigh = (a: number): Limb => ({ a: [a, 180], s: [0.35, 1] })
  const legs = (w: number) => ({ legN: thigh(180 + w), legF: thigh(180 - w) })
  const [a, b] = open ? [14, 48] : [48, 14]
  return {
    view: 'front',
    work: ['thighs'],
    props: [{ kind: 'box', x: 106, y: 120, w: 48 }],
    move: [1.0, 1.2], hold: [0.3, 0.4],
    frames: [a, b].map((w) => P({ hip: [130, 119], torso: 0, ...legs(w), armN: A(196, 180), armF: A(164, 180) })),
  }
}

// ---------- More arms, shoulders and presses ----------

/** Front raise with one arm, then the other. */
function altFrontRaise(props: Prop[]): Movement {
  return {
    work: ['upperArms'],
    planted: ['ankleN'],
    props,
    move: [1.0, 1.1, 1.0, 1.1], hold: [0.1, 0.3, 0.1, 0.3],
    ghost: null,
    frames: [
      P({ ...STAND, arms: A(176, 176) }),
      P({ ...STAND, armN: A(86, 82), armF: A(176, 176) }),
      P({ ...STAND, arms: A(176, 176) }),
      P({ ...STAND, armN: A(176, 176), armF: A(86, 82) }),
    ],
  }
}
/** Chest on an incline bench, straight arms lift from hanging to forward (or past the head). */
function proneRaise(props: Prop[], end = 70): Movement {
  return {
    work: ['upperArms'],
    planted: ['ankleN'],
    props: [{ kind: 'pad', from: [100, 133], to: [146, 96] }, { kind: 'post', x: 118, top: 118 }, ...props],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [95, 121], torso: 50, legs: R(70, G), arms: A(176, 176) }),
      P({ hip: [95, 121], torso: 50, legs: R(70, G), arms: A(end, end) }),
    ],
  }
}
/** Arms straight from the thighs, over the chest and back past the head, lying on a bench. */
function raiseToPullover(kind: Held): Movement {
  const b = onBench(0)
  return {
    box: MID,
    work: ['torso', 'upperArms'],
    planted: ['ankleN'],
    props: [...b.props, ...one(kind)],
    ...sweep((s) => P({ hip: b.hip, torso: b.torso, legs: b.legs, arms: A(96 - 170 * s, 96 - 170 * s) }), 4, 1.5, 1.5),
  }
}
/** Press from the front of the shoulders to overhead and down behind the neck, and back. */
function bradford(): Movement {
  // Elbows out to the sides, under the bar, which goes just high enough to clear the head.
  const low = (v: 1 | -1) => P({ ...STAND, arms: OUT({ a: [180 - 20 * v, 20 * v], s: [0.45, 0.53] }) })
  const high = (v: 1 | -1) => P({ ...STAND, arms: OUT({ a: [180, 20 * v], s: [0.03, 1] }) })
  return {
    box: TALL,
    work: ['upperArms'],
    planted: ['ankleN'],
    props: one('barbell'),
    move: [0.6, 0.4, 0.6, 0.6, 0.4, 0.6], hold: [0.4, 0, 0, 0.4, 0, 0],
    smooth: true,
    ghost: null,
    frames: [low(1), high(1), high(-1), low(-1), high(-1), high(1)],
  }
}
/** Front-view press combo: upright row, turn the forearms up, then press overhead. */
function cubanPress(): Movement {
  const legs = { legN: A(184, 180), legF: A(176, 180) }
  // The forearms come round in front as the upper arms turn: hanging (1), up (-1).
  const pose = (upper: number, fore: number, up: 1 | -1) => P({
    hip: [130, 88], torso: 0, ...legs,
    armN: { a: [360 - upper, 180 - fore], s: [1, up] }, armF: { a: [upper, 180 + fore], s: [1, up] },
  })
  const hang = pose(88, 0, 1), turned = pose(88, 0, -1), press = pose(16, 10, -1)
  return {
    view: 'front',
    box: TALL,
    work: ['upperArms'],
    props: both('dumbbell'),
    move: [1.1, 0.9, 0.9, 1.1], hold: [0.3, 0.2, 0.4, 0.2],
    frames: [hang, turned, press, turned],
    ghost: 2,
  }
}
/** Front view, arms out to the sides at shoulder height: forearms curl in toward the head. */
function highCurl(): Movement {
  const legs = { legN: A(184, 180), legF: A(176, 180) }
  return {
    view: 'front',
    box: TALL,
    work: ['forearms', 'upperArms'],
    planted: ['elbowN', 'elbowF'],
    props: [...POSTS, { kind: 'cable', from: [18, 40], hand: 'N' }, { kind: 'cable', from: [242, 40], hand: 'F' }, ...both('handle')],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: [130, 88], torso: 0, ...legs, armN: A(272, 272), armF: A(88, 88) }),
      P({ hip: [130, 88], torso: 0, ...legs, armN: A(272, 380), armF: A(88, -20) }),
    ],
  }
}
/** Arms bent, upper arms on a sloped pad (seated machine): the forearms straighten. */
function padExtension(seated = true): Movement {
  return {
    work: ['upperArms'],
    planted: ['elbowN'],
    props: seated
      ? [CHAIR, { kind: 'pad', from: [106, 80], to: [128, 106] }, { kind: 'post', x: 130, top: 106 }, ...one('handle')]
      : [{ kind: 'pad', from: [106, 80], to: [128, 106] }, { kind: 'post', x: 130, top: 106 }, ...one('handle')],
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [
      P({ hip: SEAT, torso: 12, ...SEAT_FEET, arms: A(140, -12) }),
      P({ hip: SEAT, torso: 12, ...SEAT_FEET, arms: A(140, 128) }),
    ],
  }
}
/** Seated dip machine: handles at the sides pushed down until the arms are straight. */
function dipMachine(): Movement {
  return {
    work: ['upperArms'],
    props: [CHAIR, { kind: 'pad', from: [76, 128], to: [72, 70] }, ...one('handle')],
    move: [1.0, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: R(104, 98, 1) }),
      P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: R(100, 136, 1) }),
    ],
  }
}
/** Drag curl: the bar slides up the body, elbows moving back. */
function dragCurl(): Movement {
  return {
    work: ['forearms', 'upperArms'],
    planted: ['ankleN'],
    props: one('barbell'),
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [P({ ...STAND, arms: R(124, 104, 1) }), P({ ...STAND, arms: R(126, 50, 1) })],
  }
}
/** Lying on the back: upper arms along the floor (or pointing up under a high cable), forearms curl. */
function lyingCurl(where: 'floor' | 'up', props: Prop[]): Movement {
  if (where === 'up') {
    return {
      box: MID, work: ['forearms', 'upperArms'], planted: ['elbowN'],
      props: [{ kind: 'post', x: 100, top: 10 }, { kind: 'cable', from: [100, 20], hand: 'N' }, ...one('handle')],
      move: [1.0, 1.3], hold: [0.3, 0.4],
      frames: [P({ hip: LIE, torso: 270, legs: R(180, G), arms: A(352, 352) }), P({ hip: LIE, torso: 270, legs: R(180, G), arms: A(352, 230) })],
    }
  }
  return {
    box: LOW, work: ['forearms', 'upperArms'], planted: ['elbowN', 'ankleN'], props,
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [P({ hip: LIE, torso: 270, legs: R(180, G), arms: A(92, 92) }), P({ hip: LIE, torso: 270, legs: R(180, G), arms: A(92, -70) })],
  }
}
/** Bent forward, arm hanging, the dumbbell curls up (standing concentration curl). */
function bentCurl(props: Prop[]): Movement {
  return {
    work: ['forearms', 'upperArms'],
    planted: ['elbowN', 'ankleN'],
    props,
    move: [1.0, 1.3], hold: [0.3, 0.4],
    frames: [P({ hip: [88, 100], torso: 72, ...FEET, armN: A(178, 178), armF: rel(72, 110, 90) }), P({ hip: [88, 100], torso: 72, ...FEET, armN: A(178, 30), armF: rel(72, 110, 90) })],
  }
}
/** Kneeling tall, a rope from behind: the hands start behind the head and straighten forward. */
function kneelingExtension(): Movement {
  const k = { hip: fromKnee([118, 176], 180), torso: 20, legs: A(180, 270), foot: 270 }
  return {
    work: ['upperArms'],
    props: [{ kind: 'post', x: 30, top: 40 }, { kind: 'cable', from: [34, 60], hand: 'N' }],
    move: [1.0, 1.2], hold: [0.3, 0.4],
    frames: [P({ ...k, arms: A(-10, -150) }), P({ ...k, arms: A(70, 70) })],
  }
}
/** Kneeling under a high cable: pull the bar (or a handle) down to the chest. */
function kneelingPulldown(): Movement {
  const k = { hip: fromKnee([110, 176], 180), torso: -6, legs: A(180, 270), foot: 270 }
  return {
    box: [-10, -18, 280, 216],
    work: ['torso', 'upperArms'],
    props: [{ kind: 'cable', from: [150, -18], hand: 'N' }, ...one('handle')],
    move: [0.9, 1.3], hold: [0.3, 0.4],
    frames: [P({ ...k, arms: R(146, 22, 1) }), P({ ...k, arms: R(134, 80, 1) })],
  }
}
/** Kneeling with a bar on the back: sit back to the heels, then push the hips forward. */
function kneelingSquat(): Movement {
  return {
    box: MID,
    work: ['thighs'],
    planted: ['kneeN', 'ankleN'],
    props: one('barbell'),
    ...sweep((s) => {
      const thigh = 180 - 68 * s, t = 30 * s
      return P({ hip: fromKnee([110, 176], thigh), torso: t, legs: A(thigh, 270), foot: 270, arms: BACK_BAR(t) })
    }, 3, 1.0, 1.0),
  }
}
/** Squat holding a landmine bar end at the shoulder, then stand and press it forward and up. */
function jammer(props: Prop[] = one('barbell')): Movement {
  return {
    box: TALL,
    work: ['thighs', 'upperArms'],
    planted: ['ankleN', 'toeN'],
    props,
    move: [1.0, 1.0], hold: [0.3, 0.4],
    frames: [
      P({ hip: [96, 136], torso: 30, ...FEET, arms: R(128, 78, 1) }),
      P({ ...STAND, torso: 10, arms: R(176, -14, 1) }),
    ],
  }
}
/** Sit-up that ends pressing the weight up at the top. */
function sitUpPress(): Movement {
  return {
    box: MID,
    work: ['waist', 'upperArms'],
    planted: ['ankleN'],
    props: one('handle'),
    move: [1.2, 0.6, 0.6, 1.2], hold: [0.3, 0, 0.3, 0],
    ghost: null,
    frames: [
      P({ hip: LIE, torso: 270, legs: R(180, G), arms: A(50, 290) }),
      P({ hip: LIE, torso: 350, legs: R(180, G), arms: A(130, 370) }),
      P({ hip: LIE, torso: 350, legs: R(180, G), arms: A(4, 364) }),
      P({ hip: LIE, torso: 350, legs: R(180, G), arms: A(130, 370) }),
    ],
  }
}
/** Lying with the heels on a ball (or sliders), hips up: the knees bend to pull the feet in. */
function legCurlBridge(prop: 'ball' | 'slide'): Movement {
  const neck: Pt = [70, 171]
  const pose = (hip: Pt, feet: Pt) => P({ hip, torso: angleOf(hip, neck), legs: R(feet[0], feet[1]), foot: 30, arms: A(92, 92) })
  return prop === 'ball'
    ? { box: LOW, work: ['thighs'], move: [1.0, 1.2], hold: [0.3, 0.4], frames: [pose([128, 150], [200, 150]), pose([126, 132], [160, 150])] }
    : { box: LOW, work: ['thighs'], move: [1.2, 1.0], hold: [0.3, 0.4], frames: [pose([122, 142], [160, G]), pose([122, 156], [204, G])] }
}
/** Lean back, knees travelling forward over the toes, heels up (sissy squat). */
function sissySquat(): Movement {
  return {
    work: ['thighs'],
    props: one('handle'),
    move: [1.4, 1.1], hold: [0.4, 0.3],
    frames: [
      P({ hip: [X - 1, 88], torso: 0, legs: R(X, G), arms: rel(0, 160, 30) }),
      P({ hip: [104, 120], torso: -30, legs: R(124, 168), foot: 150, arms: rel(-30, 160, 30) }),
    ],
  }
}
/** Hanging (or held up on dip bars), knees come up; on a bar, a pull-up at the same time. */
function kneesUpOnBars(): Movement {
  return {
    box: [-10, -30, 280, 214],
    work: ['waist'],
    planted: ['handN'],
    props: [{ kind: 'pad', from: [100, 75], to: [176, 75] }, { kind: 'post', x: 168, top: 75 }],
    move: [0.9, 1.1], hold: [0.3, 0.4],
    frames: [
      P({ hip: [124, 54], torso: 2, legs: A(184, 184), foot: 150, arms: R(133, 70, 1) }),
      P({ hip: [126, 54], torso: -4, legs: A(70, 170), foot: 150, arms: R(133, 70, 1) }),
    ],
  }
}
/** Handstand against a wall: the head lowers toward the floor and pushes back up. */
function handstandPushUp(): Movement {
  return {
    box: TALL,
    work: ['upperArms'],
    planted: ['handN'],
    props: [{ kind: 'wall', x: 152 }],
    move: [1.3, 1.0], hold: [0.3, 0.4],
    frames: [
      P({ hip: [136, 52], torso: 180, head: 180, legs: A(2, 2), foot: 0, arms: R(132, G, 1) }),
      P({ hip: [136, 78], torso: 186, head: 186, legs: A(2, 2), foot: 0, arms: R(132, G, 1) }),
    ],
  }
}
/** Handstand held still: the back against a wall, or free with the body in one line. */
function handstand(wall: boolean): Movement {
  const { frames, props } = handstandPushUp()
  return {
    box: TALL, work: ['upperArms', 'torso'], props: wall ? props : [],
    frames: [wall ? frames[0] : P({ hip: [132, 53], torso: 180, head: 180, legs: A(0, 0), foot: 0, arms: R(132, G, 1) })],
  }
}
/** Hands down in front of a wall, one leg swings up, the other pushes off and follows. */
function handstandKickUp(): Movement {
  const arms = R(132, G, 1)
  return {
    ...handstandPushUp(), work: ['upperArms', 'torso'], ghost: null, smooth: true,
    move: [0.5, 0.5, 1.4], hold: [0.5, 0, 0.8],
    frames: [
      P({ hip: [77, 89], torso: 110, head: 130, legN: A(180, 180), legF: A(215, 215), footN: 90, footF: 170, arms }),
      P({ hip: [101, 60], torso: 150, head: 160, legN: A(240, 240), legF: A(345, 345), footN: 240, footF: 345, arms }),
      P({ hip: [136, 52], torso: 180, head: 180, legs: A(362, 362), foot: 360, arms }),
    ],
  }
}
/** From a plank with the feet at a wall: the feet walk up it as the hands walk in. */
function wallWalk(): Movement {
  // Straight at every step, shoulders over the hands and feet on the wall.
  const at = (beta: number) => {
    const ankle: Pt = [42, 108 + 143.6 * Math.cos(rad(beta))]
    return P({ ...straight(ankle, beta), foot: 165 + (beta - 66) * 1.5, arms: R(42 + 143.6 * Math.sin(rad(beta)) + 3, G, 1) })
  }
  const up = [66, 80, 94, 108, 122, 136, 150, 166].map(at)
  const frames = [...up, ...up.slice(1, -1).reverse()]
  return {
    box: TALL, work: ['upperArms', 'torso'], props: [{ kind: 'wall', x: 30 }], ghost: null, smooth: true,
    move: frames.map(() => 0.4), hold: frames.map((_, k) => (k === 0 ? 0.4 : k === up.length - 1 ? 0.6 : 0)), frames,
  }
}
/** Hips high over the hands, feet on a chair: half a handstand. */
function pikeHold(): Movement {
  return {
    box: TALL, work: ['upperArms', 'torso'], props: [{ kind: 'box', x: 52, y: 121, w: 56 }],
    frames: [P({ hip: [152, 54], torso: 172, head: 172, legs: R(84, 112), foot: 110, arms: R(162, G, 1) })],
  }
}
/** Hips high, legs straight: the head lowers in front of the hands and pushes back up. */
function pikePushUp(): Movement {
  return {
    box: MID, work: ['upperArms'], planted: ['handN', 'ankleN'],
    move: [1.3, 1.0], hold: [0.3, 0.4],
    frames: [
      P({ hip: [130, 85], torso: 136, legs: R(110, 172), foot: 120, arms: R(208, 176, 1) }),
      P({ hip: [161, 103], torso: 140, legs: R(110, 172), foot: 120, arms: R(208, 176, 1) }),
    ],
  }
}
/** Push-up, then turn into a side plank with the top arm reaching to the ceiling. */
function pushUpToSidePlank(): Movement {
  const top = P({ ...straight([46, 166], 66), foot: 165, arms: R(177, G, 1) })
  return {
    box: [0, 40, 260, 154],
    work: ['waist', 'upperArms'],
    planted: ['toeN', 'handN'],
    move: [1.0, 1.0, 1.0, 1.0], hold: [0.2, 0.2, 0.2, 0.5],
    ghost: null,
    frames: [
      top,
      P({ ...straight([46, 166], 84), foot: 165, arms: R(177, G, 1) }),
      top,
      { ...top, armF: OUT(R(solve(top).body.shoulderF[0] + 50, solve(top).body.shoulderF[1] - 50, 1)) },
    ],
  }
}
/** Forearms on a bench, body straight: the arms push straight, lifting the body. */
function benchTricepPress(): Movement {
  return {
    work: ['upperArms'],
    planted: ['toeN'],
    props: [{ kind: 'bench', x: 150, y: 120, w: 60 }],
    move: [1.0, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ ...straight([46, 166], 62), foot: 165, arms: R(186, 116, 1) }),
      P({ ...straight([46, 166], 54), foot: 165, arms: R(178, 116, 1) }),
    ],
  }
}
/** Lying on a bench with the head off the end: the head nods up (face down) or the chin
 *  comes to the chest (face up). */
function neckNod(face: 'down' | 'up'): Movement {
  const down = face === 'down'
  return {
    box: MID,
    work: ['torso'],
    props: [{ kind: 'bench', x: down ? 40 : 106, y: 137, w: 120 }],
    move: [1.0, 1.2], hold: [0.3, 0.4],
    frames: down
      ? [130, 52].map((h) => P({ hip: [110, 130], torso: 90, head: h, legs: A(270, 270), foot: 180, arms: A(268, 268) }))
      : [232, 318].map((h) => P({ hip: [160, 130], torso: 270, head: h, legs: R(196, G), arms: A(90, 90) })),
  }
}
/** Standing row toward the body from a cable (or sled straps) in front, elbow driving back. */
function standingRow(): Movement {
  return {
    work: ['torso', 'upperArms'],
    planted: ['ankleN'],
    props: [{ kind: 'post', x: 222, top: 60 }, { kind: 'cable', from: [219, 70], hand: 'N' }, ...one('handle')],
    move: [0.9, 1.2], hold: [0.3, 0.4],
    frames: [P({ ...STAND, torso: 4, arms: A(84, 86) }), P({ ...STAND, torso: 4, arms: A(200, 70) })],
  }
}
// ---------- Olympic lifts and kettlebell cleans, snatches, jerks ----------

/** Bar on the front of the shoulders after a clean, `t` = torso lean. */
const RACK = FRONT_RACK
/** Where a pull starts: the floor, the hang (bar at the thighs), below the knees, or blocks
 *  at knee height. */
type From = 'floor' | 'hang' | 'knee' | 'blocks'
const PULL_FROM: Record<From, Pose> = {
  floor: P({ hip: [92, 122], torso: 60, ...FEET, arms: OUT(A(186, 186)) }),
  hang: P({ hip: [106, 96], torso: 26, ...FEET, arms: OUT(A(180, 180)) }),
  knee: P({ hip: [96, 110], torso: 48, ...FEET, arms: OUT(A(184, 184)) }),
  blocks: P({ hip: [96, 110], torso: 48, ...FEET, arms: OUT(A(184, 184)) }),
}
/** Tall on the toes at the top of the pull, shoulders shrugged. */
const ON_TOES = P({ hip: [X, 80], torso: -3, torsoS: 1.12, legs: R(X + 2, G - 8), foot: 140, arms: OUT(A(178, 178)) })
/** Feet split under the weight: front shin upright, back knee a little bent. */
const split = (arms: Limb, hipY = 108, front = 150, back = 74) =>
  P({ hip: [114, hipY], torso: 2, legN: R(front, G), legF: R(back, 166), footF: 128, arms })
/** How the weight is caught: in a full squat, a quarter squat (power), feet split, or
 *  standing straight (muscle). */
type Catch = 'squat' | 'power' | 'split' | 'muscle'
function caught(at: Catch, arms: (t: number) => Limb): Pose {
  if (at === 'squat') return P({ hip: [95, 146], torso: 22, ...FEET, arms: arms(22) })
  if (at === 'power') return P({ hip: [110, 100], torso: 8, ...FEET, arms: arms(8) })
  if (at === 'split') return split(arms(2))
  return P({ ...STAND, arms: arms(0) })
}
const STAND_WITH = (arms: (t: number) => Limb) => P({ ...STAND, arms: arms(0) })
/** Clean (to the shoulders) or snatch (overhead): pull, rise on the toes, catch, stand up.
 *  `pullOnly` stops at the top of the pull (pulls and shrugs). */
function olympic(o: { from: From; to: 'rack' | 'overhead'; at?: Catch; pullOnly?: boolean; props?: Prop[]; rack?: (t: number) => Limb }): Movement {
  const start = PULL_FROM[o.from]
  const props = [...(o.from === 'blocks' ? [{ kind: 'box' as const, x: 126, y: 146, w: 30 }] : []), ...(o.props ?? one('barbell'))]
  if (o.pullOnly) return { work: ['thighs', 'torso'], props, move: [0.8, 1.0], hold: [0.4, 0.4], frames: [start, ON_TOES] }
  const at = o.at ?? 'squat'
  const rack = o.rack ?? RACK
  if (o.to === 'rack') return {
    box: [-20, -40, 300, 226],
    work: ['thighs', 'torso', 'upperArms'],
    props,
    move: [0.8, 0.9, 1.0, 1.3], hold: [0.5, 0.05, 0.5, 0.6],
    ghost: null,
    frames: [start, ON_TOES, caught(at, rack), STAND_WITH(rack)],
  }
  // The bar goes up close to the body, elbows above it, then the body drops under it.
  const bar = (p: Pose, to: Pt = solve(p).body.handN): Pose => ({ ...p, armN: OUT(R(...to)), armF: OUT(R(...to)) })
  const up = () => PRESS.up
  return {
    box: TALL,
    work: ['thighs', 'torso', 'upperArms'],
    props,
    move: [0.2, 0.2, 0.2, 0.2, 0.4, 0.6, 1.0, 0.7, 0.8], hold: [0.5, 0, 0, 0, 0, 0, 0.6, 0.6, 0],
    smooth: true,
    ghost: null,
    frames: [...[0, 0.25, 0.5, 0.75, 1].map((k) => bar(mix(start, ON_TOES, k))), bar(ON_TOES, [136, 40]), bar(caught(at, up)), bar(STAND_WITH(up)), bar(STAND_WITH(up), [136, 48])],
  }
}
/** From the shoulders overhead: a dip and drive, then a catch (or a strict press), stand,
 *  and back down to the shoulders. */
function jerk(at: Catch | 'press', o: { props?: Prop[]; arms?: Press; dipOnly?: boolean } = {}): Movement {
  const { low, half, up } = o.arms ?? BAR_PRESS
  const rest = STAND_WITH(() => low)
  // Straight down, back upright, knees forward.
  const dip = P({ hip: [116, 99], torso: 1, ...FEET, arms: low })
  const lower = STAND_WITH(() => half)
  // [frame, seconds to the next one, seconds held]
  const steps: [Pose, number, number][] = o.dipOnly ? [[rest, 1.0, 0.4], [dip, 1.2, 0.4]]
    : at === 'press' ? [[rest, 0.6, 0.5], [lower, 0.6, 0], [STAND_WITH(() => up), 0.6, 0.5], [lower, 0.6, 0]]
    : [
      [rest, 0.7, 0.6],
      [dip, 0.45, 0.15],
      [P({ hip: [X, 80], torso: 0, legs: R(X + 2, G - 8), foot: 140, arms: half }), 0.45, 0],
      [caught(at, () => up), 0.7, 0.8],
      // Out of the split, the front foot comes back first.
      ...(at === 'split' ? [[split(up, 98, 132, 82), 0.6, 0.1] as [Pose, number, number]] : []),
      [STAND_WITH(() => up), 0.6, 0.6],
      [lower, 0.6, 0],
    ]
  return {
    box: TALL,
    work: ['upperArms', 'thighs'],
    props: o.props ?? one('barbell'),
    frames: steps.map((s) => s[0]), move: steps.map((s) => s[1]), hold: steps.map((s) => s[2]),
    smooth: true,
    ghost: null,
  }
}
/** A clean, then a jerk or a press overhead; from there the weight goes back down to where
 *  the clean starts. */
function then(c: Movement, j: Movement): Movement {
  const join = <T,>(a: T[], b: T[]) => [...a, ...b.slice(1, -1)]
  const move = join(c.move!, j.move!)
  move[move.length - 1] = 1.5
  return { ...j, work: ['thighs', 'torso', 'upperArms'], move, hold: join(c.hold!, j.hold!), frames: join(c.frames, j.frames) }
}
function cleanThen(next: Catch | 'press', props: Prop[] = one('barbell')): Movement {
  const c = olympic({ from: 'floor', to: 'rack', props })
  // The same forearm angles counted from the other side: from the clean's high elbows the
  // hands stay on the shoulders while the elbows come down for the drive.
  const back = (l: Limb): Limb => ('a' in l ? { ...l, a: [l.a[0], l.a[1] - 360] } : l)
  return then({ ...c, frames: c.frames.map((p) => ({ ...p, armN: back(p.armN), armF: back(p.armF) })) }, jerk(next, { props }))
}
/** Snatch balance: bar on the back, drop into a squat as the arms push it overhead. */
function snatchBalance(heave = false): Movement {
  const j = jerk('squat', { arms: BACK_PRESS })
  const keep = <T,>(xs: T[]) => (heave ? xs : xs.filter((_, i) => i !== 1))
  return { ...j, work: ['thighs', 'upperArms'], frames: keep(j.frames), move: keep(j.move!), hold: keep(j.hold!) }
}
/** Kettlebell (or dumbbell) swung back between the legs, then driven up by the hips to the
 *  shoulder (clean) or overhead (snatch); `floor` starts from the floor (dead clean). */
function bellUp(to: 'rack' | 'overhead', props: Prop[] = one('kettlebell'), o: { floor?: boolean; split?: boolean } = {}): Movement {
  const start = o.floor ? P({ hip: [94, 124], torso: 56, ...FEET, arms: A(180, 180) }) : P({ hip: [91, 100], torso: 68, ...FEET, arms: A(198, 202) })
  const arms = to === 'rack' ? A(160, 20) : A(-4, -4)
  return {
    box: to === 'overhead' ? TALL : undefined,
    work: ['thighs', 'upperArms'],
    props,
    move: [0.9, 1.0], hold: [0.3, 0.8],
    frames: [start, o.split ? lunge(112, 154, 70, 'N', arms) : P({ ...STAND, torso: -2, arms })],
  }
}
/** Kettlebell from the shoulder overhead: a press, a jerk (dip, drive) or a split jerk. */
const bellOverhead = (how: 'press' | 'jerk' | 'split', props: Prop[] = one('kettlebell')) =>
  jerk(how === 'jerk' ? 'power' : how, { props, arms: PRESS })
/** Kettlebell clean then a jerk, from the swing. */
function bellCleanJerk(split: boolean): Movement {
  return then(bellUp('rack'), bellOverhead(split ? 'split' : 'jerk'))
}
/** Halo: the kettlebell circles round the head, elbows bent; optionally
 *  pressed overhead at the end. */
function halo(press = false): Pair {
  // Round the head: in front of the face, past one ear, behind, past the other.
  const spots: [number, number, number][] = [[24, 130, 26], [2, 100, 16], [-20, 130, 14], [2, 160, 16]]
  if (press) spots.push([24, 130, 26], [2, 130, -30])
  const step = { move: spots.map(() => 0.6), hold: spots.map((_, i) => (press && i === 5 ? 0.3 : 0)), ...(press ? {} : { smooth: true as const }), ghost: null }
  const props = one('kettlebell'), work: Movement['work'] = ['upperArms', 'torso']
  return [
    { box: TALL, work, props, ...step, frames: spots.map(([x, , y]) => P({ ...STAND, arms: OUT(R(X - 1 + x, y, 1)) })) },
    { view: 'front', box: TALL, work, props, ...step, frames: spots.map(([, x, y]) => P({ ...FRONT_STAND, torso: 0, armN: R(x - 3, y, 1), armF: R(x + 3, y, -1) })) },
  ]
}
/** Turkish get-up: from lying with the bell pointing at the ceiling, to sitting, a kneeling
 *  lunge and standing, then back down the same way. */
function getUp(): Movement {
  const up = A(0, 0)
  const lie = P({ hip: [140, 171], torso: 270, legN: R(196, G, -1), legF: R(180, G, -1), armN: up, armF: R(157, 177, 1) })
  const sit = P({ hip: [140, 168], torso: 315, legN: R(196, G, -1), legF: R(180, G, -1), armN: up, armF: R(154, 176, 1) })
  const kneel = { ...lunge(112, 152, 66, 'N', up), torso: 360, armF: R(116, 140, 1) }
  const stand = { ...STAND_WITH(() => up), torso: 360, armF: R(122, 104, 1) }
  const frames = [lie, sit, kneel, stand]
  return { box: TALL, work: ['torso', 'upperArms', 'thighs'], props: one('kettlebell'), move: [0.8, 0.9, 0.9, 1.4], hold: [0.3, 0.2, 0.3, 1.2], ghost: null, frames }
}

// ---------- Jumps, hops, sprints ----------

const JUMP_BOX: [number, number, number, number] = [-20, -40, 300, 226]
/** Standing at `x`, crouched with the arms back, ready to jump. */
const crouch = (x: number) => P({ hip: [x - 14, 130], torso: 40, legs: R(x, G), arms: A(210, 220) })
const standX = (x: number, arms: Limb = A(180, 180)) => P({ hip: [x - 1, 88], torso: 0, legs: R(x, G), arms })
/** In the air, knees tucked a little, arms forward. */
const flight = (x: number, y: number) => P({ hip: [x, y], torso: 14, legs: R(x + 18, y + 70), foot: 140, arms: A(70, 40) })
const landX = (x: number, y = G) => P({ hip: [x - 14, y - 46], torso: 34, legs: R(x, y), arms: A(90, 60) })
/** The far foot lifted behind, for one-legged jumps and hops. */
const liftBack = (p: Pose): Pose => ({ ...p, legF: R(p.hip[0] - 30, Math.min(p.hip[1] + 56, 162)), footF: 160 })
/** Long jump: crouch, fly forward, land in a squat. `oneLeg` takes off and lands on one leg. */
function broadJump(oneLeg = false): Movement {
  const frames = [standX(70), crouch(70), flight(118, 70), landX(180)]
  if (oneLeg) frames.forEach((p, i) => (frames[i] = liftBack(p)))
  return { box: JUMP_BOX, work: ['thighs', 'shins'], move: [0.5, 0.35, 0.4, 0.5], hold: [0.2, 0.05, 0, 0.4], ghost: null, frames }
}
/** Jump onto a box from the floor (or from sitting on a bench), land in a squat, stand up. */
function boxJump(top = 132, seated = false): Movement {
  const box: Prop = { kind: 'box', x: 150, y: top, w: 70 }
  const start = seated
    ? P({ hip: [70, 124], torso: 10, legs: R(108, G), arms: A(200, 210) })
    : crouch(90)
  const frames = [seated ? start : standX(90), start, flight(130, top - 84), landX(180, top - 3), P({ hip: [179, top - 92], torso: 0, legs: R(180, top - 3), arms: A(180, 180) })]
  return { box: TALL, work: ['thighs', 'shins'], props: [box, ...(seated ? [{ kind: 'bench' as const, x: 40, y: 132, w: 50 }] : [])], move: [0.5, 0.35, 0.4, 0.4, 0.7], hold: [0.2, 0.05, 0, 0.2, 0.4], ghost: null, frames }
}
/** Step off a box, land, and jump straight up (or forward) at once. */
function depthJump(forward = false): Movement {
  const top = 132
  const frames = [
    P({ hip: [69, top - 92], torso: 0, legs: R(70, top - 3), arms: A(180, 180) }),
    landX(130),
    forward ? flight(190, 70) : P({ hip: [130, 70], torso: 0, legs: R(132, 158), foot: 140, arms: A(-4, -4) }),
  ]
  return { box: TALL, work: ['thighs', 'shins'], props: [{ kind: 'box', x: 30, y: top, w: 70 }], move: [0.6, 0.3, 0.5], hold: [0.3, 0.1, 0.3], ghost: null, frames }
}
/** Two-footed (or one-footed) hops forward over a low cone or hurdle. */
function hops(oneLeg = false, hurdle = true): Movement {
  const lift = (p: Pose) => (oneLeg ? liftBack(p) : p)
  const frames = [landX(90), flight(130, 80), landX(180)].map(lift)
  return { box: JUMP_BOX, work: ['shins', 'thighs'], props: hurdle ? [{ kind: 'box', x: 138, y: 160, w: 8 }] : [], move: [0.3, 0.3, 0.3], hold: [0.1, 0, 0.1], ghost: null, frames }
}
/** Front view: hops from side to side over a cone, on one or both feet, or a bench. */
function sideHops(oneLeg = false, top = 164): Movement {
  const at = (x: number, y: number, bend: number) => P({
    hip: [x, y], torso: 0,
    legN: R(x - 8, y + 89 - bend, 1), legF: oneLeg ? R(x + 14, y + 52, -1) : R(x + 8, y + 89 - bend, -1),
    armN: A(200, 160), armF: A(160, 200),
  })
  return {
    view: 'front', box: JUMP_BOX, work: ['shins', 'thighs'],
    props: [{ kind: 'box', x: 124, y: top, w: 12 }],
    move: [0.3, 0.3, 0.3, 0.3], hold: [0.15, 0.15, 0.15, 0.15], ghost: null,
    frames: [at(84, 94, 4), at(130, 58, 8), at(176, 94, 4), at(130, 58, 8)],
  }
}
/** Split jump: lunge, jump, land with the other foot in front. */
function splitJump(): Movement {
  return {
    box: JUMP_BOX, work: ['thighs', 'shins'],
    move: [0.4, 0.35, 0.4, 0.35], hold: [0.1, 0, 0.1, 0], ghost: null,
    frames: [
      lunge(112, 154, 70, 'N', A(150, 90)),
      P({ hip: [112, 70], torso: 0, legN: R(132, 150), legF: R(92, 150), foot: 140, arms: A(180, 120) }),
      lunge(112, 154, 70, 'F', A(150, 90)),
      P({ hip: [112, 70], torso: 0, legN: R(92, 150), legF: R(132, 150), foot: 140, arms: A(180, 120) }),
    ],
  }
}
/** Star jump (front view): squat, then spring up with arms and legs spread wide. */
function starJump(): Movement {
  return {
    view: 'front', box: TALL, work: ['thighs', 'upperArms'],
    move: [0.4, 0.35], hold: [0.1, 0.1], ghost: null,
    frames: [
      P({ hip: [130, 124], torso: 0, legN: R(112, G, 1), legF: R(148, G, -1), armN: A(190, 170), armF: A(170, 190) }),
      P({ hip: [130, 62], torso: 0, legN: R(96, 140, 1), legF: R(164, 140, -1), armN: A(320, 320), armF: A(40, 40) }),
    ],
  }
}
/** Running stride, knees driving up, arms bent: one leg, then the other; `on` over the
 *  floor, otherwise on the spot.
 *  `heels` kicks the heels up to the backside instead. */
function run(o: { heels?: boolean; lean?: number; both?: boolean; arms?: boolean; on?: boolean } = {}): Movement {
  const lean = o.lean ?? 8
  const up = (x: number): Limb => (o.heels ? R(x - 26, 110) : R(x + 38, 132))
  const fwd = A(140, 50), back = A(220, 150)
  const side = (n: boolean) => P({
    hip: [X, 88], torso: lean,
    legN: n ? R(X + 4, G) : up(X), legF: n ? up(X) : R(X + 4, G),
    footN: n ? undefined : 150, footF: n ? 150 : undefined,
    armN: o.arms === false ? A(180, 180) : n ? back : fwd, armF: o.arms === false ? A(180, 180) : n ? fwd : back,
  })
  const frames = o.both
    ? [standX(X), P({ hip: [X, 70], torso: 0, legs: R(X - 26, 112), foot: 160, arms: A(160, 100) })]
    : [side(true), side(false)]
  return { box: TALL, work: ['thighs', 'shins'], move: [0.3, 0.3], hold: [0.02, 0.02], ghost: null, frames, ...(o.on ? { travel: [54, 54] } : {}) }
}
/** An easy run: the foot lands under the hips, pushes off behind, and folds up on its way
 *  forward. `on`: over the floor, not on a belt. */
function jog(on: boolean): Movement {
  const legs = [R(X + 12, G), R(X - 30, 168), R(X - 34, 128), R(X + 28, 138)]
  const feet = [undefined, 125, 200, 110]
  const arms = [A(190, 100), A(155, 60), A(200, 110), A(228, 140)]
  const frames = [0, 1, 2, 3].map((i) => {
    const far = (i + 2) % 4
    return P({ hip: [X, i % 2 ? 86 : 90], torso: 7, legN: legs[i], legF: legs[far], footN: feet[i], footF: feet[far], armN: arms[i], armF: arms[far] })
  })
  return { box: TALL, work: ['thighs', 'shins'], move: [0.2, 0.16, 0.2, 0.16], hold: [0, 0, 0, 0], ghost: null, frames, ...(on ? { travel: [42, 34, 42, 34] } : {}) }
}
/** Leaning into a wall with straight arms, driving the knees up in turn. */
function wallDrill(): Movement {
  const p = (n: boolean) => P({
    ...straight([60, G], 45),
    legN: n ? R(60, G) : R(98, 140), legF: n ? R(98, 140) : R(60, G), footN: n ? undefined : 150, footF: n ? 150 : undefined,
    arms: R(212, 46, 1),
  })
  return { work: ['thighs'], props: [{ kind: 'wall', x: 214 }], move: [0.3, 0.3], hold: [0.05, 0.05], ghost: null, frames: [p(true), p(false)] }
}
/** Kneeling tall, swinging the arms as in a sprint. */
function kneelingArms(): Movement {
  const body = { hip: fromKnee([120, 176], 180), torso: 0, legs: R(70, G, -1), foot: 270 }
  return { work: ['upperArms'], move: [0.3, 0.3], hold: [0.02, 0.02], ghost: null, frames: [P({ ...body, armN: A(140, 50), armF: A(220, 150) }), P({ ...body, armN: A(220, 150), armF: A(140, 50) })] }
}

// ---------- Throws ----------

/** Ball at the chest pushed straight out (chest pass, push), or straight up lying down. */
function chestPush(o: { lying?: boolean; stance?: boolean; kneel?: boolean } = {}): Movement {
  if (o.lying) {
    const body = { hip: [140, 171] as Pt, torso: 270, legs: R(176, G, -1) }
    return { box: MID, work: ['torso', 'upperArms'], props: one('ball'), move: [0.4, 0.8], hold: [0.3, 0.3], frames: [P({ ...body, arms: R(100, 140, 1) }), P({ ...body, arms: R(92, 104, 1) })] }
  }
  if (o.kneel) {
    const at = (thigh: number, torso: number, u: number, v: number) => {
      const hip = fromKnee([100, 176], thigh)
      return P({ hip, torso, legs: R(54, G, -1), foot: 270, arms: RB(hip, torso, u, v) })
    }
    return { work: ['torso', 'upperArms'], props: one('ball'), move: [0.5, 0.8], hold: [0.5, 0.5], frames: [at(180, 4, 44, 24), at(200, 26, 52, 66)] }
  }
  const body = o.stance ? { hip: [100, 120] as Pt, torso: 50, legN: R(118, G), legF: R(70, 166), footF: 140 } : { hip: [X - 1, 92] as Pt, torso: 6, legN: R(130, G), legF: R(104, G) }
  return {
    work: ['torso', 'upperArms'],
    props: one('ball'),
    move: [0.5, 0.3], hold: [0.5, 0.5],
    frames: [P({ ...body, arms: o.stance ? R(170, 120, 1) : R(150, 48, 1) }), P({ ...body, ...(o.stance ? {} : { legN: R(146, G) }), torso: body.torso + 8, arms: o.stance ? R(210, 90, 1) : R(196, 40, 1) })],
  }
}
/** Ball overhead, thrown forward (standing or lying), or swung up from between the legs
 *  forward (scoop) or backward over the head. */
function ballThrow(how: 'overhead' | 'scoop' | 'backward' | 'lyingOverhead' | 'oneArmLying'): Movement {
  if (how === 'lyingOverhead' || how === 'oneArmLying') {
    const body = { hip: [140, 171] as Pt, torso: 270, legs: R(176, G, -1) }
    return {
      box: MID, work: ['waist', 'upperArms'], props: one('ball'), move: [0.5, 0.4], hold: [0.3, 0.3],
      frames: [P({ ...body, armN: A(282, 282), armF: how === 'oneArmLying' ? A(80, 80) : A(282, 282) }), P({ ...body, armN: A(390, 390), armF: how === 'oneArmLying' ? A(80, 80) : A(390, 390) })],
    }
  }
  if (how === 'overhead') {
    return {
      box: TALL, work: ['torso', 'upperArms'], props: one('ball'), move: [0.6, 0.35], hold: [0.2, 0.4],
      frames: [P({ ...STAND, torso: -10, arms: A(-24, -70) }), P({ hip: [X + 2, 90], torso: 12, ...FEET, arms: A(70, 72) })],
    }
  }
  return {
    box: TALL, work: ['thighs', 'torso'], props: one('ball'), move: [0.6, 0.4], hold: [0.3, 0.4], ghost: null,
    frames: [
      P({ hip: [94, 132], torso: 44, ...FEET, arms: A(186, 186) }),
      how === 'scoop'
        ? P({ hip: [X + 2, 82], torso: 4, legs: R(X + 4, G - 8), foot: 140, arms: A(48, 44) })
        : P({ hip: [X - 2, 80], torso: -14, legs: R(X, G - 8), foot: 140, arms: A(-30, -34) }),
    ],
  }
}

// ---------- Strongman ----------

/** Pushing a sled: body leaning in, arms on the posts, driving the legs. */
function sledPush(): Movement {
  const p = (n: boolean) => P({
    hip: [96, 104], torso: 58,
    legN: n ? R(66, 172) : R(132, 150), legF: n ? R(132, 150) : R(66, 172), footN: n ? 110 : 150, footF: n ? 150 : 110,
    arms: R(208, 52, 1),
  })
  return { work: ['thighs', 'shins'], props: [{ kind: 'post', x: 210, top: 50 }, { kind: 'box', x: 186, y: 150, w: 60 }], move: [0.5, 0.5], hold: [0.05, 0.05], travel: [60, 60], ghost: null, frames: [p(true), p(false)] }
}
/** Walking with something held: on the back, on the chest, overhead, or straps to a sled in
 *  front (walking backward) or a harness behind. */
function carry(arms: Limb | null, o: { props?: Prop[]; lean?: number; backward?: boolean } = {}): Movement {
  const frames = walk(false, o.lean ?? 2).map((p) => (arms ? { ...p, armN: arms, armF: arms } : p))
  return { work: ['torso', 'thighs'], props: o.props ?? [], ...WALK_ON, ghost: null, frames, ...(o.backward ? { frames: [...frames].reverse(), travel: [-21, -23, -21, -23] } : {}) }
}
/** Hugging a stone (keg, sandbag) up from the floor and loading it onto a box. */
function stoneLoad(): Movement {
  return {
    box: [-20, -30, 300, 216],
    work: ['thighs', 'torso'],
    props: [{ kind: 'box', x: 170, y: 100, w: 60 }, ...one('ball')],
    move: [1.0, 0.9, 0.8], hold: [0.3, 0.3, 0.6], ghost: null,
    frames: [
      P({ hip: [92, 128], torso: 56, ...FEET, arms: A(168, 168) }),
      P({ hip: [100, 120], torso: 20, ...FEET, arms: A(150, 40) }),
      P({ hip: [130, 84], torso: 8, legs: R(X + 2, G - 8), foot: 140, arms: A(142, 142) }),
    ],
  }
}
/** Tire flip: low, hands under the tire; drive up chest to it; push it over. */
function tireFlip(): Movement {
  return {
    box: [-20, -30, 300, 216],
    work: ['thighs', 'torso'],
    move: [0.9, 0.6, 0.7], hold: [0.3, 0.1, 0.4], ghost: null,
    frames: [
      P({ hip: [84, 130], torso: 66, ...FEET, arms: R(160, 168, 1) }),
      P({ hip: [104, 110], torso: 40, ...FEET, arms: R(158, 88, 1) }),
      P({ hip: [112, 98], torso: 30, legN: R(150, G), legF: R(96, 170), footF: 130, arms: R(198, 40, 1) }),
    ],
  }
}
/** Climbing a rope hand over hand (or leaning back with feet on the floor). */
function ropeClimb(leaning = false): Movement {
  const rope: Prop = { kind: 'band', from: leaning ? [250, -40] : [128, -70], hand: 'N' }
  const f = (n: boolean) => leaning
    ? P({ ...straight([170, G], -30), armN: R(n ? 150 : 138, n ? 30 : 46, 1), armF: R(n ? 138 : 150, n ? 46 : 30, 1) })
    : P({ hip: [124, 56], torso: 4, legN: R(150, 110), legF: R(150, 110), armN: R(128, n ? -50 : -24, 1), armF: R(128, n ? -24 : -50, 1) })
  return { box: TALL, work: ['torso', 'upperArms'], props: [rope], move: [0.7, 0.7], hold: [0.1, 0.1], ghost: null, frames: [f(true), f(false)] }
}
/** Muscle-up: hang, pull the chest to the bar, turn the wrists over and press up above it. */
function muscleUp(kip = false): Movement {
  const bar: Pt = [124, -40]
  return {
    box: [-60, -140, 380, 330],
    work: ['torso', 'upperArms'],
    props: [{ kind: 'bar', at: bar }],
    move: [0.8, 0.5, 0.8], hold: [0.3, 0.1, 0.6], ghost: null,
    frames: [
      P({ hip: [kip ? 130 : 120, 84], torso: kip ? -10 : 2, legs: A(kip ? 200 : 186, kip ? 220 : 225), arms: R(...bar, 1) }),
      P({ hip: [94, 40], torso: 14, legs: A(186, 225), arms: R(...bar, 1) }),
      P({ hip: [94, -48], torso: 14, legs: A(186, 225), arms: R(...bar, 1) }),
    ],
  }
}
/** Battling ropes: half squat, the arms whipping up and down in turn. */
function battleRopes(): Movement {
  const body = { hip: [100, 118] as Pt, torso: 28, ...FEET }
  const ropes: Prop[] = [{ kind: 'band', from: [250, 176], hand: 'N' }, { kind: 'band', from: [250, 176], hand: 'F' }]
  return { work: ['upperArms', 'torso'], props: ropes, move: [0.25, 0.25], hold: [0, 0], ghost: null, frames: [P({ ...body, armN: A(80, 40), armF: A(140, 120) }), P({ ...body, armN: A(140, 120), armF: A(80, 40) })] }
}
/** A still position: one key frame, drawn without playback. */
const still = (pose: Pose, o: Partial<Movement> = {}): Movement => ({ work: [], ...o, frames: [pose] })

// ---------- A second angle (drawn beside the first, in step with it) ----------

/** An arm at angle `a` showing fraction `s` of its length (the rest points at the viewer). */
const shown = (a: number, s: number): Limb => ({ a: [a, a], s: [Math.max(0.25, s), Math.max(0.25, s)] })
const sinD = (d: number) => Math.sin(rad(d))
const FRONT_STAND = { hip: [130, 88] as Pt, legN: A(186, 180), legF: A(174, 180) }
const FRONT_SEAT = { hip: [130, 124] as Pt, legN: { a: [186, 180], s: [0.25, 1] } as Limb, legF: { a: [174, 180], s: [0.25, 1] } as Limb }
/** Lateral raise sitting on a bench, from the front. */
const seatedLateral = (props: Prop[]) => like('lateral_raise', {
  props: [{ kind: 'box', x: 112, y: 132, w: 36 }, ...props], pose: (p) => ({ ...p, ...FRONT_SEAT }),
})
/** Seen from above, the legs of someone bent over or lying face down point away. */
const LEGS_AWAY = { legN: { a: [186, 180], s: [0.3, 0.3] } as Limb, legF: { a: [174, 180], s: [0.3, 0.3] } as Limb }
/** The same arc as `fly()` (wide to together, s from 0 to 1), drawn from the side: the arms
 *  move toward the viewer, so they show `len(e)` of their length, e going 0 to 90. */
const sideArc = (body: Omit<Parameters<typeof P>[0], 'arms' | 'armN' | 'armF'>, a: number, len: (e: number) => number, oneArm = false) =>
  sweep((s) => P({ ...body, armN: shown(a, len(s * 90)), armF: oneArm ? shown(a, len(0)) : shown(a, len(s * 90)) }), 4, 1.0, 1.4)
const keepFarArm = (m: Pick<Movement, 'frames'>) => ({ frames: m.frames.map((f) => ({ ...f, armF: m.frames[0].armF })) })
type Pair = [Movement, Movement]

/** Fly lying on a bench (tilted for incline/decline): from the side the arms come up from
 *  pointing at the viewer; from above they open out and meet over the chest. */
function lyingFly(tilt: number, props: Prop[], oneArm = false): Pair {
  const b = onBench(tilt)
  const side = sideArc({ hip: b.hip, torso: b.torso, legs: b.legs }, tilt, (e) => sinD(e), oneArm)
  // On an incline the shins hang down off the seat, away from the viewer.
  const above = fly({ upper: [-10, 0], fore: [16, 0] }, FLY_CHEST, tilt > 0 ? { hip: [130, 88], legN: { a: [186, 180], s: [1, 0.35] } as Limb, legF: { a: [174, 180], s: [1, 0.35] } as Limb } : FRONT_STAND)
  return [
    { box: tilt > 0 ? [0, 0, 260, 196] : MID, work: ['torso'], planted: tilt >= 0 ? ['ankleN'] : [], props: [...b.props, ...props], ...side, ghost: 0 },
    { view: 'front', turn: -90, box: [0, 10, 260, 180], work: ['torso'], props: [{ kind: 'box', x: 112, y: 4, w: 36, h: 100 }, ...props], ...above, ...(oneArm ? keepFarArm(above) : {}) },
  ]
}
/** A fly whose palms turn towards the head as the hands meet. */
const twisted = ([side, above]: Pair): Pair => [{ ...side, palms: side.frames.map((_, i) => (i ? 'fly' : 'under')) }, above]
/** Bent over (or lying face down): the arms rise from hanging to out at the sides. From
 *  above, head the same way as in the side view. */
function bentFly(body: { hip: Pt; torso: number; legs: Limb }, props: Prop[], o: { oneArm?: boolean; bench?: Prop[] } = {}): Pair {
  const side = sideArc(body, 180, (e) => sinD(e), o.oneArm)
  const above = fly({ upper: [0, 0], fore: [0, 0] }, { upper: [-74, 0], fore: [-80, 0] }, { hip: [130, 100], ...LEGS_AWAY })
  return [
    { work: ['upperArms', 'torso'], props: [...(o.bench ?? []), ...props], ...side, ghost: 0 },
    { view: 'front', turn: 90, box: [0, 10, 260, 180], work: ['upperArms', 'torso'], props, ...above, ...(o.oneArm ? keepFarArm(above) : {}) },
  ]
}
/** Arms straight out in front, pulled apart to the sides (band, cables, machine). */
function pullApart(props: Prop[] = [], seated = false): Pair {
  const side = sideArc(seated ? { hip: SEAT, torso: 0, ...SEAT_FEET } : { ...STAND }, 90, (e) => sinD(90 - e))
  return [
    { work: ['upperArms', 'torso'], props: [...(seated ? [CHAIR] : []), ...props], ...side, ghost: 4 },
    { view: 'front', work: ['upperArms', 'torso'], props, ...fly({ upper: [80, 4], fore: [86, 6] }, { upper: [0, 0], fore: [0, 0] }, seated ? FRONT_SEAT : FRONT_STAND), ghost: 4 },
  ]
}
/** Lying, the arms sweep from the thighs out to the sides and overhead (around the worlds). */
function aroundTheWorld(): Pair {
  const body = { hip: [149, 133] as Pt, torso: 270, legs: R(184, G) }
  const side = sweep((s) => P({ ...body, arms: s < 0.5 ? shown(90, Math.cos(rad(s * 180))) : shown(-90, -Math.cos(rad(s * 180))) }), 4, 1.4, 1.4)
  const above = sweep((s) => P({ ...FRONT_STAND, torso: 0, armN: A(180 + s * 180, 180 + s * 180), armF: A(180 - s * 180, 180 - s * 180) }), 4, 1.4, 1.4)
  const props: Prop[] = both('dumbbell')
  return [
    { box: MID, work: ['torso', 'upperArms'], props: [{ kind: 'bench', x: 58, y: 140, w: 118 }, ...props], ...side, ghost: 0 },
    { view: 'front', turn: -90, box: [-24, 0, 304, 200], work: ['torso', 'upperArms'], props: [{ kind: 'box', x: 112, y: 4, w: 36, h: 100 }, ...props], ...above, ghost: 0 },
  ]
}
const BENT = { hip: [100, 104] as Pt, torso: 78, legs: R(112, G) }
const SEATED_BENT = { hip: SEAT, torso: 70, ...SEAT_FEET }
const FACE_DOWN = { hip: [110, 98] as Pt, torso: 90, legs: A(270, 270), foot: 180 }
const FACE_DOWN_BENCH: Prop[] = [{ kind: 'bench', x: 60, y: 105, w: 140 }]
const FACE_DOWN_INCLINE: Prop[] = [{ kind: 'pad', from: [100, 133], to: [146, 96] }, { kind: 'post', x: 118, top: 118 }]
/** Exercises that get a second angle, main figure first. */
const PAIRS: Record<string, Pair> = {
  kettlebell_halo: halo(),
  kettlebell_halo_with_overhead_extension: halo(true),
  dumbbell_flyes: lyingFly(0, both('dumbbell')),
  incline_dumbbell_flyes: lyingFly(30, both('dumbbell')),
  incline_dumbbell_flyes_with_a_twist: twisted(lyingFly(30, both('dumbbell'))),
  decline_dumbbell_flyes: lyingFly(-20, both('dumbbell')),
  one_arm_flat_bench_dumbbell_flye: lyingFly(0, one('dumbbell'), true),
  flat_bench_cable_flyes: lyingFly(0, both('handle')),
  incline_cable_flye: lyingFly(30, both('handle')),
  around_the_worlds: aroundTheWorld(),
  reverse_flyes: bentFly(BENT, both('dumbbell')),
  reverse_flyes_with_external_rotation: bentFly(BENT, both('dumbbell')),
  bent_over_dumbbell_rear_delt_raise_with_head_on_bench: bentFly(BENT, both('dumbbell')),
  seated_bent_over_rear_delt_raise: bentFly(SEATED_BENT, both('dumbbell'), { bench: [CHAIR] }),
  dumbbell_lying_rear_lateral_raise: bentFly({ hip: [95, 121], torso: 50, legs: R(70, G) }, both('dumbbell'), { bench: FACE_DOWN_INCLINE }),
  lying_rear_delt_raise: bentFly(FACE_DOWN, both('dumbbell'), { bench: FACE_DOWN_BENCH }),
  bent_over_low_pulley_side_lateral: bentFly(BENT, one('handle'), { oneArm: true }),
  band_pull_apart: pullApart(),
  back_flyes_with_bands: pullApart(),
  cable_rear_delt_fly: pullApart(both('handle')),
  sled_reverse_flye: pullApart(both('handle')),
  reverse_machine_flyes: pullApart(both('handle'), true),
}

const CABLE_LOW: Prop[] = [{ kind: 'post', x: 222, top: 150 }, { kind: 'cable', from: [219, 166], hand: 'N' }, ...one('handle')]

export const VARIANTS: Record<string, Movement> = {
  ...Object.fromEntries(Object.entries(PAIRS).map(([id, [main]]) => [id, main])),
  // Squats
  barbell_squat: backSquat(),
  barbell_full_squat: backSquat({ depth: 'full' }),
  squat_with_bands: backSquat(),
  squat_with_chains: backSquat(),
  squat_with_plate_movers: backSquat(),
  speed_squats: backSquat(),
  reverse_band_power_squat: backSquat(),
  smith_machine_squat: backSquat(),
  narrow_stance_squats: backSquat(),
  wide_stance_barbell_squat: backSquat(),
  olympic_squat: backSquat({ depth: 'full', lean: 30 }),
  box_squat: backSquat({ box: true }),
  box_squat_with_bands: backSquat({ box: true }),
  box_squat_with_chains: backSquat({ box: true }),
  reverse_band_box_squat: backSquat({ box: true }),
  speed_box_squat: backSquat({ box: true }),
  barbell_squat_to_a_bench: backSquat({ box: true }),
  front_barbell_squat: frontSquat(),
  front_squat_clean_grip: frontSquat(),
  front_barbell_squat_to_a_bench: frontSquat(one('barbell'), { box: true, depth: 'parallel' }),
  zercher_squats: squat({ arms: (t) => rel(t, 150, 20), props: one('barbell'), lean: 22, depth: 'full' }),
  front_squats_with_two_kettlebells: frontSquat(one('kettlebell'), { arms: (t) => rel(t, 165, 22) }),
  frankenstein_squat: squat({ arms: ARMS_FORWARD, props: [], lean: 22, depth: 'full' }),
  bodyweight_squat: handsSquat(ARMS_FORWARD),
  squats_with_bands: handsSquat(DUMBBELLS_DOWN),
  weighted_squat: handsSquat(DUMBBELLS_DOWN),
  dumbbell_squat: handsSquat(DUMBBELLS_DOWN, one('dumbbell')),
  dumbbell_squat_to_a_bench: handsSquat(DUMBBELLS_DOWN, one('dumbbell'), { box: true }),
  plie_dumbbell_squat: handsSquat(DUMBBELLS_DOWN, one('dumbbell'), { lean: 14 }),
  overhead_squat: overheadSquat(one('barbell')),
  one_arm_overhead_kettlebell_squats: overheadSquat(one('kettlebell')),
  hack_squat: hackSquat(),
  narrow_stance_hack_squats: hackSquat(),
  lying_machine_squat: hackSquat(),
  smith_machine_leg_press: like('leg_press', { props: MOVEMENTS.leg_press.props!.map((p) => (p.kind === 'footplate' ? { kind: 'footplate' } : p)) }),
  narrow_stance_leg_press: like('leg_press'),
  calf_press_on_the_leg_press_machine: legPressCalf(),
  calf_press: legPressCalf(),
  kettlebell_pistol_squat: pistol(one('kettlebell')),
  smith_machine_pistol_squat: pistol(),
  single_leg_high_box_squat: pistol(),
  split_squat_with_dumbbells: splitSquat(HANG, one('dumbbell')),
  smith_single_leg_split_squat: splitSquat(BACK_BAR(2), one('barbell')),
  barbell_side_split_squat: splitSquat(BACK_BAR(2), one('barbell')),
  one_leg_barbell_squat: { ...holding('bulgarian_split_squat', 'barbell'), frames: MOVEMENTS.bulgarian_split_squat.frames.map((p) => ({ ...p, armN: BACK_BAR(p.torso), armF: BACK_BAR(p.torso) })) },
  freehand_jump_squat: jumpSquat([A(190, 186), A(60, 70)]),
  weighted_jump_squat: jumpSquat([BACK_BAR(0), BACK_BAR(34)], one('barbell')),
  barbell_step_ups: { ...holding('step_up', 'barbell'), frames: MOVEMENTS.step_up.frames.map((p) => ({ ...p, armN: BACK_BAR(p.torso), armF: BACK_BAR(p.torso) })) },
  dumbbell_step_ups: like('step_up'),
  // Lunges
  barbell_lunge: forwardLunge(BACK_BAR(2), 'barbell'),
  dumbbell_lunges: forwardLunge(HANG, 'dumbbell'),
  barbell_walking_lunge: { ...like('walking_lunge'), props: one('barbell'), ...lungeWalk(BACK_BAR(2)) },
  bodyweight_walking_lunge: { ...like('walking_lunge'), props: [], ...lungeWalk(ON_HIPS(2)) },
  dumbbell_rear_lunge: like('reverse_lunge'),
  // Hinges
  barbell_deadlift: deadlift({}),
  axle_deadlift: deadlift({}),
  deadlift_with_bands: deadlift({}),
  deadlift_with_chains: deadlift({}),
  reverse_band_deadlift: deadlift({}),
  deficit_deadlift: deadlift({ start: [90, 126], lean: 63 }),
  clean_deadlift: deadlift({ start: [94, 126], lean: 52 }),
  snatch_deadlift: deadlift({ start: [92, 128], lean: 58 }),
  trap_bar_deadlift: deadlift({ props: one('handle'), start: [96, 128], lean: 42, arms: 182 }),
  rack_pulls: rackPull(),
  rack_pull_with_bands: rackPull(),
  sumo_deadlift: sumo(),
  sumo_deadlift_with_bands: sumo(),
  sumo_deadlift_with_chains: sumo(),
  reverse_band_sumo_deadlift: sumo(),
  leverage_deadlift: sumo(one('handle')),
  stiff_legged_barbell_deadlift: rdl(),
  stiff_legged_dumbbell_deadlift: rdl(one('dumbbell')),
  romanian_deadlift_from_deficit: rdl(),
  smith_machine_stiff_legged_deadlift: rdl(),
  wide_stance_stiff_legs: rdl(),
  good_morning: goodMorning(),
  stiff_leg_barbell_good_morning: goodMorning(),
  good_morning_off_pins: goodMorning(),
  band_good_morning: goodMorning(BACK_BAR, []),
  seated_good_mornings: seatedGoodMorning(),
  kettlebell_one_legged_deadlift: oneLegDeadlift(one('kettlebell')),
  one_arm_kettlebell_swings: like('kettlebell_swing'),
  vertical_swing: holding('kettlebell_swing', 'dumbbell'),
  hyperextensions_back_extensions: like('back_extension'),
  weighted_ball_hyperextension: like('back_extension'),
  reverse_hyperextension: reverseHyper(),
  barbell_glute_bridge: bridge({ props: one('barbell'), bar: true }),
  smith_machine_hip_raise: bridge({ props: one('barbell'), bar: true }),
  butt_lift_bridge: bridge(),
  hip_lift_with_band: bridge(),
  single_leg_glute_bridge: bridge({ oneLeg: true }),
  pull_through: pullThrough(),
  glute_ham_raise: gluteHam(),
  natural_glute_ham_raise: gluteHam(),
  floor_glute_ham_raise: gluteHam(),
  lying_leg_curls: lyingLegCurl(),
  seated_leg_curl: seatedLegCurl(),
  standing_leg_curl: standingLegCurl(),
  leg_extensions: legExtension(),
  single_leg_leg_extension: legExtension(true),
  // Calves
  standing_calf_raises: calfRaise(HANG, []),
  standing_dumbbell_calf_raise: calfRaise(HANG, one('dumbbell')),
  calf_raise_on_a_dumbbell: calfRaise(HANG, one('dumbbell')),
  calf_raises_with_bands: calfRaise(HANG, []),
  standing_barbell_calf_raise: calfRaise(BACK_BAR(0), one('barbell')),
  smith_machine_calf_raise: calfRaise(BACK_BAR(0), one('barbell')),
  rocking_standing_calf_raise: calfRaise(BACK_BAR(0), one('barbell')),
  seated_calf_raise: seatedCalf(),
  barbell_seated_calf_raise: seatedCalf(),
  dumbbell_seated_one_leg_calf_raise: seatedCalf(),
  // Chest
  barbell_bench_press_medium_grip: like('barbell_bench_press'),
  bench_press_powerlifting: like('barbell_bench_press'),
  bench_press_with_bands: like('barbell_bench_press'),
  bench_press_with_chains: like('barbell_bench_press'),
  reverse_band_bench_press: like('barbell_bench_press'),
  wide_grip_barbell_bench_press: like('barbell_bench_press'),
  close_grip_barbell_bench_press: like('barbell_bench_press'),
  smith_machine_bench_press: like('barbell_bench_press'),
  smith_machine_close_grip_bench_press: like('barbell_bench_press'),
  close_grip_ez_bar_press: like('barbell_bench_press'),
  reverse_triceps_bench_press: like('barbell_bench_press'),
  pin_presses: like('barbell_bench_press'),
  board_press: like('barbell_bench_press'),
  dumbbell_bench_press_with_neutral_grip: like('dumbbell_bench_press'),
  one_arm_dumbbell_bench_press: like('dumbbell_bench_press'),
  close_grip_dumbbell_press: like('dumbbell_bench_press'),
  barbell_incline_bench_press_medium_grip: benchPress(35, 'barbell'),
  smith_machine_incline_bench_press: benchPress(35, 'barbell'),
  incline_dumbbell_press: benchPress(35, 'dumbbell'),
  hammer_grip_incline_db_bench_press: benchPress(35, 'dumbbell'),
  incline_dumbbell_bench_with_palms_facing_in: benchPress(35, 'dumbbell'),
  decline_barbell_bench_press: benchPress(-18, 'barbell'),
  wide_grip_decline_barbell_bench_press: benchPress(-18, 'barbell'),
  decline_smith_press: benchPress(-18, 'barbell'),
  decline_dumbbell_bench_press: benchPress(-18, 'dumbbell'),
  machine_bench_press: like('machine_chest_press'),
  leverage_chest_press: like('machine_chest_press'),
  leverage_incline_chest_press: like('machine_chest_press'),
  leverage_decline_chest_press: like('machine_chest_press'),
  cable_chest_press: standingChestPress('cable'),
  standing_cable_chest_press: standingChestPress('cable'),
  svend_press: standingChestPress('plate'),
  pallof_press: pallofPress(),
  pallof_press_with_rotation: pallofPress(50),
  russian_twist: twist(LEANING, 50),
  plate_twist: twist(LEANING, 50, { props: one('handle') }),
  cable_russian_twists: { work: ['waist'], props: [CHAIR, ...sideCable(SEAT[0], 78)], move: [1.1, 1.3], hold: [0.3, 0.5], ghost: null, frames: [0, 1].map(() => P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: R(160, 78, 1) })), turns: { chest: [0, 55] } },
  seated_barbell_twist: twist(P({ hip: SEAT, torso: 0, ...SEAT_FEET, arms: BACK_BAR(0) }), 40, { props: [CHAIR, ...one('barbell')], move: [1.1, 1.1, 1.1, 1.1] }),
  medicine_ball_full_twist: twist(P({ ...STAND, arms: R(158, 62, 1) }), 75, { props: one('ball') }),
  landmine_180_s: twist(P({ ...STAND, arms: R(152, 84, 1) }), 55, { props: one('barbell') }, P({ ...STAND, arms: R(168, 24, 1) })),
  spell_caster: twist(P({ ...STAND, arms: R(142, 92, 1) }), 60, { props: one('dumbbell') }, P({ ...STAND, arms: R(174, 62, 1) })),
  car_drivers: { work: ['upperArms'], props: one('handle'), move: [0.9, 0.9, 0.9, 0.9], hold: [0, 0.3, 0, 0.3], smooth: true, ghost: null, frames: [0, 1, 2, 3].map(() => P({ ...STAND, arms: R(180, 40, 1) })), turns: { wheel: [0, 70, 0, -70] } },
  side_lying_clam: clam(),
  dumbbell_floor_press: floorPress('dumbbell'),
  floor_press: floorPress('barbell'),
  floor_press_with_chains: floorPress('barbell'),
  one_arm_floor_press: floorPress('barbell'),
  alternating_floor_press: floorPress('kettlebell'),
  one_arm_kettlebell_floor_press: floorPress('kettlebell'),
  bent_arm_dumbbell_pullover: pullover('dumbbell', true),
  straight_arm_dumbbell_pullover: pullover('dumbbell', false),
  bent_arm_barbell_pullover: pullover('barbell', true),
  cable_crossover: crossover('high'),
  single_arm_cable_crossover: singleArmCrossover(),
  cable_iron_cross: ironCross(),
  low_cable_crossover: crossover('low'),
  butterfly: butterfly(),
  pushups: like('push_up'),
  push_up_wide: like('push_up'),
  pushups_close_and_wide_hand_positions: like('push_up'),
  push_ups_close_triceps_position: like('push_up'),
  close_grip_push_up_off_of_a_dumbbell: like('push_up'),
  decline_push_up: pushUpOn('feet'),
  push_ups_with_feet_elevated: pushUpOn('feet'),
  incline_push_up: pushUpOn('hands'),
  incline_push_up_close_grip: pushUpOn('hands'),
  incline_push_up_medium: pushUpOn('hands'),
  incline_push_up_reverse_grip: pushUpOn('hands'),
  incline_push_up_wide: pushUpOn('hands'),
  parallel_bar_dip: dip(10),
  dips_triceps_version: dip(4),
  dips_chest_version: dip(32),
  ring_dips: dip(10),
  bench_dips: benchDip(),
  weighted_bench_dip: benchDip(),
  // Back
  bent_over_barbell_row: like('barbell_row'),
  reverse_grip_bent_over_rows: like('barbell_row'),
  smith_machine_bent_over_row: like('barbell_row'),
  bent_over_two_arm_long_bar_row: like('barbell_row'),
  t_bar_row_with_handle: like('barbell_row'),
  bent_over_two_dumbbell_row: row('dumbbell'),
  bent_over_two_dumbbell_row_with_palms_in: row('dumbbell'),
  two_arm_kettlebell_row: row('kettlebell'),
  one_arm_dumbbell_row: benchRow('dumbbell'),
  one_arm_kettlebell_row: benchRow('kettlebell'),
  alternating_kettlebell_row: row('kettlebell'),
  dumbbell_incline_row: like('chest_supported_db_row'),
  lying_t_bar_row: holding('chest_supported_db_row', 'handle'),
  lying_cambered_barbell_row: holding('chest_supported_db_row', 'barbell'),
  incline_bench_pull: holding('chest_supported_db_row', 'barbell'),
  seated_cable_rows: like('seated_cable_row'),
  dual_pulley_row: like('seated_cable_row', { props: [
    { kind: 'box', x: 62, y: 151, w: 50 }, { kind: 'pad', from: [178, 126], to: [178, 162] }, { kind: 'post', x: 232, top: 96 },
    { kind: 'cable', from: [230, 106], hand: 'N' }, { kind: 'cable', from: [230, 106], hand: 'F' }, ...both('handle'),
  ] }),
  seated_one_arm_cable_pulley_rows: like('seated_cable_row'),
  elevated_cable_rows: like('seated_cable_row'),
  leverage_iso_row: like('seated_machine_row'),
  leverage_high_row: like('seated_machine_row'),
  inverted_row_with_straps: like('inverted_row'),
  suspended_row: like('inverted_row'),
  bodyweight_mid_row: like('inverted_row'),
  upright_barbell_row: uprightRow([]),
  standing_dumbbell_upright_row: uprightRow(both('dumbbell')),
  smith_machine_upright_row: uprightRow([]),
  upright_cable_row: uprightRow([]),
  upright_row_with_bands: uprightRow([]),
  kettlebell_sumo_high_pull: uprightRow(one('kettlebell')),
  pullups: like('pull_up'),
  weighted_pull_ups: like('pull_up'),
  wide_grip_rear_pull_up: like('pull_up'),
  chin_up: like('pull_up'),
  mixed_grip_chin: like('pull_up'),
  v_bar_pullup: like('pull_up'),
  band_assisted_pull_up: like('pull_up'),
  gironda_sternum_chins: like('pull_up'),
  wide_grip_lat_pulldown: like('lat_pulldown'),
  close_grip_front_lat_pulldown: like('lat_pulldown'),
  full_range_of_motion_lat_pulldown: like('lat_pulldown'),
  underhand_cable_pulldowns: like('lat_pulldown'),
  v_bar_pulldown: like('lat_pulldown'),
  one_arm_lat_pulldown: like('lat_pulldown'),
  straight_arm_pulldown: straightArmPulldown(),
  rope_straight_arm_pulldown: straightArmPulldown(),
  // Shoulders
  barbell_shoulder_press: like('overhead_press'),
  standing_military_press: like('overhead_press'),
  seated_barbell_military_press: seatedPress(one('barbell')),
  smith_machine_overhead_shoulder_press: seatedPress(one('barbell')),
  standing_dumbbell_press: standingPress(),
  standing_alternating_dumbbell_press: standingPress(),
  standing_palms_in_dumbbell_press: standingPress(),
  standing_palm_in_one_arm_dumbbell_press: standingPress(),
  dumbbell_one_arm_shoulder_press: standingPress(),
  see_saw_press_alternating_side_press: standingPress(),
  arnold_dumbbell_press: { ...seatedPress(one('dumbbell')), palms: ['under', 'over'] },
  alternating_kettlebell_press: standingPress('kettlebell'),
  two_arm_kettlebell_military_press: standingPress('kettlebell'),
  kettlebell_seesaw_press: standingPress('kettlebell'),
  kettlebell_arnold_press: { ...standingPress('kettlebell'), palms: ['under', 'over'] },
  seated_dumbbell_press: seatedPress(one('dumbbell')),
  kettlebell_seated_press: floorSeatedPress(),
  machine_shoulder_military_press: seatedPress(one('handle')),
  leverage_shoulder_press: seatedPress(one('handle')),
  seated_cable_shoulder_press: seatedPress(one('handle')),
  push_press: pushPress('barbell'),
  double_kettlebell_push_press: pushPress('kettlebell'),
  one_arm_kettlebell_push_press: pushPress('kettlebell'),
  kettlebell_thruster: thruster(one('kettlebell')),
  front_dumbbell_raise: frontRaise(one('dumbbell')),
  front_two_dumbbell_raise: frontRaise(one('dumbbell')),
  single_dumbbell_raise: frontRaise(one('dumbbell')),
  front_plate_raise: frontRaise(one('handle')),
  front_cable_raise: frontRaise([{ kind: 'post', x: 30, top: 150 }, { kind: 'cable', from: [34, 166], hand: 'N' }, ...one('handle')]),
  standing_front_barbell_raise_over_head: frontRaise(one('barbell'), true),
  standing_dumbbell_straight_arm_front_delt_raise_above_head: frontRaise(one('dumbbell'), true),
  side_lateral_raise: like('lateral_raise'),
  one_arm_side_laterals: like('lateral_raise'),
  lateral_raise_with_bands: holding('lateral_raise', null),
  standing_low_pulley_deltoid_raise: holding('lateral_raise', null),
  // Arms
  barbell_curl: curl(one('barbell')),
  ez_bar_curl: curl(one('barbell')),
  close_grip_ez_bar_curl: curl(one('barbell')),
  close_grip_standing_barbell_curl: curl(one('barbell')),
  wide_grip_standing_barbell_curl: curl(one('barbell')),
  reverse_barbell_curl: curl(one('barbell')),
  close_grip_ez_bar_curl_with_band: curl(one('barbell')),
  dumbbell_bicep_curl: curl(one('dumbbell')),
  dumbbell_alternate_bicep_curl: curl(one('dumbbell')),
  alternate_hammer_curl: curl(one('dumbbell')),
  hammer_curls: curl(one('dumbbell')),
  cross_body_hammer_curl: curl(one('dumbbell')),
  standing_dumbbell_reverse_curl: curl(one('dumbbell')),
  cable_wrist_curl: wristCurl(SEATED_LOW_CABLE),
  seated_two_arm_palms_up_low_pulley_wrist_curl: wristCurl(SEATED_LOW_CABLE),
  seated_palm_up_barbell_wrist_curl: wristCurl(one('barbell')),
  seated_palms_down_barbell_wrist_curl: wristCurl(one('barbell'), 'thighs', true),
  seated_dumbbell_palms_up_wrist_curl: wristCurl(one('dumbbell')),
  seated_dumbbell_palms_down_wrist_curl: wristCurl(one('dumbbell'), 'thighs', true),
  seated_one_arm_dumbbell_palms_up_wrist_curl: wristCurl(one('dumbbell')),
  seated_one_arm_dumbbell_palms_down_wrist_curl: wristCurl(one('dumbbell'), 'thighs', true),
  palms_up_barbell_wrist_curl_over_a_bench: wristCurl(one('barbell'), 'bench'),
  palms_down_wrist_curl_over_a_bench: wristCurl(one('barbell'), 'bench', true),
  palms_up_dumbbell_wrist_curl_over_a_bench: wristCurl(one('dumbbell'), 'bench'),
  palms_down_dumbbell_wrist_curl_over_a_bench: wristCurl(one('dumbbell'), 'bench', true),
  standing_palms_up_barbell_behind_the_back_wrist_curl: wristCurl(one('barbell'), 'behind'),
  wrist_rotations_with_straight_bar: wristRoll(one('barbell'), A(172, 90), 1),
  wrist_roller: wristRoll([{ kind: 'roller', hand: 'N' }], A(94, 90), 4),
  dumbbell_lying_pronation: forearmTurn(['under', 'over']),
  dumbbell_lying_supination: forearmTurn(['over', 'under']),
  zottman_curl: zottman(curl(one('dumbbell'))),
  standing_inner_biceps_curl: curl(one('dumbbell')),
  reverse_plate_curls: curl(one('handle')),
  standing_biceps_cable_curl: curl(CABLE_LOW),
  standing_one_arm_cable_curl: curl(CABLE_LOW),
  cable_hammer_curls_rope_attachment: curl(CABLE_LOW),
  reverse_cable_curl: curl(CABLE_LOW),
  seated_dumbbell_curl: seatedCurl(one('dumbbell')),
  seated_dumbbell_inner_biceps_curl: seatedCurl(one('dumbbell')),
  incline_dumbbell_curl: inclineCurl(one('dumbbell')),
  alternate_incline_dumbbell_curl: inclineCurl(one('dumbbell')),
  incline_hammer_curls: inclineCurl(one('dumbbell')),
  incline_inner_biceps_curl: inclineCurl(one('dumbbell')),
  barbell_curls_lying_against_an_incline: spiderCurl(one('barbell')),
  preacher_curl: preacherCurl(one('barbell')),
  reverse_barbell_preacher_curls: preacherCurl(one('barbell')),
  one_arm_dumbbell_preacher_curl: preacherCurl(one('dumbbell')),
  two_arm_dumbbell_preacher_curl: preacherCurl(one('dumbbell')),
  preacher_hammer_dumbbell_curl: preacherCurl(one('dumbbell')),
  zottman_preacher_curl: zottman(preacherCurl(one('dumbbell'))),
  machine_preacher_curls: preacherCurl(one('handle')),
  machine_bicep_curl: preacherCurl(one('handle')),
  cable_preacher_curl: preacherCurl(one('handle')),
  spider_curl: spiderCurl(one('barbell')),
  dumbbell_prone_incline_curl: spiderCurl(one('dumbbell')),
  concentration_curls: concentrationCurl(one('dumbbell')),
  seated_close_grip_concentration_barbell_curl: concentrationCurl(one('barbell')),
  triceps_pushdown_rope_attachment: like('triceps_pushdown'),
  triceps_pushdown_v_bar_attachment: like('triceps_pushdown'),
  reverse_grip_triceps_pushdown: like('triceps_pushdown'),
  cable_one_arm_tricep_extension: like('triceps_pushdown'),
  standing_dumbbell_triceps_extension: overheadExtension(one('dumbbell')),
  standing_one_arm_dumbbell_triceps_extension: overheadExtension(one('dumbbell')),
  kettlebell_overhead_triceps_extension: overheadExtension(one('kettlebell')),
  standing_overhead_barbell_triceps_extension: overheadExtension(one('barbell')),
  standing_towel_triceps_extension: overheadExtension([]),
  speed_band_overhead_triceps: overheadExtension([]),
  seated_triceps_press: overheadExtension(one('dumbbell'), true),
  dumbbell_one_arm_triceps_extension: overheadExtension(one('dumbbell'), true),
  ez_bar_skullcrusher: skullCrusher(0, 'barbell'),
  lying_triceps_press: skullCrusher(0, 'barbell'),
  lying_close_grip_barbell_triceps_extension_behind_the_head: skullCrusher(0, 'barbell'),
  lying_close_grip_barbell_triceps_press_to_chin: skullCrusher(0, 'barbell'),
  lying_dumbbell_tricep_extension: skullCrusher(0, 'dumbbell'),
  band_skull_crusher: skullCrusher(0, 'handle'),
  cable_lying_triceps_extension: skullCrusher(0, 'cable'),
  decline_ez_bar_triceps_extension: skullCrusher(-18, 'barbell'),
  decline_close_grip_bench_to_skull_crusher: skullCrusher(-18, 'barbell'),
  decline_dumbbell_triceps_extension: skullCrusher(-18, 'dumbbell'),
  incline_barbell_triceps_extension: skullCrusher(35, 'barbell'),
  tricep_dumbbell_kickback: kickback(one('dumbbell')),
  standing_bent_over_one_arm_dumbbell_triceps_extension: kickback(one('dumbbell')),
  standing_bent_over_two_arm_dumbbell_triceps_extension: kickback(one('dumbbell')),
  seated_bent_over_one_arm_dumbbell_triceps_extension: kickback(one('dumbbell'), true),
  seated_bent_over_two_arm_dumbbell_triceps_extension: kickback(one('dumbbell'), true),
  // Core
  crunches: crunch(),
  weighted_crunches: crunch(),
  crunch_hands_overhead: crunch(true),
  sit_up: sitUp(),
  '3_4_sit_up': sitUp(),
  frog_sit_ups: sitUp(),
  janda_sit_up: sitUp(),
  weighted_sit_ups_with_bands: sitUp(),
  rope_crunch: like('cable_crunch'),
  cable_seated_crunch: like('cable_crunch'),
  standing_rope_crunch: standingCableCrunch(),
  ab_roller: rollout(),
  barbell_ab_rollout_on_knees: rollout(),
  flat_bench_lying_leg_raise: like('lying_leg_raise'),
  hanging_pike: like('hanging_leg_raise'),
  bent_knee_hip_raise: like('reverse_crunch'),
  air_bike: like('bicycle_crunch'),
  elbow_to_knee: like('bicycle_crunch'),
  side_bridge: like('side_plank'),
  leg_pull_in: like('lying_leg_raise', { box: LOW, pose: (p, i) => (i ? { ...p, legN: A(-35, 80), legF: A(-35, 80), footN: 80, footF: 80 } : p) }),
  flat_bench_leg_pull_in: kneeTuck(),
  seated_flat_bench_leg_pull_in: kneeTuck(),
  seated_leg_tucks: kneeTuck('floor'),
  dumbbell_side_bend: sideBend('dumbbell'),
  weighted_ball_side_bend: ballSideBend(),
  one_arm_medicine_ball_slam: slam(),
  overhead_slam: slam(),
  glute_kickback: quadrupedKickback(),
  one_legged_cable_kickback: standingKickback([]),
  hip_extension_with_bands: standingKickback([]),
  // More of the same families
  cable_rope_overhead_triceps_extension: overheadExtension([]),
  triceps_overhead_extension_with_rope: overheadExtension([]),
  standing_low_pulley_one_arm_triceps_extension: overheadExtension([]),
  low_cable_triceps_extension: overheadExtension([]),
  one_arm_pronated_dumbbell_triceps_extension: skullCrusher(0, 'dumbbell'),
  one_arm_supinated_dumbbell_triceps_extension: skullCrusher(0, 'dumbbell'),
  dumbbell_tricep_extension_pronated_grip: skullCrusher(0, 'dumbbell'),
  cable_incline_triceps_extension: skullCrusher(35, 'cable'),
  lying_high_bench_barbell_curl: spiderCurl(one('barbell')),
  flexor_incline_dumbbell_curls: inclineCurl(one('dumbbell')),
  incline_cable_chest_press: benchPress(35, 'handle'),
  smith_machine_decline_press: benchPress(-18, 'barbell'),
  neck_press: like('barbell_bench_press'),
  barbell_guillotine_bench_press: like('barbell_bench_press'),
  low_pulley_row_to_neck: like('seated_cable_row'),
  straight_bar_bench_mid_rows: holding('chest_supported_db_row', 'barbell'),
  one_arm_long_bar_row: row('handle'),
  bent_over_one_arm_long_bar_row: row('handle'),
  dumbbell_one_arm_upright_row: oneArmUprightRow(one('dumbbell')),
  smith_machine_one_arm_upright_row: oneArmUprightRow([]),
  alternating_cable_shoulder_press: standingPress('handle'),
  cable_shoulder_press: standingPress('handle'),
  shoulder_press_with_bands: standingPress(null),
  seated_side_lateral_raise: seatedLateral(both('dumbbell')),
  cable_seated_lateral_raise: seatedLateral([]),
  chair_squat: handsSquat(ARMS_FORWARD, [], { box: true }),
  hanging_bar_good_morning: goodMorning(),
  band_good_morning_pull_through: pullThrough(),
  cable_deadlifts: deadlift({ props: one('handle') }),
  jackknife_sit_up: like('v_up'),
  tuck_crunch: crunch(),
  knee_tuck_jump: jumpSquat([A(190, 186), A(60, 70)], [], true),
  rocket_jump: jumpSquat([A(-6, -6), A(200, 210)], [], false, true),
  seated_band_hamstring_curl: seatedLegCurl(),
  single_arm_push_up: like('push_up'),
  suspended_push_up: like('push_up'),
  one_arm_chin_up: like('pull_up'),
  rocky_pull_ups_pulldowns: like('pull_up'),
  // Carries and cardio-like
  farmer_s_walk: like('farmers_carry'),
  // Arms opening toward the viewer
  cross_over_with_bands: { view: 'front', work: ['torso'], ...fly({ upper: [0, 4], fore: [8, 6] }, FLY_CHEST) },
  iron_cross: like('lateral_raise'),
  power_partials: like('lateral_raise'),
  side_laterals_to_front_raise: like('lateral_raise'),
  cable_internal_rotation: rotation('in', one('handle')),
  internal_rotation_with_band: rotation('in'),
  external_rotation_with_cable: rotation('out', one('handle')),
  external_rotation_with_band: rotation('out', [], true),
  external_rotation: sideLying((s) => ({ a: [90, 0], s: [1, 0.15 + 0.85 * s] }), [{ kind: 'dumbbell', hand: 'F' }]),
  dumbbell_lying_one_arm_rear_lateral_raise: sideLying((s) => A(70 - 70 * s, 70 - 70 * s), [{ kind: 'dumbbell', hand: 'F' }], true),
  lying_one_arm_lateral_raise: sideLying((s) => A(70 - 70 * s, 70 - 70 * s), [{ kind: 'dumbbell', hand: 'F' }]),
  one_arm_incline_lateral_raise: sideIncline(),
  // Shrugs
  barbell_shrug: shrug(),
  barbell_shrug_behind_the_back: shrug(),
  smith_machine_behind_the_back_shrug: shrug(),
  dumbbell_shrug: shrug(both('dumbbell')),
  cable_shrugs: shrug(),
  leverage_shrug: shrug(),
  calf_machine_shoulder_shrug: shrug([]),
  middle_back_shrug: { ...proneRaise(both('dumbbell')), work: ['torso'], frames: [0, 1].map((i) => P({ hip: [95, 121], torso: 50, shoulders: [0, i ? -5 : 3], legs: R(70, G), arms: A(176, 176) })) },
  // Twists, chops, side bends
  standing_cable_lift: chop(true),
  standing_cable_wood_chop: chop(),
  cable_judo_flip: chop(false, true),
  kneeling_cable_crunch_with_alternating_oblique_twists: like('cable_crunch'),
  barbell_side_bend: sideBend('barbell'),
  one_arm_high_pulley_cable_side_bends: sideBend('cable'),
  bosu_ball_cable_crunch_with_side_bends: seatedCrunch([{ kind: 'wheel', at: [92, 140], r: 18 }]),
  kettlebell_pirate_ships: arcOverhead(one('kettlebell')),
  kettlebell_windmill: windmill([{ kind: 'kettlebell', hand: 'F' }]),
  advanced_kettlebell_windmill: windmill([{ kind: 'kettlebell', hand: 'F' }]),
  double_kettlebell_windmill: windmill(both('kettlebell')),
  bent_press: windmill([{ kind: 'kettlebell', hand: 'F' }]),
  // Core
  ab_crunch_machine: seatedCrunch(),
  alternate_heel_touchers: heelTouch(),
  cross_body_crunch: crunchHandsHead(),
  oblique_crunches: crunchHandsHead(),
  decline_crunch: declineCrunch(),
  decline_oblique_crunch: declineCrunch(),
  decline_reverse_crunch: declineReverseCrunch(),
  cable_reverse_crunch: like('reverse_crunch'),
  crunch_legs_on_exercise_ball: { ...crunch(), planted: [], props: [{ kind: 'wheel', at: [196, 160], r: 20 }], frames: crunch().frames.map((p) => ({ ...p, legN: A(60, 96), legF: A(60, 96), footN: 30, footF: 30 })) },
  exercise_ball_crunch: { ...crunch(), box: MID, props: [{ kind: 'wheel', at: [134, 160], r: 20 }], frames: [270, 310].map((t) => P({ hip: [140, 142], torso: t, legs: R(196, G), arms: OUT(rel(t, 40, 170)) })) },
  cocoons: cocoon(),
  bottoms_up: legsUpLift(),
  butt_ups: forearmPlank('hips'),
  body_up: forearmPlank('hands'),
  exercise_ball_pull_in: pullIn([]),
  suspended_reverse_crunch: pullIn([]),
  oblique_crunches_on_the_floor: sideCrunch({ a: [90, 110], s: [0.3, 0.6] }),
  side_jackknife: sideCrunch(A(90, 90), A(68, 68)),
  otis_up: sitUpPress(),
  press_sit_up: sitUpPress(),
  barbell_ab_rollout: rollout(),
  barbell_rollout_from_bench: rollout(),
  suspended_fallout: rollout(),
  downward_facing_balance: still(P({ ...straight([40, 140], 78), foot: 160, arms: R(168, G, 1) }), { box: LOW, work: ['torso'], props: [{ kind: 'wheel', at: [40, 158], r: 20 }] }),
  gorilla_chin_crunch: like('pull_up', { work: ['waist', 'upperArms'], pose: (p, i) => ({ ...p, legN: i ? A(70, 170) : A(186, 225), legF: i ? A(70, 170) : A(186, 225) }) }),
  knee_hip_raise_on_parallel_bars: kneesUpOnBars(),
  isometric_wipers: like('plank'),
  spider_crawl: crawl(),
  push_up_to_side_plank: pushUpToSidePlank(),
  // Shoulders and presses
  alternating_deltoid_raise: altFrontRaise(both('dumbbell')),
  dumbbell_raise: frontRaise(both('dumbbell')),
  dumbbell_scaption: frontRaise(both('dumbbell')),
  front_incline_dumbbell_raise: { ...inclineCurl(one('dumbbell')), work: ['upperArms'], planted: [], frames: [182, 62].map((a) => P({ hip: SEAT, torso: -28, ...SEAT_FEET, arms: A(a, a) })) },
  anti_gravity_press: proneRaise(one('barbell'), 20),
  straight_raises_on_incline_bench: proneRaise(one('barbell')),
  front_raise_and_pullover: raiseToPullover('barbell'),
  bradford_rocky_presses: bradford(),
  standing_bradford_press: bradford(),
  standing_barbell_press_behind_neck: { ...jerk('press', { arms: BACK_PRESS }), work: ['upperArms'] },
  cuban_press: cubanPress(),
  barbell_incline_shoulder_raise: { ...benchPress(35, 'barbell'), work: ['torso'], frames: [0.9, 1].map((k) => P({ hip: onBench(35).hip, torso: 305, legs: R(184, G), arms: RB(onBench(35).hip, 305, 49, 70 * k) })) },
  dumbbell_incline_shoulder_raise: { ...benchPress(35, 'dumbbell'), work: ['torso'], frames: [0.9, 1].map((k) => P({ hip: onBench(35).hip, torso: 305, legs: R(184, G), arms: RB(onBench(35).hip, 305, 49, 70 * k) })) },
  smith_incline_shoulder_raise: { ...benchPress(35, 'barbell'), work: ['torso'], frames: [0.9, 1].map((k) => P({ hip: onBench(35).hip, torso: 305, legs: R(184, G), arms: RB(onBench(35).hip, 305, 49, 70 * k) })) },
  chain_press: benchPress(0, 'handle'),
  jm_press: benchPress(0, 'barbell'),
  tate_press: skullCrusher(0, 'dumbbell'),
  extended_range_one_arm_kettlebell_floor_press: floorPress('kettlebell'),
  leg_over_floor_press: floorPress('kettlebell'),
  wide_grip_decline_barbell_pullover: pullover('barbell', false, -18),
  cable_incline_pushdown: inclinePushdown(),
  handstand_push_ups: handstandPushUp(),
  pike_push_up: pikePushUp(),
  feet_elevated_pike_hold: pikeHold(),
  wall_walk: wallWalk(),
  handstand_kick_up: handstandKickUp(),
  wall_handstand_hold: handstand(true),
  handstand_hold: handstand(false),
  outdoor_run: jog(true),
  treadmill_run: { ...jog(false), props: MOVEMENTS.incline_treadmill_walk.props },
  run_walk: jog(true),
  bodyweight_flyes: like('push_up'),
  clock_push_up: like('push_up'),
  plyo_kettlebell_pushups: like('push_up'),
  push_ups_with_feet_on_an_exercise_ball: pushUpOn('feet'),
  // Arms
  machine_triceps_extension: padExtension(),
  dip_machine: dipMachine(),
  body_tricep_press: benchTricepPress(),
  chain_handle_extension: overheadExtension([]),
  kneeling_cable_triceps_extension: kneelingExtension(),
  drag_curl: dragCurl(),
  high_cable_curls: highCurl(),
  overhead_cable_curl: highCurl(),
  lying_cable_curl: lyingCurl('floor', one('handle')),
  lying_supine_dumbbell_curl: lyingCurl('floor', one('dumbbell')),
  lying_close_grip_bar_curl_on_high_pulley: lyingCurl('up', []),
  standing_concentration_curl: bentCurl(one('dumbbell')),
  standing_one_arm_dumbbell_curl_over_incline_bench: preacherCurl(one('dumbbell')),
  // Rows and pulls
  alternating_renegade_row: { box: MID, work: ['torso', 'upperArms'], planted: ['toeN', 'handF'], props: both('kettlebell'), move: [0.9, 1.1], hold: [0.3, 0.4], frames: [P({ ...straight([46, 166], 66), foot: 165, arms: R(177, 162, 1) }), P({ ...straight([46, 166], 66), foot: 165, armF: R(177, 162, 1), armN: R(150, 118, 1) })] },
  barbell_rear_delt_row: like('barbell_row'),
  cable_rope_rear_delt_rows: like('face_pull'),
  shotgun_row: { ...standingRow(), palms: ['over', 'under'] },
  sled_row: standingRow(),
  kneeling_high_pulley_row: kneelingPulldown(),
  kneeling_single_arm_high_pulley_row: kneelingPulldown(),
  wide_grip_pulldown_behind_the_neck: like('lat_pulldown'),
  side_to_side_chins: like('pull_up'),
  scapular_pull_up: like('pull_up', { pose: (p, i) => ({ ...p, hip: [118, i ? 78 : 84], arms: R(122, -40, 1) }) }),
  // Legs and hips
  barbell_hack_squat: squat({ arms: () => A(195, 195), props: one('barbell'), lean: 12, depth: 'full' }),
  jefferson_squats: handsSquat(DUMBBELLS_DOWN, one('barbell'), { lean: 22, depth: 'full' }),
  kneeling_squat: kneelingSquat(),
  weighted_sissy_squat: sissySquat(),
  landmine_linear_jammer: jammer(),
  single_arm_linear_jammer: jammer(),
  elevated_back_lunge: like('reverse_lunge'),
  lunge_pass_through: like('reverse_lunge'),
  suspended_split_squat: like('bodyweight_bulgarian_split_squat'),
  step_up_with_knee_raise: like('step_up'),
  ball_leg_curl: legCurlBridge('ball'),
  platform_hamstring_slides: legCurlBridge('slide'),
  physioball_hip_bridge: like('hip_thrust'),
  prone_manual_hamstring: lyingLegCurl(),
  hyperextensions_with_no_hyperextension_bench: like('back_extension'),
  hip_flexion_with_band: { work: ['thighs'], planted: ['ankleN'], move: [0.9, 1.1], hold: [0.3, 0.4], frames: [standAt(X, HANG), standAt(X, HANG, { leg: 'F', to: [150, 112] })] },
  leg_lift: like('standing_hip_abduction'),
  band_hip_adductions: { ...like('standing_hip_abduction'), frames: [...MOVEMENTS.standing_hip_abduction.frames].reverse() },
  cable_hip_adduction: { ...like('standing_hip_abduction'), frames: [...MOVEMENTS.standing_hip_abduction.frames].reverse() },
  thigh_abductor: hipMachine(true),
  thigh_adductor: hipMachine(false),
  monster_walk: sideSteps(),
  donkey_calf_raises: { ...like('standing_calf_raise'), frames: like('standing_calf_raise').frames.map((p) => ({ ...p, torso: 80, hip: [p.hip[0] - 22, p.hip[1] + 6], armN: R(160, 110, 1), armF: R(160, 110, 1) })), props: [{ kind: 'box', x: 112, y: 160, w: 60 }, { kind: 'bench', x: 150, y: 110, w: 60 }] },
  smith_machine_reverse_calf_raises: { ...like('standing_calf_raise'), planted: ['ankleN'], ghost: 1, frames: [90, 62].map((f) => P({ ...STAND, foot: f, arms: HANG })) },
  // Holds
  balance_board: still(P({ ...STAND, arms: A(150, 160) }), { work: ['thighs'], props: [{ kind: 'pad', from: [96, 177], to: [146, 177] }] }),
  crucifix: still(P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), armN: A(270, 270), armF: A(90, 90) }), { view: 'front', work: ['upperArms'], props: both('handle') }),
  isometric_chest_squeezes: still(P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), ...aimBoth([70, 30], [150, 0]) }), { view: 'front', work: ['torso'] }),
  isometric_neck_exercise_front_and_back: still(P({ ...STAND, arms: R(132, 6, 1) }), { work: ['torso'] }),
  isometric_neck_exercise_sides: still(P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), armN: R(116, 10, 1), armF: A(170, 176) }), { view: 'front', work: ['torso'] }),
  plate_pinch: still(P({ ...STAND, arms: HANG }), { work: ['forearms'], props: one('handle') }),
  standing_olympic_plate_hand_squeeze: still(P({ ...STAND, arms: HANG }), { work: ['forearms'], props: one('handle') }),
  lying_face_down_plate_neck_resistance: neckNod('down'),
  lying_face_up_plate_neck_resistance: neckNod('up'),
  seated_head_harness_neck_resistance: { work: ['torso'], props: [CHAIR], move: [1.0, 1.2], hold: [0.3, 0.4], frames: [80, 40].map((h) => P({ hip: SEAT, torso: 40, head: h, ...SEAT_FEET, arms: rel(40, 150, 110) })) },
  // Olympic lifts
  clean: olympic({ from: 'floor', to: 'rack' }),
  power_clean: olympic({ from: 'floor', to: 'rack', at: 'power' }),
  power_clean_from_blocks: olympic({ from: 'blocks', to: 'rack', at: 'power' }),
  clean_from_blocks: olympic({ from: 'blocks', to: 'rack' }),
  hang_clean: olympic({ from: 'hang', to: 'rack' }),
  hang_clean_below_the_knees: olympic({ from: 'knee', to: 'rack' }),
  smith_machine_hang_power_clean: olympic({ from: 'hang', to: 'rack', at: 'power' }),
  split_clean: olympic({ from: 'floor', to: 'rack', at: 'split' }),
  clean_pull: olympic({ from: 'floor', to: 'rack', pullOnly: true }),
  clean_shrug: olympic({ from: 'hang', to: 'rack', pullOnly: true }),
  snatch: olympic({ from: 'floor', to: 'overhead' }),
  power_snatch: olympic({ from: 'floor', to: 'overhead', at: 'power' }),
  power_snatch_from_blocks: olympic({ from: 'blocks', to: 'overhead', at: 'power' }),
  snatch_from_blocks: olympic({ from: 'blocks', to: 'overhead' }),
  hang_snatch: olympic({ from: 'hang', to: 'overhead' }),
  hang_snatch_below_knees: olympic({ from: 'knee', to: 'overhead' }),
  split_snatch: olympic({ from: 'floor', to: 'overhead', at: 'split' }),
  muscle_snatch: olympic({ from: 'hang', to: 'overhead', at: 'muscle' }),
  snatch_pull: olympic({ from: 'floor', to: 'overhead', pullOnly: true }),
  snatch_shrug: olympic({ from: 'hang', to: 'overhead', pullOnly: true }),
  snatch_balance: snatchBalance(),
  heaving_snatch_balance: snatchBalance(true),
  rack_delivery: { ...olympic({ from: 'hang', to: 'rack', at: 'power' }), frames: [STAND_WITH(RACK), caught('power', RACK)], move: [0.5, 0.8], hold: [0.3, 0.3] },
  power_jerk: jerk('power'),
  split_jerk: jerk('split'),
  squat_jerk: jerk('squat'),
  jerk_balance: { ...jerk('split'), work: ['thighs', 'upperArms'], frames: [split(BAR_PRESS.up, 96, 134, 84), split(BAR_PRESS.up, 116)], move: [0.8, 1.2], hold: [0.6, 0.6] },
  jerk_dip_squat: jerk('power', { dipOnly: true }),
  push_press_behind_the_neck: jerk('power', { arms: BACK_PRESS }),
  clean_and_jerk: cleanThen('split'),
  clean_and_press: cleanThen('press'),
  log_lift: cleanThen('press'),
  dumbbell_clean: olympic({ from: 'knee', to: 'rack', at: 'power', props: both('dumbbell'), rack: () => PRESS.low }),
  circus_bell: cleanThen('press', one('dumbbell')),
  // Kettlebell cleans, snatches, jerks
  one_arm_kettlebell_clean: bellUp('rack'),
  one_arm_open_palm_kettlebell_clean: bellUp('rack'),
  open_palm_kettlebell_clean: bellUp('rack'),
  kettlebell_hang_clean: bellUp('rack'),
  alternating_hang_clean: bellUp('rack'),
  double_kettlebell_alternating_hang_clean: bellUp('rack'),
  two_arm_kettlebell_clean: bellUp('rack', both('kettlebell')),
  bottoms_up_clean_from_the_hang_position: { ...bellUp('rack'), frames: bellUp('rack').frames.map((p, i) => (i ? { ...p, armN: A(160, 0), armF: A(160, 0) } : p)) },
  kettlebell_dead_clean: bellUp('rack', one('kettlebell'), { floor: true }),
  one_arm_kettlebell_snatch: bellUp('overhead'),
  double_kettlebell_snatch: bellUp('overhead', both('kettlebell')),
  one_arm_kettlebell_split_snatch: bellUp('overhead', one('kettlebell'), { split: true }),
  one_arm_kettlebell_jerk: bellOverhead('jerk'),
  two_arm_kettlebell_jerk: bellOverhead('jerk', both('kettlebell')),
  double_kettlebell_jerk: bellOverhead('jerk', both('kettlebell')),
  one_arm_kettlebell_split_jerk: bellOverhead('split'),
  one_arm_kettlebell_para_press: bellOverhead('press'),
  one_arm_kettlebell_military_press_to_the_side: bellOverhead('press'),
  one_arm_kettlebell_clean_and_jerk: bellCleanJerk(false),
  kettlebell_turkish_get_up_lunge_style: getUp(),
  kettlebell_turkish_get_up_squat_style: getUp(),
  // Jumps and hops
  standing_long_jump: broadJump(),
  side_standing_long_jump: broadJump(),
  quick_leap: boxJump(),
  single_leg_stride_jump: broadJump(true),
  stride_jump_crossover: broadJump(true),
  alternate_leg_diagonal_bound: broadJump(true),
  lateral_bound: broadJump(true),
  front_box_jump: boxJump(),
  box_jump_multiple_response: boxJump(),
  lateral_box_jump: boxJump(),
  dumbbell_seated_box_jump: boxJump(132, true),
  linear_depth_jump: depthJump(),
  depth_jump_leap: depthJump(true),
  hurdle_hops: hops(),
  front_cone_hops_or_hurdle_hops: hops(),
  single_leg_hop_progression: hops(true, false),
  lateral_cone_hops: sideHops(),
  single_leg_lateral_hop: sideHops(true),
  bench_jump: sideHops(false, 150),
  side_to_side_box_shuffle: sideHops(false, 150),
  split_jump: splitJump(),
  scissors_jump: splitJump(),
  star_jump: starJump(),
  kneeling_jump_squat: { work: ['thighs'], move: [0.4, 0.3, 0.5], hold: [0.3, 0, 0.4], ghost: null, frames: [P({ hip: fromKnee([120, 176], 180), torso: 10, legs: R(70, G, -1), foot: 270, arms: A(210, 220) }), { ...flight(124, 70), footN: 300, footF: 300 }, { ...landX(140), footN: 450, footF: 450 }], box: JUMP_BOX },
  // Sprints and drills
  wind_sprints: run({ lean: 14, on: true }),
  fast_skipping: run({ on: true }),
  moving_claw_series: run({ lean: 2 }),
  carioca_quick_step: run({ lean: 2 }),
  bench_sprint: { ...run({ lean: 4 }), props: [{ kind: 'box', x: 140, y: 150, w: 60 }] },
  box_skip: { ...run({ lean: 4 }), props: [{ kind: 'box', x: 140, y: 150, w: 60 }] },
  power_stairs: { ...like('step_up') },
  single_leg_push_off: { ...run({ lean: 2, arms: false }), props: [{ kind: 'box', x: 140, y: 150, w: 60 }] },
  linear_3_part_start_technique: run({ lean: 30, on: true }),
  lunge_sprint: run({ lean: 20 }),
  single_cone_sprint_drill: run({ lean: 14, on: true }),
  side_hop_sprint: sideHops(),
  single_leg_butt_kick: run({ heels: true, lean: 2 }),
  double_leg_butt_kick: run({ heels: true, both: true }),
  linear_acceleration_wall_drill: wallDrill(),
  kneeling_arm_drill: kneelingArms(),
  // Throws and pushes
  medicine_ball_chest_pass: chestPush(),
  return_push_from_stance: chestPush(),
  heavy_bag_thrust: chestPush(),
  chest_push_from_3_point_stance: chestPush({ stance: true }),
  chest_push_multiple_response: chestPush({ kneel: true }),
  chest_push_single_response: chestPush({ kneel: true }),
  chest_push_with_run_release: chestPush({ stance: true }),
  supine_chest_throw: chestPush({ lying: true }),
  standing_two_arm_overhead_throw: ballThrow('overhead'),
  catch_and_overhead_throw: ballThrow('overhead'),
  medicine_ball_scoop_throw: ballThrow('scoop'),
  backward_medicine_ball_throw: ballThrow('backward'),
  supine_two_arm_overhead_throw: ballThrow('lyingOverhead'),
  supine_one_arm_overhead_throw: ballThrow('oneArmLying'),
  plyo_push_up: { ...like('push_up'), move: [0.6, 0.3], hold: [0.1, 0.1] },
  drop_push: { ...like('push_up'), move: [0.5, 0.3], hold: [0.1, 0.1] },
  incline_push_up_depth_jump: pushUpOn('hands'),
  // Strongman
  sled_push: sledPush(),
  bear_crawl_sled_drags: crawl(),
  sled_drag_harness: carry(null, { lean: 14 }),
  backward_drag: carry(A(90, 90), { lean: -6, backward: true }),
  forward_drag_with_press: carry(A(90, 90), { lean: -6, backward: true }),
  sled_overhead_backward_walk: { ...carry(A(-4, -4), { backward: true }), box: TALL },
  sled_overhead_triceps_extension: overheadExtension(one('handle')),
  yoke_walk: carry(BACK_BAR(2)),
  conan_s_wheel: carry(A(165, 70)),
  rickshaw_carry: carry(HANG, { props: both('handle') }),
  atlas_stones: stoneLoad(),
  atlas_stone_trainer: stoneLoad(),
  keg_load: stoneLoad(),
  sandbag_load: stoneLoad(),
  car_deadlift: deadlift({ props: both('handle') }),
  rickshaw_deadlift: deadlift({ props: both('handle') }),
  one_arm_side_deadlift: deadlift({ props: one('barbell') }),
  tire_flip: tireFlip(),
  rope_climb: ropeClimb(),
  london_bridges: ropeClimb(true),
  muscle_up: muscleUp(),
  kipping_muscle_up: muscleUp(true),
  sledgehammer_swings: { ...slam(), props: one('handle') },
  battling_ropes: battleRopes(),
  kettlebell_figure_8: { ...like('kettlebell_swing'), frames: [P({ hip: [94, 106], torso: 58, ...FEET, arms: A(196, 198) }), P({ hip: [96, 104], torso: 54, ...FEET, arms: A(150, 150) })] },
  kettlebell_pass_between_the_legs: { ...like('kettlebell_swing'), frames: [P({ hip: [94, 106], torso: 58, ...FEET, arms: A(196, 198) }), P({ hip: [96, 104], torso: 54, ...FEET, arms: A(150, 150) })] },
}


/** A front view of a drawn movement, one pose per main frame from `at(each[i])`. */
function frontOf<T>(id: string, each: T[], at: (v: T) => Omit<Parameters<typeof P>[0], 'torso'>, props: Prop[] = []): Movement {
  const main = MOVEMENTS[id]
  return { view: 'front', box: main.box, work: main.work, props, move: main.move, hold: main.hold, frames: each.map((v) => P({ torso: 0, ...at(v) })) }
}
/** A second view, played beside the main figure with the same timing: for moves where the
 *  arms open toward the viewer, and where the front shows what the side hides (knee and
 *  elbow width). */
export const SECOND_ANGLE: Record<string, Movement> = {
  ...Object.fromEntries(Object.entries(PAIRS).map(([id, [, second]]) => [id, second])),
  dumbbell_shoulder_press: {
    view: 'front', box: MOVEMENTS.dumbbell_shoulder_press.box, work: ['upperArms'], props: [{ kind: 'box', x: 112, y: 132, w: 36 }, ...both('dumbbell')],
    move: MOVEMENTS.dumbbell_shoulder_press.move, hold: MOVEMENTS.dumbbell_shoulder_press.hold,
    frames: [
      P({ ...FRONT_SEAT, torso: 0, armN: A(225, 345), armF: A(135, 15) }),
      P({ ...FRONT_SEAT, torso: 0, armN: A(345, 355), armF: A(15, 5) }),
    ],
  },
  pull_up: frontOf('pull_up', [82, 36], (y) => ({ armN: R(100, -40, -1), armF: R(160, -40, 1), legN: { a: [184, 180], s: [1, 0.6] } as Limb, legF: { a: [176, 180], s: [1, 0.6] } as Limb, hip: [130, y] }), [{ kind: 'pad', from: [76, -40], to: [184, -40] }]),
  band_assisted_pull_up: frontOf('pull_up', [82, 36], (y) => ({ armN: R(100, -40, -1), armF: R(160, -40, 1), legN: { a: [184, 180], s: [1, 0.6] } as Limb, legF: { a: [176, 180], s: [1, 0.6] } as Limb, hip: [130, y] }), [{ kind: 'pad', from: [76, -40], to: [184, -40] }]),
  lat_pulldown: frontOf('lat_pulldown', [14, 76], (y) => ({ ...FRONT_SEAT, armN: R(98, y, -1), armF: R(162, y, 1) }), [{ kind: 'cable', from: [130, -18], hand: 'N' }, { kind: 'cable', from: [130, -18], hand: 'F' }]),
  barbell_back_squat: frontOf('barbell_back_squat', [88, 138], (y) => ({ hip: [130, y], legN: R(110, G, 1), legF: R(150, G, -1), armN: R(92, y - 58, 1), armF: R(168, y - 58, -1) }), both('barbell')),
  overhead_press: frontOf('overhead_press', [0, 1], (i) => (i ? { ...FRONT_STAND, armN: A(345, 355), armF: A(15, 5) } : { ...FRONT_STAND, armN: A(215, 355), armF: A(145, 5) }), both('barbell')),
  bodyweight_bulgarian_split_squat: frontOf('bodyweight_bulgarian_split_squat', [0, 1], (i) => ({
    hip: [130, i ? 126 : 89], legN: { a: [184, 180], s: [i ? 0.15 : 0.95, 1] } as Limb, legF: { a: [176, 180], s: [i ? 0.9 : 1, 0.2] } as Limb,
    armN: R(118, i ? 126 : 89, 1), armF: R(142, i ? 126 : 89, -1),
  })),
  goblet_squat: {
    view: 'front', work: ['thighs'], props: [{ kind: 'kettlebell', hand: 'N' }],
    move: MOVEMENTS.goblet_squat.move, hold: MOVEMENTS.goblet_squat.hold,
    frames: [
      P({ hip: [130, 88], torso: 0, legN: R(120, G, 1), legF: R(140, G, -1), armN: A(200, 40), armF: A(160, 320) }),
      P({ hip: [130, 136], torso: 0, legN: R(110, G, 1), legF: R(150, G, -1), armN: A(200, 40), armF: A(160, 320) }),
    ],
  },
}

/** Every figure the app can show: the hand-drawn ones and their variants. */
export const FIGURES: Record<string, Movement> = { ...MOVEMENTS, ...EVERYDAY, ...VARIANTS }

/** Exercises with no figure, and why. */
export const NO_FIGURE = CORE_NO_FIGURE
