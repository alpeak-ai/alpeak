import { useEffect, useState } from 'react'
import { Trans } from '@lingui/react/macro'
import {
  confirmProfileTrait,
  correctProfileTrait,
  deleteMyAccount,
  downloadMyData,
  createProfileTrait,
  deleteCoachNote,
  getAccountSettings,
  getConversationsJson,
  getHealthDetails,
  getMe,
  rejectProfileTrait,
  restartOnboarding,
  saveAccountSettings,
  startAsNewMember,
  wipeUserData,
  withdrawConsent,
} from '../api'
import type { AccountSettings } from '../api'
import { signedOut, signInEnabled, signOut } from '../auth'
import { currentLocale, intlLocale, LANGUAGE_NAMES, PREVIEW, SHIPPED } from '../i18n'
import { chooseLocale } from '../i18n/account'
import { forgetLocalData } from '../localData'
import { useStore } from '../store'
import { testMemberId } from '../testMember'
import type { HealthDetails, ProfileTrait, RungInfo } from '../types'
import { confirmQuestion, GROUP_ORDER, groupLabel, provenance, traitGroup, traitLabel, traitValue } from '../lib/traits'
import { ValueEditor, draftValid } from './ValueEditor'
import { ProfileCards, sectionTitle } from './ProfileCards'
import type { Save } from './ProfileCards'
import { errMsg } from '../lib/sessionOps'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'
import { IntegrationsSheet, integrationsBadge } from './Integrations'
import { AdminPage } from './Admin'
import { MembershipRow, MembershipSheet, useMembership } from './Membership'
import { PrivacyNotice } from './Consent'
import type { Conn } from './Integrations'
import { t } from '@lingui/core/macro'

/** Parse a typed value: a number, a comma-separated list ("barbell, dumbbells"), else text. */
function parseValue(text: string): unknown {
  const v = text.trim()
  if (!v) return ''
  if (/^-?\d+([.,]\d+)?$/.test(v)) return Number(v.replace(',', '.'))
  if (v.includes(',')) return v.split(',').map((x) => x.trim()).filter(Boolean)
  return v
}

function rungMap(tr: ProfileTrait | undefined, declaredOnly = false): Record<string, RungInfo> {
  if (!tr || !tr.value || typeof tr.value !== 'object' || Array.isArray(tr.value)) return {}
  if (declaredOnly && tr.source !== 'declared' && !tr.metadata?.confirmed_by_user) return {}
  return tr.value as Record<string, RungInfo>
}

/**
 * Profile (DESIGN.md §13): what the coach plans around. The overview (/profile) is quick
 * questions plus one line per section; each section opens on its own screen
 * (/profile/<section>). Settings is its own tab (/settings): account, integrations, data,
 * start over, admin tools.
 */
