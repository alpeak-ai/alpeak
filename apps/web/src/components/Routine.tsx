import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { changeRoutine, sayRoutine, stopRoutine } from '../api'
import type { Movement } from '../figure/skeleton'
import { FigureThumb } from '../figure/Figure'
import { isoDay } from '../lib/plan'
import { unlockSound } from '../lib/cue'
import { dropRun, minutesOn, savedRun, steps, type RoutineRun } from '../lib/routine'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Routine as State, RoutineDone, RoutineItem, RoutineLimit } from '../types'
import { BodySpots } from './BodySpots'
import { HowToSheet } from './HowToSheet'
import { RoutinePlayer } from './RoutinePlayer'
import { dose, shownAs } from './routineItem'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import './routine.css'

/** The figures, loaded on demand like the how-to's, so the main bundle stays small. */
function useFigures(): Record<string, Movement> | null {
  const [figures, setFigures] = useState<Record<string, Movement> | null>(null)
  useEffect(() => {
    let live = true
    import('../figure/variants').then((m) => live && setFigures(m.FIGURES)).catch(() => {})
    return () => { live = false }
  }, [])
  return figures
}

function Thumb({ figures, item }: { figures: Record<string, Movement> | null; item: RoutineItem }) {
  const full = figures?.[item.exercise_id]
  const figure = useMemo(() => full && shownAs(item, full), [full, item.gentle]) // eslint-disable-line react-hooks/exhaustive-deps
  return <span className="wo-thumb">{figure ? <FigureThumb id={item.exercise_id} movement={figure} /> : figures && <Icon name="dumbbell" size={20} />}</span>
}

const LIMITS = (): [RoutineLimit, string][] => [
  ['no_floor', t`Nothing down on the floor`],
  ['seated', t`I exercise sitting down`],
  ['bones', t`I have osteoporosis or weak bones`],
  ['bendy', t`My joints bend further than most people's`],
  ['balance', t`I lose my balance easily`],
]

/** Everything in today's routine, each opening its how-to. */
function RoutineSheet({ items, figures, onClose, footer }: { items: RoutineItem[]; figures: Record<string, Movement> | null; onClose: () => void; footer: ReactNode }) {
  const [howTo, setHowTo] = useState<RoutineItem | null>(null)
  if (howTo) return <HowToSheet exerciseId={howTo.exercise_id} name={howTo.name} as={(m) => shownAs(howTo, m)} onClose={onClose} onBack={() => setHowTo(null)}>{howTo.note && <p className="how-to-note">{howTo.note}</p>}</HowToSheet>
  return (
    <Sheet title={t`Loosen up`} onClose={onClose} footer={footer}>
      <div className="routine-rows" data-testid="routine-rows">
        {items.map((i) => (
          <button key={i.exercise_id} className="routine-row" onClick={() => setHowTo(i)}>
            <Thumb figures={figures} item={i} />
            <span className="grow"><b>{i.name}</b><small className="muted">{[dose(i), i.note].filter(Boolean).join(' · ')}</small></span>
            <Icon name="chevron" size={18} />
          </button>
        ))}
      </div>
    </Sheet>
  )
}

