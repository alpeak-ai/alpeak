import { t } from '@lingui/core/macro'
import { Trans } from '@lingui/react/macro'
import { intlLocale } from '../i18n'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { deleteMember, getAdminMembers, getAllowance, getGarminSetup, getJoinSettings, getWaitlist, inviteFromWaitlist, letMemberIn, liftMemberHold, removeFromWaitlist, removeManyFromWaitlist, saveAllowance, saveJoinSettings, setMemberBlocked, setMemberRole, setMemberTier } from '../api'
import { useStore } from '../store'
import type { AdminAllowance, AdminJoin, AdminMember, AllowanceSettings, GarminSetup, JoinSettings, MemberProblem, MemberTier, SentEmail, WaitlistEntry } from '../types'
import { errMsg } from '../lib/sessionOps'
import { Icon } from './ui/Icon'
import { PREVIEW, SHIPPED } from '../i18n'
import { LanguageSheet } from './LanguageSheet'
import { useMembership } from './Membership'
import { CoachStatusSheet, DevSheet, TestPaymentSheet, useCoachBadge, useHealthDetails } from './ServerSheets'
import { AdminFeedbackCard, AdminUseCard } from './AdminInsights'
import { AdminTestAccountsCard } from './AdminTestAccounts'
import { AdminWelcomeNoteCard } from './AdminWelcomeNote'
import { AdminVersionsCard, useAdminVersions, versionsSummary } from './AdminVersions'
import { adminScreens } from '../hosted'
import type { HostedAdminScreen } from '../hosted'

/** The server's own tools, which used to sit in Settings: an admin's Settings looks
 *  exactly like a member's, so everything only an admin can see or do lives here. Rows
 *  in the overview's Server group; each opens a sheet. */
function ServerRows() {
  const details = useHealthDetails()
  const coach = useCoachBadge()
  const [membership] = useMembership()
  const [sheet, setSheet] = useState<null | 'coach' | 'test' | 'language' | 'dev'>(null)
  return (
    <>
      <button className="setting" onClick={() => setSheet('coach')} data-testid="admin-server">
        <span className="grow"><Trans>Coach model</Trans></span>
        <span className={`badge ${coach[0]}`}>{coach[1]}</span>
        <Icon name="chevron" size={16} />
      </button>
      {membership?.test_payments && (
        <button className="setting" onClick={() => setSheet('test')}>
          <span className="grow"><Trans>Test payment</Trans></span>
          <Icon name="chevron" size={16} />
        </button>
      )}
      {PREVIEW.length > 0 && (
        <button className="setting" onClick={() => setSheet('language')}>
          <span className="grow"><Trans>Languages being translated</Trans></span>
          <Icon name="chevron" size={16} />
        </button>
      )}
      {details?.debug_routes && (
        <button className="setting" onClick={() => setSheet('dev')}>
          <span className="grow"><Trans>Developer</Trans></span>
          <Icon name="chevron" size={16} />
        </button>
      )}
      {sheet === 'coach' && <CoachStatusSheet details={details} onClose={() => setSheet(null)} />}
      {sheet === 'test' && membership && <TestPaymentSheet m={membership} onClose={() => setSheet(null)} />}
      {sheet === 'language' && <LanguageSheet languages={[...SHIPPED, ...PREVIEW]} onClose={() => setSheet(null)} />}
      {sheet === 'dev' && <DevSheet onClose={() => setSheet(null)} />}
    </>
  )
}

/** The overview's Versions row: the live version, or what needs a look. On the hosted
 *  service its Features screen shows the versions too, and this row opens it. */
function VersionsRow({ title, testId, onOpen }: { title: string; testId: string; onOpen: () => void }) {
  const v = useAdminVersions()
  const summary = v && v !== 'failed' ? versionsSummary(v) : null
  return (
    <button className="setting" onClick={onOpen} data-testid={testId}>
      <span className="grow">{title}</span>
      {summary && <span className={`badge num ${summary[0]}`}>{summary[1]}</span>}
      <Icon name="chevron" size={16} />
    </button>
  )
}

const showsVersions = (s: HostedAdminScreen) => !!s.aliases?.includes('versions')

function VersionsScreen() {
  return <AdminVersionsCard versions={useAdminVersions()} />
}

/** Garmin's developer portal asks for two addresses: where people come back after
 *  connecting, and where Garmin sends new data. Shown once the program is set up. */
function GarminSetupCard({ setup }: { setup: GarminSetup }) {
  const { toast } = useStore()
  const copy = async (text: string) => {
    try { await navigator.clipboard.writeText(text); toast(t`Copied`) } catch { toast(t`Couldn't copy. Select the address instead.`, 'error') }
  }
  return (
    <section className="card admin-card" data-testid="admin-garmin">
      {!setup.public_url_set && <p className="hint admin-error"><Trans>Set PUBLIC_URL on the server first: these addresses start with it.</Trans></p>}
      <p className="hint"><Trans>In Garmin's developer portal, use this as the app's redirect address:</Trans></p>
      <p><code className="admin-code">{setup.callback_url}</code> <button className="link-btn" onClick={() => void copy(setup.callback_url)}><Trans>Copy</Trans></button></p>
      <p className="hint"><Trans>And this as the push address for every kind of data (workouts, sleep, daily summaries, HRV, deregistrations):</Trans></p>
      <p><code className="admin-code">{setup.push_url}</code> <button className="link-btn" onClick={() => void copy(setup.push_url)}><Trans>Copy</Trans></button></p>
      <p className="hint"><Trans>Keep the push address private: anyone who has it can send data in your members' names.</Trans></p>
    </section>
  )
}

