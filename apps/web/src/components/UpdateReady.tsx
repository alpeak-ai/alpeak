import { useEffect, useState } from 'react'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { onUpdateReady, restart } from '../liveUpdate'
import { useStore } from '../store'
import { liveNow } from './LiveWorkout'

/** Is a newer release ready to restart on? Not said while a workout is going. */
export function useUpdateReady(): boolean {
  const { live } = useStore()
  const [ready, setReady] = useState(false)
  useEffect(() => onUpdateReady(setReady), [])
  return ready && !live && !liveNow()
}

/** A newer release is ready (src/liveUpdate.ts): says so, with the button that restarts
 *  Alpeak on it. On Today and at the top of Settings. */
export function UpdateReady() {
  const { toast } = useStore()
  const [busy, setBusy] = useState(false)
  return (
    <>
      <span className="grow need-title"><Trans>A new version of Alpeak is ready</Trans></span>
      <button className="btn small" disabled={busy} onClick={() => {
        setBusy(true)
        // Once it works, this page is gone: only a failure comes back here.
        restart().catch(() => { setBusy(false); toast(t`Alpeak couldn't restart. Close it and open it again.`, 'error') })
      }}>{busy ? t`Restarting…` : t`Restart`}</button>
    </>
  )
}
