import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { getHowTo } from '../api'
import type { ExerciseHowTo } from '../types'
import { Sheet } from './ui/Sheet'
import { Trans } from '@lingui/react/macro'
import type { Movement } from '../figure/skeleton'
import { useFeature } from '../lib/features'
import { Figure, FigureSpace, GripPicture } from '../figure/Figure'

/** How to do one exercise: a moving figure, three short steps, one key cue, the most common
 *  mistake and where to feel it (first outside tester, 2026-11-29: "I didn't know how to do half of these").
 *  `children`: what this exercise means in today's workout (why it's there, easier and harder
 *  options), kept here so the workout list stays short. */
export function HowToSheet({ exerciseId, name, onClose, onBack, as, guest = false, children }: { exerciseId: string; name: string; onClose: () => void; onBack?: () => void; /** Their own version of it (a gentler one goes less far). */ as?: (m: Movement) => Movement; /** Not signed in yet. */ guest?: boolean; children?: ReactNode }) {
  const [howTo, setHowTo] = useState<ExerciseHowTo | null>(null)
  const [failed, setFailed] = useState(false)
  const [movement, setMovement] = useState<Movement | null | undefined>()
  const look = useFeature('new_look')
  const [second, setSecond] = useState<Movement | undefined>()
  useEffect(() => {
    let live = true
    getHowTo(exerciseId, guest).then((h) => live && setHowTo(h)).catch(() => live && setFailed(true))
    // The figures load on demand, so the main bundle stays small.
    import('../figure/variants').then((m) => {
      if (!live) return
      setMovement(m.FIGURES[exerciseId] ?? null)
      setSecond(m.SECOND_ANGLE[exerciseId])
    }).catch(() => live && setMovement(null))
    return () => { live = false }
  }, [exerciseId, guest])
  const shown = useMemo(() => movement && as ? as(movement) : movement, [movement]) // eslint-disable-line react-hooks/exhaustive-deps
  const figure = shown && <Figure id={exerciseId} movement={shown} second={second} />
  return (
    <Sheet title={name} look={look ? { title: name, hero: movement === null ? undefined : movement ? figure : <FigureSpace /> } : undefined} onClose={onClose} onBack={onBack}>
      <div className="how-to" data-testid="how-to">
        {failed ? (
          <p className="muted"><Trans>Can't load this right now. Try again when you're online.</Trans></p>
        ) : !howTo ? (
          <div className="skeleton" style={{ height: 160, borderRadius: 12 }} />
        ) : (
          <>
            {!look && figure}
            {howTo.grip && (
              <div className="how-to-grip">
                {movement && <GripPicture id={exerciseId} movement={movement} />}
                <p><b><Trans>Grip:</Trans></b> {howTo.grip}</p>
              </div>
            )}
            <ol className="how-to-steps">
              {howTo.steps.map((s) => <li key={s}>{s}</li>)}
            </ol>
            {howTo.cue && <p className="how-to-cue"><b><Trans>Key point:</Trans></b> {howTo.cue}</p>}
            {howTo.mistake && <p className="how-to-note"><b><Trans>Common mistake:</Trans></b> {howTo.mistake}</p>}
            {howTo.feel && <p className="how-to-note"><b><Trans>Feel it in:</Trans></b> {howTo.feel}.</p>}
          </>
        )}
      </div>
      {children}
    </Sheet>
  )
}
