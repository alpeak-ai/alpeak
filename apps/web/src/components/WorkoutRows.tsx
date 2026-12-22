import { useState } from 'react'
import { t } from '@lingui/core/macro'
import { setAsks, useAsks } from '../lib/asks'
import { setSoundOn, soundOn } from '../lib/cue'

/** The live workout's own switches, on this device: in Settings and in the workout's overview,
 *  where a quiet gym (or a question too many) is noticed. */
export function WorkoutRows() {
  const [sounds, setSounds] = useState(soundOn)
  const asks = useAsks()
  return (
    <>
      <button className="setting" role="switch" aria-checked={sounds} data-testid="workout-sounds"
        onClick={() => { setSoundOn(!sounds); setSounds(!sounds) }}>
        <span className="grow">{t`Workout sounds`}</span>
      </button>
      <button className="setting" role="switch" aria-checked={asks} data-testid="workout-asks" onClick={() => setAsks(!asks)}>
        <span className="grow">{t`Questions after sets`}</span>
      </button>
    </>
  )
}
