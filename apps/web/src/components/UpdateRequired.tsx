import { useEffect, useState } from 'react'
import { Browser } from '@capacitor/browser'
import { Trans } from '@lingui/react/macro'
import { onUpdateRequired } from '../liveUpdate'
import { BrandMark } from './ui/BrandMark'

/** In the store app only: this app version is older than the oldest one the server still
 *  works with (src/liveUpdate.ts, `oldestApp`), so it can't carry on until it is updated
 *  from the store. Rare: most releases reach the app by themselves. */
export function UpdateRequired({ children }: { children: React.ReactNode }) {
  const [store, setStore] = useState<{ url: string | null } | null>(null)
  useEffect(() => onUpdateRequired((url) => setStore({ url })), [])
  if (!store) return <>{children}</>
  return (
    <main className="signin-screen">
      <span className="brand"><BrandMark />Alpeak</span>
      <div className="signin-card">
        <h1 className="welcome-title"><Trans>Update Alpeak</Trans></h1>
        <p className="muted"><Trans>This version of the app no longer works. Update it to carry on with your programme.</Trans></p>
        {store.url && (
          <button className="btn block primary" onClick={() => { void Browser.open({ url: store.url! }) }}>
            <Trans>Update</Trans>
          </button>
        )}
      </div>
    </main>
  )
}
