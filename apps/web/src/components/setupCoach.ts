import type { MessageDescriptor } from '@lingui/core'
import { msg } from '@lingui/core/macro'
import { i18n } from '../i18n'

/** What the coach says about the last answer, shown at the top of the next setup screen:
 *  written here (no model call), and only what the planner really does with that answer
 *  (rule book: goal.bands, effort.beginner_start, block.length.ramp, age.midlife,
 *  age.older_adults, split.upper_lower, equipment fit). */
const GOAL: Record<string, MessageDescriptor> = {
  build_muscle: msg`Building muscle: moderate weights, and the last reps of each set feel hard.`,
  get_stronger: msg`Getting stronger: a few main exercises, a little heavier as the weeks go by.`,
  lose_fat: msg`Losing weight: strength training keeps your muscle, so what you lose is fat. Plus a little cardio.`,
  get_fitter: msg`Getting fitter: strength and some cardio, so everyday things feel easier.`,
  feel_healthier: msg`Feeling healthier: steady work that keeps you strong without wearing you out.`,
  mobility: msg`Feeling less stiff: a few minutes of easy moves, for the spots that need it.`,
  after_baby: msg`We'll start gently and build from there.`,
  get_back: msg`Getting back in shape: we start easier than you'd think and build up each week.`,
}

const EXPERIENCE: Record<string, MessageDescriptor> = {
  new: msg`New to it: simple moves first, and each one shows you how it's done.`,
  some: msg`You have a base: we start just below what you can do and build from there.`,
  few_years: msg`You know your way around: real weights from the first week.`,
  many_years: msg`Many years in: harder versions and more work from the start.`,
  returning: msg`Coming back: the first week is lighter, so you're not sore for days.`,
}

const AGE: Record<string, MessageDescriptor> = {
  '45_59': msg`Your first week will be a little gentler.`,
  '60_69': msg`I'll start a little gentler and end each workout with some balance work.`,
  '70_plus': msg`I'll start a little gentler and end each workout with some balance work.`,
}

/** Upper/lower days from this many a week (split.upper_lower.v1, as on the server). */
const SPLIT_FROM = 4

/** The line for the screen `screen`, from the answers so far; null when there is nothing
 *  worth saying (the first screen, a typed goal, an age that changes nothing). */
export function coachLine(screen: string, picked: Record<string, string[]>): string | null {
  const one = (step: string) => picked[step]?.[0]
  const say = (m: MessageDescriptor | undefined) => (m ? i18n._(m) : null)
  if (one('goal') === 'mobility') return screen === 'about' ? say(GOAL.mobility) : null
  switch (screen) {
    case 'experience': return say(GOAL[one('goal') ?? ''])
    case 'about': return say(EXPERIENCE[one('experience') ?? ''])
    case 'week': return say(AGE[one('age') ?? ''])
    case 'equipment': {
      const n = Number(one('days_per_week') ?? 0)
      if (!n) return null
      return n >= SPLIT_FROM
        ? i18n._(msg`${n} days a week: upper-body and lower-body days, so each gets a rest in between.`)
        : i18n._(msg`${n} days a week: whole-body workouts, so every muscle gets work each time.`)
    }
    case 'care': {
      const kit = picked.kit ?? []
      if (!kit.length) return null
      if (kit.includes('none')) return i18n._(msg`No equipment is fine: bodyweight moves that get harder as you do.`)
      if (kit.includes('full_gym')) return i18n._(msg`A full gym: every exercise is on the table.`)
      return i18n._(msg`I'll only pick exercises you can do with what you have.`)
    }
    default: return null
  }
}