export function Profile() {
  const { profile, offline, reloadProfile, toast, section, openSection } = useStore()
  const [editing, setEditing] = useState<ProfileTrait | null>(null)
  const [adding, setAdding] = useState(false)
  const [busy, setBusy] = useState(false)
  const [info, setInfo] = useState<string | null>(null)

  const traits = (profile?.traits ?? []).filter((t) => t.status !== 'rejected' && t.status !== 'superseded')
  const byKey = new Map(traits.map((t) => [t.key, t]))
  const toConfirm = new Set(profile?.to_confirm ?? [])
  const candidates = traits.filter((t) => toConfirm.has(t.key))
  const sp = profile?.structured
  const options = profile?.options
  const title = section ? sectionTitle(section) : null

  // Only what no section shows already, so nothing appears twice.
  const otherKeys = profile?.other_facts ? new Set(profile.other_facts) : null
  const others = traits.filter((t) => !otherKeys || otherKeys.has(t.key))
  const groups = new Map<string, ProfileTrait[]>()
  for (const t of others) {
    const g = traitGroup(t.key, profile?.categories?.[t.key])
    if (!groups.has(g)) groups.set(g, [])
    groups.get(g)!.push(t)
  }
  for (const list of groups.values()) list.sort((a, b) => traitLabel(a.key).localeCompare(traitLabel(b.key)))

  async function run(fn: () => Promise<unknown>, ok: string): Promise<boolean> {
    setBusy(true)
    try {
      await fn()
      toast(ok)
      setEditing(null)
      setAdding(false)
      await reloadProfile()
      return true
    } catch (e) {
      toast(errMsg(e), 'error')
      await reloadProfile()
      return false
    } finally {
      setBusy(false)
    }
  }

  const save: Save = (pairs, ok) =>
    run(async () => {
      for (const [k, v] of pairs) await createProfileTrait(k, v)
    }, ok)

  // One plain question per row ("Would you rather train with dumbbells?"): tap it to
  // change the answer instead.
  const confirmRows = candidates.map((tr) => (
    <div className="trait-row" key={tr.id}>
      <button className="trait-main" onClick={() => setEditing(tr)}>
        <span className="trait-question">{confirmQuestion(tr, profile?.questions)}</span>
      </button>
      <button
        className="btn small ghost"
        disabled={busy || offline}
        onClick={() => void run(() => rejectProfileTrait(tr.key, 'rejected on profile'), t`Removed`)}
      >
        <Trans>No</Trans>
      </button>
      <button className="btn small" disabled={busy || offline} onClick={() => void run(() => confirmProfileTrait(tr.key), t`Confirmed`)}>
        <Trans>Yes</Trans>
      </button>
    </div>
  ))

  const factList = (
    <>
      {GROUP_ORDER.filter((g) => groups.has(g)).map((g) => (
        <div className="fact-group" key={g}>
          {groups.size > 1 && <h4 className="fact-group-title">{groupLabel(g as Parameters<typeof groupLabel>[0])}</h4>}
          <div className="trait-rows">
            {groups.get(g)!.map((t) => (
              <div className="trait-row" key={t.id}>
                <button className="trait-main" onClick={() => !offline && setEditing(t)}>
                  <span className="trait-label">{traitLabel(t.key)}</span>
                  <span className="trait-value">{traitValue(t)}</span>
                </button>
                <InfoButton trait={t} open={info === t.id} onToggle={() => setInfo(info === t.id ? null : t.id)} />
                {info === t.id && <p className="provenance">{provenance(t)}</p>}
              </div>
            ))}
          </div>
        </div>
      ))}
      {others.length === 0 && <p className="hint"><Trans>Anything else the coach picks up shows here.</Trans></p>}
      {!offline && (
        <button className="btn secondary block add-fact" onClick={() => setAdding(true)}>
          <Icon name="plus" size={18} /> <Trans>Add something</Trans>
        </button>
      )}
    </>
  )

  return (
    <div className="screen">
      <header className={title ? 'screen-head row section-head' : 'screen-head row'}>
        {title && (
          <button className="icon-btn back" aria-label={t`Back to Profile`} onClick={() => openSection(null)}>
            <Icon name="chevron" size={22} className="flip-x" />
          </button>
        )}
        <div className="grow"><h1>{title ?? t`Profile`}</h1></div>
      </header>

      {!profile ? (
        <div className="card skeleton" style={{ height: 160 }} />
      ) : sp && options ? (
        <ProfileCards
          sp={sp}
          options={options}
          measuredRungs={rungMap(byKey.get('capability_rungs'))}
          declaredRungs={rungMap(byKey.get('declared_capabilities'), true)}
          offline={offline}
          busy={busy}
          save={save}
          notify={(m) => toast(m, 'error')}
          toConfirm={{ rows: confirmRows, count: candidates.length }}
          otherFacts={factList}
          notes={profile.coach_notes ?? []}
          onRemoveNote={(id) => void run(() => deleteCoachNote(id), t`Removed`)}
          section={title ? section : null}
          onOpen={openSection}
        />
      ) : null}

      {editing && (
        <TraitSheet
          trait={editing}
          busy={busy}
          onClose={() => setEditing(null)}
          onSave={(v) => void run(() => correctProfileTrait(editing.key, v), t`Saved`)}
          onDelete={() => void run(() => rejectProfileTrait(editing.key, 'removed on profile'), t`Removed`)}
        />
      )}
      {adding && (
        <AddSheet busy={busy} onClose={() => setAdding(false)} onAdd={(k, v) => void run(() => createProfileTrait(k, v), t`Added`)} />
      )}
    </div>
  )
}

