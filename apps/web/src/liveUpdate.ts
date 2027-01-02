/** Live updates for the store app: new releases reach the phone apps without a store
 *  review.
 *
 *  The app runs the web bundle it shipped with (the "built-in" one) until the server has
 *  another: then it downloads that bundle in the background (from the same server as the
 *  API, /app-updates/, scripts/app-update.mjs) and switches to it without anyone having to
 *  force-close the app: at once when the app opens and the bundle is already on the phone,
 *  on coming back after a while away, or else the next time the app goes to the
 *  background. Meanwhile Today and Settings offer to restart on it (UpdateReady). Never in the middle of a workout, or while the app waits for the sign-in
 *  sheet or a permission screen to send it back (holdSwitch). A bundle that doesn't start
 *  (no `notifyAppReady` within 10 s) is dropped and the previous one comes back by itself
 *  (@capgo/capacitor-updater, capacitor.config.ts). Offline, nothing changes: the bundle in
 *  use stays on the phone. When the app is built with the updates' public key
 *  (app-updates.json), it takes only an update signed with its private key, whoever
 *  serves it (lib/appUpdate.ts readManifest).
 *
 *  Only native parts (Capacitor, a plugin, the Android/iOS projects) still need a store
 *  release: a bundle built for another native shell (scripts/native-inputs.mjs) is not
 *  installed, the app keeps its own until the store update brings the new shell; once the
 *  store says it has it, Today says a new version is ready (onStoreUpdate). When a
 *  release can't keep older store apps working, latest.json names the oldest one that still
 *  works (`oldestApp`) and older apps ask to be updated from the store (UpdateRequired).
 *
 *  On the website the same card comes up once the server has a newer web app than the page
 *  that is open (/version.json). */
import { AppUpdate, AppUpdateAvailability } from '@capawesome/capacitor-app-update'
import { App } from '@capacitor/app'
import { Browser } from '@capacitor/browser'
import { CapacitorUpdater } from '@capgo/capacitor-updater'
import { compareVersions, decide, onPhone, readManifest } from './lib/appUpdate'
import { isNative, nativePlatform } from './native'

/** The shell the built-in bundle was built with, kept when it runs: a downloaded bundle
 *  carries its own build's value in __NATIVE_SHELL__, not the installed app's. */
const SHELL_KEY = 'alpeak.nativeShell'
/** The workout in progress on this device (components/LiveWorkout.tsx): never switch then,
 *  nor while a routine is on screen. */
const LIVE_WORKOUT_KEY = 'alpeak.liveWorkout'
/** Checks on coming back to the app at most this often (a small file, so a release
 *  reaches someone who reopens the app soon after it). */
const CHECK_EVERY_MS = 2 * 60 * 1000
/** A bundle already on the phone when the app opens is switched to at once if found this
 *  soon after opening: nobody has started anything yet. */
