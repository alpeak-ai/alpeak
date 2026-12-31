import type {
  Activity,
  AdminAllowance,
  AdminJoin,
  GiftConfig,
  Invite,
  GiftOrder,
  AdminMember,
  NewsItem, WhatsNewItem,
  JoinSettings,
  WaitlistEntry,
  WaitlistInviteResult,
  AllowanceSettings,
  MemberTier,
  ActualEntry,
  AdaptPreview,
  ChatMessageOut,
  ChatResponse,
  ChatStatus,
  CoachNote,
  OnboardingInput,
  OnboardingQuestion,
  OnboardingState,
  ForecastReport, NextPlanPreview,
  Health,
  HealthDetails,
  GarminSetup,
  Integrations,
  Learning,
  Membership,
  MomentResult,
  Plan,
  Prescription,
  PlannedEventIn,
  PlannedEventOut,
  PlanReport,
  Progress,
  Routine,
  RoutineDone,
  RoutineLimit,
  RuleEvidence,
  ExerciseHowTo,
  ExerciseSuggestion,
  KnownWeightsOut,
  LiveNow,
  ProfileOut,
  ProfileTrait,
  Session,
  SetupPreview,
  SyncJob,
  UsageSummary,
  WelcomeNote,
  TestAccount,
} from './types'

import type { HealthUpload } from './lib/healthUpload'
import type { CalendarBlock, EventReading } from './lib/calendarBlocks'
import { accessToken, signedOut, signInEnabled } from './auth'
import { API_URL } from './apiUrl'
import { retryingFetch } from './lib/updating'
import { currentLocale } from './i18n'
import { t } from '@lingui/core/macro'
import { CLIENT_HEADER, clientHeader } from './lib/clientHeader'
import { setTestMember, TEST_MEMBER_ENDED, TEST_MEMBER_HEADER, testMemberId } from './testMember'

export { API_URL }

const reachListeners = new Set<(reachable: boolean) => void>()
function reached(reachable: boolean) { reachListeners.forEach((f) => f(reachable)) }

/** Told after every API call whether the server answered: the one place the app learns
 *  it is offline or back, so no screen keeps an "offline" state after the next answer. */
export function onReachable(listener: (reachable: boolean) => void): () => void {
  reachListeners.add(listener)
  return () => { reachListeners.delete(listener) }
}

/** Every API call: adds the signed-in account's token when there is one (in token mode
 *  the proxy adds the shared one), and a refused token ends the session so the app asks
 *  to sign in again. A restarting API (a deploy) is ridden out: reads wait for it, writes
 *  fail with `UpdatingError` (lib/updating.ts). */
async function apiFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const token = accessToken()
  const headers = new Headers(init.headers)
  if (token) headers.set('Authorization', `Bearer ${token}`)
  // Text the server writes (questions, statuses, errors) comes back in the app's language.
  if (!headers.has('Accept-Language')) headers.set('Accept-Language', currentLocale())
  // Which app and version this is (Admin > Versions).
  const client = clientHeader()
  if (client) headers.set(CLIENT_HEADER, client)
  // A preview's fresh new member (testMember.ts).
  const testMember = testMemberId()
  if (testMember) headers.set(TEST_MEMBER_HEADER, testMember)
  let res: Response
  try {
    res = await retryingFetch(input, { ...init, headers })
  } catch (e) {
    // No answer at all (no network, the server out of reach): the app is offline.
    if (e instanceof TypeError) reached(false)
    throw e
  }
  // Any answer, even an error, means the server is in reach again.
  reached(true)
  if (res.status === 401 && token) signedOut()
  if (res.status === 403 && testMember && (await testMemberEnded(res))) {
    // It ended (Start over in another tab, or its time ran out): open as a new one.
    setTestMember(null)
    window.location.reload()
  }
  return res
}

async function testMemberEnded(res: Response): Promise<boolean> {
  try {
    return (await res.clone().json())?.detail?.reason === TEST_MEMBER_ENDED
  } catch {
    return false
  }
}

/** A preview's Start over: the test member and all it made are erased, and the app
 *  opens again as a brand-new one. */
export async function startAsNewMember(): Promise<void> {
  const id = testMemberId()
  if (!id) return
  // As the preview's owner (no X-Test-Member): only the owner ends a test member.
  const res = await retryingFetch(`${API_URL}/admin/test-member/${encodeURIComponent(id)}`, { method: 'DELETE' })
  if (!res.ok && res.status !== 404) throw new HttpError(res.status, `HTTP ${res.status}`)
  setTestMember(null)
  window.location.reload()
}

/** Who this session is signed in as: an admin sees the server's settings. `owner` is the
 *  same answer from servers before roles. */
export async function getMe(): Promise<{ signed_in: boolean; admin?: boolean; owner: boolean }> {
  return json(await apiFetch(`${API_URL}/auth/me`))
}

/** A refused API call; the message is the server's detail, as before. */
export class HttpError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

/** The sentence inside a `{"detail": {"message": ...}}` refusal (a plan on hold, adults
 * only), so screens show the words and not the JSON around them. A refusal with no
 * sentence for the person (just a reason code, or a validation list) never reaches the
 * screen as JSON: it reads as a plain "something went wrong". */
export function plainDetail(text: string): string {
  let body: unknown
  try {
    body = JSON.parse(text)
  } catch {
    return text.trimStart().startsWith('<') ? '' : text  // an HTML error page: no words
  }
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string' && detail) return detail
  const message = (detail as { message?: unknown } | null | undefined)?.message
  if (typeof message === 'string' && message) return message
  return ''
}

/** A call to the API for screens the hosted service adds (src/hosted): the same sign-in,
 *  offline handling and errors as every call here. `path` starts with "/". */
export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  return json<T>(await apiFetch(`${API_URL}${path}`, init))
}

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const detail = await res.text().catch(() => res.statusText)
    throw new HttpError(res.status, plainDetail(detail) || t`Something went wrong. Try again.`)
  }
  return res.json() as Promise<T>
}

/** The longest message the coach takes (the API's MESSAGE_MAX_CHARS). */
export const MESSAGE_MAX_CHARS = 4000

/** POST /chat at the monthly budget cap → 429 budget-reached (DESIGN.md §2.10/§8). */
export class BudgetReachedError extends Error {
  detail: { reason: string; message?: string; month?: string; spent_usd?: number; monthly_budget_usd?: number }
  constructor(detail: BudgetReachedError['detail']) {
    super(t`The coach is paused for now. Try again later.`)
    this.detail = detail
  }
}

/** POST /chat with no LLM key configured → 503 no_llm_key (typed chat needs the model).
 *  `message` is the server's copy for the athlete. */
export class CoachOfflineError extends Error {
  constructor(message?: string) {
    super(message ?? t`The coach is offline right now.`)
    this.name = 'CoachOfflineError'
  }
}

/** adapt/apply with a stale expected_version → 409 (a concurrent writer moved the plan). */
export class PlanConflictError extends Error {
  currentVersion: number | null
  constructor(currentVersion: number | null) {
    super(t`Your plan changed in the meantime. Try again.`)
    this.currentVersion = currentVersion
  }
}

/** POST /chat. `onboarding`: a tap on an onboarding question or the recap card, applied
 *  without a model (works with no key); `message` is then the chip's label. `photo`: a
 *  photo of their workout (lib/photo.ts), read once on the server and joined to the message.
 *  `live`: the workout they're in the middle of, so the coach knows what's done and added. */
