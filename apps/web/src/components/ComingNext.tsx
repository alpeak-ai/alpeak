import { useEffect, useState } from 'react'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { getNextPlan } from '../api'
import type { Movement } from '../figure/skeleton'
import { FigureThumb } from '../figure/Figure'
import { formatNumber, intlLocale } from '../i18n'
import { toTheTop } from '../lib/climb'
import { useFeature } from '../lib/features'
import { addDays, fmtDay, isoDay } from '../lib/plan'
import { useStore } from '../store'
import type { ComingExercise, NextPlanPreview, Plan } from '../types'
import { HowToSheet } from './HowToSheet'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'

/** In a plan's last week: what the next one holds, as things stand
 *  (services/api/app/coach/next_plan.py). Nothing before that, nor when none is coming. */
export function ComingNext({ plan }: { plan: Plan }) {
  const { offline } = useStore()
  const on = useFeature('next_plan_preview')
  const { lastDay } = toTheTop(plan)
  // The server knows when the last week starts; no need to ask it long before.
  const near = on && !offline && !!lastDay && lastDay >= isoDay() && lastDay <= addDays(isoDay(), 7)
  const [next, setNext] = useState<NextPlanPreview | null>(null)
  const [figures, setFigures] = useState<Record<string, Movement>>({})
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!near) return setNext(null)
    let live = true
    getNextPlan(plan.id).then((n) => { if (live) setNext(n) }).catch(() => { /* a look ahead: nothing to show without it */ })
    // The figures load on demand, so the main bundle stays small.
    import('../figure/variants').then((m) => { if (live) setFigures(m.FIGURES) }).catch(() => { /* rows show an icon */ })
    return () => { live = false }
  }, [near, plan.id, plan.version])
  if (!near || !next) return null
  const start = fmtDay(next.first_workout, { weekday: 'long', day: 'numeric', month: 'long' })
  const perWeek = plural(next.workouts_a_week, { one: '# workout a week', other: '# workouts a week' })
  const names = new Intl.ListFormat(intlLocale(), { type: 'conjunction' }).format(next.new.map((e) => e.name))
  // What's new, else the exercise that climbs the most.
  const gain = next.lifts.filter((l) => l.to_kg !== null).sort((a, b) => (b.to_kg! - b.from_kg!) - (a.to_kg! - a.from_kg!))[0]
  const teaser = next.new.length ? { list: next.new, text: t`New: ${names}` }
    : gain ? { list: [gain], text: `${gain.name} · ${formatNumber(gain.from_kg!)} → ${formatNumber(gain.to_kg!)} kg` } : null
  return (
    <>
      <button className="card coming" data-testid="coming-next" onClick={() => setOpen(true)}>
        <span className="coming-main">
          <span className="hero-label"><Trans>Your next plan</Trans></span>
          <span className="coming-title">{t`Starts ${start}`}</span>
          <span className="muted">{[plural(next.weeks, { one: '# week', other: '# weeks' }), perWeek].join(' · ')}</span>
        </span>
        <Icon name="chevron" size={18} />
        {teaser && (
          <span className="coming-new">
            {teaser.list.map((e) => <span key={e.exercise_id} className="wo-thumb" aria-hidden="true"><Thumb id={e.exercise_id} figures={figures} /></span>)}
            <span className="coming-names">{teaser.text}</span>
          </span>
        )}
      </button>
      {open && <ComingSheet next={next} start={start} perWeek={perWeek} figures={figures} onClose={() => setOpen(false)} />}
    </>
  )
}

function Thumb({ id, figures }: { id: string; figures: Record<string, Movement> }) {
  return figures[id] ? <FigureThumb id={id} movement={figures[id]} /> : <Icon name="dumbbell" size={20} />
}

function ComingSheet({ next, start, perWeek, figures, onClose }: {
  next: NextPlanPreview; start: string; perWeek: string; figures: Record<string, Movement>; onClose: () => void
}) {
  const { setCoachStarter, setTab } = useStore()
  const [howTo, setHowTo] = useState<{ exercise_id: string; name: string } | null>(null)
  if (howTo) return <HowToSheet exerciseId={howTo.exercise_id} name={howTo.name} onBack={() => setHowTo(null)} onClose={onClose} />
  const { minutes, hard_until: top } = next
  const climbs = next.lifts.some((l) => l.to_kg !== null)
  return (
    <Sheet title={t`Your next plan`} onClose={onClose} footer={
      <button className="btn primary block" onClick={() => { onClose(); setCoachStarter(t`In my next plan, I'd like `); setTab('coach') }}><Trans>Ask the coach to change it</Trans></button>
    }>
      <div className="coming-sheet" data-testid="coming-sheet">
        <p className="summit-big">{t`Starts ${start}`}</p>
        <p>{next.title}</p>
        <p className="muted">{minutes ? `${perWeek} · ${t`~${minutes} min`}` : perWeek}</p>
        {next.new.length > 0 && (
          <section>
            <h3>{plural(next.new.length, { one: 'New exercise', other: 'New exercises' })}</h3>
            {next.new.map((e) => <Row key={e.exercise_id} e={e} figures={figures} onOpen={() => setHowTo(e)} />)}
          </section>
        )}
        {next.lifts.length > 0 && (
          <section>
            <h3><Trans>Main exercises you keep</Trans></h3>
            {climbs && <p className="muted">{top < next.weeks ? t`Your weights go up from the first workout to week ${top}, then comes a lighter week.` : t`Your weights go up from the first workout to week ${top}.`}</p>}
            {next.lifts.map((l) => <Row key={l.exercise_id} e={l} figures={figures} onOpen={() => setHowTo(l)} />)}
          </section>
        )}
        {next.because.length > 0 && (
          <section>
            <h3><Trans>What's different</Trans></h3>
            {next.because.map((line) => <p key={line}>{line}</p>)}
          </section>
        )}
        <p className="sub"><Trans>It can still change a little with this week's workouts.</Trans></p>
      </div>
    </Sheet>
  )
}

/** An exercise of the next plan, with its weights; a tap shows how it's done. */
function Row({ e, figures, onOpen }: { e: ComingExercise & Partial<NextPlanPreview['lifts'][number]>; figures: Record<string, Movement>; onOpen: () => void }) {
  const from = e.from_kg !== null && formatNumber(e.from_kg)
  const to = e.to_kg != null && formatNumber(e.to_kg)
  const unit = e.each ? t`kg each` : t`kg`
  return (
    <button className="wo-row" onClick={onOpen}>
      <span className="wo-thumb"><Thumb id={e.exercise_id} figures={figures} /></span>
      <span className="wo-main"><span className="ex-title">{e.name}</span></span>
      {from && (
        <span className="coming-gain num">
          {to ? <span role="img" aria-label={t`from ${from} to ${to} kg`}>{from} → <b>{to}</b> {unit}</span> : <span>{from} {unit}</span>}
          {!to && <small><Trans>to start</Trans></small>}
        </span>
      )}
      <Icon name="chevron" size={16} className="wo-chev" />
    </button>
  )
}
