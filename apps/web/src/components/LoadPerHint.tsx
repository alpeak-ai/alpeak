import { useState } from 'react'
import { t } from '@lingui/core/macro'
import { Icon } from './ui/Icon'

/** The load convention on a dumbbell / kettlebell exercise: kg is for ONE implement. Tap the
 * "i" for the worked example. */
export function LoadPerHint({ per }: { per: 'dumbbell' | 'kettlebell' }) {
  const [open, setOpen] = useState(false)
  return (
    <p className="load-per">
      <button
        className="load-per-btn"
        aria-expanded={open}
        aria-label={per === 'dumbbell' ? t`Weight is per dumbbell` : t`Weight is per kettlebell`}
        onClick={() => setOpen((o) => !o)}
      >
        <Icon name="info" size={14} />
        <span>{per === 'dumbbell' ? t`kg per dumbbell` : t`kg per kettlebell`}</span>
      </button>
      {open && (
        <span className="load-per-text">
          {per === 'dumbbell'
            ? t`Log one dumbbell's weight, not the pair: 2 × 20 kg → 20. Enter the same on the watch.`
            : t`Log one kettlebell's weight, not the pair: 2 × 20 kg → 20. Enter the same on the watch.`}
        </span>
      )}
    </p>
  )
}
