import { intlLocale } from '../i18n'
import { useState } from 'react'
import { connectPhoneStore, disconnectIntegration, garminConnect, garminSignIn, garminSignInCode } from '../api'
import { askToRead, openStoreSettings, phoneStore, storeAvailable } from '../health'
import { isNative } from '../native'
import { capabilityLine, syncFailureReason } from '../lib/integrations'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Integration, Integrations } from '../types'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'
import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'

export type Conn = 'ok' | 'warn' | 'error' | 'unknown'

export function ago(ts: string): string {
  const m = Math.round((Date.now() - new Date(ts).getTime()) / 60000)
  if (m < 1) return t`now`
  if (m < 60) return t`${m}m ago`
  const h = Math.round(m / 60)
  if (h < 24) return t`${h}h ago`
  const d = Math.round(h / 24)
  return t`${d}d ago`
}

/** Badge for one provider: state + a short line. */
export function providerBadge(p: Integration): [Conn, string] {
  if (p.state === 'coming_soon') return ['unknown', t`Coming soon`]
  if (p.state === 'not_connected') return ['unknown', p.awaiting_code ? t`Waiting for code` : t`Not connected`]
  if (p.state === 'needs_attention') return ['warn', t`Sync failed`]
  return ['ok', p.last_sync_at ? t`Synced ${ago(p.last_sync_at)}` : t`Connected`]
}

/** The Settings row's badge: which providers are connected, or that none is. */
export function integrationsBadge(i: Integrations | null): [Conn, string] {
  if (!i) return ['unknown', '—']
  const live = i.providers.filter((p) => p.state === 'connected' || p.state === 'needs_attention')
  if (!live.length) return ['unknown', t`None connected`]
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
    <Sheet title={t`Integrations`} onClose={onClose}>
      <p className="hint integrations-lead"><Trans>Connect where your workouts and recovery come from. The coach uses all of them.</Trans></p>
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
        {!integrations && <p className="hint"><Trans>Loading…</Trans></p>}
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
  if (provider.connect_method === 'garmin_consent') return <GarminConsentSheet provider={provider} onClose={onClose} />
  return <SignInSheet provider={provider} onClose={onClose} onConnected={onConnected} />
}

/** Garmin: its own page asks the person what to share; Garmin sends them back to
 *  Settings → Integrations, and from then on sends their new workouts and nights itself. */