export async function chat(message: string, conversationId: string | null, onboarding?: OnboardingInput, photo?: string, live?: LiveNow | null): Promise<ChatResponse> {
  const res = await apiFetch(`${API_URL}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, conversation_id: conversationId, onboarding: onboarding ?? null, photo: photo ?? null, live: live ?? null }),
  })
  if (res.status === 409 || res.status === 429) {
    const body = await res.json().catch(() => null)
    const reason = body?.detail?.reason
    // Too fast, or the last message is still being answered: say so, don't pause chat.
    if (reason === 'busy' || reason === 'slow_down') throw new Error(body.detail.message ?? t`Try again in a moment.`)
    if (res.status === 429) throw new BudgetReachedError(body?.detail ?? { reason: 'budget_reached' })
    throw new Error(body?.detail?.message ?? `HTTP ${res.status}`)
  }
  if (res.status === 503) {
    const body = await res.json().catch(() => null)
    throw new CoachOfflineError(body?.detail?.message)
  }
  return json<ChatResponse>(res)
}

/** GET /onboarding — the onboarding question to ask now, or the recap card. */
export async function getOnboarding(): Promise<OnboardingState> {
  return json<OnboardingState>(await apiFetch(`${API_URL}/onboarding`))
}


/** GET /setup/questions — public: the setup questions, for setup before signing in. */
export async function getSetupQuestions(): Promise<OnboardingQuestion[]> {
  return (await json<{ form: OnboardingQuestion[] }>(await apiFetch(`${API_URL}/setup/questions`))).form
}

/** POST /setup/preview — public: the programme these answers would build (null until
 *  every question it needs is answered). Nothing is stored. */
/** POST /setup/preview — the programme those answers would build (no account, nothing
 *  stored), or the first question still to answer (`missing`, a setup step). */
export async function previewSetup(answers: Record<string, string[]>, dumbbellMaxKg?: number): Promise<SetupPreview> {
  return postSetup('preview', { answers, dumbbell_max_kg: dumbbellMaxKg ?? null })
}

/** How long someone waits for their first week before they get its days alone. */
const FIRST_WEEK_MS = 20_000

/** POST /setup/first-week — the same, with the first week picked by the coach (nothing
 *  stored). `agreed`: the privacy notice they agreed to. */
export async function firstWeek(
  a: { answers: Record<string, string[]>; dumbbell_max_kg?: number; note: string }, agreed: string,
): Promise<SetupPreview> {
  return postSetup('first-week', { answers: a.answers, dumbbell_max_kg: a.dumbbell_max_kg ?? null, note: a.note.slice(0, 2000), agreed },
    AbortSignal.timeout(FIRST_WEEK_MS))
}

async function postSetup(route: string, body: unknown, signal?: AbortSignal): Promise<SetupPreview> {
  return json<SetupPreview>(await apiFetch(`${API_URL}/setup/${route}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
  }))
}

/** GET /healthz — app version, LLM provider + keyless flag, database connectivity. */
export async function getHealth(): Promise<Health> {
  return json<Health>(await apiFetch(`${API_URL}/healthz`))
}

/** Owner only (403 for anyone else). */
export async function getHealthDetails(): Promise<HealthDetails> {
  return json<HealthDetails>(await apiFetch(`${API_URL}/healthz/details`))
}

/** Is the coach available right now? No LLM key / budget-capped ⇒ unavailable with a reason. */
export async function getChatStatus(): Promise<ChatStatus> {
  return json<ChatStatus>(await apiFetch(`${API_URL}/chat/status`))
}

/** GET /chat/progress — what the coach is doing on the message it is answering ("Reading
 * your plan"), or null between turns. */
/** What the coach is doing on the message being answered, and its reply as far as it is
 *  written (both null between turns; `draft` is absent from an older server). */
export interface ChatProgress { status: string | null; draft?: string | null; writing_week?: boolean }

export async function getChatProgress(): Promise<ChatProgress> {
  return json<ChatProgress>(await apiFetch(`${API_URL}/chat/progress`))
}

export async function getPlans(): Promise<Plan[]> {
  return json<Plan[]>(await apiFetch(`${API_URL}/plans`))
}

const rules = new Map<string, Promise<RuleEvidence>>()

/** GET /rulebook/rules/{id} — a rule with its claims and sources (cached: the book is
 * versioned with the app). */
export function getRule(ruleId: string): Promise<RuleEvidence> {
  let hit = rules.get(ruleId)
  if (!hit) {
    hit = apiFetch(`${API_URL}/rulebook/rules/${encodeURIComponent(ruleId)}`).then((r) => json<RuleEvidence>(r))
    hit.catch(() => rules.delete(ruleId))
    rules.set(ruleId, hit)
  }
  return hit
}

/** GET /plans/{id}/report — weekly volume per muscle (planned and performed). */
export async function getPlanReport(planId: string): Promise<PlanReport> {
  return json<PlanReport>(await apiFetch(`${API_URL}/plans/${planId}/report`))
}

/** The saved check-in; `eased`: today's workout, made lighter for a rough day, with the
 *  plan version Undo takes it back from. */
export type ReadinessSaved = Record<string, unknown> & { eased?: { note: string; plan: Plan; undo_version: number } | null; message?: string | null }

export async function saveReadiness(data: {
  day: string
  sleep?: number | null
  soreness?: number | null
  energy?: number | null
  stress?: number | null
  note?: string | null
  /** Where it is sore (BodySpots). */
  areas?: string[]
}): Promise<ReadinessSaved> {
  const res = await apiFetch(`${API_URL}/readiness`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  return json<ReadinessSaved>(res)
}

export async function getTodayReadiness(): Promise<Record<string, unknown> | null> {
  try {
    const res = await apiFetch(`${API_URL}/readiness/today`)
    if (res.status === 404) return null
    return json<Record<string, unknown> | null>(res)
  } catch { return null }
}

/** Last night's sleep from the person's health data, for the check-in's Sleep row, and
 *  the coach's morning line for Today (empty when nothing synced, or on an older server). */
type SyncedSleep = { sleep_hours: number | null; sleep_stars: number | null; morning?: string | null }
export async function getSyncedSleep(): Promise<SyncedSleep> {
  const none = { sleep_hours: null, sleep_stars: null }
  try {
    const res = await apiFetch(`${API_URL}/readiness/synced`)
    if (!res.ok) return none
    return await json<SyncedSleep>(res)
  } catch { return none }
}

/** The first sync's strength history, once it set the starting weights ahead (shown on
 *  Today once). Nulls when there is none, it was closed, or an older server. */
export async function getHistoryNote(): Promise<{ sessions: number | null; workouts_changed: number | null }> {
  const none = { sessions: null, workouts_changed: null }
  try {
    const res = await apiFetch(`${API_URL}/me/history-note`)
    if (!res.ok) return none
    return await json<{ sessions: number | null; workouts_changed: number | null }>(res)
  } catch { return none }
}

export async function markHistoryNoteSeen(): Promise<void> {
  await apiFetch(`${API_URL}/me/history-note/seen`, { method: 'POST' })
}

export async function getUsage(): Promise<UsageSummary> {
  return json<UsageSummary>(await apiFetch(`${API_URL}/usage`))
}

/** POST /plans/{id}/sessions/{id}/bests — which of these sets (not saved yet) beat that
 *  lift's best of every earlier day, by the Progress screen's rule. Read-only. */
export interface SessionBests {
  /** Prescription ids whose set is a new best. */
  bests: string[]
  /** Prescription ids whose lift was never done before: today's set is the one to beat. */
  firsts?: string[]
  /** One line on the days people usually give up, when this workout is past one. */
  milestone?: string | null
}

export async function sessionBests(planId: string, sessionId: string, entries: ActualEntry[]): Promise<SessionBests> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/sessions/${sessionId}/bests`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ entries }),
  })
  return json<SessionBests>(res)
}

/** What happened to the live workout's warm-up (its lighter sets are never logged). */
export type WarmUpOutcome = 'done' | 'skipped'

export async function logSession(
  planId: string,
  sessionId: string,
  entries: ActualEntry[],
  markDone = true,
  warmUp?: WarmUpOutcome,
  startedAt?: string,
): Promise<Session> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/sessions/${sessionId}/log`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      entries, mark_done: markDone,
      ...(warmUp ? { warm_up: warmUp } : {}),
      ...(startedAt ? { started_at: startedAt } : {}),
    }),
  })
  return json<Session>(res)
}