type SettingsSheet = 'coach' | 'integrations' | 'dev' | 'restart' | 'data' | 'language' | 'membership'

/** Settings, its own tab: what people change rarely, most-used first. */
export function Settings() {
  const { usage, health, plan, startTour, offline, toast, section, openSettings } = useStore()
  const [sheet, setSheet] = useState<SettingsSheet | null>(null)
  const conn = useConn()
  const admin = useIsAdmin()
  const details = useHealthDetails(admin)
  const languages = admin ? [...SHIPPED, ...PREVIEW] : SHIPPED
  const [membership, reloadMembership] = useMembership()
  // Back from the pay page (/settings?paid=1): open Membership, which waits for the payment.
  const [paid] = useState(() => new URLSearchParams(window.location.search).get('paid') === '1')
  // The three-month reminder email links to /settings?data=1: open Your data to download.
  const [wantsData] = useState(() => new URLSearchParams(window.location.search).get('data') === '1')
  useEffect(() => {
    if (!paid && !wantsData) return
    setSheet(paid ? 'membership' : 'data')
    window.history.replaceState(null, '', window.location.pathname)
  }, [paid, wantsData])
  // Admin is a screen of its own (/settings/admin), with a way back.
  if (section === 'admin' && admin) return <AdminPage onBack={() => openSettings()} />
  return (
    <div className="screen">
      <header className="screen-head">
        <h1><Trans>Settings</Trans></h1>
      </header>

      <section className="card settings-card">
        <CoachingThisMonth />
        <MembershipRow m={membership} onOpen={() => setSheet('membership')} />
        <button className="setting" onClick={() => setSheet('integrations')}>
          <span className="grow"><Trans>Integrations</Trans></span>
          <span className={`badge ${conn.integrations[0]}`}>{conn.integrations[1]}</span>
          <Icon name="chevron" size={16} />
        </button>
        <button className="setting" onClick={() => setSheet('data')}>
          <span className="grow"><Trans>Your data</Trans></span>
          <Icon name="chevron" size={16} />
        </button>
        <CoachEmailsRow />
        {languages.length > 1 && (
          <button className="setting" onClick={() => setSheet('language')}>
            <span className="grow"><Trans>Language</Trans></span>
            <span className="muted">{LANGUAGE_NAMES[currentLocale()] ?? currentLocale()}</span>
            <Icon name="chevron" size={16} />
          </button>
        )}
        {plan && (
          <button className="setting" onClick={startTour}>
            <span className="grow"><Trans>Show me around</Trans></span>
            <Icon name="chevron" size={16} />
          </button>
        )}
        <button className="setting" onClick={() => setSheet('restart')}>
          <span className="grow"><Trans>Start over</Trans></span>
          <Icon name="chevron" size={16} />
        </button>
        {testMemberId() && (
          // PR previews only (testMember.ts): erase everything and open as someone new.
          <button className="setting" disabled={offline} onClick={() => {
            startAsNewMember().catch((e) => toast(errMsg(e), 'error'))
          }}>
            <span className="grow"><Trans>Wipe all data</Trans></span>
          </button>
        )}
        {signInEnabled() && (
          <button className="setting" onClick={() => { void signOut() }}>
            <span className="grow"><Trans>Sign out</Trans></span>
          </button>
        )}
      </section>

      {admin && (
        <section className="card settings-card">
          <div className="card-head"><h3>Server</h3></div>
          <button className="setting" onClick={() => openSettings('admin')}>
            <span className="grow">Admin</span>
            <Icon name="chevron" size={16} />
          </button>
          <button className="setting" onClick={() => setSheet('coach')}>
            <span className="grow">Coach model</span>
            <span className={`badge ${conn.coach[0]}`}>{conn.coach[1]}</span>
            <Icon name="chevron" size={16} />
          </button>
          <div className="setting static">
            <span className="grow">Usage this month</span>
            <span className="muted num">{usage ? `$${usage.month_usd.toFixed(2)}` : '—'}</span>
          </div>
          {details?.debug_routes && (
            <button className="setting" onClick={() => setSheet('dev')}>
              <span className="grow">Developer</span>
              <Icon name="chevron" size={16} />
            </button>
          )}
        </section>
      )}

      <p className="version">
        <Trans>Version {__APP_VERSION__}</Trans>
        {health && health.version !== __APP_VERSION__ && (
          <span className="version-skew"> · <Trans>server {health.version} (reload to update)</Trans></span>
        )}
      </p>

      {sheet === 'coach' && <CoachStatusSheet details={details} onClose={() => setSheet(null)} />}
      {sheet === 'integrations' && <IntegrationsSheet onClose={() => setSheet(null)} />}
      {sheet === 'dev' && <DevSheet onClose={() => setSheet(null)} />}
      {sheet === 'restart' && <StartOverSheet onClose={() => setSheet(null)} />}
      {sheet === 'data' && <MyDataSheet onClose={() => setSheet(null)} />}
      {sheet === 'language' && <LanguageSheet languages={languages} onClose={() => setSheet(null)} />}
      {sheet === 'membership' && membership && (
        <MembershipSheet initial={membership} paid={paid} onClose={() => { setSheet(null); void reloadMembership() }} />
      )}
    </div>
  )
}

