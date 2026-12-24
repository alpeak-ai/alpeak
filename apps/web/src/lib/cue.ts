/** Short sounds and buzzes for the live workout, so a timer is heard across the gym without
 *  looking: a tick on each of the last three seconds, then "go" when something starts (a set
 *  after a rest, a timed set after its get-ready) or "stop" when a timed set is over. Tones
 *  are generated (no sound files). Browsers only play sound after a tap, so the first tap on
 *  the workout screen calls `unlockSound`. Sound can be turned off on this device; the buzz
 *  stays (it is silent, and it is what tells someone in a quiet gym). */
import { Haptics, ImpactStyle, NotificationType } from '@capacitor/haptics'

import { isNative } from '../native'
import { workoutPhone } from './workoutPhone'
import type { Tone } from './workoutPhone'

let ctx: AudioContext | null = null

const KEY = 'alpeak.sounds'

/** Workout sounds on this device (on unless turned off). */
export function soundOn(): boolean {
  try { return localStorage.getItem(KEY) !== 'off' } catch { return true }
}

export function setSoundOn(on: boolean) {
  try {
    if (on) localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, 'off')
  } catch { /* private mode: it lasts this visit only */ }
  // Turned on: one tick, so they hear how loud it is (the tap that turned it on allows sound).
  if (on) { unlockSound(); window.setTimeout(() => sound({ freq: TICK, ms: 90, delay: 0 }), 60) }
}

export function unlockSound() {
  try {
    // Short sounds over the music: play on top of it (or lower it a moment where the
    // browser can) instead of pausing it.
    const session = (navigator as unknown as { audioSession?: { type: string } }).audioSession
    if (session && session.type === 'auto') session.type = 'transient'
  } catch { /* not supported */ }
  try {
    if (!ctx) {
      const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
      if (!Ctx) return
      ctx = new Ctx()
    }
    if (ctx.state === 'suspended') void ctx.resume().catch(() => {})
  } catch { /* no sound on this device */ }
}

const TICK = 880
const HIGH = 1320

/** Play `tones`: through the phone app where there is one, else as the browser does. The iPhone app
 *  plays them itself (heard in headphones with the phone on silent, which mutes the web view);
 *  the Android app lowers the music under the web view's. */
function sound(...tones: Tone[]) {
  const web = () => tones.forEach((x) => beep(x.freq, x.ms, x.delay))
  if (workoutPhone) workoutPhone.play({ tones }).then((r) => { if (r?.web) web() }, web)
  else web()
}

/** One tone, starting `delay` ms from now: a sine with a quieter octave above it, so it cuts
 *  through gym noise and music without sounding harsh. */
function beep(freq: number, ms: number, delay: number) {
  if (!ctx || ctx.state !== 'running') return
  try {
    const t0 = ctx.currentTime + delay / 1000
    const end = t0 + ms / 1000
    const gain = ctx.createGain()
    gain.gain.setValueAtTime(0.0001, t0)
    gain.gain.exponentialRampToValueAtTime(0.5, t0 + 0.01)
    gain.gain.exponentialRampToValueAtTime(0.0001, end)
    gain.connect(ctx.destination)
    for (const [f, level] of [[freq, 1], [freq * 2, 0.25]] as const) {
      const osc = ctx.createOscillator()
      const g = ctx.createGain()
      osc.type = 'sine'
      osc.frequency.value = f
      g.gain.value = level
      osc.connect(g).connect(gain)
      osc.start(t0)
      osc.stop(end + 0.02)
    }
  } catch { /* no sound on this device */ }
}

type Feel = { impact: ImpactStyle } | { note: NotificationType }

/** A buzz the hand feels. In the phone apps it goes through the phone's own haptics (iPhone's
 *  Taptic Engine, Android's vibrator), so it feels like the rest of the phone. A phone app
 *  built before haptics were added has no such plugin: it falls back to the web's vibrate,
 *  as on the web itself (Android only: iPhone has no vibrate in web views). */
function buzz(feel: Feel, pattern: number | number[]) {
  const web = () => { try { navigator.vibrate?.(pattern) } catch { /* not supported */ } }
  if (!isNative) return web()
  const done = 'impact' in feel ? Haptics.impact({ style: feel.impact }) : Haptics.notification({ type: feel.note })
  done.catch(web)
}

/** One of the last three seconds. */
export function tick() {
  if (soundOn()) sound({ freq: TICK, ms: 90, delay: 0 })
  // Long enough to feel with the phone on a bench or in a pocket (40 ms barely registers).
  buzz({ impact: ImpactStyle.Light }, 80)
}

/** Time's up, start: the next set, or a timed set after its get-ready. */
export function go() {
  if (soundOn()) sound({ freq: HIGH, ms: 450, delay: 0 })
  buzz({ note: NotificationType.Success }, [200, 100, 200])
}

/** A timed set is over: stop. Two falling notes, so it never sounds like "go". */
export function stop() {
  if (soundOn()) sound({ freq: HIGH, ms: 160, delay: 0 }, { freq: TICK, ms: 420, delay: 180 })
  buzz({ note: NotificationType.Warning }, [400])
}

/** One slow rep done (a routine at its own pace): soft, and no buzz. */
export function rep() {
  if (soundOn()) sound({ freq: 440, ms: 120, delay: 0 })
}

/** The same exercise on the other side: two quick rising notes. */
export function otherSide() {
  if (soundOn()) sound({ freq: TICK, ms: 140, delay: 0 }, { freq: HIGH, ms: 220, delay: 160 })
  buzz({ impact: ImpactStyle.Medium }, [80, 80, 80])
}

/** A set ticked off: a short, firm tap under the thumb, no sound. */
export function setDone() {
  buzz({ impact: ImpactStyle.Medium }, 30)
}

/** The workout is saved. */
export function workoutSaved() {
  buzz({ note: NotificationType.Success }, [60, 60, 60])
}
