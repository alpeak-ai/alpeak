import { useState } from 'react'
import type { MessageDescriptor } from '@lingui/core'
import { msg, plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { i18n, intlLocale } from '../i18n'
import { useBack } from '../lib/back'
import { planProgress, toTheTop } from '../lib/climb'
import { addDays, fmtDay } from '../lib/plan'
import { useStore } from '../store'
import type { BodyArea, MomentResult, Plan, Progress, ProgressMoment } from '../types'
import { Peak } from './Peak'
import { Icon } from './ui/Icon'

const AREA: Record<BodyArea, { name: MessageDescriptor; inList: MessageDescriptor }> = {
  legs: { name: msg`Legs`, inList: msg({ message: 'legs', context: 'body part in a list' }) },
  back: { name: msg({ message: 'Back', context: 'body part' }), inList: msg({ message: 'back', context: 'body part in a list' }) },
  chest: { name: msg`Chest`, inList: msg({ message: 'chest', context: 'body part in a list' }) },
  shoulders: { name: msg`Shoulders`, inList: msg({ message: 'shoulders', context: 'body part in a list' }) },
  arms: { name: msg`Arms`, inList: msg({ message: 'arms', context: 'body part in a list' }) },
  core: { name: msg`Core`, inList: msg({ message: 'core', context: 'body part in a list' }) },
}

const longDay = (d: string) => fmtDay(d, { day: 'numeric', month: 'long' })

// The display font draws the narrow space some languages put before % as nothing.
const pct = (n: number) => `+${(n / 100).toLocaleString(intlLocale(), { style: 'percent' }).replace(/\u202f/g, '\u00a0')}`

/** One change to the workouts ahead: what gets more (or less), and from when. */
function NextLine({ c, today }: { c: MomentResult['changes'][number]; today: string }) {
  const n = c.exercises.length
  const list = (words: string[]) => new Intl.ListFormat(intlLocale(), { type: 'conjunction' }).format(words)
  const what = n === 1 || !c.areas.length ? list(c.exercises) : list(c.areas.map((a) => i18n._(AREA[a].inList)))
  const day = fmtDay(c.since, { weekday: 'long', ...(c.since < addDays(today, 7) ? {} : { day: 'numeric', month: 'long' }) })
  return (
    <div className="moment-change">
      <b>{c.more ? t`Going well: ${what}` : t`A little less: ${what}`}</b>
      <span className="ok-text"><Icon name="check" size={14} /> <span>{c.more
        ? plural(n, { one: `Added to your plan: 1 more set, starting ${day}`, other: `Added to your plan: 1 more set of each, starting ${day}` })
        : plural(n, { one: `Changed in your plan: 1 set fewer, starting ${day}`, other: `Changed in your plan: 1 set fewer of each, starting ${day}` })}</span></span>
      {n > 1 && c.areas.length > 0 && <small>{n <= 3 ? list(c.exercises) : plural(n, { other: '# exercises' })}</small>}
    </div>
  )
}

/** How far they've come: what training brought since the first workout, for any goal, and
 *  what comes next because of it. Opens by itself about once a month after a workout, and
 *  from "Your progress" (services/api/app/coach/progress_moment.py). */
export function MomentScreen({ p, moment, next, onClose, onLifts, onUndo }: {
  p: Progress
  moment: ProgressMoment
  /** What it just put in the plan; without a plan once undone. */
  next: MomentResult | null
  onClose: () => void
  onLifts: () => void
  onUndo: (plan: Plan) => Promise<void>
}) {
  const { plan } = useStore()
  const [busy, setBusy] = useState(false)
  useBack({ back: onClose, close: onClose })
  const { hours } = moment
  const weeks = p.weeks_in_a_row ?? 0
  const top = plan ? toTheTop(plan) : null
  const ahead = plan && top?.lastDay && !top.reached && top.lastDay > p.as_of ? planProgress(plan).open.length : 0
  // Never so close to either end that the days' labels touch.
  const climbed = ahead ? Math.min(0.8, Math.max(0.25, p.workouts / (p.workouts + ahead))) : 1
  const most = Math.max(...moment.areas.map((a) => a.percent))
  const undoable = next?.plan && plan?.version === next.plan.version ? next.plan : null
  return (
    <div className="live-screen on-peak moment" role="dialog" aria-modal="true" aria-label={t`You've come a long way!`} data-testid="progress-moment">
      <div className="live-body">
        <Peak draw climbed={climbed} label={t`Today`} start={longDay(moment.since)} top={ahead && top?.lastDay ? t`Ends ${longDay(top.lastDay)}` : undefined} head={null}>
          <h1 className="peak-title"><Trans>You've come a long way!</Trans></h1>
          <div className="live-stats">
            <div><b>{p.workouts}</b><small>{plural(p.workouts, { one: 'workout done', other: 'workouts done' })}</small></div>
            {hours > 0 && <div><b>{t`${hours} h`}</b><small>{t`of training`}</small></div>}
            {weeks > 1 && <div><b>{weeks}</b><small>{plural(weeks, { one: 'week in a row', other: 'weeks in a row' })}</small></div>}
          </div>
          <h2>{t`Your strength since ${longDay(moment.since)}`}</h2>
          <ul className="moment-areas">
            {moment.areas.map(({ area, percent }) => (
              <li key={area}>
                <span>{i18n._(AREA[area].name)}</span>
                <span className="moment-bar" aria-hidden="true"><i style={{ width: `${(percent / most) * 45}%` }} /></span>
                <b className="num">{pct(percent)}</b>
              </li>
            ))}
          </ul>
          {!!next?.changes.length && (
            <section className="moment-next" data-testid="moment-next">
              {undoable && (
                <button className="link-btn" disabled={busy} onClick={() => { setBusy(true); void onUndo(undoable).finally(() => setBusy(false)) }}><Trans>Undo</Trans></button>
              )}
              {next.plan ? next.changes.map((c) => <NextLine key={String(c.more)} c={c} today={p.as_of} />) : <p><Trans>Your plan is back as it was.</Trans></p>}
            </section>
          )}
        </Peak>
      </div>
      <div className="live-foot live-foot-row">
        <button className="live-cta quiet" onClick={onLifts}>{t`Progress by exercise`}</button>
        <button className="live-cta" onClick={onClose}>{t({ message: 'Done', context: 'closes a screen' })}</button>
      </div>
    </div>
  )
}