const AT_OPEN_MS = 15 * 1000
/** Back after at least this long away: switched to at once, like a fresh start. */
const AWAY_MS = 5 * 60 * 1000
/** Where the server keeps its bundles: next to the API (/api -> /app-updates/). */
function updatesBase(): string | null {
  const api = import.meta.env.VITE_API_URL as string | undefined
  if (!api || !/^https?:\/\//.test(api)) return null
  return new URL('/', api).href
}

type Listener = (storeUrl: string | null) => void
let updateRequired: { url: string | null } | null = null
const listeners = new Set<Listener>()

/** This store app is too old for the server (UpdateRequired shows the store link). */
export function onUpdateRequired(listener: Listener): () => void {
  listeners.add(listener)
  if (updateRequired) listener(updateRequired.url)
  return () => listeners.delete(listener)
}

/** A newer release is a restart away: already on this phone, or live on the website. */
let ready = false
const readyListeners = new Set<(ready: boolean) => void>()

export function onUpdateReady(listener: (ready: boolean) => void): () => void {
  readyListeners.add(listener)
  listener(ready)
  return () => { readyListeners.delete(listener) }
}

/** `version` can be restarted on. A rollback to an older one is nothing to announce. */
function setReady(version: string): void {
  ready = compareVersions(version, __APP_VERSION__) > 0
  readyListeners.forEach((l) => l(ready))
}

/** The store page with a newer app (store-newer), once the store has it. `build`: Google
 *  Play's number for it, or the App Store's version, to look up its release notes. */
export type StoreUpdate = { url: string; build: string | null }
let storeUpdate: StoreUpdate | null = null
const storeListeners = new Set<(update: StoreUpdate | null) => void>()

/** A newer store app this one can't update to by itself (Today offers it). */
export function onStoreUpdate(listener: (update: StoreUpdate | null) => void): () => void {
  storeListeners.add(listener)
  listener(storeUpdate)
  return () => storeListeners.delete(listener)
}

/** What this phone's store has for this person right now, when it is newer than their app.
 *  Google Play answers for their account (testers included), the App Store for its public
 *  version. */
async function newerInStore(url: string): Promise<StoreUpdate | null> {
  const s = await AppUpdate.getAppUpdateInfo({ country: 'ch' })
  if (s.updateAvailability !== AppUpdateAvailability.UPDATE_AVAILABLE) return null
  return { url, build: s.availableVersionCode ?? s.availableVersionName ?? null }
}

/** Open the app's page in the store app itself, or on the web when that fails. */
export async function openStore(url: string): Promise<void> {
  try {
    await AppUpdate.openAppStore({ appId: /\/id(\d+)/.exec(url)?.[1] })
  } catch {
    await Browser.open({ url })
  }
}

let openedAt = 0
let pausedAt = 0
let lastCheck = 0
let checking = false
/** Downloaded during a workout, switched to once it's over. */
let waiting: string | null = null
/** The bundle handed to the updater for the next trip to the background. */
let queued: string | null = null
/** Trips out of the app that wait for an answer (holdSwitch): the sign-in sheet, a system
 *  permission screen. Switching then would reload the page that is waiting for it. */
let holds = 0

function inWorkout(): boolean {
  try { return !!localStorage.getItem(LIVE_WORKOUT_KEY) || !!document.querySelector('.live-screen') } catch { return false }
}

/** Switch to `id` right now (the app reloads on the new bundle), when nothing is going on. */
async function switchNow(id: string): Promise<boolean> {
  if (inWorkout() || holds > 0) return false
  await CapacitorUpdater.set({ id })
  return true
}

/** Switch to `id` the next time the app goes to the background, unless a workout is on.
 *  During a hold the updater keeps it lined up until the hold ends. */
async function switchLater(id: string): Promise<void> {
  if (inWorkout()) { waiting = id; return }
  waiting = null
  await CapacitorUpdater.next({ id })
  queued = id
}

/** Restart on the newer release, when the person asks for it (onUpdateReady). The page is
 *  gone once it works; it throws when it doesn't. */
export async function restart(): Promise<void> {
  if (isNative) {
    const id = queued ?? waiting
    if (!id) throw new Error('no update on this phone')
    await CapacitorUpdater.set({ id })
    return
  }
  // The service worker serves the release it has: let it fetch the new one first, or the
  // reload would bring the old one back.
  const sw = await navigator.serviceWorker?.getRegistration()
  await sw?.update()
  const next = sw?.installing ?? sw?.waiting
  if (next) {
    await new Promise<void>((resolve, reject) => {
      const look = () => {
        if (next.state === 'activated') resolve()
        else if (next.state === 'redundant') reject(new Error('the new release did not install'))
      }
      next.addEventListener('statechange', look)
      look()
    })
  }
  window.location.reload()
}

/** Keep the bundle in use while the app is away for something it waits on (the sign-in
 *  sheet, a system permission screen); call the returned function once that is over (done
 *  or given up). Every flow that leaves the app and waits to be sent back goes through
 *  here. The updater's own delay does the holding: nothing lined up switches in on a trip
 *  to the background until it is lifted, or the app is closed. (Lining up the bundle in use
 *  instead doesn't work: Android ignores next() for the current bundle and keeps the one
 *  already lined up.) */
export async function holdSwitch(): Promise<() => void> {
  if (!isNative) return () => {}
  holds++
  try {
    await CapacitorUpdater.setMultiDelay({ delayConditions: [{ kind: 'kill' }] })
  } catch { /* the updater isn't in this app build */ }
  let released = false
  return () => {
    if (released) return
    released = true
    holds--
    if (holds === 0) void CapacitorUpdater.cancelDelay().catch(() => {})
  }
}

async function check(): Promise<void> {
  const base = updatesBase()
  if (!base || checking) return
  checking = true
  lastCheck = Date.now()
  try {
    const res = await fetch(new URL('app-updates/latest.json', base).href, { cache: 'no-store' })
    if (!res.ok) return
    const m = await readManifest(await res.json(), __UPDATE_KEY__)
    if (!m) return // not signed with our key: not ours
    const info = await App.getInfo()
    let shell: string | null = null
    try { shell = localStorage.getItem(SHELL_KEY) } catch { /* storage blocked */ }
    const d = decide(m, { running: __APP_VERSION__, appVersion: info.version, shell, platform: nativePlatform, base })
    if (d.kind === 'store') {
      updateRequired = { url: d.url }
      listeners.forEach((l) => l(d.url))
      return
    }
    if (d.kind === 'store-newer') {
      storeUpdate = await newerInStore(d.url)
      storeListeners.forEach((l) => l(storeUpdate))
      return
    }
    if (d.kind !== 'install') return
    // Downloaded on an earlier check already? Then, right after opening, switch at once.
    const had = onPhone((await CapacitorUpdater.list()).bundles, m.version)
    if (had === 'failed') return
    if (had && Date.now() - openedAt < AT_OPEN_MS && await switchNow(had.id)) return
    const bundle = had ?? await CapacitorUpdater.download({ url: d.url, version: m.version, checksum: m.sha256 })
    await switchLater(bundle.id)
    setReady(m.version)
  } catch {
    // Offline, or the server has no bundles (a self-hosted server without them): keep
    // the bundle in use and try again later.
  } finally {
    checking = false
  }
}

/** The website: is a newer web app live than the page that is open? */
async function checkWeb(): Promise<void> {
  lastCheck = Date.now()
  try {
    const res = await fetch('/version.json', { cache: 'no-store' })
    if (res.ok) setReady((await res.json() as { version: string }).version)
  } catch { /* offline, or the dev server: look again later */ }
}

/** Once the first screen is up: confirm this bundle works, then look for a newer one now
 *  and on coming back to the app. */
export async function startLiveUpdates(): Promise<void> {
  if (!isNative) {
    void checkWeb()
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && Date.now() - lastCheck >= CHECK_EVERY_MS) void checkWeb()
    })
    return
  }
  try {
    await CapacitorUpdater.notifyAppReady()
    const { bundle } = await CapacitorUpdater.current()
    if (bundle.id === 'builtin') {
      try { localStorage.setItem(SHELL_KEY, __NATIVE_SHELL__) } catch { /* storage blocked */ }
    }
    // A hold left by a page that didn't get to lift it (the app reloaded meanwhile).
    await CapacitorUpdater.cancelDelay()
  } catch {
    return // the updater isn't in this app build
  }
  openedAt = Date.now()
  void check()
  void App.addListener('pause', () => { pausedAt = Date.now() })
  void App.addListener('resume', () => {
    // Back after a while with a newer bundle lined up: like a fresh start, so switch now
    // instead of waiting for yet another trip to the background.
    const away = pausedAt > 0 && Date.now() - pausedAt >= AWAY_MS
    pausedAt = 0
    const lined = queued ?? waiting
    if (lined && away) {
      void switchNow(lined).then((done) => { if (!done) return switchLater(lined) }).catch(() => {})
      return
    }
    if (waiting) void switchLater(waiting).catch(() => {})
    else if (Date.now() - lastCheck >= CHECK_EVERY_MS) void check()
  })
}