export interface DeleteLogOut {
  plan_version: number
  /** The session left the plan (a workout logged after the fact). */
  removed: boolean
  session: Session | null
  observations_removed: number
}

/** Delete what was logged by hand for a session (Garmin-pulled sets stay). */
export async function deleteSessionLog(planId: string, sessionId: string): Promise<DeleteLogOut> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/sessions/${sessionId}/log`, { method: 'DELETE' })
  return json<DeleteLogOut>(res)
}

export async function setSessionStatus(
  planId: string,
  sessionId: string,
  status: string,
): Promise<Session> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/sessions/${sessionId}/status`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ status }),
  })
  return json<Session>(res)
}

export async function adaptPreview(
  planId: string,
  message?: string,
): Promise<AdaptPreview> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/adapt/preview`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message: message ?? null }),
  })
  return json<AdaptPreview>(res)
}

export async function adaptApply(
  planId: string,
  preview: AdaptPreview,
  expectedVersion?: number | null,
): Promise<Plan> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/adapt/apply`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      loop: preview.loop,
      scope: preview.scope,
      rationale: preview.rationale,
      ops: preview.ops,
      expected_version: expectedVersion ?? preview.expected_version ?? null,
    }),
  })
  if (res.status === 409) {
    const body = await res.json().catch(() => null)
    throw new PlanConflictError(body?.detail?.current_version ?? null)
  }
  return json<Plan>(res)
}

/** Undo the last change saved to the plan (a coach change, or a card's option): the plan
 *  as it was before it. 409 → `UndoRefusedError` (the plan changed since). */
export async function undoChange(planId: string, version?: number | null): Promise<Plan> {
  const q = version != null ? `?version=${version}` : ''
  const res = await apiFetch(`${API_URL}/plans/${planId}/undo${q}`, { method: 'POST' })
  if (res.status === 409) {
    const body = await res.json().catch(() => null)
    throw new UndoRefusedError(body?.detail?.message ?? t`Your plan has changed since. Ask your coach to change it back.`)
  }
  return json<Plan>(res)
}

/** POST /plans/{id}/redo — take the last Undo back: the change is in the plan again (409
 *  when the plan changed since). The returned plan's version is the one a new Undo takes. */
export async function redoChange(planId: string): Promise<Plan> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/redo`, { method: 'POST' })
  if (res.status === 409) {
    const body = await res.json().catch(() => null)
    throw new UndoRefusedError(body?.detail?.message ?? t`Your plan has changed since. Ask your coach to change it back.`)
  }
  return json<Plan>(res)
}

export class UndoRefusedError extends Error {}

/** After a Profile change to what they like: how many exercises a rework of the workouts
 *  still to do would swap. 0 when nothing would change, or the server predates it. */
export async function tasteReworkChanges(planId: string): Promise<number> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/taste-rework`)
  if (!res.ok) return 0
  const body = await res.json().catch(() => null) as { changes?: number } | null
  return body?.changes ?? 0
}

/** Rework the workouts still to do around what they like, saved with Undo. */
export async function tasteRework(planId: string): Promise<{ note: string; plan: Plan; undo_version: number }> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/taste-rework`, { method: 'POST' })
  return json(res)
}

/** What a sick or busy stretch did: the plan after it, one line, and Undo's version. */
export interface LifeChange { plan: Plan; note: string; undo_version: number | null }

/** "I'm sick" from today (services/api/app/routers/life.py). */
export async function startSick(planId: string): Promise<LifeChange> {
  return json(await apiFetch(`${API_URL}/plans/${planId}/sick`, { method: 'POST' }))
}

/** Better: the next workouts ease them back in, with Undo. */
export async function sickBetter(planId: string): Promise<LifeChange> {
  return json(await apiFetch(`${API_URL}/plans/${planId}/sick/better`, { method: 'POST' }))
}

/** Back after a week or more away: the plan picks up where they stopped, with Undo. */
export async function pickPlanUp(planId: string): Promise<LifeChange> {
  return json(await apiFetch(`${API_URL}/plans/${planId}/back`, { method: 'POST' }))
}

/** Busy for a few weeks: a few short workouts a week keep what they've built. */
export async function startKeep(planId: string): Promise<LifeChange> {
  return json(await apiFetch(`${API_URL}/plans/${planId}/keep`, { method: 'POST' }))
}

/** How many workouts a week a busy stretch would keep. */
export async function keepOffer(planId: string): Promise<{ per_week: number }> {
  return json(await apiFetch(`${API_URL}/plans/${planId}/keep`))
}

/** Back to full training. */
export async function endKeep(planId: string): Promise<LifeChange> {
  return json(await apiFetch(`${API_URL}/plans/${planId}/keep`, { method: 'DELETE' }))
}

export async function getLearnings(): Promise<Learning[]> {
  return json<Learning[]>(await apiFetch(`${API_URL}/learnings`))
}

/** Start a sync (kind 'sync': the one two-way Sync, pulling what's new from every
 *  connected provider then bringing the watch up to date with the plan, re-sending only
 *  what changed; 'push': only send the plan) in the background; follow it with
 *  getLatestSyncJob(). A sync already running is returned instead of a second one. */
export async function startSyncJob(
  kind: 'sync' | 'push', planId?: string, days = 30, sessionId?: string,
): Promise<SyncJob> {
  const params = new URLSearchParams({ kind, days: String(days) })
  if (planId) params.set('plan_id', planId)
  if (sessionId) params.set('session_id', sessionId)
  return json<SyncJob>(await apiFetch(`${API_URL}/sync/jobs?${params.toString()}`, { method: 'POST' }))
}

export async function getIntegrations(): Promise<Integrations> {
  return json<Integrations>(await apiFetch(`${API_URL}/integrations`))
}

/** Garmin's own consent page, where the member allows Garmin to share with Alpeak. */
export async function garminConnect(): Promise<{ url: string }> {
  return json(await apiFetch(`${API_URL}/integrations/garmin/connect`, { method: 'POST' }))
}

/** What to paste into Garmin's developer portal (Admin). */
export async function getGarminSetup(): Promise<GarminSetup> {
  return json(await apiFetch(`${API_URL}/admin/garmin`))
}

/** The athlete allowed the app to read the phone's health store. */
export async function connectPhoneStore(id: string): Promise<Integrations> {
  return json<Integrations>(await apiFetch(`${API_URL}/integrations/${encodeURIComponent(id)}/connect`, { method: 'POST' }))
}

/** What the app read from the phone's health store (src/lib/healthUpload.ts). */
export async function uploadPhoneStore(id: string, body: HealthUpload): Promise<{ workouts: number; days: number; integrations: Integrations }> {
  return json(await apiFetch(`${API_URL}/integrations/${encodeURIComponent(id)}/upload`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }))
}

/** POST /integrations/{id}/workout-record — how to save a live workout to the phone's
 *  health store (switch health_save, part of a membership): its active energy, when the
 *  athlete's body weight is known. */
export async function workoutRecord(id: string, start: string, end: string): Promise<{ kind: string; kcal: number | null; minutes: number }> {
  return json(await apiFetch(`${API_URL}/integrations/${encodeURIComponent(id)}/workout-record`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ start, end }),
  }))
}

export async function setAutoSync(id: string, on: boolean): Promise<Integrations> {
  return json<Integrations>(await apiFetch(`${API_URL}/integrations/${encodeURIComponent(id)}/auto-sync`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on }),
  }))
}

export async function disconnectIntegration(id: string): Promise<Integrations> {
  return json<Integrations>(await apiFetch(`${API_URL}/integrations/${encodeURIComponent(id)}`, { method: 'DELETE' }))
}

export async function getLatestSyncJob(): Promise<SyncJob | null> {
  return json<SyncJob | null>(await apiFetch(`${API_URL}/sync/jobs/latest`))
}

/** Put a workout on the day the athlete picked; the rest of the plan follows. `note` says
 *  in plain words what else moved and, when the day strains the week, a heads-up ("" when
 *  nothing did); `undo_version`, when other workouts moved, lets `undoChange` put it all
 *  back. A server
 *  from before `/move` (404 with no detail) gets the older reschedule call, so the app
 *  works next to it. */
export async function moveWorkout(
  planId: string,
  sessionId: string,
  newDate: string,
): Promise<{ plan: Plan | null; note: string; undo_version?: number | null }> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/sessions/${sessionId}/move`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ new_date: newDate }),
  })
  if (res.status === 404) {
    const body = await res.clone().json().catch(() => null) as { detail?: unknown } | null
    if (body?.detail === 'Not Found') {
      await rescheduleSession(planId, sessionId, newDate)
      return { plan: null, note: '' }
    }
  }
  return json<{ plan: Plan; note: string; undo_version?: number | null }>(res)
}

