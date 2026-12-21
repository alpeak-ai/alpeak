/** What the phone app sends after reading Apple Health / Health Connect (POST
 *  /integrations/{id}/upload, services/api/app/integrations/phone_health.py). Pure functions
 *  over the plugin's shapes, so they run (and are tested) without a phone. */

/** The plugin's workout record (the fields used here). */
export interface StoreWorkout {
  workoutType: string
  startDate: string
  endDate: string
  totalEnergyBurned?: number
  sourceName?: string
  sourceId?: string
  platformId?: string
}

/** The plugin's sample record (the fields used here). */
export interface StoreSample {
  value: number
  startDate: string
  endDate: string
  sourceId?: string
  sourceName?: string
  sleepState?: string
  stages?: { startDate: string; endDate: string; stage: string; durationMinutes: number }[]
}

export interface UploadWorkout {
  id: string
  start: string
  end: string
  sport: string
  calories: number | null
  origin: string | null
}

export interface UploadDay {
  day: string
  sleep_hours?: number
  hrv_ms?: number
  resting_hr?: number
}

export interface HealthUpload {
  workouts: UploadWorkout[]
  days: UploadDay[]
}

const pad = (n: number) => String(n).padStart(2, '0')

/** An instant as the phone's local time with its offset ("2026-11-27T18:00:00+01:00"): the
 *  server keeps the wall clock, as it does for Garmin. */
export function localIso(at: string | Date): string {
  const d = typeof at === 'string' ? new Date(at) : at
  const off = -d.getTimezoneOffset()
  const sign = off >= 0 ? '+' : '-'
  const abs = Math.abs(off)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`
}

/** The phone's local calendar day of an instant ("2026-11-27"). */
export function localDay(at: string | Date): string {
  return localIso(at).slice(0, 10)
}

/** The app's own id in the phone's health store: workouts it saved there itself (switch
 *  health_save) are already logged in Alpeak, so they never come back in as new ones. */
export const OWN_APP_ID = 'ai.alpeak.app'

export function toWorkouts(workouts: StoreWorkout[]): UploadWorkout[] {
  const out: UploadWorkout[] = []
  const seen = new Set<string>()
  for (const w of workouts) {
    if (w.sourceId === OWN_APP_ID) continue
    // A record without the store's own id can't be told apart from its next upload.
    const id = w.platformId || `${w.sourceId ?? 'store'}:${w.startDate}`
    if (seen.has(id) || !w.startDate) continue
    seen.add(id)
    out.push({
      id,
      start: localIso(w.startDate),
      end: localIso(w.endDate || w.startDate),
      sport: w.workoutType || 'other',
      calories: w.totalEnergyBurned != null ? Math.round(w.totalEnergyBurned) : null,
      origin: w.sourceName || w.sourceId || null,
    })
  }
  return out
}

const ASLEEP = new Set(['asleep', 'rem', 'deep', 'light'])
const minutesBetween = (a: string, b: string) => Math.max(0, (new Date(b).getTime() - new Date(a).getTime()) / 60000)

/** Hours asleep per night, on the day the night ended (the morning you wake up). Several
 *  apps may record the same night (the watch and the phone): each app's total is computed
 *  on its own and the night is the largest of them, never their sum. */
export function sleepByDay(samples: StoreSample[]): Map<string, number> {
  const perSource = new Map<string, Map<string, number>>() // day -> source -> minutes
  const add = (day: string, source: string, minutes: number) => {
    const bySource = perSource.get(day) ?? new Map<string, number>()
    bySource.set(source, (bySource.get(source) ?? 0) + minutes)
    perSource.set(day, bySource)
  }
  for (const s of samples) {
    const source = s.sourceId || s.sourceName || 'store'
    if (s.stages && s.stages.length) {
      // Health Connect: one session with its stages; count the asleep ones.
      for (const st of s.stages) if (ASLEEP.has(st.stage)) add(localDay(s.endDate), source, minutesBetween(st.startDate, st.endDate))
    } else if (s.sleepState) {
      // Apple Health: one sample per stage segment; "inBed" and "awake" aren't sleep.
      if (ASLEEP.has(s.sleepState)) add(localDay(s.endDate), source, minutesBetween(s.startDate, s.endDate))
    } else {
      // A session without stages: its whole length.
      add(localDay(s.endDate), source, minutesBetween(s.startDate, s.endDate))
    }
  }
  const out = new Map<string, number>()
  for (const [day, bySource] of perSource) {
    const minutes = Math.max(...bySource.values())
    if (minutes >= 60) out.set(day, Math.round((minutes / 60) * 100) / 100)
  }
  return out
}

/** The day's mean of a reading (HRV, resting heart rate), on the local day it was taken. */
export function meanByDay(samples: StoreSample[]): Map<string, number> {
  const sums = new Map<string, [number, number]>()
  for (const s of samples) {
    if (!(s.value > 0)) continue
    const day = localDay(s.startDate)
    const [sum, n] = sums.get(day) ?? [0, 0]
    sums.set(day, [sum + s.value, n + 1])
  }
  return new Map([...sums].map(([day, [sum, n]]) => [day, sum / n]))
}

export function buildUpload(
  workouts: StoreWorkout[], sleep: StoreSample[], hrv: StoreSample[], restingHr: StoreSample[],
): HealthUpload {
  const nights = sleepByDay(sleep)
  const hrvDays = meanByDay(hrv)
  const rhrDays = meanByDay(restingHr)
  const days = [...new Set([...nights.keys(), ...hrvDays.keys(), ...rhrDays.keys()])].sort()
  return {
    workouts: toWorkouts(workouts),
    days: days.map((day) => ({
      day,
      ...(nights.has(day) ? { sleep_hours: nights.get(day) } : {}),
      ...(hrvDays.has(day) ? { hrv_ms: Math.round(hrvDays.get(day)! * 10) / 10 } : {}),
      ...(rhrDays.has(day) ? { resting_hr: Math.round(rhrDays.get(day)!) } : {}),
    })),
  }
}
