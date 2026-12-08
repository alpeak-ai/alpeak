/** The rest of the catalog: exercises that move like one already drawn in movements.ts
 *  (an incline press, a sumo deadlift, a hammer curl), built from adjustable templates.
 *  Written for this app, like movements.ts. e2e/figure.spec.ts checks every figure. */
import { type Limb, type Movement, type Pose, type Prop, type Pt } from './skeleton'
import {
  MOVEMENTS, NO_FIGURE as CORE_NO_FIGURE,
  G, X, A, R, OUT, rel, P, straight, FEET, HANG, STAND, LIE, SEAT, SEAT_FEET, CHAIR, LOW, MID, TALL,
  lunge, sweep, fly, aim, FLY_CHEST,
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

type Held = 'dumbbell' | 'kettlebell' | 'barbell' | 'handle'
const HELD = new Set(['dumbbell', 'kettlebell', 'barbell', 'handle'])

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
const both = (kind: Held): Prop[] => [{ kind, hand: 'N' }, { kind, hand: 'F' }] as Prop[]
const one = (kind: Held): Prop[] => [{ kind, hand: 'N' } as Prop]

/** Hands on a bar resting across the upper back. */
const BACK_BAR = (t: number) => OUT(rel(t, 200, 345))
/** Hands holding a bar across the front of the shoulders, elbows up (hands outside the shoulders, so the arm counts as turned out). */
const FRONT_RACK = (t: number) => OUT(rel(t, 75, 235))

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
    move: [0.5, 0.45, 1.0], hold: [0.3, 0.05, 0.4],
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
/** Pullover: arms from over the chest to behind the head. */
function pullover(kind: Held, bent: boolean): Movement {
  const b = onBench(0)
  const fold = bent ? 30 : 4
  return {
    box: MID,
    work: ['torso', 'upperArms'],
    planted: ['ankleN'],
    props: [...b.props, ...one(kind)],
    move: [1.4, 1.2], hold: [0.3, 0.4],
    frames: [
      P({ hip: b.hip, torso: b.torso, legs: b.legs, arms: rel(b.torso, 88, 88 - fold) }),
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
function sideBend(props: Prop[], arms: 'down' | 'back' = 'down'): Movement {
  const pose = (t: number) => P({
    hip: [130, 90.6], torso: t, legN: R(119, G), legF: R(141, G),
    armN: arms === 'back' ? A(t + 300, t + 60) : A(180, 180), armF: arms === 'back' ? A(t + 60, t + 300) : A(t + 150, t + 30),
  })
  return {
    view: 'front',
    work: ['torso'],
    props,
    move: [1.0, 1.0], hold: [0.3, 0.3],
    frames: [pose(0), pose(-22)],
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
    work: ['torso'],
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
    work: ['torso'],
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
    work: ['torso'],
    planted: ['kneeN'],
    props: one('barbell'),
    ...sweep((s) => {
      const th = 180 + 40 * s
      return P({ hip: fromKnee([72, 176], th), torso: 65 + 15 * s, legs: A(th, 270), foot: 270, arms: R(130 + 70 * s, 167, 1) })
    }, 4, 1.6, 1.3),
  }
}
/** Seated knee tuck on the edge of a bench. */
function kneeTuck(): Movement {
  return {
    work: ['torso', 'thighs'],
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
    work: ['torso', 'upperArms'],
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
    work: ['torso'],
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

const CABLE_LOW: Prop[] = [{ kind: 'post', x: 222, top: 150 }, { kind: 'cable', from: [219, 166], hand: 'N' }, ...one('handle')]

export const VARIANTS: Record<string, Movement> = {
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
  front_squats_with_two_kettlebells: frontSquat(one('kettlebell')),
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
  smith_machine_leg_press: like('leg_press'),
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
  barbell_lunge: { ...holding('walking_lunge', 'barbell'), frames: MOVEMENTS.walking_lunge.frames.map((p) => ({ ...p, armN: BACK_BAR(p.torso), armF: BACK_BAR(p.torso) })) },
  barbell_walking_lunge: { ...holding('walking_lunge', 'barbell'), frames: MOVEMENTS.walking_lunge.frames.map((p) => ({ ...p, armN: BACK_BAR(p.torso), armF: BACK_BAR(p.torso) })) },
  bodyweight_walking_lunge: holding('walking_lunge', null),
  dumbbell_lunges: like('walking_lunge'),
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
  standing_dumbbell_press: like('dumbbell_shoulder_press'),
  standing_alternating_dumbbell_press: like('dumbbell_shoulder_press'),
  standing_palms_in_dumbbell_press: like('dumbbell_shoulder_press'),
  standing_palm_in_one_arm_dumbbell_press: like('dumbbell_shoulder_press'),
  dumbbell_one_arm_shoulder_press: like('dumbbell_shoulder_press'),
  see_saw_press_alternating_side_press: like('dumbbell_shoulder_press'),
  arnold_dumbbell_press: like('dumbbell_shoulder_press'),
  alternating_kettlebell_press: holding('dumbbell_shoulder_press', 'kettlebell'),
  two_arm_kettlebell_military_press: holding('dumbbell_shoulder_press', 'kettlebell'),
  kettlebell_seesaw_press: holding('dumbbell_shoulder_press', 'kettlebell'),
  kettlebell_arnold_press: holding('dumbbell_shoulder_press', 'kettlebell'),
  seated_dumbbell_press: seatedPress(one('dumbbell')),
  kettlebell_seated_press: seatedPress(one('kettlebell'), false),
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
  zottman_curl: curl(one('dumbbell')),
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
  barbell_curls_lying_against_an_incline: inclineCurl(one('barbell')),
  preacher_curl: preacherCurl(one('barbell')),
  reverse_barbell_preacher_curls: preacherCurl(one('barbell')),
  one_arm_dumbbell_preacher_curl: preacherCurl(one('dumbbell')),
  two_arm_dumbbell_preacher_curl: preacherCurl(one('dumbbell')),
  preacher_hammer_dumbbell_curl: preacherCurl(one('dumbbell')),
  zottman_preacher_curl: preacherCurl(one('dumbbell')),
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
  leg_pull_in: kneeTuck(),
  flat_bench_leg_pull_in: kneeTuck(),
  seated_flat_bench_leg_pull_in: kneeTuck(),
  seated_leg_tucks: kneeTuck(),
  dumbbell_side_bend: sideBend(one('dumbbell')),
  weighted_ball_side_bend: sideBend([]),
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
  dumbbell_one_arm_upright_row: uprightRow(one('dumbbell')),
  smith_machine_one_arm_upright_row: uprightRow([]),
  alternating_cable_shoulder_press: holding('dumbbell_shoulder_press', 'handle'),
  cable_shoulder_press: holding('dumbbell_shoulder_press', 'handle'),
  shoulder_press_with_bands: holding('dumbbell_shoulder_press', null),
  seated_side_lateral_raise: like('lateral_raise'),
  cable_seated_lateral_raise: holding('lateral_raise', null),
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
}

/** Every figure the app can show: the hand-drawn ones and their variants. */
export const FIGURES: Record<string, Movement> = { ...MOVEMENTS, ...VARIANTS }

/** Exercises with no figure, and why. */
export const NO_FIGURE = CORE_NO_FIGURE
