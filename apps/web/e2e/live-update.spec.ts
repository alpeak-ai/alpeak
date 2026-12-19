/** Which live update the phone app takes (src/lib/appUpdate.ts, used by src/liveUpdate.ts).
 *  Runs without the browser. */
import { expect, test } from '@playwright/test'

import { compareVersions, decide, type Manifest } from '../src/lib/appUpdate'

const latest: Manifest = {
  version: '1.71.0', zip: '1.71.0.zip', sha256: 'f'.repeat(64), shell: 'shell-a', oldestApp: null,
  stores: { android: 'https://play.example/alpeak', ios: '' },
}
const phone = { running: '1.70.0', appVersion: '1.70.0', shell: 'shell-a', platform: 'android', base: 'https://app.example.com/' }

test('versions compare part by part, as numbers', () => {
  expect(compareVersions('1.70.0', '1.9.3')).toBe(1)
  expect(compareVersions('1.9.3', '1.70.0')).toBe(-1)
  expect(compareVersions('2.0.0', '2.0.0')).toBe(0)
})

test('a newer release on the server is downloaded from the same server', () => {
  expect(decide(latest, phone)).toEqual({ kind: 'install', url: 'https://app.example.com/app-updates/1.71.0.zip' })
})

test('the release already running: nothing to do', () => {
  expect(decide(latest, { ...phone, running: '1.71.0' })).toEqual({ kind: 'none' })
})

test('after a rollback on the server, the app follows it back down', () => {
  expect(decide({ ...latest, version: '1.69.0', zip: '1.69.0.zip' }, phone).kind).toBe('install')
})

test('a bundle built for other native parts waits for the store update', () => {
  // Not installed: the store has the newer app, so the app points there.
  expect(decide({ ...latest, shell: 'shell-b' }, phone)).toEqual({ kind: 'store-newer', url: 'https://play.example/alpeak' })
  // No store page for this platform yet, or this app is already ahead (a store build
  // installed before the server's deploy): nothing to say.
  expect(decide({ ...latest, shell: 'shell-b' }, { ...phone, platform: 'ios' })).toEqual({ kind: 'none' })
  expect(decide({ ...latest, shell: 'shell-b', version: '1.69.0' }, phone)).toEqual({ kind: 'none' })
  // Not known yet (running a downloaded bundle on a phone that never recorded it): wait.
  expect(decide(latest, { ...phone, shell: null })).toEqual({ kind: 'none' })
})

test('an app older than the oldest one the server works with is sent to its store', () => {
  expect(decide({ ...latest, oldestApp: '1.71.0' }, phone)).toEqual({ kind: 'store', url: 'https://play.example/alpeak' })
  // No store page known for this platform yet: the screen shows without a button.
  expect(decide({ ...latest, oldestApp: '1.71.0' }, { ...phone, platform: 'ios' })).toEqual({ kind: 'store', url: null })
  expect(decide({ ...latest, oldestApp: '1.70.0' }, phone).kind).toBe('install')
})
