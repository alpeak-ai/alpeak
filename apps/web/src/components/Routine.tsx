import { useCallback, useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { changeRoutine, sayRoutine } from '../api'
import type { Movement } from '../figure/skeleton'
import { isoDay } from '../lib/plan'
import { minutesOn, savedRun, steps, type RoutineRun } from '../lib/routine'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Routine as State, RoutineDone, RoutineLimit } from '../types'
import { BodySpots } from './BodySpots'
import { RoutinePlayer } from './RoutinePlayer'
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

const LIMITS = (): Record<RoutineLimit, string> => ({
  no_floor: t`Nothing down on the floor`,
  seated: t`I exercise sitting down`,
  bones: t`I have osteoporosis or weak bones`,
  bendy: t`My joints bend further than most people's`,
  balance: t`I lose my balance easily`,
})

/** How long it is, and what to plan around. */
function RoutineMenu({ state, onSaved, onBack, onClose }: { state: State; onSaved: (s: State) => void; onBack: () => void; onClose: () => void }) {
  const { toast, offline } = useStore()
  const [busy, setBusy] = useState(false)
  const change = (what: Omit<Parameters<typeof changeRoutine>[0], 'day'>) => {
    setBusy(true)
    changeRoutine({ day: isoDay(), ...what }).then(onSaved).catch((e) => toast(errMsg(e), 'error')).finally(() => setBusy(false))
  }
  const { limits } = state
  return (
    <Sheet title={t`Length and what to avoid`} onClose={onClose} onBack={onBack} footer={<button className="btn primary block" onClick={onBack}><Trans>Done</Trans></button>}>
      <h3 className="routine-sub"><Trans>How long each time</Trans></h3>
      <div className="seg routine-minutes" role="radiogroup" aria-label={t`How long each time`}>
        {[3, 5, 8, 10].map((n) => <button key={n} role="radio" aria-checked={state.minutes === n} disabled={busy || offline} className={state.minutes === n ? 'on' : ''} onClick={() => change({ minutes: n })}>{t`${n} min`}</button>)}
      </div>
      <h3 className="routine-sub"><Trans>What to watch out for</Trans></h3>
      <div className="routine-limits">
        {state.asks.map((id) => {
          const on = limits.includes(id)
          return (
            <button key={id} type="button" role="checkbox" aria-checked={on} disabled={busy || offline} className={`routine-limit${on ? ' on' : ''}`} onClick={() => change({ limits: on ? limits.filter((x) => x !== id) : [...limits, id] })}>
              <span className="grow">{LIMITS()[id]}</span>
              <span className="routine-box">{on && <Icon name="check" size={16} />}</span>
            </button>
          )
        })}
      </div>
      {state.hidden > 0 && <button className="btn secondary block" disabled={busy || offline} onClick={() => change({ unhide: true })}><Trans>Bring back the exercises I hid</Trans></button>}
    </Sheet>
  )
}

const runOf = ({ today }: State): RoutineRun => ({ day: today.day, areas: today.areas, ask: today.ask, items: today.items, at: 0, spent: 0, done: [], changed: {}, liked: {}, hidden: [] })
const same = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x))

/** Starting a workout of the mobility programme: where they feel it today (nothing: all
 *  over), as they left it last time, then the exercises one after the other. One left
 *  part-way goes on where it was. */
export function RoutineStart({ state, save, did, onClose }: {
  /** Undefined: still loading. Null: it couldn't be. */
  state: State | null | undefined; save: (s: State) => void; did: (d: RoutineDone) => Promise<void>; onClose: () => void
}) {
  const { offline, toast } = useStore()
  const figures = useFigures()
  const [menu, setMenu] = useState(false)
  const [playing, setPlaying] = useState<RoutineRun | null>(savedRun)
  const [busy, setBusy] = useState(false)
  /** What they tapped here; null: as it was. */
  const [tapped, setTapped] = useState<string[] | null>(null)
  const [worseNow, setWorse] = useState<boolean | null>(null)

  // The first one right after setup, which asked where: straight into it.
  const straight = !playing && !!state?.first && !state.hold && steps(state.today.items).length > 0
  const go = useCallback(() => { if (state) setPlaying(runOf(state)) }, [state])
  useEffect(() => { if (straight) go() }, [straight, go])
  if (straight) return null
  if (playing && steps(playing.items).length > 0) return <RoutinePlayer run={playing} figures={figures} onDid={did} onClose={onClose} />
  if (!state) {
    return (
      <Sheet title={t`Loosen up`} onClose={onClose}>
        {state === null ? <p className="muted"><Trans>Check your connection and try again.</Trans></p> : <div className="skeleton" style={{ height: 300 }} />}
      </Sheet>
    )
  }
  if (menu) return <RoutineMenu state={state} onSaved={save} onBack={() => setMenu(false)} onClose={onClose} />

  const { today, looser, answered } = state
  const areas = tapped ?? today.areas
  const worse = areas.length > 0 && (worseNow ?? today.worse)
  const asBefore = same(areas, today.areas) && worse === today.worse

  async function start() {
    let now = state!
    if (!asBefore) {
      setBusy(true)
      try {
        now = await sayRoutine({ day: isoDay(), areas, worse })
        save(now)
      } catch (e) {
        toast(errMsg(e), 'error')
        return
      } finally {
        setBusy(false)
      }
    }
    setPlaying(runOf(now))
  }

  const minutes = asBefore ? minutesOn(today, state.minutes) : state.minutes
  return (
    <Sheet title={state.hold ? t`Loosen up` : t`Where do you feel it today?`} onClose={onClose} footer={!state.hold && (
      <button className="btn primary block" disabled={busy} data-testid="routine-start" onClick={() => void start()}>
        {t`Start · ${minutes} min`}
      </button>
    )}>
      <div className="routine" data-testid="routine-sheet">
        {state.hold ? <p className="muted">{state.hold}</p> : (
          <>
            <p className="muted"><Trans>Tap where it's stiff or sore.</Trans></p>
            <BodySpots areas={state.areas} on={areas} disabled={busy || offline} onTap={(a) => setTapped(areas.includes(a) ? areas.filter((x) => x !== a) : [...areas, a])} onAll={() => setTapped([])} />
            {areas.length > 0 && !offline && (
              <button type="button" role="checkbox" aria-checked={worse} disabled={busy} className={`routine-worse${worse ? ' on' : ''}`} onClick={() => setWorse(!worse)}><span className="routine-box">{worse && <Icon name="check" size={16} />}</span><Trans>Worse than usual: only gentle moves</Trans></button>
            )}
            {asBefore && today.changed && <p className="routine-changed">{today.changed}</p>}
            {answered >= 4 && looser * 2 > answered && <p className="routine-changed">{t`Looser after ${looser} of the last ${answered}`}</p>}
            {!offline && <button className="link-btn" onClick={() => setMenu(true)}><Trans>Length and what to avoid</Trans></button>}
          </>
        )}
      </div>
    </Sheet>
  )
}
