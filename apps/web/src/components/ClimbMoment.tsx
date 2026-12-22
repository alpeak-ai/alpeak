import type { ReactNode } from 'react'
import { plural, t } from '@lingui/core/macro'
import type { ClimbMoment as Moment } from '../lib/climb'

/** What a moment on the climb says: a real "well done", in a few words, and what comes next. */
export function momentWords(m: Moment): { title: string; line: string; next?: string } {
  switch (m.kind) {
    case 'top':
      return {
        title: t`You made it to the top!`,
        line: plural(m.weeks, {
          one: `${m.done} workouts, from the first to the last. # week of showing up for yourself. Take a moment and enjoy the view.`,
          other: `${m.done} workouts, from the first to the last. # weeks of showing up for yourself. Take a moment and enjoy the view.`,
        }),
        next: t`Your next climb starts higher, because you do.`,
      }
    case 'last_stretch':
      return {
        title: t`Last stretch!`,
        line: plural(m.left, { one: 'The top is right there: # workout to go.', other: 'The top is right there: # workouts to go.' }),
      }
    case 'halfway':
      return {
        title: t`Halfway up!`,
        line: plural(m.done, { one: '# workout behind you, and every one of them counts.', other: '# workouts behind you, and every one of them counts.' }),
      }
    case 'first_week':
      return { title: t`First week done!`, line: t`Starting is the hardest part, and you've done it.` }
  }
}

/** The moment, as it shows on the workout summary; `next` says what comes after it, when
 *  that's known. */
export function ClimbMomentCard({ m, next, children }: { m: Moment; next?: string; children?: ReactNode }) {
  const w = momentWords(m)
  const after = next ?? w.next
  return (
    <section className={`climb-moment ${m.kind}`} data-testid="climb-moment">
      <svg viewBox="0 0 64 36" className="climb-moment-peak" aria-hidden="true">
        <path d="M2 34 L22 14 L28 19 L38 6 L62 34 Z" className="land" />
        <path d="M33 12 L38 6 L43 12 L40 11 L38 13 L36 11 Z" className="snow" />
        <path d="M38 6 V-6 l7 3 l-7 3" className="flag" />
      </svg>
      <h2>{w.title}</h2>
      <p>{w.line}</p>
      {after && <p className="climb-moment-next">{after}</p>}
      {children}
    </section>
  )
}
