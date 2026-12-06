/** The server's own tools, opened from the Admin page only: which models the coach runs
 *  on and what they cost, test payments, and the developer tools of a dev server. Admins
 *  see the rest of the app exactly as a member does. Admin-only screens, so English only. */
import { useEffect, useState } from 'react'

import { getConversationsJson, getHealthDetails, startCheckout, wipeUserData } from '../api'
import { forgetLocalData } from '../localData'
import { errMsg } from '../lib/sessionOps'
import { useStore } from '../store'
import type { HealthDetails, Membership } from '../types'
import type { Conn } from './Integrations'
import { money } from './Membership'
import { Sheet } from './ui/Sheet'

/** The server's setup (null until loaded). */
export function useHealthDetails(): HealthDetails | null {
  const [details, setDetails] = useState<HealthDetails | null>(null)
  useEffect(() => {
    getHealthDetails().then(setDetails).catch(() => setDetails(null))
  }, [])
  return details
}

/** The coach's state, for the Coach model row. */
export function useCoachBadge(): [Conn, string] {
  const { chatStatus, offline } = useStore()
  return offline
    ? ['error', 'Offline']
    : !chatStatus
      ? ['unknown', '—']
      : chatStatus.reason === 'ok'
        ? ['ok', 'Connected']
        : chatStatus.reason === 'budget_reached'
          ? ['warn', 'Paused']
          : chatStatus.reason === 'not_included'
            ? ['warn', 'Not on Free']
            : ['error', 'No API key']
}

function Rows({ rows }: { rows: [string, string, Conn?][] }) {
  return (
    <dl className="meta">
      {rows.map(([k, v, s]) => (
        <div key={k}><dt>{k}</dt><dd className={s ?? ''}>{v}</dd></div>
      ))}
    </dl>
  )
}

const PROVIDER_NAMES: Record<string, string> = {
  mistral: 'Mistral', anthropic: 'Anthropic', google: 'Google', openai_compatible: 'OpenAI-compatible server',
}

/** "Mistral · api.eu.mistral.ai": the company the calls go to, and the address. */
function servedBy(h: HealthDetails): string {
  const name = PROVIDER_NAMES[h.llm_provider] ?? h.llm_provider
  return h.llm_host ? `${name} · ${h.llm_host}` : name
}

const MODEL_NAMES: Record<string, string> = {
  'deepseek-v4-1-flash-1017': 'DeepSeek V4.1 Flash',
  'mistral-large-latest': 'Mistral Large',
  'mistral-small-latest': 'Mistral Small',
}

/** Most spent first, e.g. "Mistral Large $0.08 · Mistral Small $0.04". */
function spendByModel(byModel: Record<string, number>): string {
  const rows = Object.entries(byModel).sort((a, b) => b[1] - a[1])
  return rows.map(([m, usd]) => `${MODEL_NAMES[m] ?? m} $${usd.toFixed(2)}`).join(' · ') || '—'
}

export function CoachStatusSheet({ details, onClose }: { details: HealthDetails | null; onClose: () => void }) {
  const { chatStatus, usage } = useStore()
  const health = details
  const b = chatStatus?.budget
  return (
    <Sheet title="Coach model" onClose={onClose}>
      <Rows rows={[
        // What runs now, from the server's routing (the usage history below can still
        // list models the coach no longer uses).
        ...(health?.llm_models ?? []).map(m => [m.job, m.name] as [string, string]),
        ['Served by', health ? servedBy(health) : '—'],
        ['API key', chatStatus ? (chatStatus.llm_offline ? 'Not set' : 'Set') : '—', chatStatus ? (chatStatus.llm_offline ? 'error' : 'ok') : undefined],
        ...([
          ['Budget', b ? (b.monthly_budget_usd > 0 ? `$${b.spent_usd.toFixed(2)} of $${b.monthly_budget_usd.toFixed(2)}` : `$${b.spent_usd.toFixed(2)} · no cap`) : '—', b?.reached ? 'warn' : undefined],
          ['Your spend this month', usage ? `$${usage.month_usd.toFixed(2)}` : '—'],
          ['Your calls (all time)', usage ? String(usage.event_count) : '—'],
          ['Your spend (all time)', usage ? `$${usage.total_usd.toFixed(2)}` : '—'],
          ['Your spend by model', usage ? spendByModel(usage.by_model) : '—'],
        ] as [string, string, Conn?][]),
        ['Database', health ? health.database + (health.database_error ? `: ${health.database_error}` : '') : '—', health ? (health.database === 'ok' ? 'ok' : 'error') : undefined],
      ]} />
    </Sheet>
  )
}

