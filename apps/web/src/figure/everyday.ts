/** The daily mobility routine's own moves (services/api/app/coach/daily_routine.py): easy
 *  joint moves, and the everyday things people want back, such as reaching a shelf, getting
 *  up from the floor or putting a sock on. Written for this app, like movements.ts. */
import type { Limb, Movement, Pose, Pt } from './skeleton'
import { A, CHAIR, FEET, G, HANG, MID, P, R, SEAT, SEAT_FEET, STAND, TALL, rel } from './movements'

type Spec = Parameters<typeof P>[0]
const sit = (s: Partial<Spec> = {}): Pose => P({ hip: SEAT, torso: 2, ...SEAT_FEET, arms: ON_KNEES, ...s })
const stand = (s: Partial<Spec> = {}): Pose => P({ ...STAND, arms: HANG, ...s })
const ON_KNEES: Limb = R(134, 128, 1)
/** Slow and even, with a breath where it turns. */
const SLOW = { move: [1.5, 1.5], hold: [0.4, 0.6] }
/** Arms crossed on the chest, whichever way it leans (with `crossed`). */
const FOLDED = (t: number): Limb => ({ ...rel(t, 160, 30), s: [0.65, 0.35] })
/** A chair standing on its own, its seat from `x`. */
const chairAt = (x: number, y = 132, w = 48) => ({ kind: 'bench' as const, x, y, w })
const shelf = (y = 12) => ({ kind: 'box' as const, x: 166, y, w: 46, h: 6 })
const holdOn = (x: number, top = 90) => ({ kind: 'post' as const, x, top })
/** A chair to hold on to by its back. */
const CHAIR_BACK = [{ kind: 'post' as const, x: 160, top: 86, wide: 21 }, chairAt(156, 132, 46)]
const step = { kind: 'box' as const, x: 60, y: 156, w: 74 }

/** Standing up from a seat at `seat` high, and slowly back down. */
function standUp(arms: (torso: number) => Limb, seat: { hip: Pt; top: number }, end: (torso: number) => Limb = arms): Movement {
  const [x, y] = seat.hip
  return {
    work: ['thighs'], planted: ['ankleN'], ghost: null,
    props: [chairAt(x - 30, seat.top)],
    move: [0.8, 1.0, 1.3, 0.9], hold: [0.4, 0, 0.5, 0],
    frames: [
      P({ hip: seat.hip, torso: 4, legs: R(128, G), arms: arms(4) }),
      P({ hip: [x + 8, y - 3], torso: 38, legs: R(128, G), arms: arms(38) }),
      P({ hip: [127, 88], torso: 1, legs: R(128, G), arms: end(1) }),
      P({ hip: [x + 12, y - 8], torso: 34, legs: R(128, G), arms: arms(34) }),
    ],
  }
}

/** One arm up to a shelf and back. */
const toShelf = (props: Movement['props'], both = false): Movement => ({
  box: TALL, work: ['upperArms', 'torso'], planted: ['ankleN'],
  props: [shelf(), ...(props ?? [])],
  move: [1.8, 1.8], hold: [0.4, 0.8],
  frames: both
    ? [stand({ arms: R(142, 66, 1) }), stand({ arms: R(172, 4, 1) })]
    : [stand({ armN: R(132, 98, 1) }), stand({ armN: R(176, 6, 1) })],
})

/** Bend from the hips and knees to something at `y`, and stand tall with it. */
const pickUp = (low: { hip: Pt; torso: number; hand: Pt }, props: Movement['props']): Movement => ({
  work: ['thighs', 'torso'], planted: ['ankleN'],
  props: [{ kind: 'ball', hand: 'N' }, ...(props ?? [])],
  move: [1.5, 1.7], hold: [0.5, 0.4],
  frames: [
    stand({ arms: R(134, 94, 1) }),
    P({ hip: low.hip, torso: low.torso, ...FEET, arms: R(low.hand[0], low.hand[1], 1) }),
  ],
})

const frontSit = { hip: [130, 119] as Pt, legN: { a: [184, 180], s: [0.25, 1] } as Limb, legF: { a: [176, 180], s: [0.25, 1] } as Limb }
const FRONT_CHAIR = { kind: 'bench' as const, x: 104, y: 132, w: 52 }
/** Turning to one side, back, and to the other. */
const LEFT_RIGHT = { move: [1.4, 1.2, 1.4, 1.2], hold: [0.2, 0.7, 0.2, 0.7], ghost: null }
const turning = (chest: number, head: number, arms: Limb): Movement => ({
  work: ['torso'], props: [CHAIR], ...LEFT_RIGHT,
  frames: [0, 1, 2, 3].map(() => sit({ arms })),
  turns: { chest: [0, chest, 0, -chest], head: [0, head, 0, -head] },
})

