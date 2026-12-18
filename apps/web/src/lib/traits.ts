import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { i18n } from '../i18n'
import type { ProfileTrait } from '../types'

const LABELS: Record<string, MessageDescriptor> = {
  goal: msg`Goal`,
  goals: msg`Goals`,
  age: msg`Age`,
  sex: msg`Sex`,
  experience_level: msg`Experience`,
  injuries: msg`Injuries`,
  safety_constraints: msg`Safety constraints`,
  days_per_week: msg`Days per week`,
  session_minutes: msg`Workout length`,
  running_sessions_per_week: msg`Runs per week`,
  weekly_running_minutes: msg`Weekly running`,
  longest_recent_run_minutes: msg`Longest recent run`,
  equipment_access: msg`Equipment`,
  preferred_exercises: msg`Usual exercises`,
  lifetime_history: msg`Training background`,
  activity_mix: msg`Activity mix`,
  race_history: msg`Races`,
  avoided_exercises: msg`Avoided exercises`,
  training_days: msg`Training days`,
  dislikes: msg`Dislikes`,
  hrv_baseline_ms: msg`HRV baseline`,
  hrv_readiness: msg`HRV readiness`,
  rhr_baseline_bpm: msg`Resting HR`,
  sleep_baseline_hours: msg`Sleep`,
  acwr: msg`Acute:chronic load`,
  adherence: msg`Adherence`,
  avg_sessions_per_week: msg`Workouts per week`,
  avg_sets_per_session: msg`Sets per workout`,
  days_since_training: msg`Days since training`,
  detraining_flag: msg`Detraining`,
  monotony: msg`Monotony`,
  strain: msg`Strain`,
  primary_training_days: msg`Training days`,
  training_consistency: msg`Consistency`,
  weekly_sets_by_pattern: msg`Weekly sets by movement`,
  undertrained_patterns: msg`Barely trained`,
  volume_tolerance: msg`How much training suits you`,
  stress_level: msg`Stress`,
  motivation: msg`Motivation`,
}

const UNITS: Record<string, MessageDescriptor> = {
  hrv_baseline_ms: msg`ms`,
  rhr_baseline_bpm: msg`bpm`,
  sleep_baseline_hours: msg`h`,
  session_minutes: msg`min`,
  weekly_running_minutes: msg`min`,
  longest_recent_run_minutes: msg`min`,
  age: msg`yrs`,
}

export type TraitGroup = 'About you' | 'Preferences' | 'What you do' | 'Strength' | 'Training' | 'Recovery' | 'Other'
export const GROUP_ORDER: TraitGroup[] = ['About you', 'Preferences', 'What you do', 'Strength', 'Training', 'Recovery', 'Other']

const GROUP_LABEL: Record<TraitGroup, MessageDescriptor> = {
  'About you': msg`About you`,
  Preferences: msg`Preferences`,
  'What you do': msg`What you do`,
  Strength: msg`Strength`,
  Training: msg`Training`,
  Recovery: msg`Recovery`,
  Other: msg`Other`,
}

/** A group's heading, in the app's language. */
export function groupLabel(g: TraitGroup): string {
  return i18n._(GROUP_LABEL[g])
}

/** Backend trait categories (GET /profile `categories`, app.models.trait_category). */
const CATEGORY_GROUP: Record<string, TraitGroup> = {
  about: 'About you',
  preferences: 'Preferences',
  history: 'What you do',
  strength: 'Strength',
  training: 'Training',
  recovery: 'Recovery',
  other: 'Other',
}

/** Group for a trait: the backend's category when the API sent one, else a local guess. */
export function traitGroup(key: string, category?: string): TraitGroup {
  if (category && CATEGORY_GROUP[category]) return CATEGORY_GROUP[category]
  if (key.startsWith('e1rm:') || key.startsWith('known_weight:')) return 'Strength'
  if (/^(goal|goals|age|sex|experience_level|injuries|safety_constraints)$/.test(key)) return 'About you'
  if (/preferred_exercises|activit|race/.test(key)) return 'What you do'
  if (/hrv|rhr|sleep|readiness|stress|motivation|strain/.test(key)) return 'Recovery'
  if (/dislike|avoid|equipment|primary_training_days|session_minutes/.test(key)) return 'Preferences'
  if (/adherence|sessions|sets|volume|acwr|consistency|monotony|days|detraining|pattern/.test(key)) return 'Training'
  return 'Other'
}

