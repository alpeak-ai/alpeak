import { useEffect, useState } from 'react'
import { endKeep, keepOffer, pickPlanUp, sickBetter, startKeep, startSick, undoChange } from '../api'
import { useFeature } from '../lib/features'
import { errMsg } from '../lib/sessionOps'
import { planOver } from '../lib/climb'
import { awayFrom, fmtDay, isoDay } from '../lib/plan'
import { useStore } from '../store'
import type { LifeChange } from '../api'
import type { Plan } from '../types'
import { Sheet } from './ui/Sheet'
import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

/** Sick and busy stretches (services/api/app/coach/life_stretch.py), behind the switch
 *  `life_stretches`. The state rides on the plan. */
export const LIFE_FEATURE = 'life_stretches'

/** Sick now: said so, and no workout done since (doing one means they're back). */
export function isSick(plan: Plan | null): boolean {
  const since = plan?.sick_since
  if (!plan || !since) return false
  return !plan.blocks.some((b) => b.weeks.some((w) => w.sessions.some((s) => s.status === 'done' && s.date >= since)))
}

/** The actions that start a stretch, for menus: "I'm sick", "Busy for a few weeks". */
export function useLifeActions(): {
  on: boolean
  sick: boolean
  keeping: boolean
  sayingSick: () => Promise<void>
  keepSheet: boolean
  openKeep: () => void
  closeKeep: () => void
} {
  const on = useFeature(LIFE_FEATURE)
  const { plan, replacePlan, toast } = useStore()
  const [keepSheet, setKeepSheet] = useState(false)
  const sayingSick = async () => {
    if (!plan) return
    try {
      replacePlan((await startSick(plan.id)).plan)
    } catch (e) {
      toast(errMsg(e), 'error')
    }
  }
  return {
    on, sick: isSick(plan), keeping: !!plan?.keep, sayingSick,
    keepSheet, openKeep: () => setKeepSheet(true), closeKeep: () => setKeepSheet(false),
  }
}

/** Busy for a few weeks? One sheet, one button, the exact number of workouts kept. */
export function KeepSheet({ onClose }: { onClose: () => void }) {
  const { plan, replacePlan, toast } = useStore()
  const [busy, setBusy] = useState(false)
  const [perWeek, setPerWeek] = useState<number | null>(null)
  useEffect(() => {
    if (plan) keepOffer(plan.id).then((o) => setPerWeek(o.per_week)).catch(() => setPerWeek(null))
  }, [plan?.id])
  const go = async () => {
    if (!plan) return
    setBusy(true)
    try {
      const out = await startKeep(plan.id)
      replacePlan(out.plan)
      toast(out.note)
      onClose()
    } catch (e) {
      toast(errMsg(e), 'error')
      setBusy(false)
    }
  }
  return (
    <Sheet
      title={t`Busy for a few weeks?`}
      onClose={onClose}
      footer={<button className="btn primary block" disabled={busy || perWeek == null} onClick={() => void go()}><Trans>Train less for now</Trans></button>}
    >
      {perWeek != null && (
        <p>{plural(perWeek, {
          one: 'One short workout a week, with the main exercises at the weights you use now, keeps the fitness and strength you\'ve built.',
          other: '# short workouts a week, with the main exercises at the weights you use now, keep the fitness and strength you\'ve built.',
        })}</p>
      )}
      <p className="muted"><Trans>Your other workouts become rest days. Go back to full training whenever you like.</Trans></p>
    </Sheet>
  )
}

/** Shows a change made to the plan: the new plan, one line, and Undo. */
function useShowChange(): (planId: string, out: LifeChange) => void {
  const { replacePlan, toast } = useStore()
  return (planId, out) => {
    replacePlan(out.plan)
    const version = out.undo_version
    toast(out.note, 'ok', version != null ? {
      label: t`Undo`,
      run: () => { undoChange(planId, version).then(replacePlan).catch((e) => toast(errMsg(e), 'error')) },
    } : undefined)
  }
}

const NOT_BACK = 'alpeak.keepDates'

/** Back after a week or more away (services/api/app/coach/welcome_back.py, switch
 *  `welcome_back`): one tap picks the plan up where they stopped. `away` is null when there
 *  is nothing to offer, or they chose to keep the plan on its dates this time. */
