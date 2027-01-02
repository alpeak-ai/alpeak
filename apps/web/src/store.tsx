import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import {
  getChatMessages,
  getChatProgress,
  getChatStatus,
  onReachable,
  getIntegrations,
  getOnboarding,
  finishTour,
  getLatestSyncJob,
  getHealth,
  getPlanReport,
  getPlans,
  getProfile,
  getTodayReadiness,
  getUsage,
  startSyncJob,
  undoChange,
} from './api'
import { syncCalendar } from './calendar'
import { FIRST_SYNC_DAYS, LATER_SYNC_DAYS, phoneStore, readAndUpload } from './health'
import { forThisDevice } from './lib/devices'
import { nativePlatform } from './native'
import { errMsg } from './lib/sessionOps'
import { readCachedPlan, writeCachedPlan } from './localData'
import { allSessions } from './lib/plan'
import { getPendingCount, syncQueue } from './offlineQueue'
import { prefetchMembership } from './lib/membership'
import { i18n, setGrammaticalForm } from './i18n'
import type { Session, ChatMessageOut, ChatStatus, Health, Integrations, OnboardingState, Plan, PlanReport, ProfileOut, SyncJob, UsageSummary } from './types'
import type { Msg } from './components/Coach'
import { plural, t } from '@lingui/core/macro'


export type Tab = 'today' | 'plan' | 'coach' | 'profile' | 'settings'

/** Each tab has its own URL so a refresh (or a shared link) lands on the same screen. */
const TAB_PATH: Record<Tab, string> = { today: '/', plan: '/plan', coach: '/coach', profile: '/profile', settings: '/settings' }

function segments(path: string): string[] {
  return path.replace(/\/+$/, '').split('/').filter(Boolean)
}

export function tabFromPath(path: string): Tab {
  const [seg = '', sub] = segments(path)
  // Older links: the profile used to live at /you and Settings at /you/settings.
  if (seg === 'you') return sub === 'settings' ? 'settings' : 'profile'
  return (Object.keys(TAB_PATH) as Tab[]).find((t) => t !== 'today' && seg === t) ?? 'today'
}

/** A section open on its own screen (/profile/<section>, /settings/<section> such as
 *  Admin), else null (the tab's overview). */
function sectionFromPath(path: string): string | null {
  const [seg, sub] = segments(path)
  return (seg === 'profile' || seg === 'settings') && sub ? sub : null
}

/** Rewrite an older /you address to where that screen lives now. */
function canonicalPath(path: string): string | null {
  const [seg, sub] = segments(path)
  if (seg !== 'you') return null
  return sub === 'settings' ? TAB_PATH.settings : TAB_PATH.profile
}

/** Messages per chat page: the first load and each "older" fetch on scroll-up. */
export const CHAT_PAGE = 40

function toMsgs(history: ChatMessageOut[]): Msg[] {
  return history
    .filter((m) => m.role === 'user' || m.role === 'assistant')
    .map((m) => ({
      id: m.id, at: m.created_at, role: m.role as 'user' | 'assistant', text: m.content,
      // A check-in the coach posted on its own keeps its taps after a reload.
      ...(m.quick_replies?.length ? { quickReplies: m.quick_replies } : {}),
      // A reply's change card stays under it (undone on this device: shown as undone).
      ...(m.card ? { planDiff: m.card, ...(undoneCards().has(m.id) ? { undone: true } : {}) } : {}),
    }))
}

/** How often the app asks again while the server is out of reach. */
const OFFLINE_RECHECK_MS = 15_000
const UNDONE_KEY = 'alpeak.undoneCards'
/** Cards undone on this device, by message id: a reload shows them as undone. */
export function undoneCards(): Set<string> {
  try { return new Set(JSON.parse(localStorage.getItem(UNDONE_KEY) ?? '[]') as string[]) } catch { return new Set() }
}
export function rememberUndone(id: string | undefined) {
  if (!id) return
  // The latest few are enough: an older card's Undo is gone anyway (the plan moved on).
  const ids = [...undoneCards(), id].slice(-50)
  try { localStorage.setItem(UNDONE_KEY, JSON.stringify(ids)) } catch { /* private mode */ }
}
/** `action`: one button on the toast (Undo after a change that moved other workouts).
 *  `stays`: news the person didn't just ask for (the coach wrote, the plan changed by itself),
 *  so they may not be looking: it's there until they close it. The rest answers a tap, and goes
 *  by itself. */