type Kind = 'monthly' | 'months_3' | 'months_6' | 'months_12'
const KINDS: { kind: Kind; label: string }[] = [
  { kind: 'monthly', label: 'Monthly' },
  { kind: 'months_3', label: '3 months' },
  { kind: 'months_6', label: '6 months' },
  { kind: 'months_12', label: '12 months' },
]

/** Buy through the Stripe sandbox with a test card: no real money. Comes back to
 *  /settings?paid=1 like a real payment. */
export function TestPaymentSheet({ m, onClose }: { m: Membership; onClose: () => void }) {
  const { toast, offline } = useStore()
  const [busy, setBusy] = useState(false)
  const kinds = KINDS.filter((k) => k.kind === 'monthly' || m.prices[k.kind])
  const [kind, setKind] = useState<Kind>(kinds[0]?.kind ?? 'monthly')
  return (
    <Sheet title="Test payment" onClose={onClose}>
      <p className="detail">Stripe sandbox: pay with a test card. No real money moves.</p>
      <ul className="options" role="radiogroup" aria-label="What to buy">
        {kinds.map((k) => {
          const price = money(m.prices[k.kind])
          return (
            <li key={k.kind}>
              <button className={`option${kind === k.kind ? ' on' : ''}`} role="radio"
                aria-checked={kind === k.kind} onClick={() => setKind(k.kind)}>
                <span className="option-dot" aria-hidden />
                <span className="option-body">
                  <span className="option-title">{price ? `${k.label} · ${price}` : k.label}</span>
                </span>
              </button>
            </li>
          )
        })}
      </ul>
      <button className="btn primary block membership-buy" disabled={busy || offline} onClick={async () => {
        setBusy(true)
        try {
          window.location.assign(await startCheckout(kind, true))
        } catch (e) {
          toast(errMsg(e), 'error')
          setBusy(false)
        }
      }}>{busy ? 'Opening…' : 'Continue to test payment'}</button>
    </Sheet>
  )
}

export function DevSheet({ onClose }: { onClose: () => void }) {
  const { toast } = useStore()
  const [confirmWipe, setConfirmWipe] = useState(false)
  const [busy, setBusy] = useState(false)
  return (
    <Sheet title="Developer" onClose={onClose}>
      <div className="action-list">
        <button className="action-row" onClick={async () => {
          try {
            const data = await getConversationsJson()
            await navigator.clipboard.writeText(JSON.stringify(data, null, 2))
            toast('Conversations copied')
          } catch (e) {
            toast(errMsg(e), 'error')
          }
        }}>
          Copy conversations as JSON
        </button>
        <button className="action-row danger" disabled={busy} onClick={async () => {
          if (!confirmWipe) {
            setConfirmWipe(true)
            setTimeout(() => setConfirmWipe(false), 5000)
            return
          }
          setBusy(true)
          try {
            await wipeUserData()
            await forgetLocalData()
            try { localStorage.clear() } catch { /* ignore */ }
            window.location.reload()
          } catch (e) {
            toast(errMsg(e), 'error')
            setBusy(false)
          }
        }}>
          {busy ? 'Wiping…' : confirmWipe ? 'Tap again to wipe all data' : 'Wipe all data'}
        </button>
      </div>
    </Sheet>
  )
}