export function useWelcomeBack(): { away: ReturnType<typeof awayFrom>; keepDates: () => void } {
  const on = useFeature('welcome_back')
  const { plan } = useStore()
  const away = on && plan ? awayFrom(plan) : null
  const key = plan && away ? `${plan.id}|${away.since}` : ''
  const [kept, setKept] = useState(() => { try { return localStorage.getItem(NOT_BACK) } catch { return null } })
  return {
    away: away && kept !== key ? away : null,
    keepDates: () => {
      setKept(key)
      try { localStorage.setItem(NOT_BACK, key) } catch { /* storage blocked: asked again next time */ }
    },
  }
}

export function WelcomeBack({ away, onKeepDates }: { away: NonNullable<ReturnType<typeof awayFrom>>; onKeepDates: () => void }) {
  const { plan, toast } = useStore()
  const show = useShowChange()
  const [busy, setBusy] = useState(false)
  if (!plan) return null
  const go = async () => {
    setBusy(true)
    try {
      show(plan.id, await pickPlanUp(plan.id))
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="card upnext life-card" data-testid="welcome-back">
      {away.trained && <p className="hero-label">{plural(away.days, { one: 'Last workout # day ago', other: 'Last workout # days ago' })}</p>}
      <h2 className="upnext-title"><Trans>Welcome back</Trans></h2>
      <p className="muted">{away.moves
        ? t`No need to catch up on the workouts you missed. Start with a short, easier one, and the rest of your plan moves to later dates.`
        : t`No need to catch up on the workouts you missed. Start with a short, easier one.`}</p>
      <button className="btn primary block" disabled={busy} onClick={() => void go()}><Trans>Continue with an easier workout</Trans></button>
      {/* A plan that has ended has no dates to keep: the next plan's card is right below. */}
      {!planOver(plan, isoDay()) && <button className="btn ghost block" disabled={busy} onClick={onKeepDates}>{away.moves ? t`Keep the same dates` : t`Do the planned workout`}</button>}
    </section>
  )
}

/** Sick, or keeping what they've built: what it means now, and the one way out. Shown on
 *  Today (in place of the workout while sick) and at the top of the Plan. */
export function LifeCard() {
  const on = useFeature(LIFE_FEATURE)
  const { plan, replacePlan, toast } = useStore()
  const show = useShowChange()
  const [busy, setBusy] = useState(false)
  if (!on || !plan) return null
  const sick = isSick(plan)
  if (!sick && !plan.keep) return null

  const run = async (fn: () => Promise<void>) => {
    setBusy(true)
    try {
      await fn()
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }
  const better = () => run(async () => show(plan.id, await sickBetter(plan.id)))
  const full = () => run(async () => {
    const out = await endKeep(plan.id)
    replacePlan(out.plan)
    toast(out.note)
  })

  if (sick && plan.sick_since) {
    const since = plan.sick_since === isoDay() ? t`Off sick today` : t`Off sick since ${fmtDay(plan.sick_since, { weekday: 'long' })}`
    return (
      <section className="card upnext life-card sick" data-testid="sick-card">
        <p className="hero-label">{since}</p>
        <h2 className="upnext-title"><Trans>Get well soon</Trans></h2>
        <p className="muted"><Trans>Rest up. Your workouts are on hold until you feel better. With a fever or a deep cough, rest until it's gone.</Trans></p>
        <div className="row-end upnext-actions">
          <button className="btn primary" disabled={busy} onClick={() => void better()}><Trans>I'm feeling better</Trans></button>
        </div>
      </section>
    )
  }
  const n = plan.keep?.per_week ?? 2
  return (
    <section className="card life-card keep" data-testid="keep-card">
      <h3 className="need-title"><Trans>Training less for now</Trans></h3>
      <p className="muted">{plural(n, { one: 'One short workout a week keeps your fitness.', other: '# short workouts a week keep your fitness.' })}</p>
      <div className="row-end">
        <button className="btn secondary small" disabled={busy} onClick={() => void full()}><Trans>Back to full training</Trans></button>
      </div>
    </section>
  )
}
