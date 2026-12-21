import { useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { guessLabel } from '../lib/weights'
import { doneInsteadOptions } from '../api'
import { plannedOf, type Instead } from '../lib/doneInstead'
import type { Prescription, Session } from '../types'
import { Sheet } from './ui/Sheet'

/** "Taken?" in the live workout: the machine (or bench, or rack) is busy. Do it later moves
 *  the exercise to the end of the workout, where it comes back by itself; or swap it for now,
 *  from the choices a swap offers (same movement, so the workout keeps its balance), each
 *  with a weight to start from. The choices were fetched when the workout started, so this
 *  works in a gym with no signal. Only this workout changes. */
export function TakenSheet({ planId, session, presc, shown, cached, canLater, onLater, onPick, onClose }: {
  planId: string
  session: Session
  /** The slot as the plan has it. */
  presc: Prescription
  /** The exercise on screen now (the plan's, or one picked before). */
  shown: string
  /** Choices fetched at the start of the workout, if any. */
  cached?: Instead[]
  /** Something else is still to do, so moving this one to the end changes anything. */
  canLater: boolean
  onLater: () => void
  onPick: (x: Instead) => void
  onClose: () => void
}) {
  const [options, setOptions] = useState<Instead[] | null>(cached ?? null)
  useEffect(() => {
    if (cached) return
    let live = true
    doneInsteadOptions(planId, session.id, presc.id).then((o) => live && setOptions(o))
    return () => { live = false }
  }, [planId, session.id, presc.id, cached])

  const planned = plannedOf(presc)
  const list = (options ?? []).filter((o) => o.exercise_id !== shown && o.exercise_id !== planned.exercise_id).slice(0, 4)
  const back = shown !== planned.exercise_id
  const pick = (o: Instead) => { onPick(o); onClose() }
  return (
    <Sheet title={t`Equipment taken?`} onClose={onClose}>
      <div className="action-list" data-testid="taken-sheet">
        {canLater && (
          <button className="action-row" data-testid="taken-later" onClick={() => { onLater(); onClose() }}>{t`Do it at the end`}</button>
        )}
        {back && (
          <button className="action-row" onClick={() => pick({ exercise_id: planned.exercise_id, display_name: planned.display_name, load_per: presc.load_per, one_implement: presc.one_implement, weighted: true })}>
            {t`Back to ${planned.display_name}`}
          </button>
        )}
      </div>
      <p className="eyebrow" style={{ marginTop: 16 }}>{t`Instead, for now`}</p>
      {options === null ? (
        <div className="card skeleton" style={{ height: 120 }} />
      ) : list.length ? (
        <div className="action-list" data-testid="taken-options">
          {list.map((o) => (
            <button key={o.exercise_id} className="action-row" onClick={() => pick(o)}>
              {o.display_name}
              {o.guess_kg != null && <span className="muted num"> · {guessLabel(o.guess_kg, o.load_per, o.one_implement)}</span>}
            </button>
          ))}
        </div>
      ) : (
        <p className="muted">{t`No close swap for this one.`}</p>
      )}
    </Sheet>
  )
}
