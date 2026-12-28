import { type ReactNode, useEffect, useState } from 'react'
import { revealSoon } from '../lib/reveal'
import { useFeature } from '../lib/features'
import { Trans } from '@lingui/react/macro'
import {
  confirmProfileTrait,
  correctProfileTrait,
  deleteMyAccount,
  downloadMyData,
  createProfileTrait,
  deleteCoachNote,
  getAccountSettings,
  getMe,
  getChatProgress,
  rejectProfileTrait,
  restartOnboarding,
  saveAccountSettings,
  startAsNewMember,
  startOver,
  tasteRework,
  tasteReworkChanges,
  undoChange,
  withdrawConsent,
} from '../api'
import { getWhatsNew } from '../api'
import type { AccountSettings } from '../api'
import { signedOut, signInEnabled, signOut } from '../auth'
import { currentLocale, intlLocale, LANGUAGE_NAMES, SHIPPED } from '../i18n'
import { forgetLocalData, forgetTrainingOnDevice } from '../localData'
import { useStore } from '../store'
import { testMemberId } from '../testMember'
import type { ProfileTrait, RungInfo, WhatsNewItem } from '../types'
import { confirmQuestion, GROUP_ORDER, groupLabel, provenance, traitGroup, traitLabel, traitValue } from '../lib/traits'
import { ValueEditor, draftValid } from './ValueEditor'
import { ProfileCards, sectionTitle } from './ProfileCards'
import type { Save } from './ProfileCards'
import { errMsg } from '../lib/sessionOps'

/** Profile answers about what they like or rule out: after saving one, a rework of the
 *  workouts still to do is offered (never made on its own). */
