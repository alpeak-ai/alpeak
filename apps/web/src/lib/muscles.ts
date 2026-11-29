import type { MessageDescriptor } from '@lingui/core'
import { msg } from '@lingui/core/macro'
import { i18n } from '../i18n'

/** The catalog's muscle names (packages/exercise-db), as the reader reads them. */
const MUSCLE: Record<string, MessageDescriptor> = {
  abdominals: msg`abs`,
  abductors: msg`abductors`,
  adductors: msg`adductors`,
  biceps: msg`biceps`,
  calves: msg`calves`,
  chest: msg`chest`,
  forearms: msg`forearms`,
  glutes: msg`glutes`,
  hamstrings: msg`hamstrings`,
  'hip flexors': msg`hip flexors`,
  lats: msg`lats`,
  'lower back': msg`lower back`,
  'middle back': msg`middle back`,
  neck: msg`neck`,
  obliques: msg`obliques`,
  quadriceps: msg`quads`,
  shoulders: msg`shoulders`,
  traps: msg`traps`,
  triceps: msg`triceps`,
}

/** "quads" for "quadriceps"; an unknown name as it came. */
export function muscleName(m: string): string {
  const d = MUSCLE[m.toLowerCase()]
  return d ? i18n._(d) : m
}
