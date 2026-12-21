import { useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { moreAfter } from '../api'
import { scheme } from '../lib/plan'
import type { Prescription } from '../types'
import { Sheet } from './ui/Sheet'

/** "Add an exercise" once the workout is done: a few that fit after it (the server's
 *  picks, fetched as the workout started so a gym with no signal still has them), or any
 *  exercise found by name. Each comes ready to do: sets, reps, rest, a weight to start at. */
export function MoreSheet({ planId, sessionId, picks, taken, onPick, onClose }: {
  planId: string
  sessionId: string
  /** The picks fetched as the workout started (null: not fetched). */
  picks: Prescription[] | null
  /** Exercises already in today's workout, left out of the list. */
  taken: Set<string>
  onPick: (x: Prescription) => void
  onClose: () => void
}) {
  const [q, setQ] = useState('')
  const [hits, setHits] = useState<Prescription[] | null>(null)
  const [options, setOptions] = useState<Prescription[] | null>(picks)

  useEffect(() => {
    if (picks) return
    let live = true
    moreAfter(planId, sessionId).then((o) => live && setOptions(o))
    return () => { live = false }
  }, [planId, sessionId, picks])

  useEffect(() => {
    const text = q.trim()
    if (text.length < 2) { setHits(null); return }
    let live = true
    const timer = setTimeout(() => {
      moreAfter(planId, sessionId, text).then((r) => live && setHits(r))
    }, 200)
    return () => { live = false; clearTimeout(timer) }
  }, [q, planId, sessionId])

  const list = (hits ?? options ?? []).filter((o) => !taken.has(o.exercise_id))
  return (
    <Sheet title={t`Add an exercise`} onClose={onClose}>
      <label className="field">
        <input type="search" aria-label={t`Search exercises`} value={q} onChange={(e) => setQ(e.target.value)}
          placeholder={t`Search exercises`} data-testid="more-search" />
      </label>
      {options === null && !hits ? (
        <div className="card skeleton" style={{ height: 120 }} />
      ) : list.length ? (
        <>
        {!hits && <h3 className="eyebrow more-heading">{t`Good after this workout`}</h3>}
        <div className="action-list" data-testid="more-options">
          {list.map((o) => (
            <button key={o.exercise_id} className="action-row more-row" onClick={() => { onPick(o); onClose() }}>
              <b>{o.display_name}</b>
              <small>{scheme(o)}</small>
            </button>
          ))}
        </div>
        </>
      ) : hits ? (
        <p className="muted">{t`No exercise by that name.`}</p>
      ) : null}
    </Sheet>
  )
}
