/** Apple Health / Health Connect: what the app uploads from the plugin's records
 *  (src/lib/healthUpload.ts), and which providers each device shows. Pure functions, run
 *  in the test process: the phone's own reading needs a phone. */
import { expect, test } from '@playwright/test'
import { OWN_APP_ID, buildUpload, localIso, sleepByDay } from '../src/lib/healthUpload'
import { forThisDevice } from '../src/lib/devices'
import type { Integration, Integrations } from '../src/types'

// The phone's time zone decides the athlete's day: run these in Paris (UTC+1 in winter).
let savedTz: string | undefined
test.beforeEach(() => { savedTz = process.env.TZ; process.env.TZ = 'Europe/Paris' })
test.afterEach(() => { if (savedTz === undefined) delete process.env.TZ; else process.env.TZ = savedTz })

test('a workout keeps the phone\'s local time and its store id', () => {
  const up = buildUpload([{
    workoutType: 'strengthTraining', startDate: '2026-11-26T17:00:00Z', endDate: '2026-11-26T17:50:00Z',
    totalEnergyBurned: 301.6, sourceId: 'com.garmin.android.apps.connectmobile', platformId: 'hc-1',
  }], [], [], [])
  expect(localIso('2026-11-26T17:00:00Z')).toBe('2026-11-26T18:00:00+01:00')
  expect(up.workouts).toEqual([{
    id: 'hc-1', start: '2026-11-26T18:00:00+01:00', end: '2026-11-26T18:50:00+01:00',
    sport: 'strengthTraining', calories: 302, origin: 'com.garmin.android.apps.connectmobile',
  }])
})

test('a workout Alpeak saved to the store itself never comes back as a new one', () => {
  const at = { workoutType: 'traditionalStrengthTraining', startDate: '2026-11-26T17:00:00Z', endDate: '2026-11-26T17:45:00Z' }
  const up = buildUpload([{ ...at, sourceId: OWN_APP_ID, platformId: 'hk-own' }, { ...at, sourceId: 'com.apple.health', platformId: 'hk-watch' }], [], [], [])
  expect(up.workouts.map((w) => w.id)).toEqual(['hk-watch'])
})

test('a night counts its sleep stages on the morning it ends, once per night', () => {
  // Health Connect: one session from the watch with stages, plus the same night from the
  // phone without stages (in bed 23:00 to 07:00 local). The longer of the two is the night.
  const watch = {
    value: 480, startDate: '2026-11-25T22:00:00Z', endDate: '2026-11-26T06:00:00Z', sourceId: 'watch',
    stages: [
      { startDate: '2026-11-25T22:00:00Z', endDate: '2026-11-25T22:30:00Z', stage: 'awake', durationMinutes: 30 },
      { startDate: '2026-11-25T22:30:00Z', endDate: '2026-11-26T05:30:00Z', stage: 'light', durationMinutes: 420 },
      { startDate: '2026-11-26T05:30:00Z', endDate: '2026-11-26T06:00:00Z', stage: 'awake', durationMinutes: 30 },
    ],
  }
  const phone = { value: 360, startDate: '2026-11-26T00:00:00Z', endDate: '2026-11-26T06:00:00Z', sourceId: 'phone' }
  expect([...sleepByDay([watch, phone])]).toEqual([['2026-11-26', 7]])

  // Apple Health: one sample per stage; time in bed isn't sleep.
  const apple = [
    { value: 1, startDate: '2026-11-25T22:00:00Z', endDate: '2026-11-26T06:00:00Z', sleepState: 'inBed', sourceId: 'w' },
    { value: 1, startDate: '2026-11-25T22:15:00Z', endDate: '2026-11-26T02:00:00Z', sleepState: 'deep', sourceId: 'w' },
    { value: 1, startDate: '2026-11-26T02:00:00Z', endDate: '2026-11-26T02:15:00Z', sleepState: 'awake', sourceId: 'w' },
    { value: 1, startDate: '2026-11-26T02:15:00Z', endDate: '2026-11-26T05:45:00Z', sleepState: 'rem', sourceId: 'w' },
  ]
  expect(sleepByDay(apple).get('2026-11-26')).toBe(7.25)
})

test('readings are one value per day', () => {
  const up = buildUpload([], [], [
    { value: 40, startDate: '2026-11-26T03:00:00Z', endDate: '2026-11-26T03:00:00Z' },
    { value: 50, startDate: '2026-11-26T04:00:00Z', endDate: '2026-11-26T04:00:00Z' },
  ], [
    { value: 51.4, startDate: '2026-11-26T08:00:00Z', endDate: '2026-11-26T08:00:00Z' },
  ])
  expect(up.days).toEqual([{ day: '2026-11-26', hrv_ms: 45, resting_hr: 51 }])
})

test('a phone health store shows only in the app on its own phone', () => {
  const p = (id: string, connect_method: string, platform: string | null = null): Integration => ({
    id, name: id, capabilities: ['workouts'], state: 'not_connected', connect_method, summary: '',
    last_sync_at: null, last_sync_ok: null, last_sync_detail: '', can_disconnect: false,
    can_send_workouts: false, platform,
  })
  const all: Integrations = {
    providers: [p('garmin', 'garmin_consent'), p('apple_health', 'phone_app', 'ios'), p('health_connect', 'phone_app', 'android')],
    workout_target: null, any_connected: false,
  }
  const ids = (platform: string | null) => forThisDevice(all, platform).providers.map((x) => x.id)
  expect(ids(null)).toEqual(['garmin'])
  expect(ids('android')).toEqual(['garmin', 'health_connect'])
  expect(ids('ios')).toEqual(['garmin', 'apple_health'])
})
