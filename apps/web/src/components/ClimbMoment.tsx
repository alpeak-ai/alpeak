import type { ReactNode } from 'react'
import { plural, t } from '@lingui/core/macro'
import type { ClimbMoment as Moment } from '../lib/climb'

/** What a moment on the climb says: what they reached, and the numbers. Facts only, no pep
 *  talk. */
export function momentWords(m: Moment): { title: string; line: string } {
  const { done, left } = m
  const sofar = () => [
    plural(done, { one: '# workout done', other: '# workouts done' }),
    plural(left, { one: '# to go', other: '# to go' }),
  ].join(' · ')
  switch (m.kind) {
    case 'top':
      return {
        title: t`You made it to the top!`,
        line: plural(m.weeks, { one: `${done} workouts in # week.`, other: `${done} workouts in # weeks.` }),
      }
    case 'last_stretch':
      return {
        title: t`Last stretch!`,
        line: plural(m.left, { one: 'The top is right there: # workout to go.', other: 'The top is right there: # workouts to go.' }),
      }
    case 'halfway':
      return { title: t`Halfway up!`, line: sofar() }
    case 'first_week':
      return { title: t`First week done!`, line: sofar() }
  }
}

/** The moment, as it shows on the workout summary; `next` says what comes after it, when
 *  that's known. */
export function ClimbMomentCard({ m, next, children }: { m: Moment; next?: string; children?: ReactNode }) {
  const w = momentWords(m)
  return (
    <section className={`climb-moment ${m.kind}`} data-testid="climb-moment">
      <svg viewBox="0 0 64 36" className="climb-moment-peak" aria-hidden="true">
        <path d="M2 34 L22 14 L28 19 L38 6 L62 34 Z" className="land" />
        <path d="M33 12 L38 6 L43 12 L40 11 L38 13 L36 11 Z" className="snow" />
        <path d="M38 6 V-6 l7 3 l-7 3" className="flag" />
      </svg>
      <h2>{w.title}</h2>
      <p>{w.line}</p>
      {next && <p className="climb-moment-next">{next}</p>}
      {children}
    </section>
  )
}
