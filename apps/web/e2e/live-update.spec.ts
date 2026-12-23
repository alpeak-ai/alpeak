/** Which live update the phone app takes (src/lib/appUpdate.ts, used by src/liveUpdate.ts).
 *  Runs without the browser. */
import { expect, test } from '@playwright/test'

import { generateKeyPairSync } from 'node:crypto'
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { packUpdate } from '../scripts/app-update.mjs'
import { compareVersions, decide, onPhone, readManifest, type Manifest } from '../src/lib/appUpdate'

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
  const whatsNew = { en: 'A rest timer on the lock screen.' }
  expect(decide({ ...latest, shell: 'shell-b', whatsNew }, phone)).toEqual({ kind: 'store-newer', url: 'https://play.example/alpeak', whatsNew })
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

test('a release already downloaded is switched to on reopening, one that failed is not retried', () => {
  // Downloaded but not run yet ('pending'): reopening switches to it, no second download.
  expect(onPhone([{ id: 'a', version: '1.71.0', status: 'pending' }], '1.71.0')).toEqual({ id: 'a' })
  expect(onPhone([{ id: 'a', version: '1.71.0', status: 'success' }], '1.71.0')).toEqual({ id: 'a' })
  // It didn't start and the app went back: not offered again as ready.
  expect(onPhone([{ id: 'a', version: '1.71.0', status: 'error' }], '1.71.0')).toBe('failed')
  expect(onPhone([{ id: 'a', version: '1.70.0', status: 'pending' }, { id: 'b', version: '1.71.0', status: 'downloading' }], '1.71.0')).toBeNull()
})

test('with a key, only an update signed with its private key is read', async () => {
  const pair = () => generateKeyPairSync('rsa', {
    modulusLength: 4096,
    publicKeyEncoding: { type: 'spki', format: 'pem' },
    privateKeyEncoding: { type: 'pkcs8', format: 'pem' },
  })
  const { publicKey: key, privateKey } = pair()
  const dist = mkdtempSync(join(tmpdir(), 'dist-'))
  writeFileSync(join(dist, 'index.html'), '<meta http-equiv="Content-Security-Policy" content="default-src \'self\'">')
  const pack = (opts: { key?: string; privateKey?: string }) => {
    const out = mkdtempSync(join(tmpdir(), 'out-'))
    packUpdate({ dist, out, version: '1.71.0', shell: 'shell-a', stores: {}, ...opts })
    return JSON.parse(readFileSync(join(out, 'app-updates/latest.json'), 'utf8'))
  }
  const served = pack({ key, privateKey })
  expect(await readManifest(served, key)).toMatchObject({ version: '1.71.0', zip: '1.71.0.zip', shell: 'shell-a' })
  // What the server could try: no signature, another key's, a changed manifest, changed
  // fields beside an honest signature (those are never read).
  expect(await readManifest(pack({}), key)).toBeNull()
  const other = pair()
  expect(await readManifest(pack({ key: other.publicKey, privateKey: other.privateKey }), key)).toBeNull()
  expect(await readManifest({ ...served, signed: served.signed.replace('1.71.0', '1.71.1') }, key)).toBeNull()
  expect((await readManifest({ ...served, sha256: 'e'.repeat(64) }, key))?.sha256).toBe(JSON.parse(served.signed).sha256)
  // An app built without a key reads the manifest as it comes; an app from before signing
  // still finds the plain fields in a signed one.
  expect(await readManifest(pack({}), '')).toMatchObject({ version: '1.71.0' })
  expect(served.version).toBe('1.71.0')
  // The key and its private half must be a pair, and a key always needs it.
  expect(() => pack({ key, privateKey: other.privateKey })).toThrow(/not the private key/)
  expect(() => pack({ key })).toThrow(/APP_UPDATE_KEY/)
})
