import { useEffect, useRef, useState } from 'react'
import { parseDecimal } from '../i18n'
import { getKnownWeights, saveKnownWeights } from '../api'
import { useStore } from '../store'
import type { KnownWeight } from '../types'
import { errMsg } from '../lib/sessionOps'
import { Sheet } from './ui/Sheet'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

type Row = { kg: string; reps: string }

/** "Set starting weights": the weight × reps the athlete can already do on the plan's
 *  weighted exercises, for anyone who knows (nobody has to: the coach starts light).
 *  Saved as their own word (it wins over a guess), then the upcoming workouts' starting
 *  weights are worked out again; the plan's exercises and days stay as they are. */
export function KnownWeightsSheet({ onClose, onBack }: { onClose: () => void; onBack?: () => void }) {
  const { offline, reloadPlan, reloadProfile, toast } = useStore()
  const [lifts, setLifts] = useState<KnownWeight[] | null>(null)
  const [rows, setRows] = useState<Record<string, Row>>({})
  const [busy, setBusy] = useState(false)
  // Loaded once: callers pass a fresh onClose on every render, and a refetch would wipe
  // what the athlete has typed.
  const close = useRef(onClose)
  close.current = onClose

  useEffect(() => {
    let live = true
    getKnownWeights()
      .then((r) => {
        if (!live) return
        setLifts(r.lifts)
        setRows(Object.fromEntries(r.lifts.map((l) => [l.exercise_id, {
          kg: l.source === 'declared' && l.weight_kg != null ? String(l.weight_kg) : '',
          reps: l.source === 'declared' && l.reps != null ? String(l.reps) : '',
        }])))
      })
      .catch((e) => { if (live) { toast(errMsg(e), 'error'); close.current() } })
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const set = (id: string, f: keyof Row, v: string) => setRows((r) => ({ ...r, [id]: { ...r[id], [f]: v } }))
  const filled = (lifts ?? [])
    .map((l) => ({ l, kg: parseDecimal(rows[l.exercise_id]?.kg ?? ''), reps: Number(rows[l.exercise_id]?.reps) }))
    .filter(({ kg, reps }) => kg > 0 && reps > 0 && Number.isFinite(kg) && Number.isInteger(reps) && reps <= 30)

  async function save() {
    setBusy(true)
    try {
      const r = await saveKnownWeights(filled.map(({ l, kg, reps }) => ({ exercise_id: l.exercise_id, weight_kg: kg, reps })))
      toast(r.updated ? t`Starting weights set for your next workouts` : t`Saved`)
      // Opened from a workout: back to it, now showing the weights.
      ;(onBack ?? onClose)()
      void reloadPlan()
      void reloadProfile()
    } catch (e) {
      toast(errMsg(e), 'error')
      setBusy(false)
    }
  }

  return (
    <Sheet
      title={t`Starting weights`}
      onClose={onClose}
      onBack={onBack}
      footer={
        <button className="btn primary block" disabled={busy || offline || filled.length === 0} onClick={() => void save()}>
          {busy ? t`Saving…` : t`Set my starting weights`}
        </button>
      }
    >
      <p className="muted">
        <Trans>Already know a weight you can manage for a few clean reps? Add it and how many. Leave out
        anything you don't know: you'll start light and the next workouts adjust to how it went.</Trans>
      </p>
      {lifts === null ? (
        <div className="card skeleton" style={{ height: 120 }} />
      ) : lifts.length === 0 ? (
        <p className="muted"><Trans>None of your exercises use weights.</Trans></p>
      ) : (
        <div className="known-weights">
          <div className="kw-head"><span /><span>kg</span><span><Trans>Reps</Trans></span></div>
          {lifts.map((l) => (
            <div className="kw-row" key={l.exercise_id}>
              <div className="kw-name">
                <span>{l.display_name}</span>
                {l.load_per && !l.one_implement && <small>{l.load_per === 'dumbbell' ? t`kg per dumbbell` : l.load_per === 'side' ? t`kg per side` : t`kg per kettlebell`}</small>}
                {l.source === 'measured' && l.start_kg != null && <small><Trans>From your workouts: start at {l.start_kg} kg</Trans></small>}
              </div>
              <input
                inputMode="decimal"
                aria-label={`${l.display_name} kg`}
                placeholder="–"
                value={rows[l.exercise_id]?.kg ?? ''}
                onChange={(e) => set(l.exercise_id, 'kg', e.target.value)}
              />
              <input
                inputMode="numeric"
                aria-label={t`${l.display_name} reps`}
                placeholder="–"
                value={rows[l.exercise_id]?.reps ?? ''}
                onChange={(e) => set(l.exercise_id, 'reps', e.target.value)}
              />
            </div>
          ))}
        </div>
      )}
    </Sheet>
  )
}
