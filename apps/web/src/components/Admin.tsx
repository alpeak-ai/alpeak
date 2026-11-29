import { intlLocale } from '../i18n'
import { useEffect, useState } from 'react'
import { getAdminMembers, getAllowance, getJoinSettings, getWaitlist, letMemberIn, liftMemberHold, removeFromWaitlist, removeManyFromWaitlist, saveAllowance, saveJoinSettings, setMemberBlocked, setMemberTier } from '../api'
import { useStore } from '../store'
import type { AdminAllowance, AdminJoin, AdminMember, AllowanceSettings, JoinSettings, MemberTier, WaitlistEntry } from '../types'
import { errMsg } from '../lib/sessionOps'
import { Sheet } from './ui/Sheet'

// Same shape the server accepts today (services/api/app/routers/waitlist.py).
const PLAIN_EMAIL = /^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$/i
function isPlainEmail(email: string): boolean {
  return PLAIN_EMAIL.test(email) && !/^[=+\-@]/.test(email)
}

/**
 * Owner-only Admin sheet (Settings): the coaching caps every member's monthly
 * allowance comes from, who can join (and letting waiting people in), each member's tier
 * and spend, and the landing page's waiting list. Dollars are fine here; members
 * never see them.
 */

type Draft = Record<keyof AllowanceSettings, string>

const FIELDS: { key: keyof AllowanceSettings; label: string; unit: string; long: string; step: string }[] = [
  { key: 'trial_usd', label: 'Trial', unit: '$/mo', long: 'Trial allowance', step: '0.05' },
  { key: 'coach_usd', label: 'Coach', unit: '$/mo', long: 'Coach allowance', step: '0.05' },
  { key: 'members_ceiling_usd', label: 'All members', unit: '$/mo', long: 'All members ceiling', step: '0.5' },
  { key: 'trial_days', label: 'Trial length', unit: 'days', long: 'Trial length', step: '1' },
  { key: 'background_share', label: 'Background', unit: '%', long: 'Background share', step: '5' },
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
  for (const f of FIELDS) {
    if (!Number.isFinite(body[f.key]) || body[f.key] < 0) return `${f.long} must be a number, 0 or more`
  }
  if (!Number.isInteger(body.trial_days) || body.trial_days < 1) return 'Trial length must be whole days, 1 or more'
  if (body.background_share <= 0 || body.background_share > 1) return 'Background share must be between 1 and 100%'
  return body
}

const usd = (v: number) => `$${v.toFixed(2)}`

function daysAgo(iso: string | null): string {
  if (!iso) return 'never'
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000)
  if (days <= 0) return 'today'
  if (days === 1) return 'yesterday'
  if (days < 30) return `${days} days ago`
  return new Date(iso).toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short', year: 'numeric' })
}

const shortDate = (iso: string) => new Date(iso).toLocaleDateString(intlLocale(), { day: 'numeric', month: 'short' })

/** What a member's health hold means, for the owner. */
export function holdLine(flags: string[]): string {
  if (flags.includes('minor')) return 'Said they are under 18: no coaching'
  return 'Plan on hold for a health reason'
}

function memberName(m: AdminMember): string {
  return m.display_name || m.email || `User ${m.user_id.slice(0, 8)}`
}

export function tierLine(m: AdminMember): string {
  if (m.effective_tier === 'trial') return m.trial_ends_on ? `Trial · ends ${shortDate(m.trial_ends_on)}` : 'Trial'
  if (m.effective_tier === 'coach') return 'Coach'
  return m.tier === 'trial' ? 'Free · trial ended' : 'Free'
}

function Bar({ used, of }: { used: number; of: number }) {
  const pct = of > 0 ? Math.min(100, (used / of) * 100) : 0
  return (
    <div className={`admin-bar${pct >= 80 ? ' warn' : ''}`} aria-hidden="true">
      <span style={{ width: `${pct}%` }} />
    </div>
  )
}

