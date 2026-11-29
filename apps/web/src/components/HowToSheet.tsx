import { useEffect, useState } from 'react'
import { getHowTo } from '../api'
import type { ExerciseHowTo } from '../types'
import { Sheet } from './ui/Sheet'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

/** How to do one exercise: its picture (served by the app), three short steps and one key
 *  cue (first outside tester, 2026-11-29: "I didn't know how to do half of these"). */
export function HowToSheet({ exerciseId, name, onClose }: { exerciseId: string; name: string; onClose: () => void }) {
  const [howTo, setHowTo] = useState<ExerciseHowTo | null>(null)
  const [failed, setFailed] = useState(false)
  const [noPicture, setNoPicture] = useState(false)
  useEffect(() => {
    let live = true
    getHowTo(exerciseId).then((h) => live && setHowTo(h)).catch(() => live && setFailed(true))
    return () => { live = false }
  }, [exerciseId])
  const picture = howTo?.image && !noPicture ? `${import.meta.env.BASE_URL}${howTo.image.replace(/^\//, '')}` : null
  return (
    <Sheet title={name} onClose={onClose}>
      <div className="how-to" data-testid="how-to">
        {failed ? (
          <p className="muted"><Trans>Can't load this right now. Try again when you're online.</Trans></p>
        ) : !howTo ? (
          <div className="skeleton" style={{ height: 160, borderRadius: 12 }} />
        ) : (
          <>
            {picture && <img className="how-to-pic" src={picture} alt={t`${howTo.name}, start position`} loading="lazy" onError={() => setNoPicture(true)} />}
            <ol className="how-to-steps">
              {howTo.steps.map((s) => <li key={s}>{s}</li>)}
            </ol>
            {howTo.cue && <p className="how-to-cue"><b><Trans>Key point:</Trans></b> {howTo.cue}</p>}
          </>
        )}
      </div>
    </Sheet>
  )
}