/** ⋯ on the card: how long, what to plan around, off. */
function RoutineMenu({ state, onSaved, onClose }: { state: State; onSaved: (s: State) => void; onClose: () => void }) {
  const { toast, offline } = useStore()
  const [busy, setBusy] = useState(false)
  const run = (ask: Promise<State>, then?: () => void) => {
    setBusy(true)
    ask.then((s) => { onSaved(s); then?.() }).catch((e) => toast(errMsg(e), 'error')).finally(() => setBusy(false))
  }
  const change = (what: Omit<Parameters<typeof changeRoutine>[0], 'day'>, then?: () => void) => run(changeRoutine({ day: isoDay(), ...what }), then)
  const { limits } = state
  const off = () => run(stopRoutine(isoDay()), () => {
    onClose()
    toast(t`Taken off Today`, 'ok', { label: t`Undo`, run: () => void changeRoutine({ day: isoDay() }).then(onSaved).catch((e) => toast(errMsg(e), 'error')) })
  })
  return (
    <Sheet title={t`Loosen up`} onClose={onClose} footer={<button className="btn primary block" onClick={onClose}><Trans>Done</Trans></button>}>
      <h3 className="routine-sub"><Trans>How long</Trans></h3>
      <div className="seg routine-minutes" role="radiogroup" aria-label={t`How long`}>
        {[3, 5, 8, 10].map((n) => <button key={n} role="radio" aria-checked={state.minutes === n} disabled={busy || offline} className={state.minutes === n ? 'on' : ''} onClick={() => change({ minutes: n })}>{t`${n} min`}</button>)}
      </div>
      <h3 className="routine-sub"><Trans>Good to know</Trans></h3>
      <div className="routine-limits">
        {LIMITS().map(([id, label]) => {
          const on = limits.includes(id)
          return (
            <button key={id} type="button" role="checkbox" aria-checked={on} disabled={busy || offline} className={`routine-limit${on ? ' on' : ''}`} onClick={() => change({ limits: on ? limits.filter((x) => x !== id) : [...limits, id] })}>
              <span className="grow">{label}</span>
              <span className="routine-box">{on && <Icon name="check" size={16} />}</span>
            </button>
          )
        })}
      </div>
      {state.hidden > 0 && <button className="btn secondary block" disabled={busy || offline} onClick={() => change({ unhide: true }, onClose)}><Trans>Bring back the exercises I hid</Trans></button>}
      <button className="btn ghost block" disabled={busy || offline} onClick={off}><Trans>Take it off Today</Trans></button>
    </Sheet>
  )
}

const same = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x))

/** A few minutes for wherever they feel it: tap the spot, or nothing for all over, and start.
 *  From the second time on it remembers, and starting is one tap. */
