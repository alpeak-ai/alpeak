/** Workouts done live in Alpeak, saved to Apple Health / Health Connect on the phone so they
 *  show up and count there too (switch health_save, part of a membership). Turned on by the
 *  athlete on the connected store's sheet, per phone; the app's own native plugin writes
 *  them (ios/App/App/CapacitorView.swift, android/.../HealthSavePlugin.kt), since the health
 *  plugin only reads workouts. */
import { registerPlugin } from '@capacitor/core'
import { Health } from '@capgo/capacitor-health'
import { workoutRecord } from './api'
import { phoneStore } from './health'
import { OWN_APP_ID, localIso } from './lib/healthUpload'

interface HealthSavePlugin {
  askToSave(): Promise<{ allowed: boolean }>
  saveWorkout(o: { start: string; end: string; kcal?: number }): Promise<{ saved: boolean }>
}
const HealthSave = registerPlugin<HealthSavePlugin>('HealthSave')

const KEY = 'alpeak.healthSave'

/** Saving is on for this phone. */
export function savingOn(): boolean {
  try { return localStorage.getItem(KEY) === 'on' } catch { return false }
}

/** Turn saving on (the system asks first) or off. True when it is on afterwards. */
export async function setSaving(on: boolean): Promise<boolean> {
  const allowed = on ? (await HealthSave.askToSave()).allowed : false
  try {
    if (allowed) localStorage.setItem(KEY, 'on')
    else localStorage.removeItem(KEY)
  } catch { /* storage blocked: stays off */ }
  return allowed
}

/** Another app already recorded a workout over this time (a watch): no second copy, which
 *  would count the same effort twice. */
async function recordedElsewhere(start: Date, end: Date): Promise<boolean> {
  try {
    const r = await Health.queryWorkouts({ startDate: start.toISOString(), endDate: end.toISOString(), limit: 20 })
    return r.workouts.some((w) => w.sourceId !== OWN_APP_ID
      && new Date(w.startDate) < end && new Date(w.endDate || w.startDate) > start)
  } catch {
    return false
  }
}

/** Save a live workout that just ended, when saving is on. True when it was saved; never
 *  throws (the workout is logged in Alpeak either way). */
export async function saveLiveWorkout(startedAt: number, endedAt: number): Promise<boolean> {
  const id = phoneStore()
  if (!id || !savingOn() || endedAt - startedAt < 60_000) return false
  const start = new Date(startedAt)
  const end = new Date(endedAt)
  try {
    if (await recordedElsewhere(start, end)) return false
    const rec = await workoutRecord(id, localIso(start), localIso(end))
    return (await HealthSave.saveWorkout({ start: localIso(start), end: localIso(end), ...(rec.kcal ? { kcal: rec.kcal } : {}) })).saved
  } catch {
    return false
  }
}