// Same shape the server accepts today (services/api/app/routers/waitlist.py).
const PLAIN_EMAIL = /^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$/i
function isPlainEmail(email: string): boolean {
  return PLAIN_EMAIL.test(email) && !/^[=+\-@]/.test(email)
}

/**
 * Admin, a screen of its own (/settings/admin, admins only), most-acted-on first:
 * everyone waiting to get in (signed up and waiting, or on the website's list) with one
 * tap to let them in; who can join and the caps on new members; the members; and the
 * spending caps every member's monthly allowance comes from. Dollars are fine here;
 * members never see them.
 */

type Draft = Record<keyof AllowanceSettings, string>

const FIELDS = (): { key: keyof AllowanceSettings; label: string; unit: string; long: string; step: string }[] => [
  { key: 'trial_usd', label: t`Trial`, unit: t`$/mo`, long: t`Trial allowance`, step: '0.05' },
  { key: 'coach_usd', label: t`Coach`, unit: t`$/mo`, long: t`Coach allowance`, step: '0.05' },
  { key: 'members_ceiling_usd', label: t`All members`, unit: t`$/mo`, long: t`All members ceiling`, step: '0.5' },
  { key: 'trial_days', label: t`Trial length`, unit: t`days`, long: t`Trial length`, step: '1' },
  { key: 'background_share', label: t`Background`, unit: '%', long: t`Background share`, step: '5' },
]

function toDraft(a: AllowanceSettings): Draft {
  return {
    trial_usd: String(a.trial_usd),
    coach_usd: String(a.coach_usd),
    members_ceiling_usd: String(a.members_ceiling_usd),
    trial_days: String(a.trial_days),
    background_share: String(Math.round(a.background_share * 100)),
  }
}

/** The form as the API body, or the first problem with it. */
export function parseDraft(d: Draft): AllowanceSettings | string {
  const n = (k: keyof Draft) => (d[k].trim() === '' ? NaN : Number(d[k]))
  const body: AllowanceSettings = {
    trial_usd: n('trial_usd'),
    coach_usd: n('coach_usd'),
    members_ceiling_usd: n('members_ceiling_usd'),
    trial_days: n('trial_days'),
    background_share: n('background_share') / 100,
  }
  for (const f of FIELDS()) {
    const field = f.long
    if (!Number.isFinite(body[f.key]) || body[f.key] < 0) return t`${field} must be a number, 0 or more`
  }
  if (!Number.isInteger(body.trial_days) || body.trial_days < 1) return t`Trial length must be whole days, 1 or more`
  if (body.background_share <= 0 || body.background_share > 1) return t`Background share must be between 1 and 100%`
  return body
}

const usd = (v: number) => `$${v.toFixed(2)}`

function daysAgo(iso: string | null): string {
  if (!iso) return t`never`
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000)
  if (days <= 0) return t`today`
  if (days === 1) return t`yesterday`
  if (days < 30) return t`${days} days ago`
  return new Date(iso).toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short', year: 'numeric' })
}

/** Which email it was, for the admin (app.models.MailKind on the server). */
function emailName(kind: string): string {
  switch (kind) {
    case 'welcome': return t`Welcome`
    case 'youre_in': return t`You're in`
    case 'invite': return t`Invitation`
    case 'sign_in_code': return t`Sign-in code`
    case 'first_days': return t`First week check-in`
    case 'first_workout': return t`First workout reminder`
    case 'comeback': return t`Next workout ready`
    case 'gift_receipt': return t`Gift receipt`
    case 'gift': return t`Gift`
    default: return t`Email`
  }
}

const EMAILS_SHOWN = 10

const shortDate = (iso: string) => new Date(iso).toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short' })

/** What a member's health hold means, for the owner. */
export function holdLine(flags: string[]): string {
  if (flags.includes('minor')) return t`Said they are under 18: no coaching`
  return t`Plan on hold for a health reason`
}

function memberName(m: AdminMember): string {
  const short = m.user_id.slice(0, 8)
  return m.display_name || m.email || t`User ${short}`
}

export function tierLine(m: AdminMember): string {
  if (m.effective_tier === 'trial') {
    if (!m.trial_ends_on) return t`Trial`
    const ends = shortDate(m.trial_ends_on)
    return t`Trial · ends ${ends}`
  }
  if (m.effective_tier === 'coach') return t`Coach`
  if (m.effective_tier === 'included') return t`Coach, included`
  return m.tier === 'trial' ? t`Free · trial ended` : t`Free`
}

function Bar({ used, of }: { used: number; of: number }) {
  const pct = of > 0 ? Math.min(100, (used / of) * 100) : 0
  return (
    <div className={`admin-bar${pct >= 80 ? ' warn' : ''}`} aria-hidden="true">
      <span style={{ width: `${pct}%` }} />
    </div>
  )
}


/** One person waiting to get in: signed up and waiting (an account to let in), or an
 *  address on the website's list (no account yet: invite them). */
type Waiting =
  | { kind: 'account'; key: string; email: string; since: string; member: AdminMember }
  | { kind: 'site'; key: string; email: string; since: string; invitedAt: string | null }

/** Accounts first, then addresses not invited yet, then those already invited; oldest
 *  first within each, so letting in goes in the order people came. */
export function waitingList(members: AdminMember[], waitlist: WaitlistEntry[]): Waiting[] {
  const rank = (w: Waiting) => (w.kind === 'account' ? 0 : w.invitedAt ? 2 : 1)
  const rows: Waiting[] = [
    ...members.filter((m) => m.access === 'waiting').map((m): Waiting => ({
      kind: 'account', key: `a:${m.user_id}`, email: m.email || memberName(m), since: m.created_at, member: m,
    })),
    ...waitlist.map((w): Waiting => ({
      kind: 'site', key: `s:${w.email}`, email: w.email, since: w.created_at, invitedAt: w.invited_at ?? null,
    })),
  ]
  return rows.sort((a, b) => rank(a) - rank(b) || a.since.localeCompare(b.since))
}