/** Reschedule a session to a new date. Returns the updated session. */
export async function rescheduleSession(
  planId: string,
  sessionId: string,
  newDate: string,
): Promise<Session> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/sessions/${sessionId}/reschedule`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ new_date: newDate }),
  })
  return json<Session>(res)
}

/** Slide all sessions from `fromWeek` onward by `days` days. */
/** Hand a planned event to the coach, who writes the weeks around it in the background. */
export async function addEvent(planId: string, body: PlannedEventIn): Promise<PlannedEventOut> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/events`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<PlannedEventOut>(res)
}

/** Remove a planned event (`series`: every week of a weekly one). */
export async function deleteEvent(planId: string, eventId: string, series = false): Promise<Plan> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/events/${eventId}?series=${series}`, { method: 'DELETE' })
  return json<Plan>(res)
}

/** Keep or veto a new exercise on the block-start card (veto swaps it back). */
export async function answerNovelty(
  planId: string,
  exerciseId: string,
  keep: boolean,
): Promise<{ plan: Plan; message: string; disliked?: string | null }> {
  const res = await apiFetch(`${API_URL}/plans/${planId}/novelty/${encodeURIComponent(exerciseId)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ keep }),
  })
  return json<{ plan: Plan; message: string; disliked?: string | null }>(res)
}

/** agreed_version: the earlier notice they agreed to, when the current one is new to them. */
export type ConsentStatus = { required: boolean; version: string; accepted_at: string | null; agreed_version?: string | null }

/** GET /me/consent: has this member agreed to the current privacy notice? */
export async function getConsent(): Promise<ConsentStatus> {
  return json<ConsentStatus>(await apiFetch(`${API_URL}/me/consent`))
}

/** POST /me/consent: agree to privacy notice `version`, confirming I'm an adult. */
export async function giveConsent(version: string): Promise<ConsentStatus> {
  return json<ConsentStatus>(await apiFetch(`${API_URL}/me/consent`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ version, adult: true }),
  }))
}

/** POST /setup/step: a visitor from a link with a code got this far. A total per link and
 *  day, nothing about who (cameFrom.ts). */
export async function postSetupStep(ref: string, step: string): Promise<void> {
  await apiFetch(`${API_URL}/setup/step`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ref, step }),
  })
}

/** POST /me/came-from: the link code this new member followed, and the app they joined in. */
export async function postCameFrom(ref: string | null, platform: string): Promise<void> {
  await apiFetch(`${API_URL}/me/came-from`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ref, platform }),
  })
}

/** DELETE /me/consent: take my OK back. The app stops using my data until I agree again. */
export async function withdrawConsent(): Promise<ConsentStatus> {
  return json<ConsentStatus>(await apiFetch(`${API_URL}/me/consent`, { method: 'DELETE' }))
}

/** GET /me/plan: membership, payments and prices (Settings → Membership). */
export async function getMembership(): Promise<Membership> {
  return json<Membership>(await apiFetch(`${API_URL}/me/plan`))
}

/** GET /billing/config (public): what this server sells and the phone app's public
 *  RevenueCat keys (empty where the app sells nothing). */
export async function getBillingConfig(): Promise<{ payments: boolean; store_keys?: { ios: string; android: string } }> {
  return json(await apiFetch(`${API_URL}/billing/config`))
}

/** POST /billing/checkout: the provider's checkout address for buying `kind`. `test`
 *  (admins, where a sandbox is set up): a test payment with a test card. */
export async function startCheckout(kind: 'monthly' | 'months_3' | 'months_6' | 'months_12', test = false): Promise<string> {
  const res = await json<{ pay_url: string }>(await apiFetch(`${API_URL}/billing/checkout`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(test ? { kind, test } : { kind }),
  }))
  return res.pay_url
}

/** GET /me/invite: their own link and what inviting earned them. */
export async function getInvite(): Promise<Invite> {
  return json<Invite>(await apiFetch(`${API_URL}/me/invite`))
}

/** GET /invites/{code} (public): who sent this link ('' when their name isn't known). */
export async function getInvitedBy(code: string): Promise<{ name: string; free_days: number }> {
  return json(await apiFetch(`${API_URL}/invites/${encodeURIComponent(code)}`))
}

/** GET /gifts/config (public). */
export async function getGiftConfig(): Promise<GiftConfig> {
  return json<GiftConfig>(await apiFetch(`${API_URL}/gifts/config`))
}

/** POST /gifts/checkout (public): the provider's checkout address for a gift. */
export async function startGiftCheckout(order: GiftOrder): Promise<string> {
  const res = await json<{ pay_url: string }>(await apiFetch(`${API_URL}/gifts/checkout`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(order),
  }))
  return res.pay_url
}

/** POST /gifts/redeem: turn a gift code into months of coaching. */
export async function redeemGift(code: string): Promise<{ months: number; starts_on: string; ends_on: string }> {
  return json(await apiFetch(`${API_URL}/gifts/redeem`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code }),
  }))
}

/** GET /billing/manage: a one-time link to the payment provider's page (card, receipts,
 *  cancel). */
export async function getManageUrl(): Promise<string> {
  return (await json<{ url: string }>(await apiFetch(`${API_URL}/billing/manage`))).url
}

/** GET /me/export: everything stored about me, saved as a JSON file. */
export async function downloadMyData(): Promise<void> {
  const res = await apiFetch(`${API_URL}/me/export`)
  if (!res.ok) throw new HttpError(res.status, plainDetail(await res.text().catch(() => '')) || t`Something went wrong. Try again.`)
  const url = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = 'my-training-data.json'
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** DELETE /me: delete my account and its data. */
/** DELETE /me: erase my data. `sign_in_deleted`: the sign-in at the provider is gone
 *  too (its sessions with it). */
export async function deleteMyAccount(): Promise<{ sign_in_deleted: boolean }> {
  const res = await apiFetch(`${API_URL}/me`, { method: 'DELETE' })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    const detail = body?.detail
    throw new Error((typeof detail === 'string' ? detail : detail?.message) || `HTTP ${res.status}`)
  }
  const body = await res.json().catch(() => null)
  return { sign_in_deleted: Boolean(body?.sign_in_deleted) }
}

