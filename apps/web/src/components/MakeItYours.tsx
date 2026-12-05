import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { i18n } from '../i18n'
import { Icon } from './ui/Icon'

/** What the athlete can tell the coach beyond the setup answers: each one starts a
 *  sentence in the message box for them to finish (shaping the coach is what sets the
 *  app apart, so it gets its own card on a new plan's Today). */
const STARTERS: { icon: string; label: MessageDescriptor }[] = [
  { icon: 'run', label: msg`Other sports I do` },
  { icon: 'heart', label: msg`Exercises I like` },
  { icon: 'close', label: msg`Exercises I avoid` },
  { icon: 'coach', label: msg`How I like to be coached` },
]

export function MakeItYours({ onStarter, busy = false }: { onStarter: (text: string) => void; busy?: boolean }) {
  return (
    <section className="card yours" data-testid="make-it-yours" aria-labelledby="yours-title">
      <h2 id="yours-title" className="yours-title">{t`Make the coach yours`}</h2>
      <p className="yours-sub">{t`Anything you tell the coach shapes your plan, now and every week after.`}</p>
      <div className="yours-starters">
        {STARTERS.map((st) => {
          const label = i18n._(st.label)
          // French puts a space before the colon.
          const text = `${label}${i18n.locale.startsWith('fr') ? ' : ' : ': '}`
          return (
            <button key={st.icon} className="yours-starter" disabled={busy} onClick={() => onStarter(text)}>
              <Icon name={st.icon} size={16} /> {label}
            </button>
          )
        })}
      </div>
    </section>
  )
}
