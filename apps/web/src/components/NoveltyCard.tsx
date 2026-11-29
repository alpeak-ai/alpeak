import { useState } from 'react'
import { answerNovelty } from '../api'
import { useStore } from '../store'
import type { Plan } from '../types'
import { errMsg } from '../lib/sessionOps'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

/** The block-start card (DESIGN.md §10 novelty budget): each exercise new this block, why it
 * came in, and Keep / Swap back. Hidden once every one is answered. */
export function NoveltyCard({ plan }: { plan: Plan }) {
  const { replacePlan, toast, offline } = useStore()
  const [busy, setBusy] = useState<string | null>(null)
  const pending = plan.blocks.flatMap((b) => b.novelty ?? []).filter((e) => e.status === 'pending')
  if (pending.length === 0) return null

  async function answer(exerciseId: string, keep: boolean) {
    setBusy(exerciseId + (keep ? ':keep' : ':swap'))
    try {
      const r = await answerNovelty(plan.id, exerciseId, keep)
      replacePlan(r.plan)
      toast(r.message)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className="card novelty-card">
      <div className="card-head"><h3><Trans>New in this plan</Trans></h3></div>
      <ul className="novelty-list">
        {pending.map((e) => (
          <li key={e.exercise_id}>
            <div className="novelty-name">
              {e.display_name}
              {e.replaces_name && !e.text.includes(e.replaces_name) && <span className="dim"> · <Trans>in place of {e.replaces_name}</Trans></span>}
            </div>
            <p className="novelty-why">{e.text}</p>
            {!offline && (
              <div className="row-end">
                <button className="btn ghost small" disabled={!!busy} onClick={() => void answer(e.exercise_id, false)}>
                  {busy === e.exercise_id + ':swap' ? <span className="spinner" /> : e.replaces_name ? t`Swap back` : t`Swap it`}
                </button>
                <button className="btn primary small" disabled={!!busy} onClick={() => void answer(e.exercise_id, true)}>
                  {busy === e.exercise_id + ':keep' ? <span className="spinner" /> : t`Keep`}
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}