export async function wipeUserData(): Promise<{ status: string; message: string }> {
  const res = await apiFetch(`${API_URL}/debug/wipe`, {
    method: 'POST',
  })
  return json<{ status: string; message: string }>(res)
}

export async function getConversationsJson(): Promise<{ conversations: Record<string, Array<{ id: string; role: string; content: string; created_at: string | null }>> }> {
  const res = await apiFetch(`${API_URL}/debug/conversations`)
  return json<{ conversations: Record<string, Array<{ id: string; role: string; content: string; created_at: string | null }>> }>(res)
}

/** GET /chat/messages — the main conversation's transcript, including coach-posted
 *  messages (post-pull review, Garmin analysis-done). */
/** A page of the main conversation, oldest first: the latest `limit` messages, or the
 *  `limit` just before message `before`. A page shorter than `limit` is the start. */
export async function getChatMessages(limit: number, before?: string, conversationId = 'main'): Promise<ChatMessageOut[]> {
  const params = new URLSearchParams({ conversation_id: conversationId, limit: String(limit) })
  if (before) params.set('before', before)
  return json<ChatMessageOut[]>(await apiFetch(`${API_URL}/chat/messages?${params}`))
}

/** GET /profile — the assembled AthleteProfile (every trait + planning inputs). */
export async function getProfile(): Promise<ProfileOut> {
  return json<ProfileOut>(await apiFetch(`${API_URL}/profile`))
}

/** POST /profile/traits — declare a new trait by hand (declared wins, §2.6). */
export async function createProfileTrait(key: string, value: unknown): Promise<ProfileTrait> {
  const res = await apiFetch(`${API_URL}/profile/traits`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key, value }),
  })
  return json<ProfileTrait>(res)
}

/** GET /exercises?q= — catalog exercises whose name holds the query's words. */
export async function searchExercises(q: string, limit = 8): Promise<ExerciseSuggestion[]> {
  const params = new URLSearchParams({ q, limit: String(limit) })
  return json<ExerciseSuggestion[]>(await apiFetch(`${API_URL}/exercises?${params}`))
}

/** GET /exercises/{id} — how to do one exercise. `guest`: not signed in yet. */
export async function getHowTo(id: string, guest = false): Promise<ExerciseHowTo> {
  return json<ExerciseHowTo>(await apiFetch(`${API_URL}${guest ? '/setup' : ''}/exercises/${encodeURIComponent(id)}`))
}

/** POST /profile/traits/{key}/confirm — promote a candidate trait to active. */
export async function confirmProfileTrait(key: string): Promise<ProfileTrait> {
  const res = await apiFetch(`${API_URL}/profile/traits/${encodeURIComponent(key)}/confirm`, {
    method: 'POST',
  })
  return json<ProfileTrait>(res)
}

/** POST /profile/traits/{key}/correct — correct a trait's value (stored as declared). */
export async function correctProfileTrait(key: string, value: unknown): Promise<ProfileTrait> {
  const res = await apiFetch(`${API_URL}/profile/traits/${encodeURIComponent(key)}/correct`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ value }),
  })
  return json<ProfileTrait>(res)
}

/** POST /profile/traits/{key}/reject — reject (delete) a trait; never resurrected. */
/** Remove a coach note; returns the notes left. */
export async function deleteCoachNote(id: string): Promise<CoachNote[]> {
  const res = await apiFetch(`${API_URL}/profile/notes/${encodeURIComponent(id)}`, { method: 'DELETE' })
  return json<CoachNote[]>(res)
}

export async function rejectProfileTrait(key: string, reason: string): Promise<ProfileTrait> {
  const res = await apiFetch(`${API_URL}/profile/traits/${encodeURIComponent(key)}/reject`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason }),
  })
  return json<ProfileTrait>(res)
}

/** GET /weights — the plan's main lifts for "Set starting weights", with what's known. */
export async function getKnownWeights(): Promise<KnownWeightsOut> {
  return json<KnownWeightsOut>(await apiFetch(`${API_URL}/weights`))
}

/** POST /weights — the weight × reps the athlete usually does on each main lift; stored as
 * declared, then the upcoming workouts' starting weights are worked out again. */
export async function saveKnownWeights(lifts: { exercise_id: string; weight_kg: number; reps: number }[]): Promise<KnownWeightsOut> {
  const res = await apiFetch(`${API_URL}/weights`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ lifts }),
  })
  return json<KnownWeightsOut>(res)
}

/** GET /plans/{id}/forecast — the block's per-lift forecasts, where each lift stands and
 * the block-end review. */
export async function getForecast(planId: string): Promise<ForecastReport> {
  return json<ForecastReport>(await apiFetch(`${API_URL}/plans/${planId}/forecast`))
}

/** GET /plans/{id}/next — what comes after this plan; null before its last week. */
export async function getNextPlan(planId: string): Promise<NextPlanPreview | null> {
  return json<NextPlanPreview | null>(await apiFetch(`${API_URL}/plans/${planId}/next`))
}

/** Owner-only admin API: coaching caps and members (403 for anyone else). */
export async function getAllowance(): Promise<AdminAllowance> {
  return json(await apiFetch(`${API_URL}/admin/allowance`))
}