export interface ToastAction { label: string; run: () => void }
export interface Toast { id: number; text: string; kind: 'ok' | 'error' | 'info'; action?: ToastAction; stays?: boolean }

interface Store {
  tab: Tab
  setTab: (t: Tab) => void
  /** The profile section open on its own screen, or null for the overview. The Profile
   *  tab button always opens the overview. */
  section: string | null
  openSection: (section: string | null) => void
  openSettings: (section?: string | null) => void
  plan: Plan | null
  planLoaded: boolean
  /** They trained in an earlier plan: this one's first workout isn't their first. */
  trainedBefore: boolean
  report: PlanReport | null
  offline: boolean
  profile: ProfileOut | null
  readiness: Record<string, unknown> | null
  setReadiness: (r: Record<string, unknown> | null) => void
  chatStatus: ChatStatus | null
  /** Connected data / workout providers (Garmin, …). */
  integrations: Integrations | null
  setIntegrations: (i: Integrations) => void
  health: Health | null
  usage: UsageSummary | null
  pendingLogs: number
  messages: Msg[]
  setMessages: React.Dispatch<React.SetStateAction<Msg[]>>
  messagesLoaded: boolean
  /** More (older) messages exist on the server. */
  hasOlder: boolean
  /** Fetch the page before the oldest loaded message; resolves to how many were added. */
  loadOlder: () => Promise<number>
  convo: string | null
  setConvo: (c: string | null) => void
  /** Draft handed from Today's "Ask coach" to the Coach composer. */
  coachDraft: string | null
  setCoachDraft: (s: string | null) => void
  /** A sentence started for them (Today's "Make the coach yours"): typed in the Coach's
   *  message box for them to finish, never sent by itself. */
  coachStarter: string | null
  setCoachStarter: (s: string | null) => void
  /** The coach opened over the live workout (its chat button): the workout stays underneath. */
  coachOverWorkout: boolean
  /** The live workout open (App.tsx shows it), or tucked away with a watch following it. */
  live: { session: Session; shown: boolean } | null
  setLive: (v: { session: Session; shown: boolean } | null) => void
  setCoachOverWorkout: (on: boolean) => void
  /** Fetch the plan again; resolves to it (null when there is none or it can't ask). */
  reloadPlan: () => Promise<Plan | null>
  reloadProfile: () => Promise<void>
  /** Where onboarding stands (no plan yet): the question now, the recap card, how many
   *  answers are in, and whether to show the welcome. Null until loaded / with a plan. */
  onboarding: OnboardingState | null
  setOnboarding: React.Dispatch<React.SetStateAction<OnboardingState | null>>
  reloadOnboarding: () => Promise<void>
  /** The first-run tour of the tabs is showing: opened once a plan exists (until finished
   *  or skipped, remembered on the server), or replayed from Settings. */
  tourOpen: boolean
  startTour: () => void
  /** Finished or skipped: closes it and remembers it was seen. */
  endTour: () => void
  skipTour: () => void
  /** Fetch the latest page of the conversation and append what's new. */
  reloadMessages: () => Promise<void>
  /** Follow weeks the coach writes in the background ("On it"): while it works the chat
   *  says so; when it's done the plan and the chat reload, and a notice says the plan was
   *  updated (when the chat isn't on screen). */
  watchWeek: () => void
  /** The coach is writing their weeks in the background now. */
  weekWriting: boolean
  reloadStatus: () => Promise<void>
  /** Goes up each time the app comes back to the screen. What an admin can switch per
   *  member (feature switches) is read from the server, so screens that fetch their own
   *  bits (the calendar link) fetch them again on it. */
  backOnScreen: number
  refreshPending: () => Promise<void>
  replacePlan: (p: Plan) => void
  toast: (text: string, kind?: Toast['kind'], action?: ToastAction, stays?: boolean) => void
  toasts: Toast[]
  /** Take a toast away now (its button was tapped, or it was closed). */
  dismissToast: (id: number) => void
  /** The sync the UI is following (running, or just finished), else null. */
  syncJob: SyncJob | null
  /** Pass `sessionId` with kind 'push' to send one workout instead of the plan. */
  startSync: (kind: 'sync' | 'push', planId?: string, sessionId?: string) => Promise<void>
  dismissSync: () => void
}

