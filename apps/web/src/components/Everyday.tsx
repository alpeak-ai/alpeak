import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { useCallback, useEffect, useState } from 'react'
import { getEveryday, rateEveryday } from '../api'
import { i18n } from '../i18n'
import { useFeature } from '../lib/features'
import { fmtDay } from '../lib/plan'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Everyday } from '../types'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'

/** Progress in everyday life (app/coach/everyday.py, switch `everyday`): up to two things
 *  they want to feel, rated by them after their first workout and near the end of each plan. */
const AREAS: { id: string; label: MessageDescriptor }[] = [
  { id: 'stairs', label: msg`Climbing stairs` },
  { id: 'carrying', label: msg`Carrying heavy bags` },
  { id: 'floor', label: msg`Getting up from the floor` },
  { id: 'energy', label: msg`Energy during the day` },
  { id: 'sleep', label: msg({ message: 'Sleep', context: 'everyday life' }) },
  { id: 'back', label: msg`My back` },
  { id: 'mood', label: msg`My mood` },
  { id: 'keeping_up', label: msg`Keeping up with kids or friends` },
]
const MAX = 2
const SCORES: MessageDescriptor[] = [
  msg({ message: 'Bad', context: 'everyday life' }),
  msg({ message: 'Not great', context: 'everyday life' }),
  msg({ message: 'OK', context: 'everyday life' }),
  msg({ message: 'Good', context: 'everyday life' }),
  msg({ message: 'Great', context: 'everyday life' }),
]
const areaName = (id: string) => { const a = AREAS.find((x) => x.id === id); return a ? i18n._(a.label) : id }
const askedAgain = () => t`Your coach keeps it in mind for your workouts, and asks again in a few weeks.`
const scoreWord = (n: number) => i18n._(SCORES[n - 1])

/** The question they put away on this phone ("pick", or "again" after the ratings of a day). */
const LATER_KEY = 'alpeak.everydayLater'

function useEveryday(): [Everyday | null, (e: Everyday) => void] {
  const on = useFeature('everyday')
  const { plan } = useStore()
  const [state, setState] = useState<Everyday | null>(null)
  const version = plan?.version
  useEffect(() => {
    if (!on) { setState(null); return }
    let live = true
    getEveryday().then((r) => { if (live) setState(r) }).catch(() => {})
    return () => { live = false }
  }, [on, version])
  return [state, useCallback((e) => setState(e), [])]
}

/** One question on Today: what they'd like to feel, or how it is now. */
export function EverydayAsk() {
  const [state, setState] = useEveryday()
  const [open, setOpen] = useState(false)
  const [later, setLater] = useState(() => { try { return localStorage.getItem(LATER_KEY) } catch { return null } })
  if (!state?.ask) return null
  const again = state.ask === 'again'
  const key = again ? `again|${state.areas[0]?.ratings.slice(-1)[0]?.day}` : 'pick'
  if (later === key) return null
  const names = state.areas.map((a) => areaName(a.area)).join(' · ')
  return (
    <section className="card compact" data-testid="everyday-ask">
      {again
        ? <><p className="muted"><Trans>You chose to improve</Trans></p><p><b>{names}</b></p><p><Trans>How is it now?</Trans></p></>
        : <><p><Trans>What would you like to improve day to day, like stairs, sleep or energy?</Trans></p><p className="muted small">{askedAgain()}</p></>}
      <div className="row-end">
        <button className="btn secondary" onClick={() => {
          setLater(key)
          try { localStorage.setItem(LATER_KEY, key) } catch { /* storage blocked: asked again next time */ }
        }}><Trans>Not now</Trans></button>
        <button className="btn primary" onClick={() => setOpen(true)}>{again ? t`Answer` : t`Choose`}</button>
      </div>
      {open && <EverydaySheet state={state} onSaved={setState} onClose={() => setOpen(false)} />}
    </section>
  )
}

