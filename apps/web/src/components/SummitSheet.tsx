import { plural, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { fmtDay, planWeeks } from '../lib/plan'
import { toTheTop, workoutsDone } from '../lib/climb'
import type { Plan } from '../types'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'

/** The flag at the top of the plan's mountain: the top is finishing the programme, so this
 *  says how many workouts are left to it. The same for every goal. */
export function SummitSheet({ plan, onClose, onWeek }: { plan: Plan; onClose: () => void; onWeek: (ordinal: number) => void }) {
  const weeks = planWeeks(plan)
  const last = weeks[weeks.length - 1]
  if (!last) return null
  const top = toTheTop(plan)
  const done = workoutsDone(plan)
  return (
    <Sheet title={t`The top`} onClose={onClose}>
      <div className="summit" data-testid="summit-sheet">
        <Icon name="mountain" size={28} />
        {top.reached ? (
          <>
            <p className="summit-big"><Trans>You reached the top</Trans></p>
            <p className="sub">{plural(done, { one: '# workout done in this programme.', other: '# workouts done in this programme.' })}</p>
          </>
        ) : (
          <>
            <p className="summit-big">{plural(top.left, { one: '# workout to the top', other: '# workouts to the top' })}</p>
            <p className="sub">
              {top.lastDay ? t`Your last workout of this programme, ${fmtDay(top.lastDay, { weekday: 'long', day: 'numeric', month: 'long' })}.` : t`Your last workout of this programme.`}
            </p>
          </>
        )}
        <button className="btn ghost small" onClick={() => { onClose(); onWeek(last.ordinal) }}><Trans>See the last week</Trans></button>
      </div>
    </Sheet>
  )
}
