import { useEffect, useRef, useState } from 'react'
import { useStore } from '../store'
import type { Tab } from '../store'
import { msg } from '@lingui/core/macro'
import type { MessageDescriptor } from '@lingui/core'
import { Trans, useLingui } from '@lingui/react/macro'

/** One stop of the tour: the tab it opens and what it says about it. */
export const TOUR_STEPS: { tab: Tab; title: MessageDescriptor; text: MessageDescriptor }[] = [
  {
    tab: 'plan',
    title: msg`Your plan`,
    text: msg`Every week of training, by date. Tap a workout to see its exercises, or "Why this plan?" to see why it looks the way it does.`,
  },
  {
    tab: 'today',
    title: msg`Today`,
    text: msg`Your next workout and your week at a glance. When you finish a workout, log it here and the next ones adjust.`,
  },
  {
    tab: 'coach',
    title: msg`Your coach`,
    text: msg`Ask anything, or say how you feel: sore, short on time, away for a few days. The coach suggests changes and you choose what to keep.`,
  },
  {
    tab: 'profile',
    title: msg`Profile`,
    text: msg`Your goals, schedule, equipment and anything to look after. Under Level, pick what you can already do, like push-ups or pull-ups, so your workouts start at the right step.`,
  },
  {
    tab: 'settings',
    title: msg`Settings`,
    text: msg`Connect a health app, manage your data, and come back to this tour any time.`,
  },
]

/** The first-run tour: a card above the tab bar that opens each tab in turn, with the tab
 *  it talks about lit up. Skip or Done ends it (remembered on the server); Settings
 *  replays it. Taps on the screen behind are blocked while it shows. */
export function Tour() {
  const { setTab, endTour, tab } = useStore()
  const { t, i18n } = useLingui()
  const [step, setStep] = useState(0)
  // Where the athlete was when it opened: Done takes them back there.
  const from = useRef<Tab>(tab)
  const nextBtn = useRef<HTMLButtonElement>(null)
  const s = TOUR_STEPS[step]
  const last = step === TOUR_STEPS.length - 1

  useEffect(() => {
    setTab(s.tab)
    window.scrollTo({ top: 0 })
    nextBtn.current?.focus()
  }, [s.tab, setTab])

  // Skip, Done and Escape all end it where it started.
  const done = useRef(() => {})
  done.current = () => {
    endTour()
    setTab(from.current)
  }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && done.current()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  return (
    <>
      <div className="tour-backdrop" aria-hidden="true" />
      <section className="tour-card" role="dialog" aria-modal="true" aria-labelledby="tour-title" aria-describedby="tour-text">
        <p className="tour-count">{t`${step + 1} of ${TOUR_STEPS.length}`}</p>
        <h2 id="tour-title">{i18n._(s.title)}</h2>
        <p id="tour-text" className="muted">{i18n._(s.text)}</p>
        <div className="tour-dots" aria-hidden="true">
          {TOUR_STEPS.map((x, i) => <span key={x.tab} className={i === step ? 'on' : ''} />)}
        </div>
        <div className="tour-actions">
          {last ? <span /> : <button className="btn ghost" onClick={() => done.current()}><Trans>Skip</Trans></button>}
          <div className="tour-nav">
            {step > 0 && <button className="btn secondary" onClick={() => setStep(step - 1)}><Trans>Back</Trans></button>}
            <button ref={nextBtn} className="btn primary" onClick={() => (last ? done.current() : setStep(step + 1))}>
              {last ? t`Done` : t`Next`}
            </button>
          </div>
        </div>
      </section>
    </>
  )
}
