import { intlLocale } from '../i18n'
import { useState } from 'react'
import { connectPhoneStore, disconnectIntegration, garminSignIn, garminSignInCode } from '../api'
import { askToRead, openStoreSettings, phoneStore, storeAvailable } from '../health'
import { capabilityLine, syncFailureReason } from '../lib/integrations'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Integration, Integrations } from '../types'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'

export type Conn = 'ok' | 'warn' | 'error' | 'unknown'

export function ago(ts: string): string {
  const m = Math.round((Date.now() - new Date(ts).getTime()) / 60000)
  if (m < 1) return 'now'
  if (m < 60) return `${m}m ago`
  const h = Math.round(m / 60)
  if (h < 24) return `${h}h ago`
  return `${Math.round(h / 24)}d ago`
}

/** Badge for one provider: state + a short line. */
export function providerBadge(p: Integration): [Conn, string] {
  if (p.state === 'coming_soon') return ['unknown', 'Coming soon']
  if (p.state === 'not_connected') return ['unknown', p.awaiting_code ? 'Waiting for code' : 'Not connected']
  if (p.state === 'needs_attention') return ['warn', 'Sync failed']
  return ['ok', p.last_sync_at ? `Synced ${ago(p.last_sync_at)}` : 'Connected']
}

/** The Settings row's badge: which providers are connected, or that none is. */
export function integrationsBadge(i: Integrations | null): [Conn, string] {
  if (!i) return ['unknown', '—']
  const live = i.providers.filter((p) => p.state === 'connected' || p.state === 'needs_attention')
  if (!live.length) return ['unknown', 'None connected']
  const names = live.map((p) => p.name).join(', ')
  return [live.some((p) => p.state === 'needs_attention') ? 'warn' : 'ok', names]
}

/** Settings → Integrations: every data / workout provider, connect or manage one. */
export function IntegrationsSheet({ onClose }: { onClose: () => void }) {
  const { integrations } = useStore()
  const [open, setOpen] = useState<string | null>(null)
  const provider = integrations?.providers.find((p) => p.id === open) ?? null
  if (provider) return <ProviderSheet provider={provider} onClose={() => setOpen(null)} />
  return (
    <Sheet title="Integrations" onClose={onClose}>
      <p className="hint integrations-lead">Connect where your workouts and recovery come from. The coach uses all of them.</p>
      <div className="integration-list">
        {(integrations?.providers ?? []).map((p) => {
          const [conn, text] = providerBadge(p)
          const soon = p.state === 'coming_soon'
          return (
            <button key={p.id} className={`setting integration${soon ? ' soon' : ''}`} disabled={soon} onClick={() => setOpen(p.id)}>
              <span className="grow">
                <span className="integration-name">{p.name}</span>
                <span className="integration-sub">{soon ? p.summary : capabilityLine(p)}</span>
              </span>
              <span className={`badge ${conn}`}>{text}</span>
              {!soon && <Icon name="chevron" size={16} />}
            </button>
          )
        })}
        {!integrations && <p className="hint">Loading…</p>}
      </div>
    </Sheet>
  )
}

function ProviderSheet({ provider, onClose }: { provider: Integration; onClose: () => void }) {
  const connected = provider.state === 'connected' || provider.state === 'needs_attention'
  if (!connected) return <ConnectSheet provider={provider} onClose={onClose} />
  return <ConnectedSheet provider={provider} onClose={onClose} />
}

/** Connecting a provider: the account sign-in, or the phone's health permissions. */
export function ConnectSheet({ provider, onClose, onConnected }: {
  provider: Integration; onClose: () => void; onConnected?: () => void
}) {
  if (provider.connect_method === 'phone_app') return <PhoneStoreSheet provider={provider} onClose={onClose} onConnected={onConnected} />
  return <SignInSheet provider={provider} onClose={onClose} onConnected={onConnected} />
}

/** Apple Health / Health Connect: the system's own permission sheet, then the first sync. */
function PhoneStoreSheet({ provider, onClose, onConnected }: {
  provider: Integration; onClose: () => void; onConnected?: () => void
}) {
  const { plan, offline, setIntegrations, startSync, toast } = useStore()
  const [step, setStep] = useState<'intro' | 'missing' | 'refused'>('intro')
  const [busy, setBusy] = useState(false)
  const android = phoneStore() === 'health_connect'

  const connect = async () => {
    setBusy(true)
    try {
      if (!(await storeAvailable())) { setStep('missing'); return }
      if (!(await askToRead())) { setStep('refused'); return }
      setIntegrations(await connectPhoneStore(provider.id))
      toast(`${provider.name} connected`)
      onClose()
      void startSync('sync', plan?.id) // first sync right away: the last months
      onConnected?.()
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(false)
    }
  }

  const settings = async () => {
    try { await openStoreSettings() } catch (e) { toast(errMsg(e), 'error') }
  }

  return (
    <Sheet
      title={`Connect ${provider.name}`}
      onClose={onClose}
      footer={
        <div className="row-end" style={{ marginTop: 0 }}>
          {step !== 'intro' && android && (
            <button className="btn secondary" onClick={() => void settings()}>Open Health Connect</button>
          )}
          <button className="btn primary" disabled={busy || offline} onClick={() => void connect()}>
            {busy ? 'Connecting…' : step === 'intro' ? 'Continue' : 'Try again'}
          </button>
        </div>
      }
    >
      {step === 'intro' && (
        <>
          <p className="hint">Bring in the workouts and sleep your phone already has, from your watch, ring or other apps. The coach plans around how you train and recover.</p>
          <p className="hint">Next, {android ? 'Health Connect' : 'your iPhone'} asks what to share. Workouts and sleep matter most; heart rate readings help the coach judge your recovery.</p>
        </>
      )}
      {step === 'missing' && (
        <p className="detail">{android
          ? "Health Connect isn't set up on this phone yet. Open it to install it, then try again."
          : "Health isn't available on this device."}</p>
      )}
      {step === 'refused' && (
        <p className="detail">Nothing was shared. To connect, allow at least workouts or sleep{android ? ' in Health Connect' : ''}, then try again.</p>
      )}
    </Sheet>
  )
}