const KNEE_CROSSED = { legN: R(140, 124), footN: 60, legF: R(135, G) }

export const EVERYDAY: Record<string, Movement> = {
  // Up, back, down and round to the front again: seen from the side, where the roll shows.
  shoulder_rolls: {
    work: ['upperArms'], near: 'shoulders', planted: ['ankleN'], move: [0.7, 0.6, 0.6, 0.8], hold: [0.2, 0, 0, 0], ghost: null, smooth: true,
    frames: ([[-1, 6], [9, 4], [8, -6], [-1, -8]] as Pt[]).map((shoulders) => stand({ shoulders, arms: A(184, 172) })),
  },
  arm_circles: {
    view: 'front', box: [-6, -30, 272, 218], work: ['upperArms'], move: [0.45, 0.45, 0.45, 0.45], hold: [0, 0, 0, 0], ghost: null,
    frames: [[262, 0.97], [272, 0.9], [282, 0.97], [272, 1]].map(([a, s]) =>
      P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), armN: { a: [a, a], s: [s, s] }, armF: { a: [360 - a, 360 - a], s: [s, s] } })),
  },
  seated_trunk_turns: { ...turning(45, 12, FOLDED(2)), crossed: true },
  seated_march: {
    work: ['thighs'], props: [CHAIR], move: [0.6, 0.6, 0.6, 0.6], hold: [0.1, 0.1, 0.1, 0.1], ghost: null,
    frames: [
      sit({ legN: R(128, 158), legF: R(135, G), armN: A(200, 130), armF: A(155, 80) }),
      sit({ legs: R(135, G), arms: A(178, 100) }),
      sit({ legN: R(135, G), legF: R(128, 158), armN: A(155, 80), armF: A(200, 130) }),
      sit({ legs: R(135, G), arms: A(178, 100) }),
    ],
  },
  wall_slide: {
    box: TALL, work: ['torso', 'upperArms'], planted: ['ankleN'], props: [{ kind: 'wall', x: 176 }], move: [1.8, 1.8], hold: [0.4, 0.6],
    frames: [
      P({ hip: [126, 88], torso: 0, legs: R(127, G), arms: R(172, 40, 1) }),
      P({ hip: [126, 88], torso: 0, legs: R(127, G), arms: R(172, -10, 1) }),
    ],
  },
  pendulum_swing: {
    work: ['upperArms'], planted: ['ankleN', 'handF'], props: [chairAt(168, 92, 44)], move: [1.1, 1.1], hold: [0, 0], ghost: null,
    frames: [
      P({ hip: [104, 92], torso: 62, legN: R(126, G), legF: R(92, G), armN: A(200, 200), armF: R(180, 89, 1) }),
      P({ hip: [106, 92], torso: 62, legN: R(126, G), legF: R(92, G), armN: A(160, 160), armF: R(180, 89, 1) }),
    ],
  },
  towel_behind_back: {
    box: TALL, work: ['upperArms'], props: [{ kind: 'towel', hand: 'N' }], ...SLOW,
    frames: [[34, 84], [8, 64]].map(([top, low]) => stand({ armN: { to: [106, top], bend: 1, out: true }, armF: { to: [110, low], bend: 1, out: true } })),
  },
  neck_turns: {
    view: 'front', work: ['neck'], near: 'shoulders', props: [FRONT_CHAIR], ...LEFT_RIGHT,
    frames: [0, 1, 2, 3].map(() => P({ torso: 0, ...frontSit, armN: { a: [190, 172], s: [0.95, 0.6] }, armF: { a: [170, 188], s: [0.95, 0.6] } })),
    turns: { head: [0, 65, 0, -65] },
  },
  seated_curl_and_arch: {
    work: ['torso'], props: [CHAIR], planted: ['ankleN', 'handN'], move: [1.8, 1.8], hold: [0.5, 0.5], ghost: null,
    frames: [
      sit({ hip: [92, 124], torso: 22, head: 62 }),
      sit({ hip: [97, 124], torso: -3, head: -10 }),
    ],
  },
  wall_push_hold: {
    view: 'front', work: ['upperArms'], props: [{ kind: 'pad', from: [84, 4], to: [84, 174] }], move: [0.8, 0.8], hold: [1.2, 0.8], ghost: null,
    frames: [0, 1].map(() => P({ hip: [130, 88], torso: 0, legN: A(184, 180), legF: A(176, 180), armN: { a: [190, 282], s: [1, 0.75] }, armF: A(174, 177) })),
  },
  seated_push_hold: {
    view: 'front', work: ['torso', 'upperArms'], props: [FRONT_CHAIR], move: [0.8, 0.8], hold: [1.0, 1.6], ghost: null,
    frames: [
      P({ torso: 0, ...frontSit, armN: { a: [218, 62], s: [0.9, 0.95] }, armF: { a: [142, 298], s: [0.9, 0.95] } }),
      P({ torso: 0, ...frontSit, armN: { a: [224, 66], s: [0.92, 0.98] }, armF: { a: [136, 294], s: [0.92, 0.98] } }),
    ],
  },
  shoulder_blade_squeeze: {
    work: ['torso'], near: 'shoulders', props: [CHAIR], ...SLOW, hold: [0.4, 1.6],
    frames: [sit({ torso: 4, shoulders: [1, 3], arms: A(176, 130) }), sit({ torso: 0, shoulders: [-1, -7], arms: A(196, 138) })],
  },
  seated_band_diagonal: {
    view: 'front', box: TALL, work: ['torso', 'upperArms'], props: [FRONT_CHAIR, { kind: 'band', from: [150, 116], hand: 'N' }], move: [1.3, 1.6], hold: [0.3, 0.5],
    frames: [
      P({ torso: 0, ...frontSit, armN: { a: [150, 118], s: [0.8, 0.9] }, armF: A(176, 180) }),
      P({ torso: 0, ...frontSit, armN: A(312, 318), armF: A(176, 180) }),
    ],
  },
  chair_band_row: {
    work: ['torso', 'upperArms'], props: [CHAIR, holdOn(236, 40), { kind: 'band', from: [234, 82], hand: 'N' }], planted: ['ankleN'], move: [1.0, 1.4], hold: [0.3, 0.6],
    frames: [sit({ torso: 3, arms: R(162, 84, 1) }), sit({ torso: 0, arms: R(110, 96, 1) })],
  },
  seated_hinge_lift: {
    crossed: true,    work: ['torso'], props: [CHAIR], planted: ['ankleN'], move: [1.5, 1.4], hold: [0.4, 0.4],
    frames: [sit({ arms: FOLDED(2) }), sit({ torso: 48, arms: FOLDED(48) })],
  },
  standing_ankle_rocks: {
    work: ['shins'], planted: ['ankleN', 'ankleF', 'handN'], props: [{ kind: 'wall', x: 186 }], move: [1.0, 1.0], hold: [0.3, 0.6],
    frames: [
      P({ hip: [122, 91], torso: 6, legN: R(146, G), legF: R(96, G), arms: R(185, 58, 1) }),
      P({ hip: [130, 97], torso: 6, legN: R(146, G), legF: R(96, G), arms: R(185, 58, 1) }),
    ],
  },
  hand_open_close: {
    work: ['forearms'], near: 'hands', props: [CHAIR], move: [0.8, 0.8], hold: [0.6, 0.6],
    frames: [sit({ arms: R(134, 118, 1) }), sit({ arms: R(134, 118, 1) })],
    grasp: [0, 1],
  },
  wrist_circles: {
    work: ['forearms'], near: 'hands', move: [0.45, 0.45, 0.45, 0.45], hold: [0, 0, 0, 0], ghost: null,
    frames: [[92, 0], [88, 4], [84, 0], [88, -4]].map(([y, x]) => stand({ arms: R(146 + x, y - 22, 1) })),
    wrists: [30, 0, -30, 0],
  },
  towel_squeeze: {
    work: ['forearms'], near: 'hands', props: [CHAIR, { kind: 'towel', hand: 'N' }], move: [0.6, 0.6], hold: [0.6, 1.8], ghost: null,
    frames: [sit({ arms: R(134, 108, 1) }), sit({ arms: R(131, 106, 1) })],
    grasp: [0, 1],
  },
  jar_turn: jar(40),
  jar_loose: jar(40),
  jar_firm: jar(28),
  // ---- Reach a high shelf
  reach_table: {
    work: ['torso', 'upperArms'], props: [CHAIR, { kind: 'bench', x: 142, y: 104, w: 92 }], planted: ['ankleN'], ...SLOW,
    frames: [sit({ torso: 4, legs: R(126, G), arms: R(150, 100, 1) }), sit({ torso: 32, legs: R(126, G), arms: R(188, 100, 1) })],
  },
  reach_wall: {
    box: TALL, work: ['upperArms'], planted: ['ankleN'], props: [{ kind: 'wall', x: 172 }], move: [2.0, 1.8], hold: [0.3, 0.7],
    frames: [
      P({ hip: [124, 88], torso: 0, legs: R(125, G), armN: R(170, 74, 1), armF: HANG }),
      P({ hip: [124, 88], torso: 0, legs: R(125, G), armN: R(170, -14, 1), armF: HANG }),
    ],
  },
  reach_shelf: toShelf([]),
  reach_shelf_light: toShelf([{ kind: 'handle', hand: 'N' }]),
  reach_shelf_half: toShelf([{ kind: 'ball', hand: 'N' }], true),
  // ---- Put on a coat
  coat_arm_back: {
    work: ['upperArms', 'torso'], planted: ['ankleN'], ...SLOW,
    frames: [stand({ armN: A(176, 172) }), stand({ torso: -2, armN: A(222, 214) })],
  },
  coat_slow: {
    work: ['upperArms', 'torso'], planted: ['ankleN'], move: [1.2, 1.0, 1.2, 1.0], hold: [0.2, 0.4, 0.2, 0.4], ghost: null,
    frames: [
      stand({ armN: A(176, 150), armF: A(176, 150) }),
      stand({ torso: -2, armN: A(222, 214), armF: A(170, 60) }),
      stand({ armN: A(168, 60), armF: A(176, 150) }),
      stand({ torso: -2, armN: A(170, 60), armF: A(222, 214) }),
    ],
  },
  // ---- Down to the floor and back up
  floor_half: {
    work: ['thighs'], planted: ['ankleN', 'toeF', 'handN'], props: CHAIR_BACK, ...SLOW,
    frames: [
      P({ hip: [112, 100], torso: 8, legN: R(134, G), legF: R(72, 168), footF: 130, arms: R(158, 87, 1) }),
      P({ hip: [108, 120], torso: 8, legN: R(134, G), legF: R(72, 168), footF: 130, arms: R(158, 87, 1) }),
    ],
  },
  floor_knee: {
    work: ['thighs'], planted: ['ankleN', 'handN'], props: [...CHAIR_BACK, { kind: 'box', x: 72, y: 173, w: 30, h: 6 }], move: [1.7, 1.7], hold: [0.4, 0.5],
    frames: [
      P({ hip: [112, 100], torso: 8, legN: R(134, G), legF: R(62, 168), footF: 130, arms: R(158, 87, 1) }),
      P({ hip: [98, 128], torso: 10, legN: R(134, G), legF: R(52, 168), footF: 130, arms: R(158, 87, 1) }),
    ],
  },
  floor_full: {
    work: ['thighs'], props: CHAIR_BACK, move: [1.2, 1.0, 1.4, 1.4, 1.0, 1.2], hold: [0.4, 0.2, 0.1, 0.8, 0.1, 0.2], ghost: null,
    frames: [
      P({ hip: [118, 92], torso: 10, legN: R(130, G), legF: R(104, G), arms: R(158, 87, 1) }),
      P({ hip: [98, 128], torso: 14, legN: R(134, G), legF: R(52, 170), footF: 130, arms: R(158, 87, 1) }),
      P({ hip: [94, 132], torso: 18, legN: R(54, 170), legF: R(54, 170), foot: 130, arms: R(158, 87, 1) }),
      P({ hip: [88, 166], torso: -4, legN: R(142, G), legF: R(142, G), foot: 90, arms: R(78, 174, 1) }),
      P({ hip: [94, 132], torso: 18, legN: R(54, 170), legF: R(54, 170), foot: 130, arms: R(158, 87, 1) }),
      P({ hip: [98, 128], torso: 14, legN: R(134, G), legF: R(52, 170), footF: 130, arms: R(158, 87, 1) }),
    ],
  },
  // ---- Get up from a chair
  chair_hands: standUp((t) => rel(t, 196, 172), { hip: [88, 124], top: 132 }, () => A(184, 176)),
  chair_nohands: { ...standUp(FOLDED, { hip: [88, 124], top: 132 }), crossed: true },
  chair_low: standUp(() => A(152, 112), { hip: [92, 138], top: 146 }),
  // ---- Look over the shoulder, as at the wheel
  look_turn: { ...turning(0, 66, R(140, 92, 1)), work: ['neck'], near: 'shoulders', props: [CHAIR, { kind: 'wheel', at: [144, 92], r: 13 }] },
  look_turn_far: { ...turning(38, 48, FOLDED(2)), crossed: true },
  // ---- Socks and shoes
  sock_stool: {
    work: ['thighs'], props: [CHAIR, { kind: 'box', x: 150, y: 152, w: 34 }], planted: ['ankleN', 'ankleF'], ...SLOW,
    frames: [
      sit({ legN: R(160, 149), legF: R(132, G), arms: R(136, 118, 1) }),
      sit({ torso: 42, legN: R(160, 149), legF: R(132, G), arms: R(154, 140, 1) }),
    ],
  },
  sock_reach: {
    work: ['thighs'], props: [CHAIR], planted: ['ankleF'], ...SLOW,
    frames: [sit({ ...KNEE_CROSSED, arms: R(124, 112, 1) }), sit({ torso: 26, ...KNEE_CROSSED, arms: R(148, 116, 1) })],
  },
  sock_on: {
    work: ['thighs'], props: [CHAIR], planted: ['ankleF'], ...SLOW,
    frames: [sit({ torso: 28, ...KNEE_CROSSED, arms: R(152, 118, 1) }), sit({ torso: 20, ...KNEE_CROSSED, arms: R(132, 112, 1) })],
  },
  // ---- Down the stairs
  stairs_down_low: {
    box: [-12, -30, 284, 218], work: ['thighs'], planted: ['ankleF'], props: [step, { kind: 'post', x: 158, top: 60, aside: 19 }], move: [1.6, 1.4], hold: [0.4, 0.4],
    frames: [
      P({ hip: [112, 68], torso: 3, legF: R(110, 153), legN: R(122, 150), armN: R(154, 74, 1), armF: HANG }),
      P({ hip: [118, 92], torso: 8, legF: R(110, 153), legN: R(142, G), armN: R(160, 96, 1), armF: HANG }),
    ],
  },
  stairs_down_few: stairs(true),
  stairs_down: stairs(false),
  // ---- Pick things up
  pick_seat: pickUp({ hip: [100, 98], torso: 58, hand: [170, 124] }, [chairAt(152, 132, 50)]),
  pick_low: pickUp({ hip: [92, 118], torso: 54, hand: [158, 148] }, [{ kind: 'box', x: 142, y: 158, w: 40 }]),
  pick_floor: pickUp({ hip: [94, 132], torso: 58, hand: [146, 166] }, []),
  // ---- Squat down
  squat_half: {
    work: ['thighs'], planted: ['ankleN'], props: [chairAt(52, 134)], move: [1.5, 1.2], hold: [0.4, 1.0],
    frames: [stand({ arms: A(150, 110) }), P({ hip: [84, 125], torso: 34, ...FEET, arms: A(84, 84) })],
  },
  squat_deep: {
    work: ['thighs'], planted: ['ankleN'], move: [1.7, 1.4], hold: [0.4, 1.0],
    frames: [stand({ arms: A(150, 110) }), P({ hip: [92, 150], torso: 32, ...FEET, arms: A(80, 80) })],
  },
  // ---- Out of bed
  bed_edge: {
    ...standUp((t) => rel(t, 192, 170), { hip: [88, 124], top: 132 }, () => A(20, 6)), box: TALL,
    props: [{ kind: 'bench', x: -20, y: 132, w: 132 }],
  },
  bed_roll: {
    box: MID, work: ['torso'], props: [{ kind: 'bench', x: 10, y: 132, w: 148 }], move: [1.6, 1.6], hold: [0.5, 0.7],
    frames: [
      P({ hip: [110, 124], torso: 278, legs: R(152, 128), arms: R(88, 112, 1) }),
      P({ hip: [118, 124], torso: 356, legs: R(162, G), arms: R(108, 129, 1) }),
    ],
  },
  // ---- Sit through the day
  sit_tall: {
    view: 'front', box: TALL, work: ['torso'], props: [FRONT_CHAIR], ...LEFT_RIGHT,
    frames: [0, -13, 0, 13].map((t) => P({ torso: t, ...frontSit, armN: A(186, 182), armF: A(174, 178) })),
  },
  sit_reset: {
    ...standUp(() => A(152, 112), { hip: [88, 124], top: 132 }, () => A(6, 3)), box: TALL, work: ['torso', 'thighs'],
  },
  // ---- Over the head with a straight back
  overhead_stick: {
    box: TALL, work: ['torso', 'upperArms'], planted: ['ankleN'], props: [{ kind: 'stick', hand: 'N' }], ...SLOW,
    frames: [stand({ arms: A(172, 165) }), stand({ arms: A(2, 0) })],
  },
  overhead_squat_stick: {
    box: TALL, work: ['thighs', 'torso'], planted: ['ankleN'], props: [{ kind: 'stick', hand: 'N' }], move: [1.7, 1.4], hold: [0.4, 0.6],
    frames: [stand({ arms: A(-2, -4) }), P({ hip: [94, 140], torso: 24, ...FEET, arms: A(-2, -4) })],
  },
  // ---- From a wheelchair
  chair_reach: {
    ...turning(0, 0, A(100, 92)), props: [CHAIR], move: [1.5, 1.5], hold: [0.3, 0.8],
    frames: [sit({ armN: A(150, 95), armF: ON_KNEES }), sit({ armN: A(96, 92), armF: ON_KNEES })],
    turns: { chest: [0, 48], head: [0, 20] },
  },
  chair_reach_light: {
    ...turning(0, 0, A(100, 92)), props: [CHAIR, { kind: 'handle', hand: 'N' }], move: [1.5, 1.5], hold: [0.5, 0.6],
    frames: [sit({ armN: A(168, 84), armF: ON_KNEES }), sit({ torso: 8, armN: A(130, 116), armF: ON_KNEES })],
    turns: { chest: [0, 52], head: [0, 12] },
  },
  // ---- Steady shoulders
  hold_steady: {
    work: ['upperArms', 'torso'], planted: ['ankleN'], move: [1.4, 1.4], hold: [0.4, 1.6],
    frames: [stand({ armN: A(174, 168) }), stand({ armN: A(92, 88) })],
  },
  lift_overhead_slow: {
    box: TALL, work: ['upperArms'], planted: ['ankleN'], props: [{ kind: 'handle', hand: 'N' }], move: [2.2, 2.2], hold: [0.4, 0.4],
    frames: [stand({ armN: A(150, 16) }), stand({ armN: A(12, 2) })],
  },
}

