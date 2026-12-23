import { useEffect, useState } from 'react'
import { myFeatures } from '../api'
import { accountId } from '../auth'

/** The switches this account last read, kept in memory and on the device so a screen opens
 *  drawn the way it will stay (a screen that started with every switch off and flipped a
 *  moment later visibly changed shape, such as the Plan screen's mountain). Carries the
 *  account it belongs to, like the cached plan: someone else's switches are never used. */
const KEY = 'alpeak.features'
type Cached = { owner: string; features: Record<string, boolean> }
let memory: Cached | null = null

function cached(): Record<string, boolean> | null {
  const owner = accountId()
  if (memory?.owner === owner) return memory.features
  try {
    const raw = localStorage.getItem(KEY)
    const c = raw ? (JSON.parse(raw) as Partial<Cached>) : null
    if (c && c.owner === owner && c.features && typeof c.features === 'object') {
      memory = { owner, features: c.features }
      return c.features
    }
  } catch { /* storage blocked or damaged: read from the server */ }
  return null
}

function remember(features: Record<string, boolean>): void {
  memory = { owner: accountId(), features }
  try { localStorage.setItem(KEY, JSON.stringify(memory)) } catch { /* storage full or blocked */ }
}

/** Forget the switches kept on this device (sign-out, start over). */
export function forgetFeatures(): void {
  memory = null
  try { localStorage.removeItem(KEY) } catch { /* storage blocked */ }
}

// One request at a time: several screens opening together share it.
let asking: Promise<Record<string, boolean>> | null = null
function ask(): Promise<Record<string, boolean>> {
  asking ??= myFeatures().then((f) => { remember(f); return f }).finally(() => { asking = null })
  return asking
}

/** A feature switch (services/api/app/features.py) for this person, or undefined while it
 *  isn't known yet (first time on this device, before the server answers). Starts from what
 *  this account last read and asks again when the screen opens, so a switch flipped in Admin
 *  shows on the next one. Unknown to the server, or unreachable with nothing kept: off. */
export function useFeatureState(id: string): boolean | undefined {
  const [on, setOn] = useState<boolean | undefined>(() => {
    const c = cached()
    return c ? !!c[id] : undefined
  })
  useEffect(() => {
    let live = true
    ask().then((f) => { if (live) setOn(!!f[id]) }).catch(() => { if (live) setOn((v) => v ?? false) })
    return () => { live = false }
  }, [id])
  return on
}

/** The same outside a screen, as last read on this device. */
export const featureOn = (id: string): boolean => !!cached()?.[id]

/** Is a feature switch on for this person? Off until known. */
export function useFeature(id: string): boolean {
  return useFeatureState(id) ?? false
}