/** Takes all five numbers; the new caps apply from the next call. */
export async function saveAllowance(body: AllowanceSettings): Promise<AdminAllowance> {
  return json(await apiFetch(`${API_URL}/admin/allowance`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
}

export async function getAdminMembers(): Promise<AdminMember[]> {
  return json(await apiFetch(`${API_URL}/admin/members`))
}

/** tier "trial" restarts a trial of `trialDays` (default: the configured length) from now. */
export async function setMemberTier(userId: string, tier: MemberTier, trialDays?: number): Promise<AdminMember> {
  return json(await apiFetch(`${API_URL}/admin/members/${encodeURIComponent(userId)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(trialDays ? { tier, trial_days: trialDays } : { tier }),
  }))
}

/** Pause a member (every request of theirs is refused at once) or let them back in. */
export async function setMemberBlocked(userId: string, blocked: boolean): Promise<AdminMember> {
  return json(await apiFetch(`${API_URL}/admin/members/${encodeURIComponent(userId)}/access`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ blocked }),
  }))
}

/** Throwaway test accounts (store reviewers, testers), newest first. */
export async function getTestAccounts(): Promise<TestAccount[]> {
  return json(await apiFetch(`${API_URL}/admin/test-accounts`))
}

export async function makeTestAccount(label: string): Promise<TestAccount> {
  return json(await apiFetch(`${API_URL}/admin/test-accounts`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ label }),
  }))
}

/** Stop it signing in, and delete its account and data if it signed in. */
export async function deleteTestAccount(email: string): Promise<void> {
  await json(await apiFetch(`${API_URL}/admin/test-accounts/${encodeURIComponent(email)}`, { method: 'DELETE' }))
}

/** Delete a member's account and all their data (as they would in Settings). */
export async function deleteMember(userId: string): Promise<void> {
  await json(await apiFetch(`${API_URL}/admin/members/${encodeURIComponent(userId)}`, { method: 'DELETE' }))
}

/** Make a member an admin, or a member again. */
export async function setMemberRole(userId: string, role: 'member' | 'admin'): Promise<AdminMember> {
  return json(await apiFetch(`${API_URL}/admin/members/${encodeURIComponent(userId)}/role`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ role }),
  }))
}

/** Lift a member's health holds (an under-18 hold set by mistake, or a paused plan). */
export async function liftMemberHold(userId: string): Promise<AdminMember> {
  return json(await apiFetch(`${API_URL}/admin/members/${encodeURIComponent(userId)}/safety-hold`, {
    method: 'DELETE',
  }))
}

/** Let a waiting person in: their trial starts now. */
export async function letMemberIn(userId: string): Promise<AdminMember> {
  return json(await apiFetch(`${API_URL}/admin/members/${encodeURIComponent(userId)}/let-in`, { method: 'POST' }))
}

export async function getJoinSettings(): Promise<AdminJoin> {
  return json(await apiFetch(`${API_URL}/admin/join`))
}

export async function saveJoinSettings(body: JoinSettings): Promise<AdminJoin> {
  return json(await apiFetch(`${API_URL}/admin/join`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
}

/** The personal note at the end of the joining emails (Admin). */
export async function getWelcomeNote(): Promise<WelcomeNote> {
  return json(await apiFetch(`${API_URL}/admin/welcome-note`))
}

export async function saveWelcomeNote(body: WelcomeNote): Promise<WelcomeNote> {
  return json(await apiFetch(`${API_URL}/admin/welcome-note`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }))
}

/** People who left their email on the landing page, newest first. `synced` is false when
 * the website's new sign-ups couldn't be brought in this time (they wait there). */
export async function getWaitlist(): Promise<{ entries: WaitlistEntry[]; synced: boolean }> {
  const res = await apiFetch(`${API_URL}/admin/waitlist`)
  const entries = await json<WaitlistEntry[]>(res)
  return { entries, synced: res.headers.get('X-Waitlist-Sync') !== 'failed' }
}

export async function removeFromWaitlist(email: string): Promise<void> {
  const res = await apiFetch(`${API_URL}/admin/waitlist/${encodeURIComponent(email)}`, { method: 'DELETE' })
  if (!res.ok) throw new Error(`Couldn't remove ${email} (${res.status})`)
}

/** Invite addresses from the waiting list: each gets an email (when the server can send
 *  one), and their first sign-in with that address gets in. */
export async function inviteFromWaitlist(emails: string[]): Promise<WaitlistInviteResult> {
  return json(await apiFetch(`${API_URL}/admin/waitlist/invite`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ emails }),
  }))
}

/** Take many addresses off the waiting list at once (a flood of junk sign-ups). */
export async function removeManyFromWaitlist(emails: string[]): Promise<number> {
  const res = await apiFetch(`${API_URL}/admin/waitlist/remove`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ emails }),
  })
  return (await json<{ removed: number }>(res)).removed
}

// ---- Onboarding: the first-open welcome and Start over (PR B)

/** POST /onboarding/welcome — the welcome's choice, remembered on the server. */
export async function chooseWelcome(choice: 'connect' | 'skip'): Promise<OnboardingState> {
  return json<OnboardingState>(await apiFetch(`${API_URL}/onboarding/welcome`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ choice }),
  }))
}

/** POST /onboarding/tour — the first-run tour was finished or skipped; not shown again. */
export async function finishTour(): Promise<OnboardingState> {
  return json<OnboardingState>(await apiFetch(`${API_URL}/onboarding/tour`, { method: 'POST' }))
}

/** POST /onboarding/restart — Settings → Reset plan: plan and answers go, logged
 *  workouts, profile, chat and connected apps stay; the questions run again. */
export async function restartOnboarding(): Promise<OnboardingState> {
  return json<OnboardingState>(await apiFetch(`${API_URL}/onboarding/restart`, { method: 'POST' }))
}

/** POST /me/start-over — Settings → Start over: every piece of training data goes (plan,
 *  workouts, health data, profile, chat; apps disconnected). Account, membership and
 *  consent stay; the next open is a new member's setup. */
export async function startOver(): Promise<void> {
  await json<unknown>(await apiFetch(`${API_URL}/me/start-over`, { method: 'POST' }))
}

/** The person's saved settings: the language they read the app in (null = not chosen). */
export type AccountSettings = {
  locale: string | null
  supported: string[]
  /** Emails from the coach (the next-workout email after 10 days away). */
  coach_emails?: boolean
  /** This server sends email: the setting means something. */
  sends_email?: boolean
  /** Phone notifications (src/push.ts): changes to their week, questions from the coach,
   *  and whether this server sends any. */
  push_week?: boolean
  push_questions?: boolean
  /** A note when an admin announces a new feature (services/api/app/news.py). */
  push_news?: boolean
  sends_push?: boolean
  /** The email they signed in with (null without sign-in; missing from older servers). */
  email?: string | null
}

/** GET /me/settings. */
export async function getAccountSettings(): Promise<AccountSettings> {
  return json<AccountSettings>(await apiFetch(`${API_URL}/me/settings`))
}

/** PUT /me/settings. */
export async function saveAccountSettings(body: {
  locale?: string | null; coach_emails?: boolean; push_week?: boolean; push_questions?: boolean; push_news?: boolean
}): Promise<AccountSettings> {
  return json<AccountSettings>(await apiFetch(`${API_URL}/me/settings`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }))
}

/** POST /me/push/devices: this phone may get the coach's notifications. */
export async function addPushDevice(token: string, platform: string, timeZone: string): Promise<void> {
  const res = await apiFetch(`${API_URL}/me/push/devices`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, platform, time_zone: timeZone }),
  })
  if (!res.ok) throw new Error(`push device ${res.status}`)
}

/** POST /me/push/devices/remove: forget this phone (signing out). */
export async function removePushDevice(token: string): Promise<void> {
  await apiFetch(`${API_URL}/me/push/devices/remove`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token }),
  })
}

/** POST /me/push/visibility: the app went off or back on screen. */
export async function setAppVisible(visible: boolean): Promise<void> {
  await apiFetch(`${API_URL}/me/push/visibility`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ visible }),
    keepalive: true,
  })
}

/** GET /progress — what was done, lift by lift: workouts per week, each lift's best set and
 *  its days, and the new records (app.coach.progress). */
export async function getProgress(): Promise<Progress> {
  return json<Progress>(await apiFetch(`${API_URL}/progress`))
}

/** POST /progress/moment — the "how far you've come" screen opened by itself: what comes next
 *  is saved in the plan (Undo: `undoChange`), and it won't open again for a month. */
export async function openMoment(): Promise<MomentResult> {
  return json<MomentResult>(await apiFetch(`${API_URL}/progress/moment`, { method: 'POST' }))
}

/** GET /activities — the workouts that came in from a watch or phone, newest first, each
 *  with the plan workout it counted as. Empty when the server is older or unreachable:
 *  they're extra information, never a reason for an error. */
export async function getActivities(q: { start?: string; end?: string; planId?: string } = {}): Promise<Activity[]> {
  const params = new URLSearchParams()
  if (q.start) params.set('start', q.start)
  if (q.end) params.set('end', q.end)
  if (q.planId) params.set('plan_id', q.planId)
  try {
    const res = await apiFetch(`${API_URL}/activities?${params}`)
    if (!res.ok) return []
    return (await json<{ activities: Activity[] }>(res)).activities ?? []
  } catch { return [] }
}

/** DELETE /activities/{id}: an imported workout deleted for good; the next sync doesn't bring
 *  it back, and a plan workout it counted as is open again. */
export async function deleteActivity(id: string): Promise<void> {
  const res = await apiFetch(`${API_URL}/activities/${encodeURIComponent(id)}`, { method: 'DELETE' })
  if (!res.ok) await json(res)
}

const swapPath = (planId: string, sessionId: string, prescriptionId: string) =>
  `${API_URL}/plans/${planId}/sessions/${sessionId}/prescriptions/${prescriptionId}/swap`