/** Turning the lid of a jar held in front of the belly: open first, then closed again. */
function jar(by: number): Movement {
  return {
    work: ['forearms'], near: 'hands', props: [{ kind: 'jar', hand: 'N' }], move: [1.0, 1.0], hold: [0.3, 0.5], ghost: null,
    frames: [stand({ arms: R(144, 66, 1) }), stand({ arms: R(144, 66, 1) })],
    turns: { lid: [by, -by] }, grasp: [0.45, 0.45],
  }
}

/** Down a flight of stairs, a step at a time: `both` feet meet on each one. The stairs come
 *  up to the figure, so it stays in the picture. */
function stairs(both: boolean): Movement {
  const step = (hip: Pt, n: Pt, f: Pt, hand: Pt) => P({ hip, torso: 4, legN: R(...n), legF: R(...f), armN: R(...hand, 1), armF: HANG })
  const down = step([108, 67], [125, 153], [88, 129], [148, 62]), low = step([124, 66], [126, 153], [122, 153], [161, 72])
  return {
    box: [-12, -50, 284, 238], work: ['thighs'], ghost: null, move: [1.3, 1.1, 1.3, 1.1], hold: [0.3, 0.1, 0.4, 0.1],
    props: [{ kind: 'box', x: 46, y: 132, w: 56 }, { kind: 'box', x: 102, y: 156, w: 48 }, { kind: 'pad', from: [84, 20], to: [214, 100], aside: 19 }],
    frames: [
      step([92, 42], [94, 129], [90, 129], [131, 47]),
      down,
      both ? low : step([140, 90], [126, 153], [160, G], [182, 90]),
      both ? down : low,
    ],
  }
}
