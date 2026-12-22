/** What the live workout asks of the iPhone app itself, where the web view falls short
 *  (ios/App/App/CapacitorView.swift): null everywhere else. An iPhone app built before this
 *  has no such plugin: the calls fail, and the callers fall back to the web's own way. */
import { registerPlugin } from '@capacitor/core'
import { nativePlatform } from '../native'

export interface Tone { freq: number; ms: number; delay: number }

interface WorkoutPhonePlugin {
  keepAwake(o: { on: boolean }): Promise<void>
  play(o: { tones: Tone[] }): Promise<void>
}

export const workoutPhone = nativePlatform === 'ios' ? registerPlugin<WorkoutPhonePlugin>('WorkoutPhone') : null
