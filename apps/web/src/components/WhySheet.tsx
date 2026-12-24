import { useEffect, useState } from 'react'
import { useRevealOnOpen } from '../lib/reveal'
import { createPortal } from 'react-dom'
import { getRule } from '../api'
import type { RuleEvidence, Why } from '../types'
import { errMsg } from '../lib/sessionOps'
import { webHref } from '../lib/links'
import { Sheet } from './ui/Sheet'
import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { i18n } from '../i18n'

const certaintyLabel = (c: string) => ({ high: t`high certainty`, moderate: t`moderate certainty`, low: t`low certainty`, very_low: t`very low certainty` } as Record<string, string>)[c] ?? `${c} certainty`

/** What each kind of trace entry decided, as the athlete reads it (mirrors
 * app/coach/explain.py KIND_LABELS). */
export const KIND_LABELS: Record<string, MessageDescriptor> = {
  goal: msg`Goal`,
  frequency: msg`How often`,
  schedule: msg`Which days`,
  block: msg`Plan length`,
  effort: msg`Effort`,
  progression: msg`Getting harder`,
  deload: msg`Lighter week`,
  ramp: msg`Easing back in`,
  phase: msg`This week`,
  split: msg`Workout type`,
  time: msg`Fitting your time`,
  selection: msg`Why this exercise`,
  dose: msg`Sets and reps`,
  volume: msg`Weekly sets`,
  rest: msg`Rest`,
  load: msg`Starting weight`,
  novelty: msg`New in this plan`,
  change: msg`Changed since`,
  injury: msg`Injury`,
  pain: msg`Pain`,
  soreness: msg`Soreness`,
}

export const BASIS_LABELS: Record<string, MessageDescriptor> = {
  evidence: msg`Backed by research`,
  consensus: msg`Expert consensus`,
  convention: msg`Coaching practice`,
  preference: msg`Your preference`,
  safety: msg`Safety limit`,
}

const kindLabel = (k: string) => (KIND_LABELS[k] ? i18n._(KIND_LABELS[k]) : k.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()))

export interface WhySection {
  heading?: string
  why: Why[]
}

/** The plain reasons behind a plan, a workout or an exercise, read off the decision trace.
 * Research stays one tap further down: each reason's "Evidence" opens its rule's claims and
 * checked sources. */
export function WhySheet({ title, sections, onClose, onBack }: { title: string; sections: WhySection[]; onClose: () => void; onBack?: () => void }) {
  const shown = sections.filter((s) => s.why.length > 0)
  return (
    <Sheet title={title} onClose={onClose} onBack={onBack}>
      {shown.length === 0 ? (
        <p className="why-empty"><Trans>No reasons were recorded for this one. It was added or changed by hand, or built before the coach kept its reasons.</Trans></p>
      ) : (
        <div className="why">
          {shown.map((s, i) => (
            <section key={i} className="why-section">
              {s.heading && <h3 className="why-heading">{s.heading}</h3>}
              <ul className="why-list">
                {s.why.map((w, j) => <WhyRow key={`${w.rule}-${w.kind}-${j}`} why={w} label={j === 0 || s.why[j - 1].kind !== w.kind} />)}
              </ul>
            </section>
          ))}
        </div>
      )}
    </Sheet>
  )
}

function WhyRow({ why, label }: { why: Why; label: boolean }) {
  const [open, setOpen] = useState(false)
  // The coach's own reason (coach.words) has no rule behind it to look up.
  const evidence = why.kind !== 'change' && why.rule !== 'coach.words'
  const ref = useRevealOnOpen<HTMLLIElement>(open)
  return (
    <li ref={ref} className={`why-row${label ? '' : ' same'}`}>
      {label && <span className="why-kind">{kindLabel(why.kind)}</span>}
      <p className="why-text">{why.text}</p>
      {evidence && (
        <button className="why-more" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
          {open ? t`Hide evidence` : t`Evidence`}
        </button>
      )}
      {open && <Evidence ruleId={why.rule} />}
    </li>
  )
}

/** A rule's basis, claims and sources, fetched on demand. */
export function Evidence({ ruleId }: { ruleId: string }) {
  const [data, setData] = useState<RuleEvidence | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    getRule(ruleId).then((d) => { if (live) setData(d) }, (e) => { if (live) setError(errMsg(e)) })
    return () => { live = false }
  }, [ruleId])
  if (error) return <p className="why-evidence error-text"><Trans>Couldn't load the evidence.</Trans> {error}</p>
  if (!data) return <p className="why-evidence dim" aria-busy="true"><Trans>Loading…</Trans></p>
  const { rule, claims, sources } = data
  const byId = new Map(sources.map((s) => [s.id, s]))
  return (
    <div className="why-evidence" data-testid="why-evidence">
      <span className={`why-basis ${rule.basis}`}>{BASIS_LABELS[rule.basis] ? i18n._(BASIS_LABELS[rule.basis]) : rule.basis}</span>
      {claims.length === 0 ? (
        <p className="why-claim">
          {rule.basis === 'convention'
            ? t`How coaches usually do it. No study tests this choice directly.`
            : rule.basis === 'preference'
              ? t`Set from what you told the coach.`
              : rule.basis === 'safety'
                ? t`A hard limit the plan never crosses, whatever else changes.`
                : rule.title}
        </p>
      ) : (
        claims.map((c) => (
          <div key={c.id} className="why-claim">
            <p>{c.statement} <span className="dim">({certaintyLabel(c.certainty)})</span></p>
            <ul className="why-sources">
              {c.sources.map((sid) => {
                const s = byId.get(sid)
                if (!s) return null
                const href = webHref(s.url, s.doi)
                return (
                  <li key={sid}>
                    {href ? <a href={href} target="_blank" rel="noreferrer">{s.citation}</a> : s.citation}
                  </li>
                )
              })}
            </ul>
          </div>
        ))
      )}
    </div>
  )
}

/** One rule's evidence on its own (a chat reply's Why? chip). Portalled to the body: the
 * Coach screen is its own fixed layer, which would trap the sheet under the tab bar. */
export function RuleSheet({ ruleId, title, onClose }: { ruleId: string; title: string; onClose: () => void }) {
  return createPortal(
    <Sheet title={title} onClose={onClose}>
      <Evidence ruleId={ruleId} />
    </Sheet>,
    document.body,
  )
}
