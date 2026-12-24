/** The 3D figure on screen (switch `new_look`): moving and turned with a finger in a how-to
 *  and during a set, still in the workout list. Loaded on demand; the drawn stick figure
 *  (Figure.tsx) stays for phones that can't draw it, or not fast enough to look smooth. */
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { MouseEvent, PointerEvent } from 'react'
import { t } from '@lingui/core/macro'
import { reducedMotion } from '../lib/motion'
import { renderer } from './gl'
import { drawGrip, drawScene, handEnd, scene } from './scene'
import { restTime, type Movement } from './skeleton'
import { SECOND_ANGLE } from './variants'

/** `alpeak.figures` on a device picks one for good: 'solid' or 'flat' (tests, support). */
const forced = (() => { try { return localStorage.getItem('alpeak.figures') } catch { return null } })()
let flat = forced === 'flat'
const watchers = new Set<() => void>()
const watch = (f: () => void) => { watchers.add(f); return () => { watchers.delete(f) } }
function goFlat() { flat = true; watchers.forEach((f) => f()) }

/** One frame may take this long (ms) before the figure is too slow to look good. */
const SLOW = 60

let checked = false
/** Draws one figure to see that this device can, and how long it takes. */
function check(movement: Movement) {
  checked = true
  const r = renderer()
  if (!r) return goFlat()
  if (forced === 'solid') return
  const s = scene('', movement)
  const time = () => { const from = performance.now(); drawScene(r, s, 0, 0, 240, 240, false); r.finish(); return performance.now() - from }
  // The first drawing also gets everything ready, which only happens once.
  time()
  if (time() > SLOW) goFlat()
}

/** Can this device draw the figure in 3D? */
export function useSolid(movement: Movement): boolean {
  if (!checked) check(movement)
  return !useSyncExternalStore(watch, () => flat)
}

const dark = () => document.documentElement.getAttribute('data-theme') === 'dark'

/** Draw into the figure's own canvas, sized to what it takes on screen. */
function paint(canvas: HTMLCanvasElement, sharp: number, draw: (r: NonNullable<ReturnType<typeof renderer>>, w: number, h: number) => void) {
  const r = renderer(), to = canvas.getContext('2d')
  const w = Math.round(canvas.clientWidth * sharp), h = Math.round(canvas.clientHeight * sharp)
  if (!r || !to || !w || !h) return
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h }
  draw(r, w, h)
  to.clearRect(0, 0, w, h)
  to.drawImage(r.canvas, 0, r.canvas.height - h, w, h, 0, 0, w, h)
}
const pixels = () => Math.min(3, window.devicePixelRatio || 1)

/** Redraws a still picture when the app turns light or dark, or its box changes size. */
function whenItChanges(canvas: HTMLCanvasElement, draw: () => void) {
  const theme = new MutationObserver(draw), size = new ResizeObserver(draw)
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
  size.observe(canvas)
  return () => { theme.disconnect(); size.disconnect() }
}

export function SolidThumb({ id, movement }: { id: string; movement: Movement }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const canvas = ref.current
    if (!canvas) return
    const at = restTime(movement), s = scene(id, movement, SECOND_ANGLE[id], at)
    return whenItChanges(canvas, () => paint(canvas, pixels(), (r, w, h) => drawScene(r, s, at, s.yaw, w, h, dark())))
  }, [id, movement])
  return <canvas ref={ref} className="fig-thumb" aria-hidden="true" />
}

/** How far each exercise was turned, so the next set shows it the way they left it. */
const turned = new Map<string, number>()

/** Where the how-to's figure is in its movement, for the hand shown up close beside it. */
const playhead = { id: '', time: 0 }

/** The near hand up close, so which way the palm faces is plain to see. When the palms turn
 *  or the wrists bend during the exercise it turns along with the figure, and says when the weight is at the
 *  bottom or at the top; otherwise it's a still. */
export function SolidGrip({ id, movement }: { id: string; movement: Movement }) {
  const ref = useRef<HTMLCanvasElement>(null)
  const [end, setEnd] = useState<'low' | 'high' | null>(null)
  useEffect(() => {
    const canvas = ref.current
    if (!canvas) return
    const s = scene(id, movement, SECOND_ANGLE[id])
    let at = 0, raf = 0
    const draw = () => paint(canvas, pixels(), (r, w, h) => drawGrip(r, s, at, w, h, dark()))
    setEnd(handEnd(s, at))
    const stop = whenItChanges(canvas, draw)
    const follow = () => {
      raf = requestAnimationFrame(follow)
      if (playhead.id !== id || Math.abs(playhead.time - at) < 0.03) return
      at = playhead.time
      setEnd(handEnd(s, at))
      draw()
    }
    if (movement.palms || movement.wrists) raf = requestAnimationFrame(follow)
    return () => { cancelAnimationFrame(raf); stop() }
  }, [id, movement])
  return (
    <div className="grip-pic" aria-hidden="true">
      <canvas ref={ref} data-testid="grip-picture" />
      {end && <span>{end === 'low' ? t`Bottom` : t`Top`}</span>}
    </div>
  )
}

