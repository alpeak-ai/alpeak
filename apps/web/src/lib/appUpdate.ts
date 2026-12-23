/** Which live update the phone app takes (src/liveUpdate.ts): kept free of native code so
 *  the rules can be tested on their own (e2e/live-update.spec.ts). */

export type Manifest = {
  version: string
  zip: string
  sha256: string
  shell: string
  oldestApp: string | null
  stores?: { android?: string; ios?: string }
  /** What the newest store app brings, one sentence per language (app-updates.json). */
  whatsNew?: Record<string, string>
}

/** The server's latest.json as the app may trust it. An app built with a public key
 *  (app-updates.json, PEM) reads only the manifest that carries a valid signature of its
 *  private key (scripts/app-update.mjs): the `signed` text, never the plain fields beside
 *  it. null when there is none, so whoever serves the files can't choose what runs. */
export async function readManifest(latest: unknown, key: string): Promise<Manifest | null> {
  if (!key) return latest as Manifest
  const { signed, signature } = (latest ?? {}) as { signed?: unknown; signature?: unknown }
  if (typeof signed !== 'string' || typeof signature !== 'string') return null
  const bytes = (b64: string) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))
  try {
    const algorithm = { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }
    const spki = bytes(key.replace(/-----[A-Z ]+-----|\s/g, ''))
    const publicKey = await crypto.subtle.importKey('spki', spki, algorithm, false, ['verify'])
    const ok = await crypto.subtle.verify(algorithm, publicKey, bytes(signature), new TextEncoder().encode(signed))
    return ok ? (JSON.parse(signed) as Manifest) : null
  } catch {
    return null
  }
}

/** 1 / 0 / -1, numeric part by part ("1.70.0" > "1.9.3"). */
export function compareVersions(a: string, b: string): number {
  const pa = a.split('.').map((n) => parseInt(n, 10) || 0)
  const pb = b.split('.').map((n) => parseInt(n, 10) || 0)
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const d = (pa[i] ?? 0) - (pb[i] ?? 0)
    if (d) return d > 0 ? 1 : -1
  }
  return 0
}

export type Decision =
  | { kind: 'none' }
  | { kind: 'store'; url: string | null }
  | { kind: 'install'; url: string }
  /** A newer release needs a newer store app (other native parts): this one keeps working,
   *  and the store has the update. */
  | { kind: 'store-newer'; url: string; whatsNew: Record<string, string> }

/** What to do with the server's latest bundle. The app follows the server's release
 *  exactly (also back down after a rollback), so its screens always match the API.
 *  `running`: this bundle's version; `appVersion`: the store app's own; `shell`: the
 *  installed app's native shell, or null when not known yet. */
export function decide(m: Manifest, o: { running: string; appVersion: string; shell: string | null; platform: string | null; base: string }): Decision {
  if (m.oldestApp && compareVersions(o.appVersion, m.oldestApp) < 0) {
    const url = o.platform === 'ios' ? m.stores?.ios : o.platform === 'android' ? m.stores?.android : undefined
    return { kind: 'store', url: url || null }
  }
  if (m.version === o.running) return { kind: 'none' }
  if (!o.shell) return { kind: 'none' }
  if (m.shell !== o.shell) {
    const url = o.platform === 'ios' ? m.stores?.ios : o.platform === 'android' ? m.stores?.android : undefined
    return url && compareVersions(m.version, o.running) > 0 ? { kind: 'store-newer', url, whatsNew: m.whatsNew ?? {} } : { kind: 'none' }
  }
  return { kind: 'install', url: new URL(`app-updates/${m.zip}`, o.base).href }
}

/** A bundle as the updater lists it (CapacitorUpdater.list). */
export type PhoneBundle = { id: string; version: string; status: string }

/** What this phone already has of `version`: a bundle that downloaded fine is 'pending'
 *  until it has run once, then 'success'; both can be switched to without another
 *  download. 'failed' when it was tried and didn't start (the updater went back to the
 *  previous bundle): it isn't tried again, so the app doesn't announce it forever. */
export function onPhone(bundles: PhoneBundle[], version: string): { id: string } | 'failed' | null {
  const mine = bundles.filter((b) => b.version === version)
  const usable = mine.find((b) => b.status === 'pending' || b.status === 'success')
  if (usable) return { id: usable.id }
  return mine.some((b) => b.status === 'error') ? 'failed' : null
}