/** "Emails from your coach: On/Off", a tap switches it. Only where the server sends email. */
function CoachEmailsRow() {
  const { toast, offline } = useStore()
  const [s, setS] = useState<AccountSettings | null>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let live = true
    getAccountSettings().then((r) => { if (live) setS(r) }).catch(() => {})
    return () => { live = false }
  }, [])
  if (!s?.sends_email) return null
  const on = s.coach_emails !== false
  return (
    <button className="setting" role="switch" aria-checked={on} disabled={busy || offline} data-testid="coach-emails"
      onClick={async () => {
        setBusy(true)
        try { setS(await saveAccountSettings({ coach_emails: !on })) } catch (e) { toast(errMsg(e), 'error') }
        setBusy(false)
      }}>
      <span className="grow"><Trans>Emails from your coach</Trans></span>
      <span className="muted">{on ? t`On` : t`Off`}</span>
    </button>
  )
}

/** Pick the language the app is in. A language still being translated (admins only)
 *  is marked, since parts of the app stay in English. */
function LanguageSheet({ languages, onClose }: { languages: string[]; onClose: () => void }) {
  const [busy, setBusy] = useState(false)
  const current = currentLocale()
  return (
    <Sheet title={t`Language`} onClose={onClose}>
      <div className="settings-card">
        {languages.map((lang) => (
          <button
            key={lang}
            className="setting"
            aria-pressed={lang === current}
            disabled={busy}
            onClick={async () => {
              setBusy(true)
              await chooseLocale(lang)
              setBusy(false)
              onClose()
            }}
          >
            <span className="grow" lang={lang}>{LANGUAGE_NAMES[lang] ?? lang}</span>
            {lang === current && <Icon name="check" size={16} />}
          </button>
        ))}
      </div>
    </Sheet>
  )
}

