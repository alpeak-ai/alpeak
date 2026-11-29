import type { ProfileTrait } from '../types'

const LABELS: Record<string, string> = {
  goal: 'Goal',
  goals: 'Goals',
  age: 'Age',
  sex: 'Sex',
  experience_level: 'Experience',
  injuries: 'Injuries',
  safety_constraints: 'Safety constraints',
  days_per_week: 'Days per week',
  session_minutes: 'Workout length',
  running_sessions_per_week: 'Runs per week',
  weekly_running_minutes: 'Weekly running',
  longest_recent_run_minutes: 'Longest recent run',
  equipment_access: 'Equipment',
  preferred_exercises: 'Usual lifts',
  lifetime_history: 'Training background',
  activity_mix: 'Activity mix',
  race_history: 'Races',
  avoided_exercises: 'Avoided exercises',
  training_days: 'Training days',
  dislikes: 'Dislikes',
  hrv_baseline_ms: 'HRV baseline',
  hrv_readiness: 'HRV readiness',
  rhr_baseline_bpm: 'Resting HR',
  sleep_baseline_hours: 'Sleep',
  acwr: 'Acute:chronic load',
  adherence: 'Adherence',
  avg_sessions_per_week: 'Sessions per week',
  avg_sets_per_session: 'Sets per session',
  days_since_training: 'Days since training',
  detraining_flag: 'Detraining',
  monotony: 'Monotony',
  strain: 'Strain',
  primary_training_days: 'Training days',
  training_consistency: 'Consistency',
  weekly_sets_by_pattern: 'Weekly sets by movement',
  undertrained_patterns: 'Barely trained',
  volume_tolerance: 'How much training suits you',
  stress_level: 'Stress',
  motivation: 'Motivation',
}

const UNITS: Record<string, string> = {
  hrv_baseline_ms: 'ms',
  rhr_baseline_bpm: 'bpm',
  sleep_baseline_hours: 'h',
  session_minutes: 'min',
  weekly_running_minutes: 'min',
  longest_recent_run_minutes: 'min',
  age: 'yrs',
}

export type TraitGroup = 'About you' | 'Preferences' | 'What you do' | 'Strength' | 'Training' | 'Recovery' | 'Other'
export const GROUP_ORDER: TraitGroup[] = ['About you', 'Preferences', 'What you do', 'Strength', 'Training', 'Recovery', 'Other']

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
  const t = s.replace(/[_:]/g, ' ').trim()
  return t.charAt(0).toUpperCase() + t.slice(1)
}

export function traitLabel(key: string): string {
  if (key.startsWith('e1rm:')) return `${titleCase(key.slice(5))}: heaviest single rep (estimate)`
  if (key.startsWith('known_weight:')) return `${titleCase(key.slice(13))}: your usual weight`
  return LABELS[key] ?? titleCase(key)
}

function num(n: number): string {
  return Number.isInteger(n) ? String(n) : n.toFixed(Math.abs(n) < 10 ? 2 : 1).replace(/\.?0+$/, '')
}

export function traitValue(t: Pick<ProfileTrait, 'key' | 'value'>): string {
  const v = t.value
  if (t.key.startsWith('e1rm:') && typeof v === 'number') return `${num(v)} kg`
  if (t.key.startsWith('known_weight:') && v && typeof v === 'object') {
    const w = v as { weight_kg?: number; reps?: number }
    if (w.weight_kg != null && w.reps != null) return `${num(w.weight_kg)} kg × ${w.reps}`
  }
  if (typeof v === 'number') {
    if (t.key === 'adherence' || t.key === 'training_consistency') return v <= 1 ? `${Math.round(v * 100)}%` : num(v)
    return UNITS[t.key] ? `${num(v)} ${UNITS[t.key]}` : num(v)
  }
  if (typeof v === 'boolean') return v ? 'Yes' : 'No'
  if (Array.isArray(v)) return v.length ? v.map((x) => (typeof x === 'object' ? JSON.stringify(x) : String(x))).join(', ') : 'None'
  if (v && typeof v === 'object') {
    return Object.entries(v as Record<string, unknown>)
      .map(([k, x]) => `${titleCase(k)} ${typeof x === 'number' ? num(x) : String(x)}`)
      .join(' · ')
  }
  const s = String(v ?? '')
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : '—'
}

export const SOURCE_TAG: Record<string, string> = {
  declared: 'You',
  inferred_activity: 'Activity',
  inferred_health: 'Health',
  inferred_chat: 'Chat',
  inferred_llm: 'Coach',
  derived: 'Derived',
}

const SOURCE_TEXT: Record<string, string> = {
  declared: 'You told the coach this.',
  inferred_activity: 'From your logged workouts and activities.',
  inferred_health: 'From your health data.',
  inferred_chat: 'From what you told the coach.',
  inferred_llm: 'From your synced workouts and health data.',
  derived: 'Worked out from the rest of your profile.',
}

/** One plain sentence on where a fact comes from. No confidence scores, counts or
 *  dates: the athlete cares about their training, not how the app keeps its notes. */
export function provenance(t: ProfileTrait): string {
  const parts = [SOURCE_TEXT[t.source] ?? '']
  const rationale = typeof t.metadata?.rationale === 'string' ? t.metadata.rationale : ''
  if (rationale) parts.push(rationale)
  return parts.filter(Boolean).join(' ')
}

/** The Yes/No question for a fact the coach picked up ("Would you rather train with
 *  dumbbells?"); the API words it. Falls back to the fact itself. */
export function confirmQuestion(t: ProfileTrait, questions?: Record<string, string>): string {
  return questions?.[t.key] ?? `${traitLabel(t.key)}: ${traitValue(t)}?`
}

export function numericValue(t: ProfileTrait | undefined): number | null {
  return t && typeof t.value === 'number' ? t.value : null
}
