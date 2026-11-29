import { useEffect, useState } from 'react'
import { isUpdating, onUpdatingChange } from '../lib/updating'
import { Trans } from '@lingui/react/macro'

/** A thin bar while the app waits for Alpeak to come back from an update (a deploy): the
 *  screen keeps what it shows and fills in once the answer arrives. */
export function UpdatingNotice() {
  const [updating, setUpdating] = useState(isUpdating())
  useEffect(() => {
    const off = onUpdatingChange(setUpdating)
    return () => { off() }
  }, [])
  if (!updating) return null
  return (
    <div className="updating-notice" role="status" aria-live="polite">
      <Trans>Alpeak is updating. Back in a moment.</Trans>
    </div>
  )
}