/** GET …/prescriptions/{id}/swap — what an exercise can be swapped for, best first. */
export async function swapOptions(planId: string, sessionId: string, prescriptionId: string): Promise<DoneOption[]> {
  return (await swapChoices(planId, sessionId, prescriptionId)).options
}

/** The swap list, and with none, why when something of theirs empties it (an injury,
 *  exercises they'd rather not do, their equipment). `sore`: where it hurts. */
export async function swapChoices(planId: string, sessionId: string, prescriptionId: string, sore?: string | null): Promise<{ options: DoneOption[]; none_reason?: string | null }> {
  return json<{ options: DoneOption[]; none_reason?: string | null }>(
    await apiFetch(swapPath(planId, sessionId, prescriptionId) + (sore ? `?sore=${sore}` : '')))
}

/** An exercise that can be done in a slot: how a weight on it is logged (per dumbbell or
 *  the whole load) and whether it takes one. */
export interface DoneOption { exercise_id: string; display_name: string; load_per?: 'dumbbell' | 'kettlebell' | null; one_implement?: boolean; weighted?: boolean; can_add_weight?: boolean; guess_kg?: number | null; cue?: string | null; needs_station?: boolean; equipment?: string[] }

/** GET …/prescriptions/{id}/swap?done=true — what may have been done in its place, best
 *  first; with `q`, any exercise found by name. Empty when it can't ask. */
export async function doneInsteadOptions(planId: string, sessionId: string, prescriptionId: string, q = ''): Promise<DoneOption[]> {
  const params = new URLSearchParams({ done: 'true' })
  if (q.trim()) params.set('q', q.trim())
  try {
    const res = await apiFetch(`${swapPath(planId, sessionId, prescriptionId)}?${params}`)
    if (!res.ok) return []
    return (await json<{ options: DoneOption[] }>(res)).options ?? []
  } catch { return [] }
}

/** GET …/sessions/{id}/more — exercises to add once the workout is done, each ready to
 *  do; with `q`, any exercise found by name. Empty when it can't ask. */
export async function moreAfter(planId: string, sessionId: string, q = ''): Promise<Prescription[]> {
  const params = new URLSearchParams()
  if (q.trim()) params.set('q', q.trim())
  try {
    const res = await apiFetch(`${API_URL}/plans/${planId}/sessions/${sessionId}/more?${params}`)
    if (!res.ok) return []
    return await json<Prescription[]>(res)
  } catch { return [] }
}

/** POST …/sessions/{id}/follow-done-instead — after a log with another exercise done: the
 *  second time it's the same one, the workouts ahead take it (null: nothing changed). */
export async function followDoneInstead(planId: string, sessionId: string): Promise<{ plan: Plan; note: string; undo_version: number } | null> {
  try {
    const res = await apiFetch(`${API_URL}/plans/${planId}/sessions/${sessionId}/follow-done-instead`, { method: 'POST' })
    if (!res.ok) return null
    return await json<{ plan: Plan; note: string; undo_version: number } | null>(res)
  } catch { return null }
}

/** GET /me/features — which feature switches are on for the signed-in person. */
export async function myFeatures(): Promise<Record<string, boolean>> {
  return (await json<{ features: Record<string, boolean> }>(await apiFetch(`${API_URL}/me/features`))).features
}

/** POST …/follow-taste — after a save with exercises marked as not liked: the workouts
 *  ahead swap them (with Undo). Null when nothing changes. */
export async function followTaste(planId: string, sessionId: string): Promise<{ plan: Plan; note: string; undo_version: number } | null> {
  try {
    const res = await apiFetch(`${API_URL}/plans/${planId}/sessions/${sessionId}/follow-taste`, { method: 'POST' })
    if (!res.ok) return null
    return await json<{ plan: Plan; note: string; undo_version: number } | null>(res)
  } catch { return null }
}

/** POST …/prescriptions/{id}/swap — swap it: everywhere and remembered ("not_for_me"), or
 *  for this workout only ("this_workout"). */
export async function swapExercise(
  planId: string, sessionId: string, prescriptionId: string, exerciseId: string, reason: 'not_for_me' | 'this_workout', sore?: string | null,
): Promise<{ plan: Plan; message: string }> {
  return json<{ plan: Plan; message: string }>(await apiFetch(swapPath(planId, sessionId, prescriptionId), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ exercise_id: exerciseId, reason, sore }),
  }))
}

/** A new feature feedback is about. */
export type FeedbackAbout = { id: string; title: string }

/** POST /feedback/prompt, right after a workout is saved: is now a good moment to ask how
 *  they like Alpeak, or the new feature it names? (The server keeps it rare.) Any failure
 *  is a no. */
export async function feedbackPrompt(): Promise<{ ask: boolean; feature?: FeedbackAbout | null }> {
  try {
    const res = await apiFetch(`${API_URL}/feedback/prompt`, { method: 'POST' })
    return res.ok ? await res.json() as { ask: boolean; feature?: FeedbackAbout | null } : { ask: false }
  } catch {
    return { ask: false }
  }
}

export type FeedbackWhere = 'after_workout' | 'settings'

/** POST /feedback: stars (1-5) and/or a line of text. */
export async function sendFeedback(body: { rating: number | null; text: string; where: FeedbackWhere; feature?: string }): Promise<void> {
  const res = await apiFetch(`${API_URL}/feedback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) throw new Error(t`Couldn't send that. Try again in a moment.`)
}

/** POST /feedback/dismiss: closed the ask without answering. */
export function dismissFeedback(): void {
  void apiFetch(`${API_URL}/feedback/dismiss`, { method: 'POST' }).catch(() => undefined)
}

/** Parts of the app only the app sees, counted as daily totals that say nobody's name. */
export type AppUse = 'tab_today' | 'tab_plan' | 'tab_coach' | 'tab_profile' | 'tab_settings' | 'live_workout_started' | 'feature:lock_screen_rest' | 'feature:workout_banner'

/** POST /app-use: one use, fire and forget. */
export function countUse(name: AppUse): void {
  // A server run for oneself (no sign-in) counts nothing.
  if (!signInEnabled() && !testMemberId()) return
  void apiFetch(`${API_URL}/app-use`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  }).catch(() => undefined)
}

/** A crash in the app: what broke and where, never what was on screen (crashReport.ts). */
export type AppError = { message: string; stack: string; where: string; platform: string; version: string }

/** POST /app-errors: fire and forget, so a report can never cause another. */
export function reportAppError(error: AppError): void {
  void apiFetch(`${API_URL}/app-errors`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(error),
  }).catch(() => undefined)
}

export type AdminFeedback = {
  id: string
  created_at: string
  rating: number | null
  text: string
  where: FeedbackWhere
  /** About one new feature; null: Alpeak. */
  feature: string | null
  feature_title: string | null
  locale: string | null
  email: string | null
  display_name: string | null
}

export async function getAdminFeedback(): Promise<AdminFeedback[]> {
  return json(await apiFetch(`${API_URL}/admin/feedback`))
}

export type AdminUse = {
  members: number
  joined_7d: number
  joined_30d: number
  with_plan: number
  active_7d: number
  active_30d: number
  workouts_7d: number
  workouts_30d: number
  first_week_workout: { did: number; of: number }
  training_after_4_weeks: { did: number; of: number }
  totals: { name: string; last_7_days: number; last_30_days: number }[]
  /** Who keeps training. Missing from older servers. */
  second_programme?: { did: number; of: number }
  back_after_break?: { did: number; of: number }
  /** By the week (its Monday) people joined in: how many did a workout in weeks 1, 2, 4, 8
   *  and 12 after joining (null: not over yet), and in the last 7 days. */
  by_joining_week?: { week: string; joined: number; trained: (number | null)[]; lately: number }[]
  /** Where members came from: the link code (null: none) and the app they joined in.
   *  Missing from older servers. */
  came_from?: {
    ref: string | null; platform: string; joined: number; with_plan: number; paying: number
    /** Visits before joining. Missing from older servers. */
    opened?: number; answered?: number; saw_week?: number
  }[]
}

