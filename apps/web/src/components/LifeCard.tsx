import { useState } from 'react'
import { endKeep, sickBetter, startKeep, startSick, undoChange } from '../api'
import { useFeature } from '../lib/features'
import { errMsg } from '../lib/sessionOps'
import { fmtDay, isoDay } from '../lib/plan'
import { useStore } from '../store'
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

/** The actions that start a stretch, for menus: "I'm sick", "Busy weeks ahead". */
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

/** Busy weeks ahead? One sheet, one button. */
export function KeepSheet({ onClose }: { onClose: () => void }) {
  const { plan, replacePlan, toast } = useStore()
  const [busy, setBusy] = useState(false)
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
      title={t`Busy weeks ahead?`}
      onClose={onClose}
      footer={<button className="btn primary block" disabled={busy} onClick={() => void go()}><Trans>Keep what I've built</Trans></button>}
    >
      <p><Trans>One or two short workouts a week, with the main exercises at your usual weights, keep the fitness and strength you've built.</Trans></p>
      <p className="muted"><Trans>Your other workouts become rest days. Go back to full training whenever you like.</Trans></p>
    </Sheet>
  )
}

/** Sick, or keeping what they've built: what it means now, and the one way out. Shown on
 *  Today (in place of the workout while sick) and at the top of the Plan. */
export function LifeCard() {
  const on = useFeature(LIFE_FEATURE)
  const { plan, replacePlan, toast } = useStore()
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
  const better = () => run(async () => {
    const out = await sickBetter(plan.id)
    replacePlan(out.plan)
    const version = out.undo_version
    toast(out.note, 'ok', version != null ? {
      label: t`Undo`,
      run: () => { undoChange(plan.id, version).then(replacePlan).catch((e) => toast(errMsg(e), 'error')) },
    } : undefined)
  })
  const full = () => run(async () => {
    const out = await endKeep(plan.id)
    replacePlan(out.plan)
    toast(out.note)
  })

  if (sick && plan.sick_since) {
    const since = plan.sick_since === isoDay() ? t`Since today` : t`Since ${fmtDay(plan.sick_since, { weekday: 'long' })}`
    return (
      <section className="card upnext life-card sick" data-testid="sick-card">
        <p className="hero-label">{since}</p>
        <h2 className="upnext-title"><Trans>Get well soon</Trans></h2>
        <p className="muted"><Trans>Rest up, your workouts will wait. With a fever or a chesty cough, rest until it's gone.</Trans></p>
        <div className="row-end upnext-actions">
          <button className="btn primary" disabled={busy} onClick={() => void better()}><Trans>I'm feeling better</Trans></button>
        </div>
      </section>
    )
  }
  const n = plan.keep?.per_week ?? 2
  return (
    <section className="card life-card keep" data-testid="keep-card">
      <h3 className="need-title"><Trans>Keeping what you've built</Trans></h3>
      <p className="muted">{plural(n, { one: 'One short workout a week.', other: '# short workouts a week.' })}</p>
      <div className="row-end">
        <button className="btn secondary small" disabled={busy} onClick={() => void full()}><Trans>Back to full training</Trans></button>
      </div>
    </section>
  )
}
