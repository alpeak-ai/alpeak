import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { fmtDay, planWeeks } from '../lib/plan'
import { toTheTop, workoutsDone } from '../lib/climb'
import type { Plan } from '../types'
import { Sheet } from './ui/Sheet'
import { momentWords } from './ClimbMoment'

/** The flag at the top of the plan's mountain: the top is finishing the programme. On the
 *  way, how far it still is in workouts; once there, a real well done. The same for every goal. */
export function SummitSheet({ plan, onClose, onWeek }: { plan: Plan; onClose: () => void; onWeek: (ordinal: number) => void }) {
  const weeks = planWeeks(plan)
  const last = weeks[weeks.length - 1]
  if (!last) return null
  const top = toTheTop(plan)
  const done = workoutsDone(plan)
  const counted = done + top.left
  const words = top.reached ? momentWords({ kind: 'top', done, left: 0, weeks: weeks.length }) : null
  return (
    <Sheet title={t`The top`} onClose={onClose}>
      <div className={`summit${top.reached ? ' reached' : ''}`} data-testid="summit-sheet">
        <svg viewBox="0 0 64 36" className="climb-moment-peak" aria-hidden="true">
          <path d="M2 34 L22 14 L28 19 L38 6 L62 34 Z" className="land" />
          <path d="M33 12 L38 6 L43 12 L40 11 L38 13 L36 11 Z" className="snow" />
          <path d="M38 6 V-6 l7 3 l-7 3" className="flag" />
        </svg>
        {words ? (
          <>
            <p className="summit-big">{words.title}</p>
            <p>{words.line}</p>
            <p className="climb-moment-next">{words.next}</p>
          </>
        ) : (
          <>
            <p className="summit-big">{plural(top.left, { one: '# workout to the top', other: '# workouts to the top' })}</p>
            {done > 0 && done >= counted / 2 && <p>{t`You're past halfway. The view is getting good.`}</p>}
            <p className="sub">
              {top.lastDay ? t`Your last workout of this programme, ${fmtDay(top.lastDay, { weekday: 'long', day: 'numeric', month: 'long' })}.` : t`Your last workout of this programme.`}
            </p>
            <button className="btn ghost small" onClick={() => { onClose(); onWeek(last.ordinal) }}><Trans>See the last week</Trans></button>
          </>
        )}
      </div>
    </Sheet>
  )
}
