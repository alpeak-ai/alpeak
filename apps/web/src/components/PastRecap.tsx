import { t } from '@lingui/core/macro'
/** A recap that an edit replaced: still drawn as a card, read-only, from its stored text
 *  ("- Goal: Lose weight"), so the thread doesn't show it as a raw list. */
export function PastRecap({ text }: { text: string }) {
  const rows = text.split('\n').map((l) => l.match(/^- ([^:]+): (.*)$/)).filter((m): m is RegExpMatchArray => !!m)
  if (!rows.length) return null
  return (
    <div className="diff recap past" data-testid="past-recap" aria-label={t`Earlier summary`}>
      <ul className="recap-items">
        {rows.map((m) => (
          <li key={m[1]}><span className="recap-item"><span className="recap-label">{m[1]}</span><span className="recap-value">{m[2]}</span></span></li>
        ))}
      </ul>
    </div>
  )
}