function titleCase(s: string): string {
  const w = s.replace(/[_:]/g, ' ').trim()
  return w.charAt(0).toUpperCase() + w.slice(1)
}

export function traitLabel(key: string): string {
  if (key.startsWith('e1rm:')) {
    const lift = titleCase(key.slice(5))
    return t`${lift}: heaviest single rep (estimate)`
  }
  if (key.startsWith('known_weight:')) {
    const lift = titleCase(key.slice(13))
    return t`${lift}: your usual weight`
  }
  return LABELS[key] ? i18n._(LABELS[key]) : titleCase(key)
}

function num(n: number): string {
  return Number.isInteger(n) ? String(n) : n.toFixed(Math.abs(n) < 10 ? 2 : 1).replace(/\.?0+$/, '')
}

export function traitValue(tr: Pick<ProfileTrait, 'key' | 'value'>): string {
  const v = tr.value
  if (tr.key.startsWith('e1rm:') && typeof v === 'number') return `${num(v)} kg`
  if (tr.key.startsWith('known_weight:') && v && typeof v === 'object') {
    const w = v as { weight_kg?: number; reps?: number }
    if (w.weight_kg != null && w.reps != null) return `${num(w.weight_kg)} kg × ${w.reps}`
  }
  if (typeof v === 'number') {
    if (tr.key === 'adherence' || tr.key === 'training_consistency') return v <= 1 ? `${Math.round(v * 100)}%` : num(v)
    return UNITS[tr.key] ? `${num(v)} ${i18n._(UNITS[tr.key])}` : num(v)
  }
  if (typeof v === 'boolean') return v ? t`Yes` : t`No`
  if (Array.isArray(v)) return v.length ? v.map((x) => (typeof x === 'object' ? JSON.stringify(x) : String(x))).join(', ') : t`None`
  if (v && typeof v === 'object') {
    return Object.entries(v as Record<string, unknown>)
      .map(([k, x]) => `${titleCase(k)} ${typeof x === 'number' ? num(x) : String(x)}`)
      .join(' · ')
  }
  const s = String(v ?? '')
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : '—'
}

export const SOURCE_TAG: Record<string, MessageDescriptor> = {
  declared: msg`You`,
  inferred_activity: msg`Activity`,
  inferred_health: msg`Health`,
  inferred_chat: msg`Chat`,
  inferred_llm: msg`Coach`,
  derived: msg`Derived`,
}

const SOURCE_TEXT: Record<string, MessageDescriptor> = {
  declared: msg`You told the coach this.`,
  inferred_activity: msg`From your logged workouts and activities.`,
  inferred_health: msg`From your health data.`,
  inferred_chat: msg`From what you told the coach.`,
  inferred_llm: msg`From your synced workouts and health data.`,
  derived: msg`Worked out from the rest of your profile.`,
}

/** One plain sentence on where a fact comes from. No confidence scores, counts or
 *  dates: the athlete cares about their training, not how the app keeps its notes. */
export function provenance(tr: ProfileTrait): string {
  const parts = [SOURCE_TEXT[tr.source] ? i18n._(SOURCE_TEXT[tr.source]) : '']
  const rationale = typeof tr.metadata?.rationale === 'string' ? tr.metadata.rationale : ''
  if (rationale) parts.push(rationale)
  return parts.filter(Boolean).join(' ')
}

/** The Yes/No question for a fact the coach picked up ("Would you rather train with
 *  dumbbells?"); the API words it. Falls back to the fact itself. */
export function confirmQuestion(tr: ProfileTrait, questions?: Record<string, string>): string {
  return questions?.[tr.key] ?? `${traitLabel(tr.key)}: ${traitValue(tr)}?`
}

export function numericValue(tr: ProfileTrait | undefined): number | null {
  return tr && typeof tr.value === 'number' ? tr.value : null
}