const TASTE_KEYS = new Set([
  'liked_exercises', 'avoided_exercises', 'never_exercises',
  'preferred_equipment', 'never_equipment', 'equipment_access', 'equipment_preset',
  'novelty_appetite',
])
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'
import { IntegrationsSheet, integrationsBadge } from './Integrations'
import { CalendarRow, CalendarSheet, useCalendarLink } from './CalendarLink'
import { CalendarReadRow } from './CalendarAsk'
import { AdminPage } from './Admin'
import { LanguageSheet } from './LanguageSheet'
import { AppearanceSheet, themeLabel } from './AppearanceSheet'
import { WorkoutRows } from './WorkoutRows'
import { askPush, markPushAsked, pushOffered, pushPermission, type PushPermission } from '../push'
import { currentTheme } from '../theme'
import { InviteSheet, useCanInvite } from './Invite'
import { MembershipRow, MembershipSheet, useMembership } from './Membership'
import { PrivacyNotice } from './Consent'
import { t } from '@lingui/core/macro'
import { FeedbackSheet } from './Feedback'
import { WhatsNewSheet } from './WhatsNew'
import { isNative } from '../native'
import { compareVersions } from '../lib/appUpdate'
import { onUpdateReady } from '../liveUpdate'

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
  const { profile, offline, reloadProfile, toast, section, openSection, plan, replacePlan, watchWeek } = useStore()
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

  async function run(fn: () => Promise<unknown>, ok: string | null): Promise<boolean> {
    setBusy(true)
    try {
      await fn()
      // An injury added or gone changes their workouts in the background: say so when it
      // takes a while, and follow it so "Plan updated" shows when it's done.
      const rewriting = !!plan && !offline && !!(await getChatProgress().catch(() => null))?.writing_week
      if (rewriting) toast(t`On it: your plan updates in a moment.`)
      else if (ok) toast(ok)
      if (plan && !offline) watchWeek()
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

  const save: Save = async (pairs, ok) => {
    // What they like or rule out: saved here, and the workouts already planned change only
    // if they choose to (offered when a rework would change something).
    const taste = !!plan && pairs.some(([k]) => TASTE_KEYS.has(k))
    const saved = await run(async () => {
      for (const [k, v] of pairs) await createProfileTrait(k, v)
    }, taste ? null : ok)
    if (saved && taste) void offerRework(ok)
    return saved
  }

  async function offerRework(ok: string) {
    const planId = plan?.id
    const changes = planId && !offline ? await tasteReworkChanges(planId).catch(() => 0) : 0
    if (!planId || !changes) {
      toast(ok)
      return
    }
    toast(t`Saved. Change the workouts already planned too?`, 'info', {
      label: t`Change them`,
      run: () => {
        tasteRework(planId)
          .then((r) => {
            replacePlan(r.plan)
            toast(r.note, 'ok', {
              label: t`Undo`,
              run: () => {
                undoChange(planId, r.undo_version)
                  .then((p) => { replacePlan(p); toast(t`Undone`) })
                  .catch((e) => toast(errMsg(e), 'error'))
              },
            })
          })
          .catch((e) => toast(errMsg(e), 'error'))
      },
    })
  }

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
                <InfoButton trait={t} open={info === t.id} onToggle={(el) => { if (info !== t.id) revealSoon(el.parentElement); setInfo(info === t.id ? null : t.id) }} />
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

type SettingsSheet = 'integrations' | 'calendar' | 'restart' | 'reset-plan' | 'data' | 'language' | 'appearance' | 'membership' | 'feedback' | 'whats-new' | 'invite'

/** Settings, its own tab: what people change rarely, most-used first. */
export function Settings() {
  const { health, plan, startTour, offline, toast, section, openSettings } = useStore()
  const [sheet, setSheet] = useState<SettingsSheet | null>(null)
  // Read by the people who run Alpeak (Admin); a server run for oneself has nobody to tell.
  const canTell = signInEnabled() || !!testMemberId()
  const [whatsNew, setWhatsNew] = useState<WhatsNewItem[]>([])
  useEffect(() => { getWhatsNew().then(setWhatsNew).catch(() => {}) }, [])
  const [theme, setThemeShown] = useState(currentTheme)
  const conn = useConn()
  // An admin sees Settings exactly as a member does: every admin tool is on the Admin
  // page, and this one row (at the very end) is the way there.
  const admin = useIsAdmin()
  const [membership, reloadMembership] = useMembership()
  const canInvite = useCanInvite()
  const [calendar, setCalendar] = useCalendarLink()
  // Back from the pay page (/settings?paid=1): open Membership, which waits for the payment.
  const [paid] = useState(() => new URLSearchParams(window.location.search).get('paid') === '1')
  // The three-month reminder email links to /settings?data=1: open Your data to download.
  const [wantsData] = useState(() => new URLSearchParams(window.location.search).get('data') === '1')
  // /settings/membership (Today's line about the trial ending) and /settings/invite (a
  // finished plan): open that sheet at once.
  useEffect(() => {
    if (section !== 'membership' && section !== 'invite') return
    setSheet(section)
    window.history.replaceState({ tab: 'settings' }, '', '/settings')
  }, [section])
  useEffect(() => {
    if (!paid && !wantsData) return
    setSheet(paid ? 'membership' : 'data')
    window.history.replaceState(null, '', window.location.pathname)
  }, [paid, wantsData])
  // Back from Garmin's consent page (/settings/integrations?garmin=connected|declined|failed).
  const [garmin] = useState(() => new URLSearchParams(window.location.search).get('garmin'))
  useEffect(() => {
    if (!garmin) return
    setSheet('integrations')
    if (garmin === 'connected') toast(t`Garmin connected`)
    else if (garmin === 'failed') toast(t`Couldn't connect Garmin. Try again in a moment.`, 'error')
    window.history.replaceState(null, '', '/settings')
  }, [garmin, toast])
  // Admin is a screen of its own (/settings/admin), with a way back.
  if (section === 'admin' && admin) return <AdminPage onBack={() => openSettings()} />
  return (
    <div className="screen">
      <header className="screen-head">
        <h1><Trans>Settings</Trans></h1>
      </header>

      {/* A few short groups instead of one long list. A group with nothing to show here
          (no payments, no sign-in, ...) is hidden by CSS (.settings-group:has(:empty)). */}
      <section className="card settings-card">
        <MembershipRow m={membership} onOpen={() => setSheet('membership')} />
        <CoachingThisMonth />
        {canInvite && (
          <button className="setting" onClick={() => setSheet('invite')}>
            <span className="grow"><Trans>Invite a friend</Trans></span>
            <Icon name="chevron" size={16} />
          </button>
        )}
      </section>

      <SettingsGroup title={t`Training`}>
        {/* Only when this device has something to connect (the phone app's health store, or
            the server's own Garmin login): an empty list is a dead end, not a promise. */}
        {conn.hasIntegrations && (
          <button className="setting" onClick={() => setSheet('integrations')}>
            <span className="grow"><Trans>Connected apps</Trans></span>
            <span className={`badge ${conn.integrations[0]}`}>{conn.integrations[1]}</span>
            <Icon name="chevron" size={16} />
          </button>
        )}
        {plan && <CalendarReadRow />}
        {plan && <CalendarRow link={calendar} onOpen={() => setSheet('calendar')} />}
        {plan && (
          <button className="setting" onClick={() => setSheet('reset-plan')}>
            <span className="grow"><Trans>Reset plan</Trans></span>
            <Icon name="chevron" size={16} />
          </button>
        )}
      </SettingsGroup>

      <SettingsGroup title={t`Preferences`}>
        {SHIPPED.length > 1 && (
          <button className="setting" onClick={() => setSheet('language')}>
            <span className="grow"><Trans>Language</Trans></span>
            <span className="muted">{LANGUAGE_NAMES[currentLocale()] ?? currentLocale()}</span>
            <Icon name="chevron" size={16} />
          </button>
        )}
        <button className="setting" onClick={() => setSheet('appearance')}>
          <span className="grow"><Trans>Appearance</Trans></span>
          <span className="muted">{themeLabel(theme)}</span>
          <Icon name="chevron" size={16} />
        </button>
        <WorkoutRows />
        <CoachEmailsRow />
        <NotificationsRow />
      </SettingsGroup>

      <SettingsGroup title={t`Help`}>
        {plan && (
          <button className="setting" onClick={startTour}>
            <span className="grow"><Trans>Show me around</Trans></span>
            <Icon name="chevron" size={16} />
          </button>
        )}
        {whatsNew.length > 0 && (
          <button className="setting" onClick={() => setSheet('whats-new')} data-testid="whats-new-row">
            <span className="grow"><Trans>What's new</Trans></span>
            <Icon name="chevron" size={16} />
          </button>
        )}
        {canTell && (
          <button className="setting" disabled={offline} onClick={() => setSheet('feedback')}>
            <span className="grow"><Trans>Send feedback</Trans></span>
            <Icon name="chevron" size={16} />
          </button>
        )}
      </SettingsGroup>

      <SettingsGroup title={t`Account`}>
        <AccountEmailRow />
        <button className="setting" onClick={() => setSheet('data')}>
          <span className="grow"><Trans>Your data</Trans></span>
          <Icon name="chevron" size={16} />
        </button>
        <button className="setting" onClick={() => setSheet('restart')}>
          <span className="grow"><Trans>Start over</Trans></span>
          <Icon name="chevron" size={16} />
        </button>
        {testMemberId() && (
          // Previews only (testMember.ts): erase everything and open as someone new.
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
      </SettingsGroup>

      {admin && (
        <section className="card settings-card">
          <button className="setting" onClick={() => openSettings('admin')}>
            <span className="grow"><Trans>Admin</Trans></span>
            <Icon name="chevron" size={16} />
          </button>
        </section>
      )}

      <VersionLine server={health?.version ?? null} />

      {sheet === 'integrations' && <IntegrationsSheet onClose={() => setSheet(null)} onMembership={() => setSheet('membership')} />}
      {sheet === 'calendar' && calendar && (
        <CalendarSheet link={calendar} onChange={setCalendar} onClose={() => setSheet(null)} />
      )}
      {sheet === 'restart' && <StartOverSheet onClose={() => setSheet(null)} />}
      {sheet === 'reset-plan' && <ResetPlanSheet onClose={() => setSheet(null)} />}
      {sheet === 'feedback' && <FeedbackSheet where="settings" onClose={() => setSheet(null)} />}
      {sheet === 'whats-new' && <WhatsNewSheet items={whatsNew} canTell={canTell} onClose={() => setSheet(null)} />}
      {sheet === 'data' && <MyDataSheet onClose={() => setSheet(null)} />}
      {sheet === 'language' && <LanguageSheet languages={SHIPPED} onClose={() => setSheet(null)} />}
      {sheet === 'appearance' && <AppearanceSheet onClose={(next) => { setThemeShown(next); setSheet(null) }} />}
      {sheet === 'invite' && <InviteSheet onClose={() => setSheet(null)} />}
      {sheet === 'membership' && membership && (
        <MembershipSheet initial={membership} paid={paid} onClose={() => { setSheet(null); void reloadMembership() }} />
      )}
    </div>
  )
}

/** One Settings group: a short heading over its own card of rows. */
/** The quiet line at the bottom of Settings: which Alpeak this is, so anyone can tell (and
 *  say, when something goes wrong). A newer release is named only once reopening brings
 *  it: in the phone app, once it's downloaded (liveUpdate.ts); on the website, once the
 *  server runs it. An older server (mid-deploy) is nothing to act on. */
function VersionLine({ server }: { server: string | null }) {
  const [ready, setReady] = useState<string | null>(null)
  useEffect(() => (isNative ? onUpdateReady(setReady) : undefined), [])
  const running = __APP_VERSION__
  const out = isNative ? ready : server
  const newer = out && compareVersions(out, running) > 0 ? out : null
  return (
    <p className="version">
      <Trans>Version {running}</Trans>
      {newer && <span className="version-skew"> · <Trans>{newer} is ready, reopen Alpeak to get it</Trans></span>}
    </p>
  )
}

function SettingsGroup({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="settings-group">
      <h2 className="settings-group-title">{title}</h2>
      <div className="card settings-card">{children}</div>
    </section>
  )
}

/** The email they signed in with, first in Account: which account this is. Nothing
 *  to tap; nothing at all without sign-in. */
function AccountEmailRow() {
  const [email, setEmail] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    getAccountSettings().then((r) => { if (live) setEmail(r.email ?? null) }).catch(() => {})
    return () => { live = false }
  }, [])
  if (!email) return null
  return (
    <div className="setting">
      <span className="grow"><Trans>Signed in as</Trans></span>
      <span className="muted setting-email" title={email}>{email}</span>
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
    </button>
  )
}

/** Phone notifications (push.ts), in the phone app when this server sends them: one
 *  "Notifications: On/Off" row like the others here; its sheet holds the kinds they get
 *  (once the phone allows them), or the way to turn them on. */
function NotificationsRow() {
  const { toast, offline } = useStore()
  const [s, setS] = useState<AccountSettings | null>(null)
  const [perm, setPerm] = useState<PushPermission>('unavailable')
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  // The morning note on a workout day goes under the coach's questions (app/coach/morning.py).
  const mornings = useFeature('morning_nudge')
  useEffect(() => {
    let live = true
    void (async () => {
      if (!(await pushOffered())) return
      const [settings, p] = await Promise.all([getAccountSettings(), pushPermission()])
      if (live) { setS(settings); setPerm(p) }
    })().catch(() => {})
    return () => { live = false }
  }, [])
  if (!s?.sends_push || perm === 'unavailable') return null
  const kinds = [
    { key: 'push_week', label: t`Changes to your week` },
    { key: 'push_questions', label: mornings ? t`Questions and morning notes from your coach` : t`Questions from your coach` },
    { key: 'push_news', label: t`New features` },
  ] as const
  // "Notifications" is feminine in French (and others): its own On/Off words.
  const on = perm === 'granted' && kinds.some(({ key }) => s[key] !== false)
  return (
    <>
      <button className="setting" data-testid="push-row" onClick={() => setOpen(true)}>
        <span className="grow"><Trans>Notifications</Trans></span>
        <span className="muted">{on ? t({ context: 'notifications', message: 'On' }) : t({ context: 'notifications', message: 'Off' })}</span>
        <Icon name="chevron" size={16} />
      </button>
      {open && (
        <Sheet title={t`Notifications`} onClose={() => setOpen(false)} footer={perm === 'prompt' && (
          <button className="btn primary block" disabled={busy} data-testid="push-allow"
            onClick={async () => {
              setBusy(true)
              markPushAsked('yes')
              setPerm(await askPush() ? 'granted' : await pushPermission())
              setBusy(false)
            }}><Trans>Turn on notifications</Trans></button>
        )}>
          {perm === 'granted' ? (
            <div className="settings-card">
              {kinds.map(({ key, label }) => {
                const kindOn = s[key] !== false
                return (
                  <button key={key} className="setting" role="switch" aria-checked={kindOn} disabled={busy || offline}
                    data-testid={`push-${key}`}
                    onClick={async () => {
                      setBusy(true)
                      try { setS(await saveAccountSettings({ [key]: !kindOn })) } catch (e) { toast(errMsg(e), 'error') }
                      setBusy(false)
                    }}>
                    <span className="grow">{label}</span>
                  </button>
                )
              })}
            </div>
          ) : (
            <p className="detail">{perm === 'denied'
              ? t`Notifications for Alpeak are off in your phone's settings.`
              : t`Get a notification when your coach changes your week or has a question for you, and when Alpeak has a new feature.`}</p>
          )}
        </Sheet>
      )}
    </>
  )
}

/** Small "i" that reveals where a trait comes from (source, confidence, evidence). */
function InfoButton({ trait, open, onToggle }: { trait: ProfileTrait; open: boolean; onToggle: (el: HTMLElement) => void }) {
  return (
    <button
      className={`info-btn ${open ? 'on' : ''}`}
      aria-label={t`Where "${traitLabel(trait.key)}" comes from`}
      aria-expanded={open}
      onClick={(e) => onToggle(e.currentTarget)}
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
  const { integrations } = useStore()
  return { integrations: integrationsBadge(integrations), hasIntegrations: !!integrations?.providers.length }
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
      ? t`Your trial runs until ${trialEnds}.`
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


/** Reset plan: the plan and the setup answers go, the setup questions run again and the
 *  new plan lands on Today. Logged workouts, profile, chat and connected apps stay. */
function ResetPlanSheet({ onClose }: { onClose: () => void }) {
  const { offline, setOnboarding, reloadPlan, reloadMessages, reloadProfile, setTab, toast } = useStore()
  const [busy, setBusy] = useState(false)
  return (
    <Sheet
      title={t`Reset your plan?`}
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
          }}>{busy ? t`Resetting…` : t`Reset plan`}</button>
        </div>
      }
    >
      <p className="detail"><Trans>You answer the setup questions again and get a new plan. Your logged workouts, profile and chat stay.</Trans></p>
    </Sheet>
  )
}

/** Start over: everything they did in the app is deleted, and it opens again as for a
 *  brand-new member (welcome, setup). The account and membership stay. */
function StartOverSheet({ onClose }: { onClose: () => void }) {
  const { offline, toast } = useStore()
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
              await startOver()
              await forgetTrainingOnDevice()
              // Opens again from scratch: no plan, no chat, the welcome and setup.
              window.location.assign('/')
            } catch (e) {
              toast(offline ? t`You're offline. Try again when connected.` : errMsg(e), 'error')
              setBusy(false)
            }
          }}>{busy ? t`Deleting…` : t`Delete everything`}</button>
        </div>
      }
    >
      <p className="detail"><Trans>All your data is deleted: your plan, logged workouts, profile and chat with the coach. Connected apps are disconnected.</Trans></p>
      <p className="detail"><Trans>Your account and membership stay. This can't be undone.</Trans></p>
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