function GarminConsentSheet({ provider, onClose }: { provider: Integration; onClose: () => void }) {
  const { offline, toast } = useStore()
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true)
    try {
      const { url } = await garminConnect()
      if (isNative) {
        const { Browser } = await import('@capacitor/browser')
        await Browser.open({ url })
        setBusy(false)
      } else {
        window.location.assign(url)
      }
    } catch (e) {
      toast(errMsg(e), 'error')
      setBusy(false)
    }
  }
  return (
    <Sheet
      title={t`Connect ${provider.name}`}
      onClose={onClose}
      footer={
        <div className="row-end" style={{ marginTop: 0 }}>
          <button className="btn primary block" disabled={busy || offline} onClick={() => void go()}>
            {busy ? t`Opening Garmin…` : t`Continue to Garmin`}
          </button>
        </div>
      }
    >
      <p className="hint"><Trans>Your workouts, sleep and heart rate from Garmin come in by themselves, so the coach plans around how you really train and recover.</Trans></p>
      <p className="hint"><Trans>Next, Garmin asks you to sign in and choose what to share.</Trans></p>
    </Sheet>
  )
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
      toast(t`${provider.name} connected`)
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
      title={t`Connect ${provider.name}`}
      onClose={onClose}
      footer={
        <div className="row-end" style={{ marginTop: 0 }}>
          {step !== 'intro' && android && (
            <button className="btn secondary" onClick={() => void settings()}><Trans>Open Health Connect</Trans></button>
          )}
          <button className="btn primary" disabled={busy || offline} onClick={() => void connect()}>
            {busy ? t`Connecting…` : step === 'intro' ? t`Continue` : t`Try again`}
          </button>
        </div>
      }
    >
      {step === 'intro' && (
        <>
          <p className="hint"><Trans>Bring in the workouts and sleep your phone already has, from your watch, ring or other apps. The coach plans around how you train and recover.</Trans></p>
          <p className="hint">{android
            ? t`Next, Health Connect asks what to share. Workouts and sleep matter most; heart rate readings help the coach judge your recovery.`
            : t`Next, your iPhone asks what to share. Workouts and sleep matter most; heart rate readings help the coach judge your recovery.`}</p>
        </>
      )}
      {step === 'missing' && (
        <p className="detail">{android
          ? t`Health Connect isn't set up on this phone yet. Open it to install it, then try again.`
          : t`Health isn't available on this device.`}</p>
      )}
      {step === 'refused' && (
        <p className="detail">{android
          ? t`Nothing was shared. To connect, allow at least workouts or sleep in Health Connect, then try again.`
          : t`Nothing was shared. To connect, allow at least workouts or sleep, then try again.`}</p>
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
                toast(t`${provider.name} disconnected`)
                onClose()
              } catch (e) { toast(errMsg(e), 'error') }
              setBusy(false)
            }}>{confirm ? t`Disconnect` : t`Disconnect…`}</button>
          )}
          <button className="btn primary" disabled={syncing || offline} onClick={() => { onClose(); void startSync('sync', plan?.id) }}>
            {syncing ? t`Syncing…` : t`Sync now`}
          </button>
        </div>
      }
    >
      <dl className="meta integration-meta">
        <div><dt><Trans>Brings in</Trans></dt><dd>{capabilityLine(provider)}</dd></div>
        <div>
          <dt><Trans>Last sync</Trans></dt>
          <dd className={provider.last_sync_ok === false ? 'error' : provider.last_sync_at ? 'ok' : ''}>
            {provider.last_sync_at ? new Date(provider.last_sync_at).toLocaleString(intlLocale(), { dateStyle: 'medium', timeStyle: 'short' }) : provider.connect_method === 'garmin_consent' ? t`Waiting for your watch to sync with Garmin Connect` : t`Not yet`}
          </dd>
        </div>
        {provider.capabilities.includes('send_workouts') && (
          <div><dt><Trans>Sends your plan</Trans></dt><dd>{provider.can_send_workouts ? t`Yes` : t`Not on this server`}</dd></div>
        )}
      </dl>
      {failed && <p className="detail">{syncFailureReason(provider.last_sync_detail)}</p>}
      {provider.connect_method === 'phone_app' && phoneStore() === 'health_connect' && (
        <button className="btn ghost block" onClick={() => { void openStoreSettings().catch((e: unknown) => toast(errMsg(e), 'error')) }}><Trans>Choose what's shared</Trans></button>
      )}
      {confirm && <p className="detail"><Trans>Syncing stops. Workouts and history already imported stay.</Trans></p>}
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
    toast(t`${provider.name} connected`)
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
      title={t`Connect ${provider.name}`}
      onClose={onClose}
      footer={
        <div className="row-end" style={{ marginTop: 0 }}>
          <button className="btn primary block" disabled={!ready || busy || offline} onClick={() => void submit()}>
            {busy ? t`Connecting…` : step === 'account' ? t`Connect` : t`Verify`}
          </button>
        </div>
      }
    >
      <form onSubmit={(e) => { e.preventDefault(); if (ready && !busy) void submit() }}>
        {step === 'account' ? (
          <>
            <p className="hint"><Trans>Sign in with your {provider.name} account. We pass your password on to {provider.name} once to sign you in, and never save it.</Trans></p>
            <label className="field">
              <span><Trans>Email</Trans></span>
              <input type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
            </label>
            <label className="field">
              <span><Trans>Password</Trans></span>
              <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </label>
          </>
        ) : (
          <>
            <p className="hint"><Trans>{provider.name} sent you a verification code. Enter it to finish.</Trans></p>
            <label className="field">
              <span><Trans>Code</Trans></span>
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
