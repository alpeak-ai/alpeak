import { useEffect, useState } from 'react'
import { getHowTo } from '../api'
import type { ExerciseHowTo } from '../types'
import { Sheet } from './ui/Sheet'
import { Trans } from '@lingui/react/macro'

/** How to do one exercise: three short steps, one key cue, the most common mistake and
 *  where to feel it (first outside tester, 2026-11-29: "I didn't know how to do half of these"). */
export function HowToSheet({ exerciseId, name, onClose }: { exerciseId: string; name: string; onClose: () => void }) {
  const [howTo, setHowTo] = useState<ExerciseHowTo | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    getHowTo(exerciseId).then((h) => live && setHowTo(h)).catch(() => live && setFailed(true))
    return () => { live = false }
  }, [exerciseId])
  return (
    <Sheet title={name} onClose={onClose}>
      <div className="how-to" data-testid="how-to">
        {failed ? (
          <p className="muted"><Trans>Can't load this right now. Try again when you're online.</Trans></p>
        ) : !howTo ? (
          <div className="skeleton" style={{ height: 160, borderRadius: 12 }} />
        ) : (
          <>
            <ol className="how-to-steps">
              {howTo.steps.map((s) => <li key={s}>{s}</li>)}
            </ol>
            {howTo.cue && <p className="how-to-cue"><b><Trans>Key point:</Trans></b> {howTo.cue}</p>}
            {howTo.mistake && <p className="how-to-note"><b><Trans>Common mistake:</Trans></b> {howTo.mistake}</p>}
            {howTo.feel && <p className="how-to-note"><b><Trans>Feel it in:</Trans></b> {howTo.feel}.</p>}
          </>
        )}
      </div>
    </Sheet>
  )
}
