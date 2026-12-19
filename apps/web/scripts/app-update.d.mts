/** Types for the tests that pack an update (e2e/live-update.spec.ts). */
export function packUpdate(options: {
  dist: string; out: string; version: string; shell: string
  oldestApp?: string; stores?: { android?: string; ios?: string }; key?: string; privateKey?: string
}): { version: string; zip: string; sha256: string; shell: string; oldestApp: string | null }
