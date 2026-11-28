import { useState } from 'react'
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
        aria-label={`Weight is per ${per}`}
        onClick={() => setOpen((o) => !o)}
      >
        <Icon name="info" size={14} />
        <span>kg per {per}</span>
      </button>
      {open && (
        <span className="load-per-text">
          Log one {per}'s weight, not the pair: 2 × 20 kg → 20. Enter the same on the watch.
        </span>
      )}
    </p>
  )
}