/** Small "i" that reveals where a trait comes from (source, confidence, evidence). */
function InfoButton({ trait, open, onToggle }: { trait: ProfileTrait; open: boolean; onToggle: () => void }) {
  return (
    <button
      className={`info-btn ${open ? 'on' : ''}`}
      aria-label={t`Where "${traitLabel(trait.key)}" comes from`}
      aria-expanded={open}
      onClick={onToggle}
    >
      <Icon name="info" size={16} />
    </button>
  )
}

function TraitSheet({ trait, busy, onClose, onSave, onDelete }: {
  trait: ProfileTrait; busy: boolean; onClose: () => void; onSave: (v: unknown) => void; onDelete: () => void
}) {
  const [draft, setDraft] = useState<unknown>(trait.value)
  const [confirmDel, setConfirmDel] = useState(false)
  return (
    <Sheet
      title={traitLabel(trait.key)}
      onClose={onClose}
      footer={
        <div className="row-split">
          <button className={`btn ${confirmDel ? 'danger' : 'ghost'}`} disabled={busy} onClick={() => (confirmDel ? onDelete() : setConfirmDel(true))}>
            {confirmDel ? t`Confirm delete` : t`Delete`}
          </button>
          <button className="btn primary" disabled={busy || !draftValid(draft)} onClick={() => onSave(draft)}><Trans>Save</Trans></button>
        </div>
      }
    >
      <ValueEditor initial={trait.value} onChange={setDraft} />
      <p className="provenance">{provenance(trait)}</p>
    </Sheet>
  )
}

function AddSheet({ busy, onClose, onAdd }: { busy: boolean; onClose: () => void; onAdd: (k: string, v: unknown) => void }) {
  const [k, setK] = useState('')
  const [v, setV] = useState('')
  const key = k.trim().toLowerCase().replace(/\s+/g, '_')
  return (
    <Sheet
      title={t`Add something`}
      onClose={onClose}
      footer={<button className="btn primary block" disabled={busy || !key || !v.trim()} onClick={() => onAdd(key, parseValue(v))}><Trans>Add</Trans></button>}
    >
      <label className="field">
        <span><Trans>What</Trans></span>
        <input value={k} onChange={(e) => setK(e.target.value)} placeholder={t`injuries`} autoFocus />
      </label>
      <label className="field">
        <span><Trans>Value</Trans></span>
        <input value={v} onChange={(e) => setV(e.target.value)} placeholder={t`left knee (commas make a list)`} />
      </label>
    </Sheet>
  )
}

function useConn() {
  const { chatStatus, integrations, offline } = useStore()
  const coach: [Conn, string] = offline
    ? ['error', t`Offline`]
    : !chatStatus
      ? ['unknown', '—']
      : chatStatus.reason === 'ok'
        ? ['ok', t`Connected`]
        : chatStatus.reason === 'budget_reached'
          ? ['warn', t`Paused`]
          : chatStatus.reason === 'not_included'
            ? ['warn', t`Not on Free`]
          : ['error', t`No API key`]
  return { coach, integrations: integrationsBadge(integrations) }
}

/** An admin's view of the server's setup (null until loaded, or for anyone else). */
function useHealthDetails(admin: boolean): HealthDetails | null {
  const [details, setDetails] = useState<HealthDetails | null>(null)
  useEffect(() => {
    if (!admin) return
    getHealthDetails().then(setDetails).catch(() => setDetails(null))
  }, [admin])
  return details
}

/** Does this person run the server (an admin)? Without sign-in the server has one user,
 *  its admin. Signed in: ask the server. */
function useIsAdmin(): boolean {
  const [admin, setAdmin] = useState(!signInEnabled() && !testMemberId())
  useEffect(() => {
    if (!signInEnabled() && !testMemberId()) return
    getMe().then((me) => setAdmin(me.admin ?? me.owner)).catch(() => setAdmin(false))
  }, [])
  return admin
}

function shortDate(iso: string): string {
  return new Date(iso + 'T12:00:00').toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short' })
}