export function AdminSheet({ onClose }: { onClose: () => void }) {
  const { toast, offline } = useStore()
  const [allowance, setAllowance] = useState<AdminAllowance | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [members, setMembers] = useState<AdminMember[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [busyMember, setBusyMember] = useState<string | null>(null)
  const [waitlist, setWaitlist] = useState<WaitlistEntry[] | null>(null)
  const [waitlistSynced, setWaitlistSynced] = useState(true)
  const [busyEmail, setBusyEmail] = useState<string | null>(null)
  const [join, setJoin] = useState<AdminJoin | null>(null)
  const [capDraft, setCapDraft] = useState('')
  const [savingJoin, setSavingJoin] = useState(false)
  const [waitFilter, setWaitFilter] = useState('')
  const [confirmBulk, setConfirmBulk] = useState(false)

  useEffect(() => {
    let live = true
    Promise.all([getAllowance(), getAdminMembers(), getWaitlist(), getJoinSettings()])
      .then(([a, m, w, j]) => {
        if (!live) return
        setAllowance(a)
        setDraft(toDraft(a))
        setMembers(m)
        setJoin(j)
        setCapDraft(String(j.daily_new_members))
        setWaitlist(w.entries)
        setWaitlistSynced(w.synced)
      })
      .catch((e) => live && setError(errMsg(e)))
    return () => { live = false }
  }, [])

  const parsed = draft ? parseDraft(draft) : null
  const dirty = !!(draft && allowance && FIELDS.some((f) => draft[f.key] !== toDraft(allowance)[f.key]))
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
      toast('Caps saved')
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setSaving(false)
    }
  }

  async function changeTier(m: AdminMember, tier: MemberTier) {
    setBusyMember(m.user_id)
    try {
      const row = await setMemberTier(m.user_id, tier)
      setMembers((list) => list?.map((x) => (x.user_id === row.user_id ? row : x)) ?? null)
      toast(tier === 'trial' ? `Trial restarted for ${memberName(row)}` : `${memberName(row)} is now ${tier === 'coach' ? 'Coach' : 'Free'}`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusyMember(null)
    }
  }

  async function liftHold(m: AdminMember) {
    setBusyMember(m.user_id)
    try {
      const row = await liftMemberHold(m.user_id)
      setMembers((list) => list?.map((x) => (x.user_id === row.user_id ? row : x)) ?? null)
      toast(`${memberName(row)} can be coached again`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusyMember(null)
    }
  }

  async function changeAccess(m: AdminMember, blocked: boolean) {
    setBusyMember(m.user_id)
    try {
      const row = await setMemberBlocked(m.user_id, blocked)
      setMembers((list) => list?.map((x) => (x.user_id === row.user_id ? row : x)) ?? null)
      toast(blocked ? `${memberName(row)} is paused` : `${memberName(row)} can use the app again`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusyMember(null)
    }
  }

  async function saveJoin(body: JoinSettings) {
    setSavingJoin(true)
    try {
      const j = await saveJoinSettings(body)
      setJoin(j)
      setCapDraft(String(j.daily_new_members))
      toast(j.mode === 'anyone' ? `Anyone can join, up to ${j.daily_new_members} a day` : 'Only people you let in can join')
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setSavingJoin(false)
    }
  }

  function saveCap() {
    if (!join) return
    const n = Number(capDraft)
    if (!Number.isInteger(n) || n < 0) {
      toast('New members a day must be a whole number, 0 or more', 'error')
      setCapDraft(String(join.daily_new_members))
      return
    }
    if (n !== join.daily_new_members) void saveJoin({ mode: join.mode, daily_new_members: n })
  }

  async function letIn(m: AdminMember) {
    setBusyMember(m.user_id)
    try {
      const row = await letMemberIn(m.user_id)
      setMembers((list) => list?.map((x) => (x.user_id === row.user_id ? row : x)) ?? null)
      setJoin((j) => (j ? { ...j, waiting: Math.max(0, j.waiting - 1) } : j))
      toast(`${memberName(row)} is in`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusyMember(null)
    }
  }

  async function removeWaiting(email: string) {
    setBusyEmail(email)
    try {
      await removeFromWaitlist(email)
      setWaitlist((list) => list?.filter((w) => w.email !== email) ?? null)
      toast(`Removed ${email}`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusyEmail(null)
    }
  }

  const shown = (waitlist ?? []).filter((w) => w.email.includes(waitFilter.trim().toLowerCase()))

  async function removeShown() {
    if (!confirmBulk) {
      setConfirmBulk(true)
      setTimeout(() => setConfirmBulk(false), 5000)
      return
    }
    setConfirmBulk(false)
    const emails = shown.map((w) => w.email)
    setBusyEmail('*')
    try {
      const removed = await removeManyFromWaitlist(emails)
      const gone = new Set(emails)
      setWaitlist((list) => list?.filter((w) => !gone.has(w.email)) ?? null)
      setWaitFilter('')
      toast(`Removed ${removed} ${removed === 1 ? 'address' : 'addresses'}`)
    } catch (e) {
      toast(errMsg(e), 'error')
    } finally {
      setBusyEmail(null)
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
      toast(`Copied ${plain.length} ${plain.length === 1 ? 'address' : 'addresses'}`
        + (skipped ? `, left out ${skipped} that ${skipped === 1 ? "doesn't" : "don't"} look like real ones` : ''))
    } catch {
      toast("Couldn't copy. Select the addresses instead.", 'error')
    }
  }

  return (
    <Sheet title="Admin" onClose={onClose}>
      {error ? (
        <p className="hint">Couldn't load admin data: {error}</p>
      ) : !allowance || !draft || !members || !waitlist || !join ? (
        <div className="card skeleton" style={{ height: 160 }} />
      ) : (
        <>
          <section className="admin-section">
            <div className="admin-head">
              <h3>This month</h3>
              <span className="muted num">
                {usd(allowance.members_spent_usd)}
                {allowance.members_ceiling_usd > 0 ? ` of ${usd(allowance.members_ceiling_usd)}` : ' · no ceiling'}
              </span>
            </div>
            {allowance.members_ceiling_usd > 0 && <Bar used={allowance.members_spent_usd} of={allowance.members_ceiling_usd} />}
            <p className="hint">All members together, you excluded.</p>
          </section>

          <section className="admin-section">
            <div className="admin-head">
              <h3>Caps</h3>
              {!allowance.stored && <span className="tag">Defaults</span>}
            </div>
            <div className="admin-fields">
              {FIELDS.map((f) => (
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
            <p className="hint">All members 0 = no ceiling. Background jobs pause once they use their share of an allowance.</p>
            {dirty && invalid && <p className="hint admin-error">{invalid}</p>}
            <button className="btn primary block" disabled={!dirty || !!invalid || saving || offline} onClick={() => void save()}>
              {saving ? 'Saving…' : 'Save caps'}
            </button>
          </section>

          <section className="admin-section" data-testid="admin-join">
            <div className="admin-head">
              <h3>Who can join</h3>
              {join.waiting > 0 && <span className="muted num">{join.waiting} waiting</span>}
            </div>
            <div className="seg small" role="radiogroup" aria-label="Who can join">
              {([['invite_only', 'People I let in'], ['anyone', 'Anyone']] as const).map(([mode, label]) => (
                <button
                  key={mode}
                  role="radio"
                  aria-checked={join.mode === mode}
                  className={join.mode === mode ? 'on' : ''}
                  disabled={savingJoin || offline || join.mode === mode}
                  onClick={() => void saveJoin({ mode, daily_new_members: join.daily_new_members })}
                >{label}</button>
              ))}
            </div>
            {join.mode === 'anyone' && (
              <div className="admin-fields">
                <label className="field">
                  <span>New members <span className="admin-unit">a day</span></span>
                  <input
                    type="number"
                    inputMode="numeric"
                    min="0"
                    step="1"
                    value={capDraft}
                    disabled={savingJoin || offline}
                    onChange={(e) => setCapDraft(e.target.value)}
                    onBlur={saveCap}
                  />
                </label>
              </div>
            )}
            <p className="hint">
              {join.mode === 'anyone'
                ? 'New sign-ins start their trial straight away. Past the daily number they wait and get in the next day.'
                : 'New sign-ins wait until you let them in below. Their trial starts then. Anyone still waiting after 30 days is removed.'}
            </p>
          </section>

          <section className="admin-section">
            <div className="admin-head">
              <h3>Members</h3>
              <span className="muted num">{members.length}</span>
            </div>
            {members.length === 0 ? (
              <p className="hint">No one else has signed in yet.</p>
            ) : (
              <div className="admin-members">
                {[...members].sort((a, b) => Number(b.access === 'waiting') - Number(a.access === 'waiting')).map((m) => m.access === 'waiting' ? (
                  <div className="admin-member admin-waiting" key={m.user_id} data-testid="admin-waiting-member">
                    <div className="grow admin-member-id">
                      {/* The name is whatever they typed at sign-up; the address is the one
                          the sign-in provider checked. Let someone in on the address. */}
                      <strong>{m.email || memberName(m)}</strong>
                      <span className="muted">
                        {m.email && m.display_name ? `${m.display_name} · ` : ''}Signed up {daysAgo(m.created_at)}, waiting
                      </span>
                    </div>
                    <button
                      className="btn primary small"
                      disabled={busyMember === m.user_id || offline}
                      aria-label={`Let ${memberName(m)} in`}
                      onClick={() => void letIn(m)}
                    >Let in</button>
                  </div>
                ) : (
                  <div className="admin-member" key={m.user_id}>
                    <div className="admin-member-top">
                      <div className="grow admin-member-id">
                        <strong>{memberName(m)}</strong>
                        <span className="muted">{m.blocked ? 'Paused' : tierLine(m)}</span>
                      </div>
                      <div className="seg small" role="radiogroup" aria-label={`Tier for ${memberName(m)}`}>
                        {(['trial', 'coach', 'free'] as const).map((t) => (
                          <button
                            key={t}
                            role="radio"
                            aria-checked={m.effective_tier === t}
                            className={m.effective_tier === t ? 'on' : ''}
                            disabled={busyMember === m.user_id || offline || (t !== 'trial' && m.effective_tier === t)}
                            title={t === 'trial' ? `Start a ${allowance.trial_days}-day trial from today` : undefined}
                            onClick={() => void changeTier(m, t)}
                          >
                            {t === 'trial' ? 'Trial' : t === 'coach' ? 'Coach' : 'Free'}
                          </button>
                        ))}
                      </div>
                    </div>
                    <div className="admin-member-spend">
                      <span className="num">
                        {usd(m.month_spent_usd)}
                        {m.allowance_usd == null ? ' · no cap' : m.allowance_usd > 0 ? ` of ${usd(m.allowance_usd)}` : ' · no coach'}
                      </span>
                      {m.allowance_usd != null && m.allowance_usd > 0 && <Bar used={m.month_spent_usd} of={m.allowance_usd} />}
                    </div>
                    <p className="admin-member-meta muted">
                      Last seen {daysAgo(m.last_seen_at)} · joined {shortDate(m.created_at)}
                      {' · '}
                      <button
                        className="link-btn"
                        disabled={busyMember === m.user_id || offline}
                        onClick={() => void changeAccess(m, !m.blocked)}
                      >{m.blocked ? 'Let back in' : 'Pause account'}</button>
                    </p>
                    {!!m.safety_flags?.length && (
                      <p className="admin-member-meta muted">
                        {holdLine(m.safety_flags)}
                        {' · '}
                        <button
                          className="link-btn"
                          disabled={busyMember === m.user_id || offline}
                          onClick={() => void liftHold(m)}
                        >Lift</button>
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="admin-section" data-testid="admin-waitlist">
            <div className="admin-head">
              <h3>Waiting list</h3>
              <span className="muted num">{waitlist.length}</span>
            </div>
            {!waitlistSynced && (
              <p className="hint">Couldn't bring in new sign-ups from the website just now. They'll show up next time.</p>
            )}
            {waitlist.length === 0 ? (
              <p className="hint">No one yet. Sign-ups from the landing page show up here.</p>
            ) : (
              <>
                <label className="field">
                  <span>Find</span>
                  <input type="search" placeholder="Address or domain" value={waitFilter}
                    onChange={(e) => { setWaitFilter(e.target.value); setConfirmBulk(false) }} />
                </label>
                <div className="admin-waitlist">
                  {shown.map((w) => (
                    <div className="admin-waiting" key={w.email}>
                      <div className="grow admin-member-id">
                        <strong>{w.email}</strong>
                        <span className="muted">Joined {daysAgo(w.created_at)}</span>
                      </div>
                      <button
                        className="btn ghost small"
                        disabled={busyEmail === w.email || busyEmail === '*' || offline}
                        aria-label={`Remove ${w.email}`}
                        onClick={() => void removeWaiting(w.email)}
                      >
                        Remove
                      </button>
                    </div>
                  ))}
                </div>
                {waitFilter.trim() && shown.length > 0 && (
                  <button className="btn ghost block danger" disabled={busyEmail !== null || offline}
                    onClick={() => void removeShown()}>
                    {confirmBulk ? `Tap again to remove ${shown.length}` : `Remove the ${shown.length} shown`}
                  </button>
                )}
                <button className="btn ghost block" onClick={() => void copyWaiting()}>Copy all addresses</button>
              </>
            )}
          </section>
        </>
      )}
    </Sheet>
  )
}
