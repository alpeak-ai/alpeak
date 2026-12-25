import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { toTheTop, workoutsDone } from '../lib/climb'
import { addDays, fmtDay, isoDay, planWeeks } from '../lib/plan'
import { useStore } from '../store'
import type { Plan } from '../types'
import { ClimbMomentCard } from './ClimbMoment'
import { InviteButton } from './Invite'
import { useMembership } from './Membership'

/** A plan with nothing left to do: well done, and what comes next. The coach builds the next
 *  plan the morning after this one's last day (services/api/app/coach/next_plan.py); past
 *  that day it takes a tap, and on Free a membership. */
export function NextPlan({ plan }: { plan: Plan }) {
  const { offline, openSettings, setCoachDraft, setTab } = useStore()
  const [membership] = useMembership(60_000)
  const today = isoDay()
  const { reached, lastDay } = toTheTop(plan)
  const done = workoutsDone(plan)
  const past = !lastDay || lastDay < today
  const comes = membership?.next_plan
  const day = lastDay ? addDays(lastDay, 1) : today
  const weekday = fmtDay(day, { weekday: 'long' })
  const free = membership?.tier === 'free'
  const next = !comes || past ? (free && reached ? t`That was the last workout of your plan.` : undefined)
    : day === addDays(today, 1) ? t`That's your plan finished! Your coach has your next plan ready tomorrow, built on what you just did.`
    : t`That's your plan finished! Your coach has your next plan ready on ${weekday}, built on what you just did.`
  const action = comes && past && !offline ? (
    <button className="btn primary block" onClick={() => { setCoachDraft(t`Build my next plan`); setTab('coach') }}><Trans>Build my next plan</Trans></button>
  ) : free ? (
    <>
      <p className="muted"><Trans>Everything you did stays here. With a membership, your coach builds your next plan from it.</Trans></p>
      <button className="btn primary block" onClick={() => openSettings('membership')}><Trans>See membership</Trans></button>
    </>
  ) : null
  if (reached && done > 0) {
    return (
      <div data-testid="next-plan">
        <ClimbMomentCard m={{ kind: 'top', done, left: 0, weeks: planWeeks(plan).length }} next={next}>{action}<InviteButton /></ClimbMomentCard>
      </div>
    )
  }
  return (
    <section className="card upnext rest" data-testid="next-plan">
      <h2 className="upnext-title"><Trans>Your plan has ended</Trans></h2>
      {next ? <p className="muted">{next}</p> : comes && <p className="muted"><Trans>Ready for the next one? Your coach builds it from the workouts you did.</Trans></p>}
      {action}
    </section>
  )
}
