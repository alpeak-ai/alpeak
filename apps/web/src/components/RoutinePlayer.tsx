import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { Figure } from '../figure/Figure'
import { held, loopLength, paced, type Movement } from '../figure/skeleton'
import { useBack } from '../lib/back'
import * as cue from '../lib/cue'
import { minutesOf, runDone, saveRun, steps, type RoutineRun, type Step } from '../lib/routine'
import { useWakeLock } from '../lib/wakeLock'
import type { RoutineAfter, RoutineDone, RoutineItem } from '../types'
import { HowToSheet } from './HowToSheet'
import { dose, shownAs } from './routineItem'
import { Icon } from './ui/Icon'

/** Seconds to get ready: before the first exercise, the next one, one done somewhere else (a
 *  chair to fetch, down to the floor or up from it), the other side. */
const READY = { first: 12, next: 12, move: 20, side: 5 }
/** The app was away this long (phone locked, another app): it waits for them, paused. */
const AWAY_S = 3

/** Figures whose loop shows two reps, one on each side. */
const TWO_A_LOOP = new Set(['seated_march', 'seated_trunk_turns', 'neck_turns', 'bird_dog', 'dead_bug', 'look_turn', 'look_turn_far'])

/** Easier or harder by one: what the server gives next time too (daily_routine.Item). */
function nudged(i: RoutineItem, by: number): RoutineItem {
  if (!by || i.own_time) return i
  if (i.reps) {
    const reps = Math.max(3, i.reps + 2 * by)
    return { ...i, reps, seconds: Math.round(i.seconds / i.reps * reps) }
  }
  return { ...i, seconds: Math.max(10, i.seconds + 5 * by) }
}

const readyFor = (all: Step[], at: number): number => {
  const now = all[at], before = all[at - 1]
  if (!before) return now.item.pos === 'floor' ? READY.move : READY.first
  if (before.index === now.index) return now.side === 2 ? READY.side : READY.next
  const [was, is] = [before.item.pos, now.item.pos]
  return was !== is && was !== 'any' && is !== 'any' ? READY.move : READY.next
}

/** The routine, one exercise at a time, to follow without touching the phone: the figure moves
 *  at the pace of the reps, a sound marks each rep, the other side and the next exercise.
 *  A tap pauses it, and that is where easier, harder and skip are. */