const Ctx = createContext<Store | null>(null)

export function useStore(): Store {
  const s = useContext(Ctx)
  if (!s) throw new Error('useStore outside StoreProvider')
  return s
}

export function StoreProvider({ children }: { children: ReactNode }) {
  const [tab, setTabState] = useState<Tab>(() => {
    const fixed = canonicalPath(window.location.pathname)
    if (fixed) window.history.replaceState(window.history.state, '', fixed + window.location.hash)
    return tabFromPath(window.location.pathname)
  })
  const [section, setSection] = useState<string | null>(() => sectionFromPath(window.location.pathname))
  const setTab = useCallback((t: Tab) => {
    setTabState(t)
    setSection(null)
    if (window.location.pathname !== TAB_PATH[t]) window.history.pushState({ tab: t }, '', TAB_PATH[t])
  }, [])
  // Back from a profile section, the profile is where it was left.
  const profileTop = useRef(0)
  const at = useRef({ tab, section })
  at.current = { tab, section }
  useLayoutEffect(() => { if (tab === 'profile') window.scrollTo({ top: section ? 0 : profileTop.current }) }, [section]) // eslint-disable-line react-hooks/exhaustive-deps
  const openSection = useCallback((s: string | null) => {
    if (s && !at.current.section) profileTop.current = at.current.tab === 'profile' ? window.scrollY : 0
    setTabState('profile')
    setSection(s)
    const path = s ? `${TAB_PATH.profile}/${s}` : TAB_PATH.profile
    if (window.location.pathname !== path) window.history.pushState({ tab: 'profile' }, '', path)
  }, [])
  const openSettings = useCallback((s: string | null = null) => {
    setTabState('settings')
    setSection(s)
    const path = s ? `${TAB_PATH.settings}/${s}` : TAB_PATH.settings
    if (window.location.pathname !== path) window.history.pushState({ tab: 'settings' }, '', path)
    window.scrollTo({ top: 0 })
  }, [])
  useEffect(() => {
    const onPop = () => {
      setTabState(tabFromPath(window.location.pathname))
      setSection(sectionFromPath(window.location.pathname))
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])
  const [plan, setPlan] = useState<Plan | null>(readCachedPlan)
  const [trainedBefore, setTrainedBefore] = useState(false)
  const [planLoaded, setPlanLoaded] = useState(false)
  const [report, setReport] = useState<PlanReport | null>(null)
  const [offline, setOffline] = useState(!navigator.onLine)
  // Offline means the server didn't answer the last call; the next answer clears it.
  useEffect(() => onReachable((reachable) => setOffline(!reachable)), [])
  const [profile, setProfile] = useState<ProfileOut | null>(null)
  const [readiness, setReadiness] = useState<Record<string, unknown> | null>(null)
  const [chatStatus, setChatStatus] = useState<ChatStatus | null>(null)
  const [integrations, setAllIntegrations] = useState<Integrations | null>(null)
  // Only the providers this device can connect (the phone health stores need the app).
  // The latest listing for startSync, which may run right after a connect set it.
  const integrationsRef = useRef<Integrations | null>(null)
  const setIntegrations = useCallback((i: Integrations) => {
    const mine = forThisDevice(i, nativePlatform)
    integrationsRef.current = mine
    setAllIntegrations(mine)
  }, [])
  const [health, setHealth] = useState<Health | null>(null)
  const [usage, setUsage] = useState<UsageSummary | null>(null)
  const [pendingLogs, setPendingLogs] = useState(0)
  const [messages, setMessages] = useState<Msg[]>([])
  const [messagesLoaded, setMessagesLoaded] = useState(false)
  const [hasOlder, setHasOlder] = useState(false)
  const olderBusy = useRef(false)
  const [convo, setConvo] = useState<string | null>(null)
  const [coachDraft, setCoachDraft] = useState<string | null>(null)
  const [coachStarter, setCoachStarter] = useState<string | null>(null)
  const [coachOverWorkout, setCoachOverWorkout] = useState(false)
  const [live, setLive] = useState<{ session: Session; shown: boolean } | null>(null)
  const [toasts, setToasts] = useState<Toast[]>([])
  const toastId = useRef(0)
  const [syncJob, setSyncJob] = useState<SyncJob | null>(null)
  const [onboarding, setOnboarding] = useState<OnboardingState | null>(null)
  // Jobs seen running in this tab: only those get an outcome shown when they finish (a
  // scheduled pull that finished while the app was closed is not news).
  const followed = useRef<Set<string>>(new Set())

  // Volume report follows the plan: refetch whenever the plan id or version changes.
  const planKey = plan ? `${plan.id}:${plan.version}:${plan.blocks.flatMap((b) => b.weeks.flatMap((w) => w.sessions.map((s) => s.status))).join('')}` : ''
  useEffect(() => {
    if (!plan) { setReport(null); return }
    let live = true
    getPlanReport(plan.id).then((r) => live && setReport(r)).catch(() => {})
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [planKey])

  const toast = useCallback((text: string, kind: Toast['kind'] = 'ok', action?: ToastAction, stays = false) => {
    const id = ++toastId.current
    // Newer news takes the place of the last; passing messages never push it out.
    setToasts((t) => [...t.filter((x) => x.stays && !stays), ...t.filter((x) => !x.stays).slice(-2), { id, text, kind, action, stays }])
    if (stays) return
    // Long enough to read a second sentence and reach the button.
    const ms = action ? 8000 : kind === 'error' ? 5000 : 2600
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), ms)
  }, [])

  const dismissToast = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), [])

  const replacePlan = useCallback((p: Plan) => {
    setPlan(p)
    writeCachedPlan(p)
  }, [])

  const reloadPlan = useCallback(async () => {
    try {
      const plans = await getPlans()
      const latest = plans[plans.length - 1] ?? null
      setPlan(latest)
      setTrainedBefore(plans.slice(0, -1).some((p) => allSessions(p).some((s) => s.status === 'done')))
      writeCachedPlan(latest)
      return latest
    } catch {
      return null
    } finally {
      setPlanLoaded(true)
    }
  }, [])

  const reloadOnboarding = useCallback(async () => {
    try {
      setOnboarding(await getOnboarding())
    } catch {
      // Keep the last state; with none yet, settle on "nothing to show" so the app
      // never waits on it forever.
      setOnboarding((cur) => cur ?? { question: null, recap: null, has_plan: false })
    }
  }, [])

  const reloadMessages = useCallback(async () => {
    try {
      const history = await getChatMessages(CHAT_PAGE)
      setMessages((cur) => mergeLatest(cur, toMsgs(history)))
    } catch { /* keep last */ }
  }, [])

  // Weeks the coach writes in the background: followed until done, then the plan and the
  // chat reload and, away from the chat, a notice says what happened (with a way there).
  const [weekWatch, setWeekWatch] = useState(0)
  const [weekWriting, setWeekWriting] = useState(false)
  const watchWeek = useCallback(() => setWeekWatch((n) => n + 1), [])
  const tabNow = useRef<Tab>('today')
  const lastCoachPost = useRef<string | null>(null)
  const planVersion = useRef<number | null>(null)
  useEffect(() => { planVersion.current = plan?.version ?? null }, [plan])
  useEffect(() => {
    const coach = [...messages].reverse().find((m) => m.role === 'assistant' && m.id)
    if (coach?.id && !lastCoachPost.current) lastCoachPost.current = coach.id
  }, [messages])
  /** The chat and the plan as the server has them now; a notice for a coach post with a
   *  plan change that came in meanwhile (unless the chat is on screen, where it shows). */
  const catchUp = useCallback(async () => {
    const before = lastCoachPost.current
    let history: ChatMessageOut[] = []
    try { history = await getChatMessages(CHAT_PAGE) } catch { return }
    const list = toMsgs(history)
    setMessages((cur) => mergeLatest(cur, list))
    const newest = [...list].reverse().find((m) => m.role === 'assistant' && m.id)
    if (!newest?.id || newest.id === before) return
    lastCoachPost.current = newest.id
    if (!before) return
    const had = planVersion.current
    const now = await reloadPlan()
    if (tabNow.current === 'coach') return
    const open = () => setTab('coach')
    if (newest.planDiff || (now && had !== null && now.version !== had)) toast(t`Plan updated`, 'ok', { label: t`See`, run: open }, true)
    else toast(newest.text, 'info', { label: newest.text.trimEnd().endsWith('?') ? t`Answer` : t`See`, run: open }, true)
  }, [reloadPlan, toast, setTab])
  useEffect(() => {
    tabNow.current = tab
    // The chat shows the coach's news itself.
    if (tab === 'coach') setToasts((t) => (t.some((x) => x.stays) ? t.filter((x) => !x.stays) : t))
  }, [tab])
  useEffect(() => {
    if (!weekWatch) return
    let stop = false
    void (async () => {
      const until = Date.now() + 3 * 60_000
      while (!stop && Date.now() < until) {
        try {
          const p = await getChatProgress()
          if (stop) return
          setWeekWriting(Boolean(p.writing_week))
          if (!p.writing_week) break
        } catch { /* asked again */ }
        await new Promise((r) => window.setTimeout(r, 2500))
      }
      if (stop) return
      setWeekWriting(false)
      await catchUp()
    })()
    return () => { stop = true }
  }, [weekWatch, catchUp])

  // Words that agree with the reader follow the sex given in the profile (i18n).
  useEffect(() => { setGrammaticalForm(profile?.structured?.body?.sex?.value) }, [profile])

  const reloadProfile = useCallback(async () => {
    try { setProfile(await getProfile()) } catch { /* keep last */ }
  }, [])

  const reloadStatus = useCallback(async () => {
    const [c, g, h, u, r] = await Promise.allSettled([
      getChatStatus(), getIntegrations(), getHealth(), getUsage(), getTodayReadiness(),
    ])
    if (c.status === 'fulfilled') setChatStatus(c.value)
    if (g.status === 'fulfilled') setIntegrations(g.value)
    if (h.status === 'fulfilled') setHealth(h.value)
    if (u.status === 'fulfilled') setUsage(u.value)
    if (r.status === 'fulfilled') setReadiness(r.value)
  }, [])

  const refreshPending = useCallback(async () => {
    try { setPendingLogs(await getPendingCount()) } catch { /* IndexedDB unavailable */ }
  }, [])

  // Onboarding follows the plan: loaded while there is none, cleared once there is.
  useEffect(() => {
    if (!planLoaded) return
    if (plan) setOnboarding(null)
    else void reloadOnboarding()
  }, [planLoaded, plan?.id, reloadOnboarding]) // eslint-disable-line react-hooks/exhaustive-deps

  // With a plan, ask once per open whether the athlete has been shown around yet.
  const [tourOpen, setTourOpen] = useState(false)
  const tourAsked = useRef(false)
  const hasPlan = planLoaded && !!plan
  useEffect(() => {
    if (!hasPlan || tourAsked.current) return
    tourAsked.current = true
    getOnboarding()
      .then((s) => { if (s.tour) setTourOpen(true) })
      .catch(() => { tourAsked.current = false })
  }, [hasPlan])
  const startTour = useCallback(() => setTourOpen(true), [])
  /** A plan just built from setup: no tour (it lands on the first workout; each tab says
   *  what it's for the first time it opens). Marked seen, so it never opens by itself. */
  const skipTour = useCallback(() => {
    tourAsked.current = true
    setTourOpen(false)
    finishTour().catch(() => {})
  }, [])
  const endTour = useCallback(() => {
    setTourOpen(false)
    // Best effort: offline, it shows again on a later open.
    finishTour().catch(() => {})
  }, [])

  // Initial load: everything in parallel, plan renders from cache meanwhile.
  useEffect(() => {
    void reloadPlan()
    void reloadProfile()
    void reloadStatus()
    void refreshPending()
    // Settings' Membership row: read now so it's there when Settings opens, not after.
    prefetchMembership()
    getChatMessages(CHAT_PAGE)
      .then((history) => {
        // A message sent before this came stays.
        setMessages((cur) => mergeLatest(cur, toMsgs(history)))
        setHasOlder(history.length >= CHAT_PAGE)
      })
      .catch(() => {})
      .finally(() => setMessagesLoaded(true))
  }, [reloadPlan, reloadProfile, reloadStatus, refreshPending])

  // The server writes the plan's exercise names, weight tips and reasons, the profile and
  // the setup questions in the language each call asks for: after switching languages,
  // fetch them again so nothing stays in the old one.
  useEffect(() => {
    let shown = i18n.locale
    return i18n.on('change', () => {
      if (i18n.locale === shown) return
      shown = i18n.locale
      void reloadPlan(); void reloadProfile(); void reloadStatus(); void reloadOnboarding()
      // The suggestions under the chat's messages too (the server says them in the new one).
      getChatMessages(CHAT_PAGE)
        .then((history) => {
          const fresh = new Map(toMsgs(history).map((m) => [m.id, m.quickReplies]))
          setMessages((cur) => cur.map((m) => (m.id && fresh.has(m.id) ? { ...m, quickReplies: fresh.get(m.id) } : m)))
        })
        .catch(() => {})
    })
  }, [reloadPlan, reloadProfile, reloadStatus, reloadOnboarding])

  // Back on the screen (the phone app or a browser tab left open for days): what the server
  // decides per person can have changed meanwhile, such as a feature an admin switched on
  // for them (the hosted Admin, or FEATURE_<ID>). Ask again rather than keep what the app read when it opened.
  const [backOnScreen, setBackOnScreen] = useState(0)
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return
      setBackOnScreen((n) => n + 1)
      void reloadStatus()
      // A plan change the coach finished while they were away: the notice says so.
      watchWeek()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => document.removeEventListener('visibilitychange', onVisible)
  }, [reloadStatus, watchWeek])

  // While the server is out of reach, ask again now and then: the phone may never say
  // it's back online (an app left open for hours), and nothing else would clear it.
  useEffect(() => {
    if (!offline) return
    const id = setInterval(() => { void reloadStatus() }, OFFLINE_RECHECK_MS)
    return () => clearInterval(id)
  }, [offline, reloadStatus])

  // Connectivity: flush queued logs when back online, refresh everything.
  useEffect(() => {
    const onOnline = async () => {
      setOffline(false)
      const n = await getPendingCount().catch(() => 0)
      if (n > 0) {
        const r = await syncQueue().catch(() => null)
        if (r?.synced) toast(plural(r.synced, { one: 'Synced # saved workout', other: 'Synced # saved workouts' }))
      }
      void refreshPending()
      void reloadPlan()
      void reloadStatus()
      void reloadProfile()
    }
    const onOffline = () => setOffline(true)
    window.addEventListener('online', onOnline)
    window.addEventListener('offline', onOffline)
    // Flush anything queued while the app was closed.
    if (navigator.onLine) {
      getPendingCount()
        .then(async (n) => {
          if (n === 0) return
          const r = await syncQueue()
          if (r.synced) {
            toast(plural(r.synced, { one: 'Synced # saved workout', other: 'Synced # saved workouts' }))
            void reloadPlan()
          }
          void refreshPending()
        })
        .catch(() => {})
    }
    return () => {
      window.removeEventListener('online', onOnline)
      window.removeEventListener('offline', onOffline)
    }
  }, [toast, refreshPending, reloadPlan, reloadStatus, reloadProfile])

  // ---- Sync jobs: follow the running one, refresh data when it ends.
  const onSyncUpdate = useCallback((j: SyncJob | null) => {
    if (!j) return
    if (j.state === 'running') {
      followed.current.add(j.id)
      setSyncJob(j)
      return
    }
    if (!followed.current.has(j.id)) return
    followed.current.delete(j.id)
    setSyncJob(j)
    void reloadPlan(); void reloadStatus(); void reloadProfile(); void reloadOnboarding()
    // The coach may have posted (sync review, or the history confirm during setup):
    // append what's new, keep loaded history.
    getChatMessages(CHAT_PAGE)
      .then((history) => setMessages((cur) => mergeLatest(cur, toMsgs(history))))
      .catch(() => {})
  }, [reloadPlan, reloadStatus, reloadProfile, reloadOnboarding])

  const running = syncJob?.state === 'running'
  useEffect(() => {
    if (offline) return
    // Fast while a sync runs; a slow idle check picks up scheduled pulls (the first
    // one is a ~12-month backfill) so they show too.
    const t = setInterval(() => {
      if (!running && document.visibilityState !== 'visible') return
      getLatestSyncJob().then(onSyncUpdate).catch(() => {})
    }, running ? 1000 : 30000)
    if (!running) getLatestSyncJob().then(onSyncUpdate).catch(() => {})
    return () => clearInterval(t)
  }, [running, offline, onSyncUpdate])

  // A clean success clears itself; warnings and failures stay until dismissed.
  useEffect(() => {
    if (syncJob?.state !== 'succeeded') return
    const t = setTimeout(() => setSyncJob((j) => (j?.id === syncJob.id ? null : j)), 6000)
    return () => clearTimeout(t)
  }, [syncJob])

  // ---- The phone's calendar (src/calendar.ts): read when the app opens or comes back on
  // screen, once a plan exists. A change that matters is written in the background (a
  // short notice now, the week in the chat after); without the week writer, what the
  // coach changed comes as one line with Undo; a trip it asks about shows up in the chat.
  const planId = plan?.id
  // Opened, or built, while the coach is still writing: its message and the plan show when done.
  useEffect(() => { if (planId && !offline) watchWeek() }, [planId, offline, watchWeek])
  useEffect(() => {
    if (!planId || offline) return
    void syncCalendar().then((r) => {
      if (!r) return
      if (r.working) {
        // Written in the background: followed like any week the coach writes, so the
        // plan reloads and "Plan updated" shows when it's done.
        toast(t`Checking your week against your calendar…`, 'info')
        watchWeek()
      }
      if (r.note && r.plan_id && r.undo_version != null) {
        const changed = r.plan_id
        const version = r.undo_version
        void reloadPlan()
        toast(r.note, 'ok', {
          label: t`Undo`,
          run: () => {
            undoChange(changed, version)
              .then((p) => { replacePlan(p); toast(t`Undone`) })
              .catch((e) => toast(errMsg(e), 'error'))
          },
        })
      }
      if (r.trips.length) {
        getChatMessages(CHAT_PAGE)
          .then((history) => setMessages((cur) => mergeLatest(cur, toMsgs(history))))
          .catch(() => {})
      }
    })
  }, [planId, offline, backOnScreen, reloadPlan, replacePlan, toast, watchWeek])

  const loadOlder = useCallback(async () => {
    const oldest = messages.find((m) => m.id)?.id
    if (olderBusy.current || !hasOlder || !oldest) return 0
    olderBusy.current = true
    try {
      const page = await getChatMessages(CHAT_PAGE, oldest)
      setHasOlder(page.length >= CHAT_PAGE)
      const older = toMsgs(page)
      setMessages((cur) => [...older, ...cur])
      return older.length
    } catch {
      return 0
    } finally {
      olderBusy.current = false
    }
  }, [messages, hasOlder])

  const startSync = useCallback(async (kind: 'sync' | 'push', planId?: string, sessionId?: string) => {
    // Sync is part of a membership: on Free the phone's health store isn't read either.
    if (integrationsRef.current?.membership_needed) return
    // In the app, the phone's health store is read first: the sync then matches what it
    // brought in. A failed read still syncs everything else.
    const store = kind === 'sync' ? phoneStore() : null
    const mine = store ? integrationsRef.current?.providers.find((p) => p.id === store) : undefined
    if (store && mine && (mine.state === 'connected' || mine.state === 'needs_attention')) {
      try {
        setIntegrations(await readAndUpload(store, mine.last_sync_at ? LATER_SYNC_DAYS : FIRST_SYNC_DAYS))
      } catch (e) {
        toast(t`Couldn't read ${mine.name}: ${errMsg(e)}`, 'error')
      }
    }
    try {
      onSyncUpdate(await startSyncJob(kind, planId, 30, sessionId))
    } catch (e) {
      toast(errMsg(e), 'error')
    }
  }, [onSyncUpdate, toast, setIntegrations])
  const dismissSync = useCallback(() => setSyncJob(null), [])

  const value = useMemo<Store>(() => ({
    tab, setTab, section, openSection, openSettings, plan, planLoaded, trainedBefore, report, offline, profile, readiness, setReadiness, chatStatus, integrations, setIntegrations, health,
    usage, pendingLogs, messages, setMessages, messagesLoaded, hasOlder, loadOlder, convo, setConvo, coachDraft, setCoachDraft, coachStarter, setCoachStarter, coachOverWorkout, setCoachOverWorkout, live, setLive,
    reloadPlan, reloadProfile, reloadStatus, backOnScreen, refreshPending, replacePlan, toast, toasts, dismissToast,
    syncJob, startSync, dismissSync, onboarding, setOnboarding, reloadOnboarding, reloadMessages, watchWeek, weekWriting,
    tourOpen, startTour, endTour, skipTour,
  }), [tourOpen, startTour, endTour, skipTour, onboarding, reloadOnboarding, reloadMessages, watchWeek, weekWriting, syncJob, startSync, dismissSync, tab, section, openSection, openSettings, plan, planLoaded, trainedBefore, report, offline, profile, readiness, chatStatus, integrations, health, usage, pendingLogs,
    messages, messagesLoaded, hasOlder, loadOlder, convo, coachDraft, coachStarter, coachOverWorkout, live, setTab, reloadPlan, reloadProfile, reloadStatus, backOnScreen, refreshPending,
    replacePlan, toast, toasts, dismissToast])

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

