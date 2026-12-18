import { useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { doneInsteadOptions } from '../api'
import { plannedOf, type Instead } from '../lib/doneInstead'
import type { Prescription, Session } from '../types'
import { Sheet } from './ui/Sheet'

/** "I did another exercise": tap the exercise's name on the log or live workout screen,
 *  pick what was really done. The choices a swap offers for the planned exercise come first
 *  (the server lists the planned one ahead of them: the way back); anything else is found
 *  by name. */
export function DoneInsteadSheet({ planId, session, presc, shown, onPick, onClose }: {
  planId: string
  session: Session
  /** The slot as the plan has it. */
  presc: Prescription
  /** The exercise on screen now (the plan's, or one picked before). */
  shown: string
  onPick: (x: Instead) => void
  onClose: () => void
}) {
  const [options, setOptions] = useState<Instead[] | null>(null)
  const [q, setQ] = useState('')
  const [hits, setHits] = useState<Instead[] | null>(null)
  const planned = plannedOf(presc)

  useEffect(() => {
    let live = true
    doneInsteadOptions(planId, session.id, presc.id).then((o) => live && setOptions(o))
    return () => { live = false }
  }, [planId, session.id, presc.id])

  useEffect(() => {
    const text = q.trim()
    if (text.length < 2) { setHits(null); return }
    let live = true
    const timer = setTimeout(() => {
      doneInsteadOptions(planId, session.id, presc.id, text).then((r) => live && setHits(r))
    }, 200)
    return () => { live = false; clearTimeout(timer) }
  }, [q, planId, session.id, presc.id])

  const list = (hits ?? options ?? []).filter((o) => o.exercise_id !== shown && o.exercise_id !== planned.exercise_id)
  const back = shown !== planned.exercise_id
  const row = (o: Instead, label: string = o.display_name) => (
    <button key={o.exercise_id} className="action-row" onClick={() => { onPick(o); onClose() }}>{label}</button>
  )
  return (
    <Sheet title={t`Which exercise did you do?`} onClose={onClose}>
      <label className="field">
        <input type="search" aria-label={t`Search exercises`} value={q} onChange={(e) => setQ(e.target.value)} placeholder={t`Search exercises`}
          data-testid="done-instead-search" />
      </label>
      {back && !hits && (
        <div className="action-list">
          {row(options?.find((o) => o.exercise_id === planned.exercise_id)
            ?? { exercise_id: planned.exercise_id, display_name: planned.display_name, load_per: presc.load_per, one_implement: presc.one_implement, weighted: true },
            t`As planned: ${planned.display_name}`)}
        </div>
      )}
      {options === null && !hits ? (
        <div className="card skeleton" style={{ height: 120 }} />
      ) : list.length ? (
        <div className="action-list" data-testid="done-instead-options">{list.map((o) => row(o))}</div>
      ) : hits ? (
        <p className="muted">{t`No exercise by that name.`}</p>
      ) : null}
    </Sheet>
  )
}