function ConnectedSheet({ provider, onClose }: { provider: Integration; onClose: () => void }) {
  const { plan, offline, syncJob, startSync, setIntegrations, toast } = useStore()
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const syncing = syncJob?.state === 'running'
  const failed = provider.state === 'needs_attention'
  return (
    <Sheet
      title={provider.name}
      onClose={onClose}
      footer={
        <div className="row-end" style={{ marginTop: 0 }}>
          {provider.can_disconnect && (
            <button className={`btn ${confirm ? 'danger' : 'secondary'}`} disabled={busy || offline} onClick={async () => {
              if (!confirm) { setConfirm(true); return }
              setBusy(true)
              try {
                setIntegrations(await disconnectIntegration(provider.id))
                toast(`${provider.name} disconnected`)
                onClose()
              } catch (e) { toast(errMsg(e), 'error') }
              setBusy(false)
            }}>{confirm ? 'Disconnect' : 'Disconnect…'}</button>
          )}
          <button className="btn primary" disabled={syncing || offline} onClick={() => { onClose(); void startSync('sync', plan?.id) }}>
            {syncing ? 'Syncing…' : 'Sync now'}
          </button>
        </div>
      }
    >
      <dl className="meta integration-meta">
        <div><dt>Brings in</dt><dd>{capabilityLine(provider)}</dd></div>
        <div>
          <dt>Last sync</dt>
          <dd className={provider.last_sync_ok === false ? 'error' : provider.last_sync_at ? 'ok' : ''}>
            {provider.last_sync_at ? new Date(provider.last_sync_at).toLocaleString(intlLocale(), { dateStyle: 'medium', timeStyle: 'short' }) : 'Not yet'}
          </dd>
        </div>
        {provider.capabilities.includes('send_workouts') && (
          <div><dt>Sends your plan</dt><dd>{provider.can_send_workouts ? 'Yes' : 'Not on this server'}</dd></div>
        )}
      </dl>
      {failed && <p className="detail">{syncFailureReason(provider.last_sync_detail)}</p>}
      {provider.connect_method === 'phone_app' && phoneStore() === 'health_connect' && (
        <button className="btn ghost block" onClick={() => { void openStoreSettings().catch((e: unknown) => toast(errMsg(e), 'error')) }}>Choose what's shared</button>
      )}
      {confirm && <p className="detail">Syncing stops. Workouts and history already imported stay.</p>}
    </Sheet>
  )
}

/** Garmin sign-in: email + password, then the code Garmin sends when it asks for one.
 *  The password is passed to Garmin once and never stored. */
export function SignInSheet({ provider, onClose, onConnected }: {
  provider: Integration; onClose: () => void; onConnected?: () => void
}) {
  const { plan, offline, setIntegrations, startSync, toast } = useStore()
  const [step, setStep] = useState<'account' | 'code'>(provider.awaiting_code ? 'code' : 'account')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const done = (i: Integrations) => {
    setIntegrations(i)
    toast(`${provider.name} connected`)
    onClose()
    void startSync('sync', plan?.id) // first sync right away
    onConnected?.()
  }
  const submit = async () => {
    setBusy(true); setError(null)
    try {
      if (step === 'account') {
        const r = await garminSignIn(email, password)
        setPassword('')
        if (r.state === 'needs_code') { setIntegrations(r.integrations); setStep('code') } else done(r.integrations)
      } else {
        done((await garminSignInCode(code)).integrations)
      }
    } catch (e) {
      setError(errMsg(e))
      if (step === 'code' && /sign in again/i.test(errMsg(e))) setStep('account')
    }
    setBusy(false)
  }
  const ready = step === 'account' ? !!email.trim() && !!password : code.trim().length >= 4

  return (
    <Sheet
      title={`Connect ${provider.name}`}
      onClose={onClose}
      footer={
        <div className="row-end" style={{ marginTop: 0 }}>
          <button className="btn primary block" disabled={!ready || busy || offline} onClick={() => void submit()}>
            {busy ? 'Connecting…' : step === 'account' ? 'Connect' : 'Verify'}
          </button>
        </div>
      }
    >
      <form onSubmit={(e) => { e.preventDefault(); if (ready && !busy) void submit() }}>
        {step === 'account' ? (
          <>
            <p className="hint">Sign in with your {provider.name} account. We pass your password on to {provider.name} once to sign you in, and never save it.</p>
            <label className="field">
              <span>Email</span>
              <input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
            </label>
            <label className="field">
              <span>Password</span>
              <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </label>
          </>
        ) : (
          <>
            <p className="hint">{provider.name} sent you a verification code. Enter it to finish.</p>
            <label className="field">
              <span>Code</span>
              <input inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} autoFocus />
            </label>
          </>
        )}
        {error && <p className="detail error-text" role="alert">{error}</p>}
        <button type="submit" hidden />
      </form>
    </Sheet>
  )
}