/** Fold the server's latest page into what's shown. A message this tab sent and still
 *  waits on has no id, so a server copy with the same role and text is the same message,
 *  not a new one. */
export function mergeLatest(cur: Msg[], latest: Msg[]): Msg[] {
  // The server's latest page is the truth for order: its messages show in its order,
  // each keeping what this tab added to it (a proposal card's state, chips). Older
  // history loaded before stays in front; this tab's own copies of messages the page
  // holds are dropped; copies still waiting for the server stay at the end. A message
  // the server stored that this tab never showed (a reply that came back late) lands
  // where it was written, not after newer replies (first-user feedback F2).
  const byId = new Map(cur.filter((m) => m.id).map((m) => [m.id as string, m]))
  const pageIds = new Set(latest.map((m) => m.id).filter(Boolean))
  const firstOnPage = cur.findIndex((m) => m.id && pageIds.has(m.id))
  const older = cur.filter((m, i) => m.id && !pageIds.has(m.id) && (firstOnPage < 0 || i < firstOnPage))
  const page = latest.map((m) => (m.id && byId.get(m.id)) || m)
  // Only server messages this tab hasn't shown yet can be its own id-less copies.
  const onPage = latest.filter((m) => !(m.id && byId.has(m.id))).map((m) => `${m.role}:${m.text}`)
  const pending = cur.filter((m) => {
    if (m.id) return false
    const k = onPage.indexOf(`${m.role}:${m.text}`)
    if (k >= 0) { onPage.splice(k, 1); return false }
    return true
  })
  const merged = [...older, ...page, ...pending]
  const same = merged.length === cur.length && merged.every((m, i) => m === cur[i])
  return same ? cur : merged
}

/** Show a turn's reply: the server's stored copies of the turn (the athlete's message, the
 *  replies, with ids and in its order) take the place of this tab's own copies, and the
 *  reply keeps what only the response carries (proposal card, sources, chips). Without
 *  stored copies (an older API), the reply is appended as before. */
export function withStored(cur: Msg[], reply: Msg, stored?: ChatMessageOut[]): Msg[] {
  const fresh = toMsgs(stored ?? [])
  const at = fresh.map((m) => m.role === 'assistant' && m.text === reply.text).lastIndexOf(true)
  if (at < 0) return [...cur, reply]
  fresh[at] = { ...reply, ...fresh[at] }
  const ids = new Set(fresh.map((m) => m.id))
  const keys = fresh.map((m) => `${m.role}:${m.text}`)
  const kept = cur.filter((m) => {
    if (m.id) return !ids.has(m.id)
    const k = keys.indexOf(`${m.role}:${m.text}`)
    if (k >= 0) { keys.splice(k, 1); return false }
    return true
  })
  return [...kept, ...fresh]
}
