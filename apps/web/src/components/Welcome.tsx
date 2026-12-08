import { useState } from 'react'
import { chooseWelcome } from '../api'
import { capabilityLine } from '../lib/integrations'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Integration } from '../types'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { ConnectSheet, providerBadge } from './Integrations'
import { Figure } from '../figure/Figure'
import { MOVEMENTS } from '../figure/movements'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { BrandMark } from './ui/BrandMark'
import { LanguageSwitch } from './ui/LanguageSwitch'

/** First open (no plan, nothing answered yet): one screen before the tabs that offers to
 *  connect a health app, or to skip. The choice is remembered on the server, so it never
 *  comes back. Connecting starts the import in the background and goes straight on to the
 *  coach's questions: nobody waits for the import. */
export function Welcome() {
  const { integrations, offline, setOnboarding, setTab, toast } = useStore()
  const [picking, setPicking] = useState(false)
  const [signIn, setSignIn] = useState<Integration | null>(null)
  const [busy, setBusy] = useState(false)

  const go = async (choice: 'connect' | 'skip') => {
    if (busy) return
    setBusy(true)
    try {
      setOnboarding(await chooseWelcome(choice))
      setTab('coach')
    } catch (e) {
      toast(offline ? t`You're offline. Try again when connected.` : errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  const providers = integrations?.providers ?? []
  const connected = (p: Integration) => p.state === 'connected' || p.state === 'needs_attention'
  // Nothing this account can connect yet (the server's own Garmin login is one person's, picked in Admin): the welcome
  // is a plain intro with one "Get started", so it never dead-ends.
  const canConnect = providers.some((p) => p.state !== 'coming_soon')
  // One provider to connect: say which ("Connect Garmin"); several: the generic words.
  const available = providers.filter((p) => p.state !== 'coming_soon')
  const only = available[0]?.name
  const connectLabel = available.length === 1 ? t`Connect ${only}` : t`Connect a health app`

  return (
    <div className="welcome" data-testid="welcome">
      <span className="brand"><BrandMark />Alpeak</span>
      {/* No tabs yet, so no Settings: the language is switched here. */}
      <LanguageSwitch className="welcome-lang" />
      {/* One centred card, like the sign-in screen before it, so the two read as one flow. */}
      <div className="welcome-card">
        {/* Our own drawn figure, moving: the app is about training, from the first screen. */}
        <div className="welcome-figure"><Figure movement={MOVEMENTS.goblet_squat} bare /></div>
        <h1 className="welcome-title"><Trans>Training that fits <strong>you</strong></Trans></h1>
        <p className="welcome-coach">
          <span className="flow-coach-ic" aria-hidden="true"><Icon name="coach" size={15} /></span>
          <span><Trans>I'm your coach. Tell me a little about you and I'll build training around your week, then adjust it as you go.</Trans></span>
        </p>
        <div className="welcome-actions">
          {canConnect ? (
            <>
              <button className="btn primary block" disabled={busy} onClick={() => setPicking(true)}>{connectLabel}</button>
              <button className="btn ghost block" disabled={busy} onClick={() => void go('skip')}><Trans>Skip for now</Trans></button>
              <p className="welcome-small"><Trans>Optional. You can connect any time later in Settings.</Trans></p>
            </>
          ) : (
            // Nothing this account can connect yet: a plain intro, nothing to skip.
            // Connecting stays reachable in Settings.
            <button className="btn primary block" disabled={busy || !integrations} onClick={() => void go('skip')}><Trans>Get started</Trans></button>
          )}
        </div>
      </div>
      {picking && !signIn && (
        <Sheet title={t`Connect a health app`} onClose={() => setPicking(false)}>
          <p className="hint integrations-lead"><Trans>Your workouts and recovery come in on their own. The coach uses them to set up your training.</Trans></p>
          <div className="integration-list">
            {providers.map((p) => {
              const soon = p.state === 'coming_soon'
              const [conn, text] = providerBadge(p)
              return (
                <button
                  key={p.id}
                  className={`setting integration${soon ? ' soon' : ''}`}
                  disabled={soon || busy}
                  onClick={() => (connected(p) ? void go('connect') : setSignIn(p))}
                >
                  <span className="grow">
                    <span className="integration-name">{p.name}</span>
                    <span className="integration-sub">{soon ? p.summary : capabilityLine(p)}</span>
                  </span>
                  <span className={`badge ${conn}`}>{text}</span>
                  {!soon && <Icon name="chevron" size={16} />}
                </button>
              )
            })}
            {!integrations && <p className="hint"><Trans>Loading…</Trans></p>}
          </div>
        </Sheet>
      )}
      {signIn && (
        <ConnectSheet
          provider={signIn}
          onClose={() => setSignIn(null)}
          onConnected={() => { setPicking(false); void go('connect') }}
        />
      )}
    </div>
  )
}
