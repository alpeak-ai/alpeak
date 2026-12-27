/** What the live workout asks of the phone app itself, where the web view falls short
 *  (CapacitorView.swift on iPhone, WorkoutPhonePlugin.kt on Android): null on the web. An app
 *  built before this has no such plugin: the calls fail, and the callers fall back to the web's own way. */
import { registerPlugin } from '@capacitor/core'
import { isNative } from '../native'

export interface Tone { freq: number; ms: number; delay: number }

/** The rest on the lock screen: when it is over (ms), its length (s), its words (`channel` names it in
 *  Android's settings), whether the phone says "Go" at its end (`alert`), and with a sound. */
export interface LockRest { until: number; total: number; rest: string; go: string; name: string; detail: string; channel: string; alert: boolean; sound: boolean }

interface WorkoutPhonePlugin {
  keepAwake(o: { on: boolean }): Promise<void>
  /** `web`: the phone only lowered the music, the web view plays the tones. */
  play(o: { tones: Tone[] }): Promise<{ web?: boolean } | undefined>
  /** `alerts`: the phone itself says when the rest is over, if the app is not in front. */
  showRest(o: LockRest): Promise<{ alerts?: boolean } | undefined>
  endRest(): Promise<void>
}

export const workoutPhone = isNative ? registerPlugin<WorkoutPhonePlugin>('WorkoutPhone') : null