/** Pick one or two, and say how each is now. */
function EverydaySheet({ state, onSaved, onClose }: { state: Everyday; onSaved: (e: Everyday) => void; onClose: () => void }) {
  const { toast } = useStore()
  const [picked, setPicked] = useState<string[]>(state.areas.map((a) => a.area))
  const [scores, setScores] = useState<Record<string, number>>({})
  const [changing, setChanging] = useState(state.areas.length === 0)
  const [busy, setBusy] = useState(false)
  const ready = picked.length > 0 && picked.every((a) => scores[a])
  const save = async () => {
    setBusy(true)
    try {
      onSaved(await rateEveryday(Object.fromEntries(picked.map((a) => [a, scores[a]]))))
      toast(t`Saved in your progress`)
      onClose()
    } catch (e) {
      toast(errMsg(e), 'error')
      setBusy(false)
    }
  }
  return (
    <Sheet
      title={changing ? t`What would you like to improve?` : t`How is it now?`}
      onClose={onClose}
      footer={<button className="btn primary block" disabled={!ready || busy} onClick={() => void save()}><Trans>Save</Trans></button>}
    >
      <div className="everyday" data-testid="everyday-sheet">
        {changing && (
          <>
            <p className="muted"><Trans>Pick one or two.</Trans></p>
            <div className="flow-pills">
              {AREAS.map((a) => {
                const on = picked.includes(a.id)
                return (
                  <button key={a.id} className={`flow-pill${on ? ' on' : ''}`} aria-pressed={on} disabled={!on && picked.length >= MAX}
                    onClick={() => setPicked((p) => (on ? p.filter((x) => x !== a.id) : [...p, a.id]))}>
                    {i18n._(a.label)}
                  </button>
                )
              })}
            </div>
          </>
        )}
        {picked.length > 0 && changing && <h3 className="pg-h"><Trans>How is it now?</Trans></h3>}
        {picked.map((a) => (
          <div key={a} className="everyday-rate">
            <span>{areaName(a)}</span>
            <div className="flow-seg" role="radiogroup" aria-label={areaName(a)}>
              {SCORES.map((s, i) => (
                <button key={i} role="radio" aria-checked={scores[a] === i + 1} className={scores[a] === i + 1 ? 'on' : ''}
                  onClick={() => setScores((v) => ({ ...v, [a]: i + 1 }))}>{i18n._(s)}</button>
              ))}
            </div>
          </div>
        ))}
        {!changing && <button className="btn secondary" onClick={() => setChanging(true)}><Trans>Change what I'm improving</Trans></button>}
      </div>
    </Sheet>
  )
}

/** The top of Progress: how the things they picked have changed, in their own answers. */
export function EverydayProgress() {
  const [state, setState] = useEveryday()
  const [open, setOpen] = useState(false)
  if (!state) return null
  const date = (day: string) => fmtDay(day, { day: 'numeric', month: 'short' })
  const waiting = state.areas.some((a) => a.ratings.length < 2)
  return (
    <section className="everyday-progress" data-testid="everyday-progress">
      <div className="pg-h-row">
        <h3 className="pg-h"><Trans>Day to day</Trans></h3>
        {state.areas.length > 0 && <button className="btn secondary small" onClick={() => setOpen(true)}><Trans>Answer again</Trans></button>}
      </div>
      {state.areas.length === 0 ? (
        <button className="link-row everyday-pick" onClick={() => setOpen(true)}>
          <span className="grow"><Trans>Pick something you'd like to improve, like stairs, sleep or energy</Trans></span>
          <Icon name="chevron" />
        </button>
      ) : (
        <ul>
          {state.areas.map((a) => {
            const first = a.ratings[0]
            const now = a.ratings[a.ratings.length - 1]
            return (
              <li key={a.area}>
                <span className="pg-name">{areaName(a.area)}</span>
                {now.score > first.score ? <span className="pg-gain"><Trans>Better</Trans></span>
                  : now !== first && now.score === first.score && <span className="pg-gain same"><Trans>Same</Trans></span>}
                <span className="pg-then"><span className="muted small">{date(first.day)}</span>{scoreWord(first.score)}</span>
                {now !== first && <span className="pg-now"><span className="muted small">{date(now.day)}</span><b>{scoreWord(now.score)}</b></span>}
              </li>
            )
          })}
        </ul>
      )}
      {waiting && <p className="muted small">{askedAgain()}</p>}
      {open && <EverydaySheet state={state} onSaved={setState} onClose={() => setOpen(false)} />}
    </section>
  )
}