/** Can be let in or invited right now (an invited address waits for them to sign up). */
const actionable = (w: Waiting) => w.kind === 'account' || !w.invitedAt

const INVITE_BATCH = 10 // emails go out one by one; keep each call short

export function AdminPage({ onBack }: { onBack: () => void }) {
  const { toast, offline } = useStore()
  const [allowance, setAllowance] = useState<AdminAllowance | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [members, setMembers] = useState<AdminMember[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [busy, setBusy] = useState<string | null>(null) // a row's key or member id, '*' for a bulk action
  const [waitlist, setWaitlist] = useState<WaitlistEntry[] | null>(null)
  const [waitlistSynced, setWaitlistSynced] = useState(true)
  const [join, setJoin] = useState<AdminJoin | null>(null)
  const [dailyDraft, setDailyDraft] = useState('')
  const [maxDraft, setMaxDraft] = useState('')
  const [savingJoin, setSavingJoin] = useState(false)
  const [waitFilter, setWaitFilter] = useState('')
  const [memberFilter, setMemberFilter] = useState('')
  const [confirm, setConfirm] = useState<'all' | 'remove' | null>(null)
  const [garmin, setGarmin] = useState<GarminSetup | null>(null)
  const route = useAdminRoute()
  const go = route.go
  const [deleteAsk, setDeleteAsk] = useState<string | null>(null) // member asked "tap again to delete"

  useEffect(() => { window.scrollTo({ top: 0 }) }, [])

  useEffect(() => {
    let live = true
    Promise.all([getAllowance(), getAdminMembers(), getWaitlist(), getJoinSettings()])
      .then(([a, m, w, j]) => {
        if (!live) return
        setAllowance(a)
        setDraft(toDraft(a))
        setMembers(m)
        setJoinState(j)
        setWaitlist(w.entries)
        setWaitlistSynced(w.synced)
      })
      .catch((e) => live && setError(errMsg(e)))
    // Garmin's addresses: only on the hosted service, once its program is set up.
    getGarminSetup().then((g) => { if (live) setGarmin(g) }).catch(() => {})
    return () => { live = false }
  }, [])

  function setJoinState(j: AdminJoin) {
    setJoin(j)
    setDailyDraft(String(j.daily_new_members))
    setMaxDraft(String(j.max_members ?? 0))
  }

  async function reloadJoin() {
    try { setJoinState(await getJoinSettings()) } catch { /* the numbers catch up on the next open */ }
  }

  function askTwice(what: 'all' | 'remove'): boolean {
    if (confirm === what) {
      setConfirm(null)
      return true
    }
    setConfirm(what)
    setTimeout(() => setConfirm((c) => (c === what ? null : c)), 5000)
    return false
  }

  const parsed = draft ? parseDraft(draft) : null
  const dirty = !!(draft && allowance && FIELDS().some((f) => draft[f.key] !== toDraft(allowance)[f.key]))
  const invalid = typeof parsed === 'string' ? parsed : null

  async function save() {
    if (!parsed || typeof parsed === 'string') return
    setSaving(true)
    try {
      const a = await saveAllowance(parsed)
      setAllowance(a)
      setDraft(toDraft(a))
      // Allowances shown per member follow the new caps.
      setMembers(await getAdminMembers())
      toast(t`Caps saved`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setSaving(false)
    }
  }

  /** Run a change to one member and put the row the server sends back in its place. */
  async function memberChange(m: AdminMember, run: () => Promise<AdminMember>, done: (row: AdminMember) => string) {
    setBusy(m.user_id)
    try {
      const row = await run()
      setMembers((list) => list?.map((x) => (x.user_id === row.user_id ? row : x)) ?? null)
      toast(done(row))
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(null)
    }
  }

  const changeTier = (m: AdminMember, tier: MemberTier) => memberChange(m, () => setMemberTier(m.user_id, tier), (row) => {
    const name = memberName(row)
    return tier === 'trial' ? t`Trial restarted for ${name}` : tier === 'coach' ? t`${name} is now Coach` : tier === 'included' ? t`Coach is now included for ${name}` : t`${name} is now Free`
  })
  const liftHold = (m: AdminMember) => memberChange(m, () => liftMemberHold(m.user_id), (row) => {
    const name = memberName(row)
    return t`${name} can be coached again`
  })
  const changeAccess = (m: AdminMember, blocked: boolean) => memberChange(m, () => setMemberBlocked(m.user_id, blocked), (row) => {
    const name = memberName(row)
    return blocked ? t`${name} is paused` : t`${name} can use the app again`
  })
  const changeRole = (m: AdminMember, role: 'member' | 'admin') => memberChange(m, () => setMemberRole(m.user_id, role), (row) => {
    const name = memberName(row)
    return role === 'admin' ? t`${name} is now an admin` : t`${name} is no longer an admin`
  })

  /** First tap asks, the second (within 5 s) deletes the account and everything in it. */
  async function removeMember(m: AdminMember) {
    if (deleteAsk !== m.user_id) {
      setDeleteAsk(m.user_id)
      setTimeout(() => setDeleteAsk((d) => (d === m.user_id ? null : d)), 5000)
      return
    }
    setDeleteAsk(null)
    setBusy(m.user_id)
    try {
      await deleteMember(m.user_id)
      setMembers((list) => list?.filter((x) => x.user_id !== m.user_id) ?? null)
      route.back('members')
      const name = memberName(m)
      toast(t`${name}'s account is deleted`)
      void reloadJoin()
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(null)
    }
  }

  async function saveJoin(body: JoinSettings) {
    setSavingJoin(true)
    try {
      const j = await saveJoinSettings(body)
      setJoinState(j)
      const perDay = j.daily_new_members
      toast(j.mode === 'anyone' ? t`Anyone can join, up to ${perDay} a day` : t`Only people you let in can join`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setSavingJoin(false)
    }
  }

  async function saveGifts(on: boolean) {
    if (!join) return
    setSavingJoin(true)
    try {
      setJoinState(await saveJoinSettings({ mode: join.mode, daily_new_members: join.daily_new_members, gifts: on }))
      toast(on ? t`Gifts are on sale at /gift` : t`Gifts are off`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setSavingJoin(false)
    }
  }

  function saveNumbers() {
    if (!join) return
    const daily = Number(dailyDraft)
    const max = Number(maxDraft)
    if (!Number.isInteger(daily) || daily < 0 || !Number.isInteger(max) || max < 0) {
      toast(t`Use whole numbers, 0 or more`, 'error')
      setJoinState(join)
      return
    }
    if (daily !== join.daily_new_members || max !== join.max_members) {
      void saveJoin({ mode: join.mode, daily_new_members: daily, max_members: max })
    }
  }

  /** Let one waiting account in. Returns whether it worked (bulk runs keep going). */
  async function letIn(m: AdminMember, quiet = false): Promise<boolean> {
    try {
      const row = await letMemberIn(m.user_id)
      setMembers((list) => list?.map((x) => (x.user_id === row.user_id ? row : x)) ?? null)
      if (!quiet) {
        const name = memberName(row)
        toast(join?.mail === false ? t`${name} is in. Email isn't set up, so tell them yourself.` : t`${name} is in. We emailed them.`)
      }
      return true
    } catch (e) {
      if (!quiet) toast(errMsg(e), 'error')
      return false
    }
  }

  /** Invite website addresses, a batch at a time. Returns how many were invited. */
  async function invite(emails: string[], quiet = false): Promise<number> {
    let invited = 0
    let failed = 0
    let mail = true
    try {
      for (let i = 0; i < emails.length; i += INVITE_BATCH) {
        const res = await inviteFromWaitlist(emails.slice(i, i + INVITE_BATCH))
        invited += res.invited
        failed += res.failed
        mail = res.mail
      }
    } catch (e) {
      toast(errMsg(e), 'error')
    }
    setWaitlist(await getWaitlist().then((w) => w.entries).catch(() => waitlist))
    if (failed) toast(failed === 1 ? t`1 invitation email didn't go out. Try again in a moment.` : t`${failed} invitation emails didn't go out. Try again in a moment.`, 'error')
    else if (!quiet && invited) {
      toast(!mail ? t`Invited. Email isn't set up, so tell them yourself.` : invited === 1 ? t`Invitation sent` : t`${invited} invitations sent`)
    }
    return invited
  }

  async function act(w: Waiting) {
    setBusy(w.key)
    if (w.kind === 'account') await letIn(w.member)
    else await invite([w.email])
    setBusy(null)
    void reloadJoin()
  }

  async function letEveryoneIn(rows: Waiting[]) {
    if (!askTwice('all')) return
    setBusy('*')
    let accounts = 0
    for (const w of rows) {
      if (w.kind === 'account' && await letIn(w.member, true)) accounts += 1
    }
    const sites = rows.flatMap((w) => (w.kind === 'site' && !w.invitedAt ? [w.email] : []))
    const invited = sites.length ? await invite(sites, true) : 0
    const total = accounts + invited
    toast(total === 1 ? t`1 person let in` : t`${total} people let in`)
    setBusy(null)
    void reloadJoin()
  }

  async function removeWaiting(email: string) {
    setBusy(`s:${email}`)
    try {
      await removeFromWaitlist(email)
      setWaitlist((list) => list?.filter((w) => w.email !== email) ?? null)
      toast(t`Removed ${email}`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(null)
    }
  }

  async function removeShown(emails: string[]) {
    if (!askTwice('remove')) return
    setBusy('*')
    try {
      const removed = await removeManyFromWaitlist(emails)
      const gone = new Set(emails)
      setWaitlist((list) => list?.filter((w) => !gone.has(w.email)) ?? null)
      setWaitFilter('')
      toast(removed === 1 ? t`Removed 1 address` : t`Removed ${removed} addresses`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusy(null)
    }
  }

  async function copyWaiting() {
    if (!waitlist?.length) return
    // Only plain addresses: an older entry shaped like a spreadsheet formula or markup
    // would run in whatever it's pasted into.
    const plain = waitlist.map((w) => w.email).filter(isPlainEmail)
    const skipped = waitlist.length - plain.length
    try {
      await navigator.clipboard.writeText(plain.join('\n'))
      const copied = plain.length
      toast((copied === 1 ? t`Copied 1 address` : t`Copied ${copied} addresses`)
        + (skipped ? (skipped === 1 ? t`, left out 1 that doesn't look like a real one` : t`, left out ${skipped} that don't look like real ones`) : ''))
    } catch {
      toast(t`Couldn't copy. Select the addresses instead.`, 'error')
    }
  }

  const subHeader = (title: string, parent: AdminScreen = 'home') => (
    <header className="screen-head row section-head">
      <button className="icon-btn back" aria-label={t`Back`} onClick={() => route.back(parent)}>
        <Icon name="chevron" size={22} className="flip-x" />
      </button>
      <div className="grow"><h1>{title}</h1></div>
    </header>
  )
  const header = (
    <header className="screen-head row section-head">
      <button className="icon-btn back" aria-label={t`Back to Settings`} onClick={onBack}>
        <Icon name="chevron" size={22} className="flip-x" />
      </button>
      <div className="grow"><h1><Trans>Admin</Trans></h1></div>
    </header>
  )
  if (error) {
    return <div className="screen">{header}<p className="hint"><Trans>Couldn't load admin data: {error}</Trans></p></div>
  }
  if (!allowance || !draft || !members || !waitlist || !join) {
    return <div className="screen">{header}<div className="card skeleton" style={{ height: 160 }} /></div>
  }

  const waiting = waitingList(members, waitlist)
  const query = waitFilter.trim().toLowerCase()
  const shownWaiting = query ? waiting.filter((w) => w.email.toLowerCase().includes(query)) : waiting
  const ready = waiting.filter(actionable)
  const shownSites = shownWaiting.flatMap((w) => (w.kind === 'site' ? [w.email] : []))
  const active = members.filter((m) => m.access !== 'waiting')
  const mq = memberFilter.trim().toLowerCase()
  const shownMembers = mq
    ? active.filter((m) => `${m.display_name ?? ''} ${m.email ?? ''}`.toLowerCase().includes(mq))
    : active
  const memberCount = join.members ?? active.length
  const disabled = busy !== null || offline
  const perDay = join.daily_new_members

  if (route.screen === 'waiting') {
    return (
      <div className="screen admin-page">
        {subHeader(t`Waiting to get in`)}
        <section className="card admin-card" data-testid="admin-waitlist">
          {ready.length > 1 && (
            <div className="admin-head">
              <span className="muted num">{waiting.length}</span>
              <button className="btn primary small" disabled={disabled} onClick={() => void letEveryoneIn(ready)}>
                {confirm === 'all' ? t`Tap again to let in ${ready.length}` : t`Let everyone in`}
              </button>
            </div>
          )}
          {join.mail === false && (
            <p className="notice admin-notice"><Trans>Email isn't set up on the server, so people you let in or invite won't hear about it.</Trans></p>
          )}
          {!waitlistSynced && (
            <p className="hint"><Trans>Couldn't bring in new sign-ups from the website just now. They'll show up next time.</Trans></p>
          )}
          {waiting.length === 0 ? (
            <p className="hint"><Trans>Nobody is waiting.</Trans></p>
          ) : (
            <>
              {waiting.length > 8 && (
                <label className="field">
                  <span><Trans>Find</Trans></span>
                  <input type="search" placeholder={t`Address or domain`} value={waitFilter}
                    onChange={(e) => { setWaitFilter(e.target.value); setConfirm(null) }} />
                </label>
              )}
              <div className="admin-list">
                {shownWaiting.map((w) => (
                  <div className="admin-row" key={w.key} data-testid={w.kind === 'account' ? 'admin-waiting-member' : 'admin-waiting-site'}>
                    <div className="grow admin-member-id">
                      <strong>{w.email}</strong>
                      <span className="muted">
                        {w.kind === 'account'
                          ? (w.member.display_name && w.member.email ? `${w.member.display_name} · ` : '') + t`Signed up ${daysAgo(w.since)}`
                          : w.invitedAt
                            ? t`Invited ${daysAgo(w.invitedAt)}, not signed up yet`
                            : t`From the website ${daysAgo(w.since)}`}
                        {w.kind === 'site' && (
                          <>
                            {' · '}
                            <button className="link-btn" disabled={disabled} aria-label={t`Remove ${w.email}`}
                              onClick={() => void removeWaiting(w.email)}><Trans>Remove</Trans></button>
                          </>
                        )}
                      </span>
                    </div>
                    {actionable(w) && (
                      <button
                        className={w.kind === 'account' ? 'btn primary small' : 'btn secondary small'}
                        disabled={disabled}
                        aria-label={w.kind === 'account' ? t`Let ${w.email} in` : t`Invite ${w.email}`}
                        onClick={() => void act(w)}
                      >{busy === w.key ? '…' : w.kind === 'account' ? t`Let in` : t`Invite`}</button>
                    )}
                  </div>
                ))}
              </div>
              <div className="admin-actions">
                {query && shownSites.length > 0 && (
                  <button className="link-btn danger" disabled={disabled} onClick={() => void removeShown(shownSites)}>
                    {confirm === 'remove' ? t`Tap again to remove ${shownSites.length}` : t`Remove the ${shownSites.length} shown`}
                  </button>
                )}
                {waitlist.length > 0 && (
                  <button className="link-btn" onClick={() => void copyWaiting()}><Trans>Copy website addresses</Trans></button>
                )}
              </div>
            </>
          )}
        </section>
      </div>
    )
  }

  if (route.screen === 'members') {
    return (
      <div className="screen admin-page">
        {subHeader(t`Members`)}
        <section className="card admin-card" data-testid="admin-members">
          {active.length > 8 && (
            <label className="field">
              <span><Trans>Find</Trans></span>
              <input type="search" placeholder={t`Name or address`} value={memberFilter}
                onChange={(e) => setMemberFilter(e.target.value)} />
            </label>
          )}
          {active.length === 0 ? (
            <p className="hint"><Trans>No one else has signed in yet.</Trans></p>
          ) : shownMembers.length === 0 ? (
            <p className="hint"><Trans>No member matches.</Trans></p>
          ) : (
            <div className="admin-list">
              {shownMembers.map((m) => (
                <div className="admin-member" key={m.user_id}>
                  <button className="admin-member-row" onClick={() => go('member', m.user_id)}>
                    <span className="grow admin-member-id">
                      <strong>{memberName(m)}</strong>
                      <span className="muted">
                        {m.blocked ? t`Paused` : m.role === 'admin' ? `${t`Admin`} · ${tierLine(m)}` : tierLine(m)}
                        {' · '}{t`seen ${daysAgo(m.last_seen_at)}`}
                      </span>
                    </span>
                    <span className="admin-member-spend num">
                      {usd(m.month_spent_usd)}
                      {m.allowance_usd != null && m.allowance_usd > 0 && <Bar used={m.month_spent_usd} of={m.allowance_usd} />}
                    </span>
                    <Icon name="chevron" size={16} />
                  </button>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    )
  }

  if (route.screen === 'member') {
    const m = active.find((x) => x.user_id === route.id)
    if (!m) {
      return <div className="screen admin-page">{subHeader(t`Member`, 'members')}<p className="hint"><Trans>This account isn't here any more.</Trans></p></div>
    }
    const name = memberName(m)
    const mine = busy === m.user_id || offline
    return (
      <div className="screen admin-page" data-testid="admin-member">
        {subHeader(name, 'members')}
        <section className="card admin-card">
          <dl className="admin-kv">
            {m.email && m.email !== name && <div><dt><Trans>Email</Trans></dt><dd>{m.email}</dd></div>}
            <div><dt><Trans>Joined</Trans></dt><dd>{shortDate(m.created_at)}</dd></div>
            <div><dt><Trans>Last used the app</Trans></dt><dd>{daysAgo(m.last_used_at ?? m.last_seen_at)}</dd></div>
            <div><dt><Trans>Role</Trans></dt><dd>{m.blocked ? t`Paused` : m.role === 'admin' ? t`Admin` : t`Member`}</dd></div>
            <div>
              <dt><Trans>Coach this month</Trans></dt>
              <dd className="num">{m.allowance_usd == null ? `${usd(m.month_spent_usd)} · ${t`no cap`}` : m.allowance_usd > 0 ? `${usd(m.month_spent_usd)} / ${usd(m.allowance_usd)}` : t`no coach`}</dd>
            </div>
          </dl>
          {m.allowance_usd != null && m.allowance_usd > 0 && <Bar used={m.month_spent_usd} of={m.allowance_usd} />}
          {!!m.safety_flags?.length && (
            <p className="admin-member-meta muted">
              {holdLine(m.safety_flags)}
              {' · '}
              <button className="link-btn" disabled={mine} onClick={() => void liftHold(m)}><Trans>Lift</Trans></button>
            </p>
          )}
        </section>

        <section className="settings-group">
          <h2 className="settings-group-title"><Trans>Plan</Trans></h2>
          <div className="card admin-card">
            <div className="seg small" role="radiogroup" aria-label={t`Plan for ${name}`}>
              {(['trial', 'coach', 'included', 'free'] as const).map((tier) => (
                <button
                  key={tier}
                  role="radio"
                  aria-checked={m.effective_tier === tier}
                  className={m.effective_tier === tier ? 'on' : ''}
                  disabled={mine || (tier !== 'trial' && m.effective_tier === tier)}
                  title={tier === 'trial' ? t`Start a ${allowance.trial_days}-day trial from today` : undefined}
                  onClick={() => void changeTier(m, tier)}
                >
                  {tier === 'trial' ? t`Trial` : tier === 'coach' ? t`Coach` : tier === 'included' ? t`Included` : t`Free`}
                </button>
              ))}
            </div>
            {(m.effective_tier === 'trial' || m.tier !== m.effective_tier) && <p className="admin-member-meta muted">{tierLine(m)}</p>}
          </div>
        </section>

        {m.emails && <MemberEmails emails={m.emails} />}
        {!!m.problems?.length && <MemberProblems problems={m.problems} />}

        <section className="settings-group">
          <h2 className="settings-group-title"><Trans>Account</Trans></h2>
          <div className="card admin-card">
            <div className="admin-actions admin-member-actions">
              <button className="link-btn" disabled={mine} onClick={() => void changeAccess(m, !m.blocked)}
              >{m.blocked ? t`Let back in` : t`Pause account`}</button>
              <button className="link-btn" disabled={mine}
                onClick={() => void changeRole(m, m.role === 'admin' ? 'member' : 'admin')}
              >{m.role === 'admin' ? t`Remove admin` : t`Make admin`}</button>
              {/* is_you comes with the delete endpoint: an older server sends neither. */}
              {m.is_you === false && (
                <button className="link-btn danger" disabled={mine} onClick={() => void removeMember(m)}
                >{deleteAsk === m.user_id ? t`Tap again to delete` : t`Delete account`}</button>
              )}
            </div>
          </div>
        </section>
      </div>
    )
  }

  if (route.screen === 'join') {
    return (
      <div className="screen admin-page">
        {subHeader(t`Who can join`)}
        <section className="card admin-card" data-testid="admin-join">
          <div className="seg small" role="radiogroup" aria-label={t`Who can join`}>
            {([['anyone', t`Anyone`], ['invite_only', t`People I let in`]] as const).map(([mode, label]) => (
              <button
                key={mode}
                role="radio"
                aria-checked={join.mode === mode}
                className={join.mode === mode ? 'on' : ''}
                disabled={savingJoin || offline || join.mode === mode}
                onClick={() => void saveJoin({ mode, daily_new_members: join.daily_new_members, max_members: join.max_members })}
              >{label}</button>
            ))}
          </div>
          {join.mode === 'anyone' && (
            <>
              <div className="admin-fields admin-join-fields">
                <label className="field">
                  <span><Trans>New members <span className="admin-unit">a day</span></Trans></span>
                  <input type="number" inputMode="numeric" min="0" step="1" value={dailyDraft}
                    disabled={savingJoin || offline}
                    onChange={(e) => setDailyDraft(e.target.value)} onBlur={saveNumbers} />
                </label>
                <label className="field">
                  <span><Trans>Members <span className="admin-unit">in total</span></Trans></span>
                  <input type="number" inputMode="numeric" min="0" step="1" value={maxDraft}
                    disabled={savingJoin || offline}
                    onChange={(e) => setMaxDraft(e.target.value)} onBlur={saveNumbers} />
                </label>
              </div>
              {join.let_in_today != null && (
                <p className="admin-join-status num">
                  <Trans>Today {join.let_in_today} of {join.daily_new_members}</Trans>
                  {' · '}
                  {join.max_members > 0
                    ? t`${memberCount} of ${join.max_members} members`
                    : t`${memberCount} members, no limit`}
                </p>
              )}
            </>
          )}
          <p className="hint">
            {join.mode === 'anyone'
              ? t`New people start their trial straight away. Past either number they wait, and get in on their own as room frees up, oldest first. 0 members in total means no limit.`
              : t`New sign-ins wait until you let them in. Their trial starts then. Anyone still waiting after 30 days is removed.`}
          </p>
          <label className="admin-toggle" data-testid="admin-gifts">
            <input type="checkbox" checked={!!join.gifts} disabled={savingJoin || offline}
              onChange={(e) => void saveGifts(e.target.checked)} />
            <span><Trans>Sell gifts (3, 6 or 12 months, at /gift)</Trans></span>
          </label>
        </section>
      </div>
    )
  }

  if (route.screen === 'welcome') {
    return <div className="screen admin-page">{subHeader(t`Welcome note`)}<AdminWelcomeNoteCard mail={!!join.mail} /></div>
  }
  if (route.screen === 'tests') {
    return <div className="screen admin-page">{subHeader(t`Test accounts`)}<AdminTestAccountsCard /></div>
  }
  if (route.screen === 'use') {
    return <div className="screen admin-page">{subHeader(t`How it's used`)}<AdminUseCard /></div>
  }
  if (route.screen === 'versions') {
    return <div className="screen admin-page" data-testid="admin-versions">{subHeader(t`Versions`)}<VersionsScreen /></div>
  }
  if (route.screen === 'feedback') {
    return <div className="screen admin-page">{subHeader(t`Feedback`)}<AdminFeedbackCard /></div>
  }
  // The hosted service's own screens (src/hosted): none on a self-hosted server.
  const hosted = route.screen === 'hosted' ? adminScreens.find((s) => s.id === route.id) : undefined
  if (hosted) {
    return (
      <div className="screen admin-page" data-testid={`admin-${hosted.id}`}>
        {subHeader(hosted.title())}
        {hosted.render({ members: active, openMember: (id) => go('member', id) })}
      </div>
    )
  }
  if (route.screen === 'garmin' && garmin?.configured) {
    return <div className="screen admin-page">{subHeader('Garmin')}<GarminSetupCard setup={garmin} /></div>
  }

  if (route.screen === 'spending') {
    return (
      <div className="screen admin-page">
        {subHeader(t`Spending`)}
        <section className="card admin-card" data-testid="admin-spending">
          <div className="admin-head">
            <div className="admin-month">
              <span className="num">
                {usd(allowance.members_spent_usd)}
                {allowance.members_ceiling_usd > 0 ? ` ${t`of`} ${usd(allowance.members_ceiling_usd)}` : ` · ${t`no ceiling`}`}
              </span>
              <span className="muted"><Trans>all members this month, you excluded</Trans></span>
            </div>
            {!allowance.stored && <span className="tag"><Trans>Defaults</Trans></span>}
          </div>
          {allowance.members_ceiling_usd > 0 && <Bar used={allowance.members_spent_usd} of={allowance.members_ceiling_usd} />}
          <div className="admin-fields">
            {FIELDS().map((f) => (
              <label className="field" key={f.key}>
                <span>{f.label} <span className="admin-unit">{f.unit}</span></span>
                <input
                  type="number"
                  inputMode="decimal"
                  min="0"
                  step={f.step}
                  value={draft[f.key]}
                  onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
                />
              </label>
            ))}
          </div>
          <p className="hint"><Trans>All members 0 = no ceiling. Background jobs pause once they use their share of an allowance.</Trans></p>
          {dirty && invalid && <p className="hint admin-error">{invalid}</p>}
          <button className="btn primary block" disabled={!dirty || !!invalid || saving || offline} onClick={() => void save()}>
            {saving ? t`Saving…` : t`Save caps`}
          </button>
        </section>
      </div>
    )
  }

  // The overview: one row per screen, in groups, most acted on first.
  const row = (screen: AdminScreen, label: string, right?: ReactNode, testId?: string, id?: string) => (
    <button className="setting" key={id ?? screen} onClick={() => go(screen, id)} data-testid={testId}>
      <span className="grow">{label}</span>
      {right}
      <Icon name="chevron" size={16} />
    </button>
  )
  return (
    <div className="screen admin-page" data-testid="admin-home">
      {header}

      <AdminGroup title={t`People`}>
        {row('waiting', t`Waiting to get in`,
          waiting.length ? <span className={`badge${ready.length ? ' warn' : ''} num`}>{waiting.length}</span> : <span className="muted"><Trans>Nobody</Trans></span>,
          'admin-row-waiting')}
        {row('members', t`Members`,
          <span className="muted num">{join.mode === 'anyone' && join.max_members > 0 ? `${memberCount} / ${join.max_members}` : memberCount}</span>,
          'admin-row-members')}
        {row('tests', t`Test accounts`, undefined, 'admin-row-tests')}
      </AdminGroup>

      <AdminGroup title={t`Joining`}>
        {row('join', t`Who can join`, <span className="muted">{join.mode === 'anyone' ? t`Anyone, ${perDay} a day` : t`People I let in`}</span>, 'admin-row-join')}
        {join.mail !== false && row('welcome', t`Welcome note`)}
      </AdminGroup>

      <AdminGroup title={t`How it's going`}>
        {row('use', t`How it's used`)}
        {row('feedback', t`Feedback`)}
        {row('spending', t`Spending`,
          <span className="muted num">{usd(allowance.members_spent_usd)}{allowance.members_ceiling_usd > 0 ? ` / ${usd(allowance.members_ceiling_usd)}` : ''}</span>,
          'admin-row-spending')}
      </AdminGroup>

      <AdminGroup title={t`Server`}>
        {!adminScreens.some(showsVersions) && <VersionsRow title={t`Versions`} testId="admin-row-versions" onOpen={() => go('versions')} />}
        {adminScreens.map((s) => showsVersions(s)
          ? <VersionsRow key={s.id} title={s.title()} testId={`admin-row-${s.id}`} onOpen={() => go('hosted', s.id)} />
          : row('hosted', s.title(), undefined, `admin-row-${s.id}`, s.id))}
        <ServerRows />
        {garmin?.configured && row('garmin', t`Garmin addresses`)}
      </AdminGroup>
    </div>
  )
}

function AdminGroup({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="settings-group">
      <h2 className="settings-group-title">{title}</h2>
      <div className="card settings-card">{children}</div>
    </section>
  )
}

// 'hosted': one of the hosted service's screens (src/hosted), its id in the route.
type AdminScreen = 'home' | 'waiting' | 'members' | 'member' | 'tests' | 'join' | 'welcome' | 'use' | 'feedback' | 'spending' | 'garmin' | 'versions' | 'hosted'
const SCREENS: AdminScreen[] = ['waiting', 'members', 'member', 'tests', 'join', 'welcome', 'use', 'feedback', 'spending', 'garmin', 'versions']
const BASE = '/settings/admin'

/** /settings/admin/<screen>[/<id>]: each Admin screen has its own address, so the phone's
 *  back gesture and a reload land where they should. */
function parseAdminPath(path: string): { screen: AdminScreen; id?: string } {
  const rest = path.startsWith(BASE) ? path.slice(BASE.length).split('/').filter(Boolean) : []
  const [seg, id] = rest
  if (seg === 'members' && id) return { screen: 'member', id: decodeURIComponent(id) }
  const hosted = adminScreens.find((s) => s.id === seg || s.aliases?.includes(seg))
  if (hosted) return { screen: 'hosted', id: hosted.id }
  const screen = SCREENS.find((s) => s === seg && s !== 'member')
  return { screen: screen ?? 'home' }
}

function adminPath(screen: AdminScreen, id?: string): string {
  if (screen === 'home') return BASE
  if (screen === 'member') return `${BASE}/members/${encodeURIComponent(id ?? '')}`
  if (screen === 'hosted') return `${BASE}/${id ?? ''}`
  return `${BASE}/${screen}`
}

function useAdminRoute() {
  const [route, setRoute] = useState(() => parseAdminPath(window.location.pathname))
  useEffect(() => {
    const onPop = () => setRoute(parseAdminPath(window.location.pathname))
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])
  const go = useCallback((screen: AdminScreen, id?: string) => {
    const path = adminPath(screen, id)
    if (window.location.pathname !== path) window.history.pushState({ tab: 'settings', admin: true }, '', path)
    setRoute({ screen, id })
    window.scrollTo({ top: 0 })
  }, [])
  /** Back: the browser's own step when we came from there, else straight to `parent`. */
  const back = useCallback((parent: AdminScreen) => {
    const state = window.history.state as { admin?: boolean } | null
    if (state?.admin) { window.history.back(); return }
    window.history.replaceState({ tab: 'settings' }, '', adminPath(parent))
    setRoute({ screen: parent })
    window.scrollTo({ top: 0 })
  }, [])
  return { ...route, go, back }
}

/** The emails the app sent one member, newest first. */
function when(iso: string): string {
  return new Date(iso).toLocaleString(intlLocale(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
}

function MemberEmails({ emails }: { emails: SentEmail[] }) {
  const [all, setAll] = useState(false)
  const shown = all ? emails : emails.slice(0, EMAILS_SHOWN)
  return (
    <section className="settings-group" data-testid="admin-member-emails">
      <h2 className="settings-group-title"><Trans>Emails</Trans></h2>
      <div className="card admin-card">
        {emails.length === 0 ? (
          <p className="hint"><Trans>None sent yet.</Trans></p>
        ) : (
          <dl className="admin-kv">
            {shown.map((e, i) => (
              <div key={`${e.at}-${i}`}>
                <dt>{emailName(e.kind)}</dt>
                <dd className={e.sent ? 'nowrap' : 'nowrap danger'}>{e.sent ? t`Sent · ${when(e.at)}` : t`Failed · ${when(e.at)}`}</dd>
              </div>
            ))}
          </dl>
        )}
        {!all && emails.length > EMAILS_SHOWN && (
          <button className="link-btn" onClick={() => setAll(true)}><Trans>Show all {emails.length}</Trans></button>
        )}
      </div>
    </section>
  )
}

/** What went wrong for one member, newest first: the error line (app's words, never
 *  theirs) and the request id to search the logs and the error tracker with. */
function MemberProblems({ problems }: { problems: MemberProblem[] }) {
  const [all, setAll] = useState(false)
  const shown = all ? problems : problems.slice(0, EMAILS_SHOWN)
  return (
    <section className="settings-group" data-testid="admin-member-problems">
      <h2 className="settings-group-title"><Trans>Problems</Trans></h2>
      <div className="card admin-card">
        {shown.map((p, i) => (
          <div key={`${p.at}-${i}`} className="admin-problem">
            <p>{p.what}</p>
            <p className="admin-member-meta muted">{p.request_id ? `${when(p.at)} · ${p.request_id}` : when(p.at)}</p>
          </div>
        ))}
        {!all && problems.length > EMAILS_SHOWN && (
          <button className="link-btn" onClick={() => setAll(true)}><Trans>Show all {problems.length}</Trans></button>
        )}
      </div>
    </section>
  )
}
