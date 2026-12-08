/** Short sounds and buzzes for the live workout, so a timer ending is heard across the gym
 *  without looking: a soft tick on each of the last three seconds, a longer tone at zero.
 *  Tones are generated (no sound files). Browsers only play sound after a tap, so the first
 *  tap on the workout screen calls `unlockSound`. */
let ctx: AudioContext | null = null

export function unlockSound() {
  try {
    if (!ctx) {
      const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
      if (!Ctx) return
      ctx = new Ctx()
    }
    if (ctx.state === 'suspended') void ctx.resume().catch(() => {})
  } catch { /* no sound on this device */ }
}

function beep(freq: number, ms: number) {
  if (!ctx || ctx.state !== 'running') return
  try {
    const t0 = ctx.currentTime
    const end = t0 + ms / 1000
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    osc.type = 'sine'
    osc.frequency.value = freq
    gain.gain.setValueAtTime(0.0001, t0)
    gain.gain.exponentialRampToValueAtTime(0.3, t0 + 0.015)
    gain.gain.exponentialRampToValueAtTime(0.0001, end)
    osc.connect(gain).connect(ctx.destination)
    osc.start(t0)
    osc.stop(end + 0.02)
  } catch { /* no sound on this device */ }
}

function buzz(pattern: number | number[]) {
  try { navigator.vibrate?.(pattern) } catch { /* not supported */ }
}

/** One of the last three seconds. */
export function tick() {
  beep(660, 90)
  buzz(40)
}

/** Time's up: move. */
export function go() {
  beep(990, 380)
  buzz([200, 100, 200])
}