/** `bare`: during a set, no controls, and a tap goes to the button around it. */
export function SolidFigure({ id, movement, bare = false, paused = false }: { id: string; movement: Movement; bare?: boolean; paused?: boolean }) {
  const still = movement.frames.length < 2
  const [playing, setPlaying] = useState(() => !still && !reducedMotion())
  const [slow, setSlow] = useState(false)
  const [used, setUsed] = useState(turned.size > 0)
  const ref = useRef<HTMLCanvasElement>(null)
  /** What the drawing loop reads: the finger moves it, not React. */
  const now = useRef({ time: reducedMotion() ? restTime(movement) : 0, turn: turned.get(id) ?? 0, speed: 0, held: false, moved: 0, last: 0, dirty: true, playing, slow })
  useEffect(() => { Object.assign(now.current, { playing: playing && !paused, slow, dirty: true }) }, [playing, slow, paused])

  useEffect(() => {
    const canvas = ref.current
    if (!canvas) return
    const s = scene(id, movement, SECOND_ANGLE[id]), n = now.current
    let raf = 0, last = 0, drawn = 0, sharp = pixels(), late = 0, seen = 0
    // A how-to opens a little turned and settles: it's a body, not a picture.
    let opening = bare || reducedMotion() || turned.has(id) ? 0 : 1
    const tick = (at: number) => {
      raf = requestAnimationFrame(tick)
      const gap = last ? (at - last) / 1000 : 0
      last = at
      // Real time even when frames come slowly, or a slow phone plays it in slow motion.
      const dt = Math.min(0.25, gap)
      if (n.playing) n.time += dt * (n.slow ? 0.4 : 1)
      if (!n.held && n.speed) {
        n.turn += n.speed * dt
        n.speed *= Math.exp(-dt * 3.2)
        if (Math.abs(n.speed) < 0.03) n.speed = 0
        turned.set(id, n.turn)
      }
      if (opening) opening = Math.max(0, opening - dt / 1.1)
      const turning = n.held || !!n.speed || !!opening
      if (!turning && !n.playing && !n.dirty) return
      // Half the frames are plenty for the movement alone, and kind to the battery.
      if (!turning && !n.dirty && at - drawn < 30) return
      drawn = at; n.dirty = false
      if (!bare) Object.assign(playhead, { id, time: n.time })
      paint(canvas, sharp, (r, w, h) => drawScene(r, s, n.time, s.yaw + n.turn + opening ** 3 * 0.9, w, h, dark(), true))
      if (forced === 'solid' || (n.playing && ++seen < 5) || gap > 0.5) return
      // Frames keep coming late: draw fewer pixels, then give up on 3D.
      late = gap * 1000 > SLOW ? late + 1 : Math.max(0, late - 1)
      if (late > 8) { late = 0; if (sharp > 1) sharp = 1; else goFlat() }
    }
    raf = requestAnimationFrame(tick)
    const stop = whenItChanges(canvas, () => { n.dirty = true })
    return () => { cancelAnimationFrame(raf); stop() }
  }, [id, movement, bare])

  const down = (e: PointerEvent<HTMLElement>) => {
    const n = now.current
    e.currentTarget.setPointerCapture(e.pointerId)
    Object.assign(n, { held: true, speed: 0, moved: 0, last: e.clientX })
  }
  const move = (e: PointerEvent<HTMLElement>) => {
    const n = now.current
    if (!n.held) return
    const dx = e.clientX - n.last
    n.last = e.clientX
    n.moved += Math.abs(dx)
    // Across the figure is about half a turn; the front follows the finger.
    const by = -dx * Math.PI / Math.max(200, e.currentTarget.clientWidth) * 1.1
    n.turn += by
    n.speed = reducedMotion() ? 0 : n.speed * 0.6 + by * 60 * 0.4
    if (n.moved > 6) { turned.set(id, n.turn); if (!used) setUsed(true) }
  }
  const up = () => { const n = now.current; n.held = false; if (n.moved <= 6) n.speed = 0 }
  // Turning it isn't a tap on the button around it.
  const click = (e: MouseEvent) => { if (now.current.moved > 6) { e.preventDefault(); e.stopPropagation() } }

  return (
    <div className="fig solid" data-testid={bare ? undefined : 'how-to-figure'}>
      <canvas ref={ref} className={movement.near} role={bare ? undefined : 'img'} aria-hidden={bare || undefined} aria-label={bare ? undefined : t`How the movement looks`}
        onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up} onClick={click} />
      {/* A turntable under the feet, until they've turned it once. */}
      <svg className={`fig-turn${used ? ' used' : ''}`} viewBox="0 0 120 26" aria-hidden="true">
        <path d="M22 5C8 8 4 13 14 17.500C24 22 41 24 60 24s36-2 46-6.500C116 13 112 8 98 5" />
        <path d="M30 1.500 21 5l6 7M90 1.500 99 5l-6 7" />
      </svg>
      {!still && !bare && (
        <div className="fig-ctrl">
          <button type="button" onClick={() => setPlaying((x) => !x)}>{playing ? t`Pause` : t`Play`}</button>
          <button type="button" aria-pressed={slow} onClick={() => setSlow((x) => !x)}>{t`Slow`}</button>
        </div>
      )}
    </div>
  )
}