export async function getAdminUse(): Promise<AdminUse> {
  return json(await apiFetch(`${API_URL}/admin/use`))
}

/** Admin > Versions (GET /admin/versions): what runs where. */
export type AppState = 'current' | 'updating' | 'store' | 'blocked' | 'unknown'
/** How far a version on its way got with a store. */
type StoreState = 'draft' | 'waiting' | 'review' | 'queued' | 'approved' | 'publishing' | 'rejected'

/** Where something that works since a version stands on one platform (services/api/app/features.py `where`). */
export type AdminWhere = {
  platform: 'web' | 'ios' | 'android'
  since: string | null
  build: string | null
  state: 'none' | 'next' | 'live' | 'unknown' | 'not_live' | 'unsent' | 'testing' | StoreState
  holds: boolean
}

/** Where the phone app stands in one store (services/api/app/stores.py). */
export type AdminStore = {
  live: string | null
  /** `since`: when it was sent, where the store says. */
  next: { version: string; state: StoreState; since: string | null } | null
  /** The newest build on each test track. */
  tests: { track: 'testflight' | 'internal' | 'closed' | 'open'; version: string }[]
  sees_review: boolean
}

export type AdminVersions = {
  server: string
  latest_release: string | null
  latest_release_at: string | null
  releases: { version: string; at: string; changes: string[]; where: AdminWhere[] }[]
  phone_build: string | null
  ios: AdminStore | null
  android: AdminStore | null
  unread?: { ios?: string; android?: string }
  live_update: string | null
  oldest_app: string | null
  looked_up: boolean
  apps: { platform: string; app_version: string | null; bundle_version: string; people: number; last_seen: string; state: AppState }[]
  active_days: number
}

export async function getAdminVersions(): Promise<AdminVersions> {
  return json(await apiFetch(`${API_URL}/admin/versions`))
}

/** GET /me/news: the newest announcement of a new feature they haven't seen, or null. */
export async function getNews(): Promise<NewsItem | null> {
  return (await json<{ item: NewsItem | null }>(await apiFetch(`${API_URL}/me/news`))).item
}

/** GET /me/whats-new: the new features they have, newest first. */
export async function getWhatsNew(): Promise<WhatsNewItem[]> {
  return json(await apiFetch(`${API_URL}/me/whats-new`))
}

/** GET /me/store-notes: the store's release notes for an app build, in their language, or
 *  null (none written, or the server can't read them). */
export async function getStoreNotes(platform: string, build: string): Promise<string | null> {
  return (await json<{ notes: string | null }>(await apiFetch(`${API_URL}/me/store-notes?platform=${platform}&build=${encodeURIComponent(build)}`))).notes
}

/** POST /me/news/seen: closed or tried; it never shows again. */
export async function markNewsSeen(): Promise<void> {
  await apiFetch(`${API_URL}/me/news/seen`, { method: 'POST' })
}

/** Workouts in their own calendar: the private link's secret, when they made one. */
export interface CalendarLink {
  available: boolean
  token: string | null
}

/** GET /me/calendar. Older servers have none: answers "not available". */
export async function getCalendarLink(): Promise<CalendarLink> {
  const res = await apiFetch(`${API_URL}/me/calendar`)
  if (res.status === 404) return { available: false, token: null }
  return json<CalendarLink>(res)
}

/** POST /me/calendar: a new link (the old one stops working). */
export async function newCalendarLink(): Promise<CalendarLink> {
  return json<CalendarLink>(await apiFetch(`${API_URL}/me/calendar`, { method: 'POST' }))
}

/** DELETE /me/calendar: stop sharing. */
export async function stopCalendarLink(): Promise<CalendarLink> {
  return json<CalendarLink>(await apiFetch(`${API_URL}/me/calendar`, { method: 'DELETE' }))
}

/** What the coach did with the phone's calendar (app/coach/calendar_read.py): `working`
 *  when it's rewriting the weeks around it in the background (the result comes in the
 *  chat, with a notification); otherwise one line and the Undo for the change it saved. */
export interface CalendarReacted {
  working?: boolean
  note: string
  plan_id: string | null
  undo_version: number | null
  trips: { start: string; end: string }[]
}

/** POST /me/calendar/read — what each event is, read by the coach's model from its name
 *  (not kept there); null for one it couldn't read. */
export async function readCalendarEvents(
  events: { title: string; calendar: string; all_day: boolean; minutes: number }[],
): Promise<(EventReading | null)[]> {
  return (await json<{ readings: (EventReading | null)[] }>(await apiFetch(`${API_URL}/me/calendar/read`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ events }),
  }))).readings
}

export interface Gym {
  name: string; address: string; url: string
  /** From where they stay, in a straight line; null when only the town is known. */
  metres: number | null
  /** Open for the workouts planned there; null when not known. */
  open: boolean | null
  /** The one that suits them best. */
  best: boolean
}
export interface GymsFound {
  gyms: Gym[]
  /** When their workouts there usually start, "18:30"; none when not known. */
  at: string[]
}

/** POST /me/gyms — a few gyms around where they stay on a trip, or in the town, from Google
 *  Maps (app/gyms.py). None when the server has no key, or can't say. */
export async function gymsThere(trip: { place: string; address: string; start: string; end: string | null }): Promise<GymsFound> {
  try {
    return await json<GymsFound>(await apiFetch(`${API_URL}/me/gyms`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(trip),
    }))
  } catch { return { gyms: [], at: [] } }
}

export interface PlaceIdea { name: string; detail: string; text: string }

/** POST /me/places — addresses that match what they typed so far, from Google Maps. */
export async function placesLike(text: string): Promise<PlaceIdea[]> {
  try {
    return (await json<{ places: PlaceIdea[] }>(await apiFetch(`${API_URL}/me/places`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
    }))).places
  } catch { return [] }
}

/** PUT /me/calendar/blocks — the phone's calendar as plain blocks (no titles). */
export async function sendCalendarBlocks(blocks: CalendarBlock[]): Promise<CalendarReacted> {
  return json<CalendarReacted>(await apiFetch(`${API_URL}/me/calendar/blocks`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ blocks }),
  }))
}

/** DELETE /me/calendar/blocks — calendar access was taken away: the server drops the blocks. */
export async function dropCalendarBlocks(): Promise<void> {
  const res = await apiFetch(`${API_URL}/me/calendar/blocks`, { method: 'DELETE' })
  if (!res.ok && res.status !== 404) throw new Error(`calendar: ${res.status}`)
}

/** The address a calendar app subscribes to. */
export function calendarFeedUrl(token: string): string {
  return new URL(`${API_URL}/calendar/${token}.ics`, window.location.origin).href
}

/** The daily routine. Every answer is its whole state; 404 where it's switched off
 *  or the server doesn't have it yet. */
export const getRoutine = (day: string) => request<Routine>(`/routine?day=${day}`)
const sendRoutine = (path: string, method: string, body: unknown) => request<Routine>(path, {
  method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
})
export const changeRoutine = (body: { day: string; minutes?: number; limits?: RoutineLimit[]; unhide?: boolean }) => sendRoutine('/routine', 'PUT', body)
export const sayRoutine = (body: { day: string; areas: string[] }) => sendRoutine('/routine/today', 'POST', body)
export const routineDone = (body: RoutineDone) => sendRoutine('/routine/done', 'POST', body)