/** A member's coaching this month: a share and plain words, never dollars. */
function CoachingThisMonth() {
  const { chatStatus } = useStore()
  const a = chatStatus?.allowance
  // Included has no monthly share to show.
  if (!a || a.tier === 'included' || a.tier === 'owner') return null
  const free = a.tier === 'free'
  const trialEnds = a.trial_ends_on ? shortDate(a.trial_ends_on) : ''
  const renews = shortDate(a.resets_on)
  const note = free
    ? a.message
    : a.tier === 'trial' && a.trial_ends_on
      ? t`Your trial runs until ${trialEnds}. After that your plan, logging and sync stay, but chatting with your coach, weekly adjustments and learning from your workouts need the Coach plan.`
      : a.state === 'ok'
        ? t`Renews ${renews}.`
        : a.message
  return (
    <div className="setting static allowance">
      <div className="allowance-head">
        <span className="grow"><Trans>Coaching this month</Trans></span>
        {!free && <span className="muted num"><Trans>{a.percent_used}% used</Trans></span>}
      </div>
      {!free && (
        <div className={`allowance-bar ${a.state}`} role="progressbar" aria-valuenow={a.percent_used} aria-valuemin={0} aria-valuemax={100}>
          <span style={{ width: `${a.percent_used}%` }} />
        </div>
      )}
      {/* What spends it, in plain words (first outside tester, 2026-11-29: "5% used" after setup, with no idea by what). */}
      {!free && <p className="allowance-note muted"><Trans>Setting up your plan and chats use your monthly coaching.</Trans></p>}
      <p className="allowance-note muted">{note}</p>
    </div>
  )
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

function CoachStatusSheet({ details, onClose }: { details: HealthDetails | null; onClose: () => void }) {
  const { chatStatus, usage } = useStore()
  const health = details
  // Spend is for admins to see; the server sends members no dollars.
  const admin = useIsAdmin()
  const b = chatStatus?.budget
  return (
    <Sheet title="Coach model" onClose={onClose}>
      <Rows rows={[
        // What runs now, from the server's routing (the usage history below can still
        // list models the coach no longer uses).
        ...(health?.llm_models ?? []).map(m => [m.job, m.name] as [string, string]),
        ['Served by', health ? servedBy(health) : '—'],
        ['API key', chatStatus ? (chatStatus.llm_offline ? 'Not set' : 'Set') : '—', chatStatus ? (chatStatus.llm_offline ? 'error' : 'ok') : undefined],
        ...(admin ? [
          ['Budget', b ? (b.monthly_budget_usd > 0 ? `$${b.spent_usd.toFixed(2)} of $${b.monthly_budget_usd.toFixed(2)}` : `$${b.spent_usd.toFixed(2)} · no cap`) : '—', b?.reached ? 'warn' : undefined],
          ['Your calls (all time)', usage ? String(usage.event_count) : '—'],
          ['Your spend (all time)', usage ? `$${usage.total_usd.toFixed(2)}` : '—'],
          ['Your spend by model', usage ? spendByModel(usage.by_model) : '—'],
        ] as [string, string, Conn?][] : []),
        ['Database', health ? health.database + (health.database_error ? `: ${health.database_error}` : '') : '—', health ? (health.database === 'ok' ? 'ok' : 'error') : undefined],
      ]} />
    </Sheet>
  )
}

/** Start over: the plan and the setup answers go, the coach asks the questions again.
 *  Logged workouts and connected apps stay. */
function StartOverSheet({ onClose }: { onClose: () => void }) {
  const { offline, setOnboarding, reloadPlan, reloadMessages, reloadProfile, setTab, toast } = useStore()
  const [busy, setBusy] = useState(false)
  return (
    <Sheet
      title={t`Start over?`}
      onClose={onClose}
      footer={
        <div className="row-end" style={{ marginTop: 0 }}>
          <button className="btn secondary" disabled={busy} onClick={onClose}><Trans>Cancel</Trans></button>
          <button className="btn danger" disabled={busy || offline} onClick={async () => {
            setBusy(true)
            try {
              setOnboarding(await restartOnboarding())
              await reloadPlan()
              await reloadMessages()
              void reloadProfile()
              onClose()
              setTab('coach')
            } catch (e) {
              toast(offline ? t`You're offline. Try again when connected.` : errMsg(e), 'error')
              setBusy(false)
            }
          }}>{busy ? t`Starting over…` : t`Start over`}</button>
        </div>
      }
    >
      <p className="detail"><Trans>Your plan and your setup answers are cleared, and the coach asks the questions again.</Trans></p>
      <p className="detail"><Trans>Your logged workouts and connected apps stay.</Trans></p>
    </Sheet>
  )
}

/** Download everything, take the OK back, or delete the account. */
function MyDataSheet({ onClose }: { onClose: () => void }) {
  const { offline, toast } = useStore()
  const [busy, setBusy] = useState<null | 'export' | 'delete' | 'stop'>(null)
  const [confirm, setConfirm] = useState(false)
  const [confirmStop, setConfirmStop] = useState(false)
  const [notice, setNotice] = useState(false)
  if (notice) return <PrivacyNotice onClose={() => setNotice(false)} />
  return (
    <Sheet title={t`Your data`} onClose={onClose}>
      <p className="detail"><Trans>Download everything the app keeps about you: your profile, plans, workouts, health data and your chat with the coach, as one file.</Trans></p>
      <div className="action-list">
        <button className="action-row" disabled={!!busy || offline} onClick={async () => {
          setBusy('export')
          try { await downloadMyData() } catch (e) { toast(errMsg(e), 'error') }
          setBusy(null)
        }}>{busy === 'export' ? t`Preparing…` : t`Download my data`}</button>
        <button className="action-row" onClick={() => setNotice(true)}><Trans>Privacy notice</Trans></button>
      </div>
      {signInEnabled() && (
        <>
          <p className="detail"><Trans>If you stop the app using your data, it stops syncing, coaching and using AI with it. Your data stays, so you can still download it, or pick up where you left off by agreeing again next time you open the app.</Trans></p>
          <div className="action-list">
            <button className="action-row" disabled={!!busy || offline} onClick={async () => {
              if (!confirmStop) {
                setConfirmStop(true)
                setTimeout(() => setConfirmStop(false), 5000)
                return
              }
              setBusy('stop')
              try {
                await withdrawConsent()
                window.location.reload() // back to the consent screen
              } catch (e) {
                toast(errMsg(e), 'error')
                setBusy(null)
              }
            }}>{busy === 'stop' ? t`Stopping…` : confirmStop ? t`Tap again to stop` : t`Stop using my data`}</button>
          </div>
          <p className="detail"><Trans>Deleting your account erases your profile, plans, workouts, health data and chat. Your sign-in is deleted too. It can't be undone.</Trans></p>
          <div className="action-list">
            <button className="action-row danger" disabled={!!busy || offline} onClick={async () => {
              if (!confirm) {
                setConfirm(true)
                setTimeout(() => setConfirm(false), 5000)
                return
              }
              setBusy('delete')
              try {
                const { sign_in_deleted } = await deleteMyAccount()
                await forgetLocalData()
                try { localStorage.clear() } catch { /* private mode */ }
                // A deleted sign-in has no session left at the provider to end.
                if (sign_in_deleted) signedOut()
                else await signOut()
              } catch (e) {
                toast(errMsg(e), 'error')
                setBusy(null)
              }
            }}>{busy === 'delete' ? t`Deleting…` : confirm ? t`Tap again to delete for good` : t`Delete my account`}</button>
          </div>
        </>
      )}
    </Sheet>
  )
}

function DevSheet({ onClose }: { onClose: () => void }) {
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
