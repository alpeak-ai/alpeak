import { t } from '@lingui/core/macro'
import { Icon } from './ui/Icon'

/** "Did you like it?" on one exercise: thumbs up or down, tap again to take it back. A like
 *  keeps it in the next programmes; a thumbs down swaps it out of the workouts ahead once
 *  the workout is saved (app/coach/exercise_taste.py). Never required. */
export function LikeAsk({ name, value, onChange, testId }: {
  name: string; value: boolean | null | undefined; onChange: (v: boolean | null) => void; testId: string
}) {
  const pick = (v: boolean) => onChange(value === v ? null : v)
  return (
    <div className="live-like" role="radiogroup" aria-label={t`Did you like ${name}?`} data-testid={testId}>
      <span aria-hidden="true">{t`Did you like it?`}</span>
      <button role="radio" aria-checked={value === true} aria-label={t`Liked it`} className={value === true ? 'on' : ''} onClick={() => pick(true)}>
        <Icon name="thumbup" size={22} />
      </button>
      <button role="radio" aria-checked={value === false} aria-label={t`Not for me`} className={value === false ? 'on' : ''} onClick={() => pick(false)}>
        <Icon name="thumbdown" size={22} />
      </button>
    </div>
  )
}
