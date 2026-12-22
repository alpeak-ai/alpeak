import { useEffect } from 'react'
import { workoutPhone } from './workoutPhone'

/** Keeps the screen on while `on`: a phone left on the bench mid-workout must not dim and
 *  lock. The browser drops the lock whenever the page is hidden, so it is asked for again
 *  each time the page comes back; it is let go when `on` turns off or the screen closes.
 *  The phone apps ask the phone itself as well: iPhone's web view has a wake lock only from
 *  iOS 18.4. Where there is neither, the screen just dims as before. */
export function useWakeLock(on: boolean) {
  useEffect(() => {
    if (!on || !workoutPhone) return
    const phone = workoutPhone
    void phone.keepAwake({ on: true }).catch(() => { /* older app: the wake lock below */ })
    return () => { void phone.keepAwake({ on: false }).catch(() => {}) }
  }, [on])
  useEffect(() => {
    if (!on || typeof navigator === 'undefined' || !('wakeLock' in navigator)) return
    let lock: WakeLockSentinel | null = null
    let asking = false
    let live = true
    const get = () => {
      if (!live || asking || document.visibilityState !== 'visible' || (lock && !lock.released)) return
      asking = true
      navigator.wakeLock.request('screen')
        .then((l) => { if (live) lock = l; else void l.release().catch(() => {}) })
        .catch(() => { /* refused (battery saver, not visible): the screen dims as usual */ })
        .finally(() => { asking = false })
    }
    get()
    document.addEventListener('visibilitychange', get)
    return () => {
      live = false
      document.removeEventListener('visibilitychange', get)
      void lock?.release().catch(() => {})
    }
  }, [on])
}
