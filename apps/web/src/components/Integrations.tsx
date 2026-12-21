import { intlLocale } from '../i18n'
import { useEffect, useState } from 'react'
import { connectPhoneStore, disconnectIntegration, garminConnect, getActivities, setAutoSync, API_URL } from '../api'
import { askToRead, openStoreSettings, phoneStore, storeAvailable } from '../health'
import { savingOn, setSaving } from '../healthSave'
import { useFeature } from '../lib/features'
import { isNative } from '../native'
import { capabilityLine, syncFailureReason } from '../lib/integrations'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { Activity, Integration, Integrations } from '../types'
import { activityTitle } from './Activities'
import { addDays, fmtDay, isoDay } from '../lib/plan'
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
export function providerBadge(p: Integration, locked = false): [Conn, string] {
  if (p.state === 'coming_soon') return ['unknown', t`Coming soon`]
  if (p.state === 'not_connected') return ['unknown', t`Not connected`]
  if (locked) return ['unknown', t`Paused`]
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

/** Settings → Connected apps: every data / workout provider, connect or manage one. */
export function IntegrationsSheet({ onClose, onMembership }: { onClose: () => void; onMembership: () => void }) {
  const { integrations } = useStore()
  const locked = integrations?.membership_needed === true
  const [open, setOpen] = useState<string | null>(null)
  const provider = integrations?.providers.find((p) => p.id === open) ?? null
  // Back returns to the list; Close closes both (one tap back to Settings).
  if (provider) return <ProviderSheet provider={provider} locked={locked} onMembership={onMembership} onClose={onClose} onBack={() => setOpen(null)} />
  return (
    <Sheet title={t`Connected apps`} onClose={onClose}>
      {/* What connecting gets them, in two everyday moments (once the data eases workouts on its own). */}
      {locked && <MembershipNote onMembership={onMembership} />}
      <p className="hint integrations-lead">{t`Slept badly? Today's workout gets lighter. Long run the day before? So does your next leg workout.`}</p>
      <div className="integration-list">
        {(integrations?.providers ?? []).map((p) => {
          const [conn, text] = providerBadge(p, locked)
          const soon = p.state === 'coming_soon'
          return (
            <button key={p.id} className={`setting integration${soon ? ' soon' : ''}`} disabled={soon} onClick={() => setOpen(p.id)}>
              {p.app_icon && <AppTile provider={p} />}
              <span className="grow">
                <span className="integration-name">{p.app_name || p.name}</span>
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

function ProviderSheet({ provider, locked, onMembership, onClose, onBack }: {
  provider: Integration; locked: boolean; onMembership: () => void; onClose: () => void; onBack?: () => void
}) {
  const connected = provider.state === 'connected' || provider.state === 'needs_attention'
  if (!connected && locked) {
    return (
      <Sheet title={provider.app_name || provider.name} onClose={onClose} onBack={onBack}>
        <MembershipNote onMembership={onMembership} />
      </Sheet>
    )
  }
  if (!connected) return <ConnectSheet provider={provider} onClose={onClose} onBack={onBack} />
  return <ConnectedSheet provider={provider} locked={locked} onMembership={onMembership} onClose={onClose} onBack={onBack} />
}

/** Free (after the trial): syncing is part of a membership, and the way to one. */
function MembershipNote({ onMembership }: { onMembership: () => void }) {
  return (
    <div className="membership-note" data-testid="sync-membership">
      <p><Trans>Syncing with Garmin and health apps is part of a membership. Your plan and logging stay free.</Trans></p>
      <button className="btn primary" onClick={onMembership}><Trans>See options</Trans></button>
    </div>
  )
}

/** Connecting a provider: the phone's health permissions, or Garmin's consent page. */
export function ConnectSheet({ provider, onClose, onBack, onConnected }: {
  provider: Integration; onClose: () => void; onBack?: () => void; onConnected?: () => void
}) {
  if (provider.connect_method === 'phone_app') return <PhoneStoreSheet provider={provider} onClose={onClose} onBack={onBack} onConnected={onConnected} />
  return <GarminConsentSheet provider={provider} onClose={onClose} onBack={onBack} />
}

/** The provider's own app icon, as its terms ask next to the app's name when connecting. */
function AppTile({ provider, size = 32 }: { provider: Integration; size?: number }) {
  return <img className="app-tile" src={`${API_URL}${provider.app_icon}`} alt="" width={size} height={size} />
}

/** Garmin: its own page asks the person what to share; Garmin sends them back to
 *  Settings → Connected apps, and from then on sends their new workouts and nights itself. */
function GarminConsentSheet({ provider, onClose, onBack }: { provider: Integration; onClose: () => void; onBack?: () => void }) {
  const { offline, toast } = useStore()
  // Connecting names the provider's app in full ("Garmin Connect™"), as its terms ask.
  const target = provider.app_name || provider.name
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
      title={target}
      onClose={onClose}
      onBack={onBack}
      footer={
        <div className="row-end" style={{ marginTop: 0 }}>
          <button className="btn primary block" disabled={busy || offline} onClick={() => void go()}>
            {busy ? t`Opening ${target}…` : t`Continue to ${target}`}
          </button>
        </div>
      }
    >
      {provider.app_icon && <p className="app-tile-row"><AppTile provider={provider} size={48} /><strong>{target}</strong></p>}
      <p className="hint"><Trans>Your workouts, sleep and heart rate from Garmin come in by themselves, so the coach plans around how you really train and recover.</Trans></p>
      <p className="hint">{t`Next, ${target} asks you to sign in and choose what to share.`}</p>
    </Sheet>
  )
}

/** Apple Health / Health Connect: the system's own permission sheet, then the first sync. */
function PhoneStoreSheet({ provider, onClose, onBack, onConnected }: {
  provider: Integration; onClose: () => void; onBack?: () => void; onConnected?: () => void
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
      onBack={onBack}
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

function ConnectedSheet({ provider, locked = false, onMembership, onClose, onBack }: {
  provider: Integration; locked?: boolean; onMembership?: () => void; onClose: () => void; onBack?: () => void
}) {
  const { plan, offline, syncJob, startSync, setIntegrations, toast } = useStore()
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [auto, setAuto] = useState(provider.auto_sync !== false)
  /** Workouts done live in Alpeak saved to this phone's health app (switch health_save). */
  const canSave = useFeature('health_save') && provider.connect_method === 'phone_app' && phoneStore() === provider.id && !locked
  const [saving, setSavingOn] = useState(savingOn)
  const syncing = syncJob?.state === 'running'
  const failed = provider.state === 'needs_attention'
  // The last few workouts it brought in: what "Synced" actually means.
  const [latest, setLatest] = useState<Activity[]>([])
  useEffect(() => {
    if (offline) return
    let live = true
    void getActivities({ start: addDays(isoDay(), -30) }).then((a) => {
      if (live) setLatest(a.filter((x) => x.source === provider.id).slice(0, 5))
    })
    return () => { live = false }
  }, [provider.id, provider.last_sync_at, offline])
  return (
    <Sheet
      title={provider.app_name || provider.name}
      onClose={onClose}
      onBack={onBack}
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
            }}>{busy && provider.can_send_workouts ? t`Removing workouts…` : confirm ? t`Disconnect` : t`Disconnect…`}</button>
          )}
          {!locked && (
            <button className="btn primary" disabled={syncing || offline} onClick={() => { onClose(); void startSync('sync', plan?.id) }}>
              {syncing ? t`Syncing…` : t`Sync now`}
            </button>
          )}
        </div>
      }
    >
      {locked && onMembership && <MembershipNote onMembership={onMembership} />}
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
        {/* The server syncs these on its own; a phone store syncs when you tap Sync. */}
        {provider.connect_method !== 'phone_app' && !locked && (
          <div>
            <dt><label htmlFor="auto-sync"><Trans>Sync automatically</Trans></label></dt>
            <dd>
              <input id="auto-sync" type="checkbox" role="switch" checked={auto} disabled={offline}
                onChange={async (e) => {
                  const on = e.target.checked
                  setAuto(on)
                  try { setIntegrations(await setAutoSync(provider.id, on)) } catch (err) { setAuto(!on); toast(errMsg(err), 'error') }
                }} />
            </dd>
          </div>
        )}
        {canSave && (
          <div>
            <dt><label htmlFor="health-save"><Trans>Save your Alpeak workouts here</Trans></label></dt>
            <dd>
              <input id="health-save" type="checkbox" role="switch" checked={saving}
                onChange={async (e) => {
                  const want = e.target.checked
                  try {
                    const on = await setSaving(want)
                    setSavingOn(on)
                    if (want && !on) toast(t`Not allowed. You can allow it in ${provider.name}.`, 'error')
                    else toast(on ? t`Your workouts will be saved to ${provider.name}` : t`Workouts are no longer saved to ${provider.name}`)
                  } catch (err) { toast(errMsg(err), 'error') }
                }} />
            </dd>
          </div>
        )}
      </dl>
      {latest.length > 0 && (
        <div className="recent-activities">
          <h3><Trans>Latest workouts</Trans></h3>
          <ul className="plain-list">
            {latest.map((a) => (
              <li key={a.id}>
                <span className="grow">{activityTitle(a)}</span>
                <span className="dim num">{[fmtDay(a.day), a.minutes ? t`${a.minutes} min` : ''].filter(Boolean).join(' · ')}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {failed && <p className="detail">{syncFailureReason(provider.last_sync_detail)}</p>}
      {provider.connect_method === 'phone_app' && phoneStore() === 'health_connect' && (
        <button className="btn ghost block" onClick={() => { void openStoreSettings().catch((e: unknown) => toast(errMsg(e), 'error')) }}><Trans>Choose what's shared</Trans></button>
      )}
      {confirm && (
        <p className="detail">
          {provider.can_send_workouts
            ? t`Syncing stops, and Alpeak's workouts are removed from ${provider.app_name || provider.name}. This can take a few seconds. Workouts and history already imported stay.`
            : t`Syncing stops. Workouts and history already imported stay.`}
        </p>
      )}
    </Sheet>
  )
}
