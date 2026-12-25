import { useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { useLingui } from '@lingui/react'
import { swapChoices, swapExercise, type DoneOption } from '../api'
import { guessLabel } from '../lib/weights'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Prescription, Session } from '../types'
import { BodySpots, SPOT_NAMES } from './BodySpots'
import { Sheet } from './ui/Sheet'

type Reason = 'not_for_me' | 'this_workout'

/** Swap one exercise: why first (it decides how far the swap goes), then what instead.
 *  "It hurts" asks where, and offers what spares it for this workout; anywhere else on the
 *  body goes to the coach, who asks and adapts. */
export function SwapSheet({ session, presc, onClose, onBack, onDone }: {
  session: Session; presc: Prescription; onClose: () => void; onBack?: () => void; onDone: () => void
}) {
  const { plan, replacePlan, toast, setCoachDraft, setTab } = useStore()
  const [reason, setReason] = useState<Reason | null>(null)
  const [hurting, setHurting] = useState(false)
  const [sore, setSore] = useState<string | null>(null)
  const [options, setOptions] = useState<DoneOption[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [noneReason, setNoneReason] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const name = presc.display_name
  const { i18n } = useLingui()
  const spot = sore && i18n._(SPOT_NAMES[sore])

  useEffect(() => {
    if (!reason || !plan) return
    let live = true
    swapChoices(plan.id, session.id, presc.id, sore)
      .then((o) => { if (live) { setNoneReason(o.none_reason ?? null); setOptions(o.options) } })
      .catch(() => { if (live) { setFailed(true); setOptions([]) } })
    return () => { live = false }
  }, [reason, sore, plan, session.id, presc.id])

  const elsewhere = () => {
    setCoachDraft(t`${name} hurts when I do it.`)
    setTab('coach')
    onClose()
  }

  // Nothing close enough: the question goes to the coach straight away (Coach sends a draft).
  const askCoach = () => {
    setCoachDraft(t`What can I do instead of ${name}?`)
    setTab('coach')
    onClose()
  }

  async function pick(exerciseId: string, by: string = exerciseId) {
    if (!plan || !reason) return
    setBusy(by)
    try {
      const out = await swapExercise(plan.id, session.id, presc.id, exerciseId, reason, sore)
      replacePlan(out.plan)
      toast(out.message)
      onDone()
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(null)
    }
  }

  if (!reason && hurting) {
    return (
      <Sheet title={t`Where does it hurt?`} onClose={onClose} onBack={() => setHurting(false)}>
        <div data-testid="swap-where">
          <BodySpots on={[]} onTap={(id) => { setSore(id); setReason('this_workout') }} />
        </div>
        <div className="action-list">
          <button className="action-row" onClick={elsewhere}>{t`Somewhere else`}</button>
        </div>
      </Sheet>
    )
  }
  if (!reason) {
    return (
      <Sheet title={t`Swap ${name}`} onClose={onClose} onBack={onBack}>
        <div className="action-list" data-testid="swap-why">
          <button className="action-row" onClick={() => setReason('not_for_me')}>{t`Not for me`}</button>
          <button className="action-row" onClick={() => setReason('this_workout')}>{t`Just this workout`}</button>
          <button className="action-row" onClick={() => setHurting(true)}>{t`It hurts`}</button>
        </div>
      </Sheet>
    )
  }
  return (
    <Sheet title={t`Instead of ${name}`} onClose={onClose} onBack={onBack}>
      {options === null ? (
        <div className="card skeleton" style={{ height: 120 }} />
      ) : options.length === 0 ? (
        <>
        <p className="muted" data-testid="swap-none">
          {failed ? t`Something went wrong. Try again.` : noneReason ?? t`No close swap for this one.`}
        </p>
        <div className="action-list">
          <button className="action-row accent" onClick={askCoach}>{t`Ask the coach`}</button>
        </div>
        </>
      ) : (
        <>
        {spot && <p className="muted small-note">{t`${spot}: these go easy on it, for this workout only.`}</p>}
        {/* The list comes best first for this athlete (lifts they do or named, their
            preferred equipment), so the coach's pick is the top one. */}
        <div className="action-list">
          <button className="action-row accent" data-testid="swap-coach-pick" disabled={!!busy}
            onClick={() => void pick(options[0].exercise_id, 'coach')}>
            {busy === 'coach' ? <span className="spinner" /> : t`Let the coach pick`}
          </button>
        </div>
        <div className="action-list" data-testid="swap-options">
          {options.map((o) => (
            <button key={o.exercise_id} className="action-row" disabled={!!busy} onClick={() => void pick(o.exercise_id)}>
              {busy === o.exercise_id ? <span className="spinner" /> : <>
                {o.display_name}
                {/* Where it would start for them, so the choice is concrete. */}
                {o.guess_kg != null && <span className="muted num"> · {guessLabel(o.guess_kg, o.load_per, o.one_implement)}</span>}
              </>}
            </button>
          ))}
        </div>
        </>
      )}
      {sore && <p className="muted small-note">{t`If the pain is sharp or keeps coming back, see a doctor or physio.`}</p>}
    </Sheet>
  )
}