export function RoutinePlayer({ run: from, figures, onDid, onClose }: {
  run: RoutineRun; figures: Record<string, Movement> | null
  onDid: (d: RoutineDone) => Promise<void>; onClose: () => void
}) {
  const [run, setRun] = useState(from)
  const [phase, setPhase] = useState<'ready' | 'go'>('ready')
  const [paused, setPaused] = useState(false)
  const [over, setOver] = useState(false)
  const [after, setAfter] = useState<RoutineAfter | null>(null)
  const [howTo, setHowTo] = useState(false)
  const all = useMemo(() => steps(run.items), [run.items])
  const at = Math.min(run.at, all.length - 1)
  const step = all[at]
  const item = nudged(step.item, run.changed[step.item.exercise_id] ?? 0)
  const length = phase === 'ready' ? readyFor(all, at) : item.seconds
  const [gone, setGone] = useState(0)
  const clock = useRef({ gone: 0, last: 0, said: -1 })
  const spent = useRef(run.spent)
  useWakeLock(!over)
  useEffect(() => {
    // Browsers only play sound once a tap allowed it.
    document.addEventListener('pointerdown', cue.unlockSound)
    return () => document.removeEventListener('pointerdown', cue.unlockSound)
  }, [])
  // A screen reader starts on the exercise.
  const title = useRef<HTMLHeadingElement>(null)
  useEffect(() => { title.current?.focus({ preventScroll: true }) }, [])

  const report = useCallback((r: RoutineRun, finished: boolean, how?: RoutineAfter) => runDone({ ...r, spent: spent.current }, finished, how), [])

  /** On to the go at `to`. `did`: the one here was done, not skipped. */
  const go = useCallback((to: number, did: boolean) => {
    clock.current = { gone: 0, last: 0, said: -1 }
    setGone(0); setPhase('ready'); setPaused(false); setHowTo(false)
    // The last round (and side) of an exercise done is the exercise done.
    const last = !all[at + 1] || all[at + 1].index !== step.index
    const done = did && last ? [...new Set([...run.done, step.item.exercise_id])] : run.done
    const next = { ...run, at: to, done, spent: spent.current }
    setRun(next)
    if (to < all.length) { saveRun(next); return }
    saveRun(null)
    if (!done.length) { onClose(); return }
    setOver(true)
    cue.workoutSaved()
    void onDid(report(next, true))
  }, [all, at, step, run, onClose, onDid, report])

  const leave = () => {
    if (!over && run.done.length) void onDid(report(run, false))
    onClose()
  }
  useBack({ back: () => over || paused ? leave() : setPaused(true), close: leave }, !howTo)

  // The clock: real time while it plays, stopped when paused or the phone was put away.
  useEffect(() => {
    if (paused || over) { clock.current.last = 0; return }
    const own = phase === 'go' && item.own_time
    const c = clock.current
    const timer = window.setInterval(() => {
      const now = performance.now()
      const dt = c.last ? (now - c.last) / 1000 : 0
      c.last = now
      if (dt > AWAY_S) { setPaused(true); return }
      spent.current += dt
      if (own) return // theirs to end
      c.gone += dt
      const left = Math.ceil(length - c.gone)
      if (c.gone >= length) {
        if (phase === 'ready') {
          c.gone = 0; c.said = -1
          cue.go(); setPhase('go'); setGone(0)
        } else {
          const other = all[at + 1]?.index === step.index && all[at + 1].side === 2
          if (other) cue.otherSide()
          else cue.stop()
          go(at + 1, true)
        }
        return
      }
      if (phase === 'go' && item.reps) {
        const reps = Math.floor(c.gone / (length / item.reps))
        if (reps !== c.said) { if (c.said >= 0) cue.rep(); c.said = reps }
      } else if (left <= 3 && left !== c.said) { c.said = left; cue.tick() }
      setGone(c.gone)
    }, 100)
    const hide = () => { if (document.hidden) setPaused(true) }
    document.addEventListener('visibilitychange', hide)
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', hide) }
  }, [paused, over, phase, length, item.reps, item.own_time, all, at, step, go])

  const nudge = (by: number) => {
    const id = step.item.exercise_id
    const next = { ...run, changed: { ...run.changed, [id]: Math.max(-2, Math.min(2, (run.changed[id] ?? 0) + by)) } }
    setRun(next); saveRun(next)
    clock.current = { gone: 0, last: 0, said: -1 }
    setGone(0); setPhase('ready'); setPaused(false)
  }
  const liked = run.liked[step.item.exercise_id] ?? step.item.liked
  const like = () => {
    const next = { ...run, liked: { ...run.liked, [step.item.exercise_id]: !liked } }
    setRun(next); saveRun(next)
  }
  const hide = () => {
    const id = step.item.exercise_id
    const next = { ...run, hidden: [...run.hidden, id] }
    // Out of today's as well, without counting as done.
    let to = at
    while (all[to]?.item.exercise_id === id) to++
    setRun(next)
    clock.current = { gone: 0, last: 0, said: -1 }
    setGone(0); setPhase('ready'); setPaused(false)
    if (to < all.length) { const on = { ...next, at: to }; setRun(on); saveRun(on) }
    else { saveRun(null); void onDid(report(next, next.done.length > 0)); if (next.done.length) setOver(true); else onClose() }
  }
  const skip = () => { let to = at + 1; while (all[to]?.index === step.index) to++; go(to, false) }
  const back = () => {
    const first = all.findIndex((s) => s.index === step.index)
    go(at > first || step.index === 0 ? first : all.findIndex((s) => s.index === step.index - 1), false)
  }

  const movement = figures?.[item.exercise_id]
  const holding = phase === 'go' && !item.reps && !item.own_time && item.role !== 'warm'
  const pace = item.reps ? item.seconds / item.reps * (TWO_A_LOOP.has(item.exercise_id) ? 2 : 1) : 0
  const figure = useMemo(() => {
    if (!movement) return null
    if (holding) return held(movement)
    const shown = shownAs(item, movement)
    return pace && loopLength(shown) ? paced(shown, pace) : shown
  }, [movement, holding, pace, item.gentle, item.exercise_id])

  if (over) {
    const minutes = minutesOf(spent.current)
    const words: Record<RoutineAfter, string> = {
      looser: t({ context: 'how the body feels after', message: 'Looser' }),
      same: t({ context: 'how the body feels after', message: 'The same' }),
      worse: t({ context: 'how the body feels after', message: 'Worse' }),
    }
    return (
      <div className="live-screen routine-play" role="dialog" aria-modal="true" aria-label={t`Loosen up`}>
        <div className="routine-over" data-testid="routine-over">
          <p className="muted">{t`Done · ${minutes} min`}</p>
          <h1>{run.ask}</h1>
          <div className="routine-after" role="radiogroup" aria-label={run.ask}>
            {(['looser', 'same', 'worse'] as const).map((a) => (
              <button key={a} role="radio" aria-checked={after === a} className={`btn secondary block${after === a ? ' on' : ''}`} onClick={() => { setAfter(a); void onDid(report(run, true, a)); if (a !== 'worse') onClose() }}>{words[a]}</button>
            ))}
          </div>
          <p className="routine-next muted" role="status">{after === 'worse' && t`The next one will be gentler.`}</p>
        </div>
        <div className="live-foot"><button className={`btn ${after ? 'primary' : 'ghost'} block live-cta`} onClick={onClose}>{after ? <Trans>Done</Trans> : <Trans>Skip</Trans>}</button></div>
      </div>
    )
  }

  const rep = item.reps ? Math.min(item.reps, Math.floor(gone / (item.seconds / item.reps)) + 1) : 0
  const count = phase === 'go' && item.reps ? rep : Math.max(1, Math.ceil(length - gone))
  const { reps } = item
  const by = run.changed[item.exercise_id] ?? 0
  const own = phase === 'go' && item.own_time
  const side = step.side === 1 ? t`Either side first` : step.side === 2 ? t`Other side` : ''
  const total = run.items.length, place = step.index + 1
  const under = phase === 'ready' ? t`Get ready` : reps ? t`of ${reps}` : t`seconds`
  const { round } = step, { rounds } = item
  const where = [side, rounds > 1 && t`Round ${round} of ${rounds}`].filter(Boolean).join(' · ')
  return (
    <div className="live-screen routine-play" role="dialog" aria-modal="true" aria-label={t`Loosen up`} data-testid="routine-player">
      <div className="live-top">
        <button className="live-round" onClick={leave} aria-label={t`Close`}><Icon name="close" size={20} /></button>
        <span className="live-title">{t`${place} of ${total}`}</span>
        <span className="live-round placeholder" />
      </div>
      <div className="routine-bar" aria-hidden="true">{run.items.map((_, i) => <i key={i} className={i < step.index ? 'done' : i === step.index ? 'on' : ''} />)}</div>
      <div className="routine-stage" onClick={() => setPaused((p) => !p)}>
        <div className="routine-fig">
          {figure && <Figure key={`${at}-${phase}-${holding}`} id={item.exercise_id} movement={figure} bare paused={paused} />}
        </div>
        {/* Said once as each one comes up, not with every number. */}
        <h1 ref={title} tabIndex={-1}>{item.name}</h1>
        <p className="sr-only" aria-live="polite">{[item.name, where, dose({ ...item, rounds: 1, sides: false }), step.side === 2 ? '' : item.how, item.note].filter(Boolean).join('. ')}</p>
        {where && <p className="routine-side">{where}</p>}
        <p className={`routine-note${phase === 'ready' ? ' how' : ''}`}>{phase === 'ready' && step.side !== 2 ? item.how : item.note}</p>
        {own ? <p className="routine-own"><Trans>In your own time</Trans></p> : (
          <p aria-hidden="true" className={`routine-count${phase === 'ready' ? ' wait' : ''}`} data-testid="routine-count"><b>{count}</b><span>{under}</span></p>
        )}
      </div>
      {paused ? (
        <div className="live-foot routine-paused" data-testid="routine-paused">
          <button className="btn primary block live-cta" onClick={() => setPaused(false)}>{t({ context: 'workout card button', message: 'Resume' })}</button>
          <div className="routine-grid">
            {!item.own_time && <button className="btn secondary" disabled={by <= -2} onClick={() => nudge(-1)}><Trans>Make it easier</Trans></button>}
            {!item.own_time && <button className="btn secondary" disabled={by >= 2} onClick={() => nudge(1)}><Trans>Make it harder</Trans></button>}
            <button className="btn secondary" disabled={at === 0} onClick={back}><Trans>Previous</Trans></button>
            <button className="btn secondary" aria-pressed={liked} onClick={like}><Icon name={liked ? 'check' : 'heart'} size={18} /> <Trans>Feels good</Trans></button>
          </div>
          <p className="routine-more" role="status">{run.liked[item.exercise_id] && t`You'll get this one more often.`}</p>
          <div className="routine-links">
            <button className="link-btn" onClick={() => setHowTo(true)}><Trans>How to do it</Trans></button>
            {item.role !== 'practise' && <button className="link-btn" onClick={hide}><Trans>Leave it out from now on</Trans></button>}
          </div>
        </div>
      ) : (
        <div className="live-foot routine-foot">
          <button className="btn ghost live-cta" onClick={skip}><Trans>Skip</Trans></button>
          {own ? <button className="btn primary block live-cta" onClick={() => go(at + 1, true)}><Trans>Done</Trans></button>
            : phase === 'ready' ? <button className="btn secondary block live-cta" onClick={() => { clock.current = { gone: 0, last: 0, said: -1 }; cue.go(); setPhase('go'); setGone(0) }}><Trans>Start now</Trans></button>
            : <button className="btn secondary block live-cta" onClick={() => setPaused(true)}><Trans>Pause</Trans></button>}
        </div>
      )}
      {howTo && <HowToSheet exerciseId={item.exercise_id} name={item.name} as={(m) => shownAs(item, m)} onClose={() => setHowTo(false)} />}
    </div>
  )
}
