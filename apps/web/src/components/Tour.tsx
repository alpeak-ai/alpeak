import { useEffect, useRef, useState } from 'react'
import { useStore } from '../store'
import type { Tab } from '../store'

/** One stop of the tour: the tab it opens and what it says about it. */
export const TOUR_STEPS: { tab: Tab; title: string; text: string }[] = [
  {
    tab: 'plan',
    title: 'Your plan',
    text: 'Every week of training, by date. Tap a workout to see its exercises, or "Why this plan?" to see why it looks the way it does.',
  },
  {
    tab: 'today',
    title: 'Today',
    text: 'Your next workout and your week at a glance. When you finish a workout, log it here and the next ones adjust.',
  },
  {
    tab: 'coach',
    title: 'Your coach',
    text: 'Ask anything, or say how you feel: sore, short on time, away for a few days. The coach suggests changes and you choose what to keep.',
  },
  {
    tab: 'profile',
    title: 'Profile',
    text: 'Your goals, schedule, equipment and anything to look after. Under Level, pick what you can already do, like push-ups or pull-ups, so your workouts start at the right step.',
  },
  {
    tab: 'settings',
    title: 'Settings',
    text: 'Connect a health app, manage your data, and come back to this tour any time.',
  },
]

/** The first-run tour: a card above the tab bar that opens each tab in turn, with the tab
 *  it talks about lit up. Skip or Done ends it (remembered on the server); Settings
 *  replays it. Taps on the screen behind are blocked while it shows. */
export function Tour() {
  const { setTab, endTour, tab } = useStore()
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
        <p className="tour-count">{step + 1} of {TOUR_STEPS.length}</p>
        <h2 id="tour-title">{s.title}</h2>
        <p id="tour-text" className="muted">{s.text}</p>
        <div className="tour-dots" aria-hidden="true">
          {TOUR_STEPS.map((x, i) => <span key={x.tab} className={i === step ? 'on' : ''} />)}
        </div>
        <div className="tour-actions">
          {last ? <span /> : <button className="btn ghost" onClick={() => done.current()}>Skip</button>}
          <div className="tour-nav">
            {step > 0 && <button className="btn secondary" onClick={() => setStep(step - 1)}>Back</button>}
            <button ref={nextBtn} className="btn primary" onClick={() => (last ? done.current() : setStep(step + 1))}>
              {last ? 'Done' : 'Next'}
            </button>
          </div>
        </div>
      </section>
    </>
  )
}
