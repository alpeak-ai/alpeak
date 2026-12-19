/** Apple Health (iPhone) and Health Connect (Android), read by the phone app (DESIGN.md
 *). The website can't reach either: everything here is native-only. The app
 *  reads the recent workouts and nights and uploads them; the server matches them into
 *  the plan and reads each workout once even when Garmin sent it too. */
import { Capacitor } from '@capacitor/core'
import { Health, type HealthDataType, type Workout } from '@capgo/capacitor-health'
import { uploadPhoneStore } from './api'
import { holdSwitch } from './liveUpdate'
import { buildUpload, type StoreSample } from './lib/healthUpload'
import type { Integrations } from './types'

export type PhoneStoreId = 'apple_health' | 'health_connect'

/** The health store on this phone, or null on the website. */
export function phoneStore(): PhoneStoreId | null {
  if (!Capacitor.isNativePlatform()) return null
  const platform = Capacitor.getPlatform()
  return platform === 'ios' ? 'apple_health' : platform === 'android' ? 'health_connect' : null
}

const READ: HealthDataType[] = ['workouts', 'sleep', 'restingHeartRate', 'heartRateVariability']

/** Can this phone's store be read at all ("Health Connect isn't installed")? */
export async function storeAvailable(): Promise<boolean> {
  try {
    return (await Health.isAvailable()).available
  } catch {
    return false
  }
}

/** The system's permission sheet. True when the athlete allowed at least the workouts or
 *  the sleep (iOS never says whether reading was refused: it then just reads nothing). */
export async function askToRead(): Promise<boolean> {
  // Health Connect's screen is another app: no update may reload this page meanwhile.
  const release = await holdSwitch()
  let status
  try {
    status = await Health.requestAuthorization({ read: READ, requestHistoryAccess: true })
  } finally {
    release()
  }
  if (Capacitor.getPlatform() === 'ios') return true
  return status.readAuthorized.some((t) => t === 'workouts' || t === 'sleep')
}

/** Android: the Health Connect screen where the athlete changes what the app may read. */
export async function openStoreSettings(): Promise<void> {
  await Health.openHealthConnectSettings()
}

async function workoutsSince(start: Date, end: Date): Promise<Workout[]> {
  const out: Workout[] = []
  let anchor: string | undefined
  for (let page = 0; page < 20; page++) {
    const r = await Health.queryWorkouts({
      startDate: start.toISOString(), endDate: end.toISOString(), limit: 200, ascending: true, anchor,
    })
    out.push(...r.workouts)
    if (!r.anchor || !r.workouts.length) break
    anchor = r.anchor
  }
  return out
}

async function samples(dataType: HealthDataType, start: Date, end: Date): Promise<StoreSample[]> {
  try {
    const r = await Health.readSamples({
      dataType, startDate: start.toISOString(), endDate: end.toISOString(), limit: 10000, ascending: true,
    })
    return r.samples
  } catch {
    return [] // not allowed, or this phone doesn't record it: the rest still syncs
  }
}

/** First sync: the last 90 days (Health Connect may cap it at 30 without history access);
 *  later ones: the last two weeks (re-sending is harmless, late writes are caught). */
export const FIRST_SYNC_DAYS = 90
export const LATER_SYNC_DAYS = 14

/** Read the recent workouts and nights and send them. Returns the server's listing. */
export async function readAndUpload(id: PhoneStoreId, days: number): Promise<Integrations> {
  const end = new Date()
  const start = new Date(end.getTime() - days * 86400000)
  let workouts: Workout[] = []
  try {
    workouts = await workoutsSince(start, end)
  } catch {
    workouts = []
  }
  // A night that ended this morning started yesterday evening.
  const sleepStart = new Date(start.getTime() - 86400000)
  const [sleep, hrv, rhr] = await Promise.all([
    samples('sleep', sleepStart, end), samples('heartRateVariability', start, end), samples('restingHeartRate', start, end),
  ])
  return (await uploadPhoneStore(id, buildUpload(workouts, sleep, hrv, rhr))).integrations
}