export function RoutineCard({ state, save: keep, did, workoutOpen, onEased }: {
  state: State; save: (s: State) => void; did: (d: RoutineDone) => Promise<void>
  /** Today has a workout still to do. */
  workoutOpen: boolean
  /** Today's workout was made easier too; null: it's back as it was. */
  onEased: (e: { note: string; version: number } | null) => void
}) {
  const { offline, toast, replacePlan } = useStore()
  const figures = useFigures()
  const { today } = state
  const [open, setOpen] = useState<'menu' | 'list' | null>(null)
  const [playing, setPlaying] = useState<RoutineRun | null>(null)
  const [busy, setBusy] = useState(false)
  /** The spots being tapped; null when it's the ones it remembers. */
  const [tapped, setTapped] = useState<string[] | null>(state.started ? null : today.areas)
  const areas = tapped ?? today.areas

  /** The routine is another one now: what was left part-way counts for what it was. */
  const save = (next: State) => {
    keep(next)
    const left = dropRun()
    if (left) void did(left)
  }
  /** Where they feel it, and whether it's worse than usual, sent. */
  async function say(worse: boolean): Promise<State | null> {
    setBusy(true)
    try {
      const next = await sayRoutine({ day: isoDay(), areas, worse })
      save(next)
      // Put back as it was: the workout's own note goes too.
      if (next.plan) { replacePlan(next.plan); if (!next.note) onEased(null) }
      if (next.note && next.undo_version != null) onEased({ note: next.note, version: next.undo_version })
      else if (next.note) toast(next.note)
      return next
    } catch (e) {
      toast(errMsg(e), 'error')
      return null
    } finally {
      setBusy(false)
    }
  }
  const run = today.finished ? null : savedRun()
  const play = (r: RoutineRun) => { setTapped(null); setOpen(null); setPlaying(r) }
  async function start() {
    // Browsers only play sound once a tap allowed it.
    unlockSound()
    if (run && same(areas, run.areas)) { play(run); return }
    const now = same(areas, today.areas) ? state : await say(today.worse && areas.length > 0)
    if (now) play({ day: now.today.day, areas: now.today.areas, ask: now.today.ask, items: now.today.items, at: 0, spent: 0, done: [], changed: {}, liked: {}, hidden: [] })
  }

  const minutes = minutesOn(today, state.minutes)
  const go = (
    <button className="btn primary block" disabled={busy} data-testid="routine-start" onClick={() => void start()}>
      {run && same(areas, run.areas) ? t({ context: 'workout card button', message: 'Resume' }) : t`Start · ${minutes} min`}
    </button>
  )
  const where = state.areas.filter((a) => areas.includes(a.id)).map((a) => a.name).join(', ') || t`All over`
  const worse = areas.length > 0 && !offline && (
    <button type="button" role="checkbox" aria-checked={today.worse} disabled={busy} className={`routine-worse${today.worse ? ' on' : ''}`} onClick={() => void say(!today.worse)}><span className="routine-box">{today.worse && <Icon name="check" size={16} />}</span><Trans>Worse than usual, go easier today</Trans></button>
  )
  const { looser, answered } = state
  const choosing = !!tapped && !state.hold
  const done = today.finished && !choosing
  return (
    <section className={`card routine${done ? ' done' : ''}`} data-testid="routine-card">
      <div className="upnext-row">
        <div className="grow">
          <h2 className="upnext-title"><Trans>Loosen up</Trans></h2>
          <p className="muted">{choosing && !areas.length ? t`${minutes} minutes for your whole body, or tap the spot that needs it.` : done ? `${t`Done · ${today.minutes} min`} · ${where}` : `${where} · ${t`${minutes} min`}`}</p>
        </div>
        <button className="icon-btn" disabled={offline} onClick={() => setOpen('menu')} aria-label={t`Routine options`}><Icon name="more" /></button>
      </div>
      {state.hold && <p className="muted">{state.hold}</p>}
      {!state.hold && !done && (
        <>
          {!choosing && (
            <button className="routine-strip" onClick={() => setOpen('list')} aria-label={t`See what's in it`}>
              {today.items.slice(0, 4).map((i) => <Thumb key={i.exercise_id} figures={figures} item={i} />)}
              {today.items.length > 4 && <span className="routine-plus">+{today.items.length - 4}</span>}
              <Icon name="chevron" size={18} />
            </button>
          )}
          {today.changed && same(areas, today.areas) && <p className="routine-changed" role="status">{today.changed}</p>}
          {today.eased && workoutOpen && <p className="routine-changed"><Trans>Today's workout goes easier on it too.</Trans></p>}
          {go}
          {choosing && <BodySpots areas={state.areas} on={areas} disabled={busy} onTap={(a) => setTapped(areas.includes(a) ? areas.filter((x) => x !== a) : [...areas, a])} />}
          {choosing && worse}
        </>
      )}
      {done && answered >= 4 && looser * 2 > answered && <p className="routine-changed">{t`Looser after ${looser} of the last ${answered}`}</p>}
      {!choosing && !state.hold && (
        <div className="routine-below">
          {!done && worse}
          {!offline && <button className="link-btn" disabled={busy} onClick={() => setTapped(today.areas)}>{done ? <Trans>Do another one</Trans> : <Trans>Choose another spot</Trans>}</button>}
        </div>
      )}
      {open === 'menu' && <RoutineMenu state={state} onSaved={save} onClose={() => setOpen(null)} />}
      {open === 'list' && <RoutineSheet items={run?.items ?? today.items} figures={figures} onClose={() => setOpen(null)} footer={go} />}
      {playing && steps(playing.items).length > 0 && (
        <RoutinePlayer run={playing} figures={figures} onDid={did} onClose={() => setPlaying(null)} />
      )}
    </section>
  )
}
