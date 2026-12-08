import { useState } from 'react'
import { t } from '@lingui/core/macro'
import { setSoundOn, soundOn } from '../lib/cue'

/** Workout sounds on or off, on this device: in Settings and in the live workout's overview,
 *  where a quiet gym (or a loud one) is noticed. */
export function SoundsRow() {
  const [on, setOn] = useState(soundOn)
  return (
    <button className="setting" role="switch" aria-checked={on} data-testid="workout-sounds"
      onClick={() => { setSoundOn(!on); setOn(!on) }}>
      <span className="grow">{t`Workout sounds`}</span>
      <span className="muted">{on ? t`On` : t`Off`}</span>
    </button>
  )
}
