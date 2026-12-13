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

/** A week's marker on the climb: how that week went (or what it holds), in workouts and
 *  minutes, and how far up the mountain it takes you. */
export function WeekMarkSheet({ plan, index, onClose, onWeek }: { plan: Plan; index: number; onClose: () => void; onWeek: (ordinal: number) => void }) {
  const weeks = planWeeks(plan)
  const ref = weeks[index]
  if (!ref) return null
  const n = index + 1
  const list = ref.week.sessions
  const done = list.filter((s) => s.status === 'done')
  const open = list.filter((s) => s.status !== 'done' && s.status !== 'skipped')
  const minutes = (xs: typeof list) => Math.round(xs.reduce((m, s) => m + (s.estimated_minutes ?? 0), 0) / 5) * 5
  const all = weeks.flatMap(({ week }) => week.sessions).filter((s) => s.status !== 'skipped')
  const upTo = weeks.slice(0, index + 1).flatMap(({ week }) => week.sessions).filter((s) => s.status !== 'skipped').length
  const pct = all.length ? Math.round((100 * upTo) / all.length) : 0
  const passed = done.length > 0 && open.length === 0
  const started = done.length > 0
  return (
    <Sheet title={t`Week ${n}`} onClose={onClose}>
      <div className="summit" data-testid="week-mark-sheet">
        {passed ? (
          <>
            <p className="summit-big">{t`Week ${n} done!`}</p>
            <p>
              {minutes(done) > 0
                ? plural(done.length, { one: `# workout, about ${minutes(done)} minutes of training.`, other: `# workouts, about ${minutes(done)} minutes of training.` })
                : plural(done.length, { one: '# workout.', other: '# workouts.' })}
            </p>
            <p className="climb-moment-next">{t`That took you ${pct}% of the way up.`}</p>
          </>
        ) : started ? (
          <>
            <p className="summit-big">{plural(open.length, { one: '# workout to go this week', other: '# workouts to go this week' })}</p>
            <p>{plural(done.length, { one: '# already done. Nice work.', other: '# already done. Nice work.' })}</p>
          </>
        ) : (
          <>
            <p className="summit-big">{plural(list.length, { one: '# workout', other: '# workouts' })}</p>
            {minutes(list) > 0 && <p>{t`About ${minutes(list)} minutes of training.`}</p>}
          </>
        )}
        {ref.week.is_deload && <p className="sub">{t`A lighter week, so your body can catch up.`}</p>}
        <button className="btn ghost small" onClick={() => { onClose(); onWeek(ref.ordinal) }}><Trans>See the week</Trans></button>
      </div>
    </Sheet>
  )
}
