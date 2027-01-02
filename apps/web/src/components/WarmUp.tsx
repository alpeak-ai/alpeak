import { useState } from 'react'
import { t } from '@lingui/core/macro'
import { formatNumber } from '../i18n'
import type { LighterSet, WarmUp, WarmUpStep } from '../types'
import type { Movement } from '../figure/skeleton'
import { FigureThumb } from '../figure/Figure'
import { useFeature } from '../lib/features'
import { HowToSheet } from './HowToSheet'
import { Sheet } from './ui/Sheet'
import { Icon } from './ui/Icon'

/** How long one warm-up step lasts: "3 min" for cardio, "40 s" for a move, "20 s each
 *  side" when it is one-sided (`seconds` is for both). */
export function stepTime(s: WarmUpStep): string {
  const one = t`${s.seconds / 2} s`
  if (s.per_side) return t`${one} each side`
  return s.seconds >= 120 && s.seconds % 60 === 0 ? t`${s.seconds / 60} min`
    : s.seconds >= 90 ? t`${Math.round(s.seconds / 60)} min` : t`${s.seconds} s`
}

/** The warm-up's steps in one line, for the workout list: "Stationary Bike, Leg Swings, Arm Circles". */
export function warmUpLine(w: WarmUp): string {
  return w.steps.map((s) => s.name).join(', ')
}

/** Warm-up sets in one line: "32.5 kg × 8 · 47.5 kg × 5 · 65 kg × 3". */
export function lighterLine(sets: LighterSet[]): string {
  return sets.map((s) => `${formatNumber(s.kg)}\u00a0kg\u00a0×\u00a0${s.reps}`).join(' · ')
}

/** Which warm-up set this is. Called "warm-up set" as fitness apps do: "lighter set 1 of 1"
 *  read as the exercise cut to one set on a day the workout was made lighter. */
export function warmUpSetNo(n: number, total: number): string {
  return total === 1 ? t`Warm-up set` : t`Warm-up set ${n} of ${total}`
}

/** The warm-up's row at the top of the workout list; opens the steps. */
export function WarmUpRow({ warmUp, figures, look, onOpen }: { warmUp: WarmUp; figures: Record<string, Movement> | null; look: boolean; onOpen: () => void }) {
  const first = warmUp.steps.find((s) => s.kind === 'move') ?? warmUp.steps[0]
  const figure = first ? figures?.[first.exercise_id] : undefined
  return (
    <li className="wo-block" data-testid="warm-up-row">
      <div className="wo-warm">
        <button className="wo-row" onClick={onOpen}>
          {!look && <span className="wo-thumb">{figure ? <FigureThumb movement={figure} /> : <Icon name="dumbbell" size={20} />}</span>}
          <span className="wo-main">
            <span className="wo-line">
              <span className="ex-name"><span className="ex-title">{t`Warm-up`}</span></span>
              <span className="ex-scheme num">{t`${warmUp.minutes} min`}</span>
            </span>
            {!look && <span className="wo-cue">{warmUpLine(warmUp)}</span>}
          </span>
          <Icon name="chevron" size={16} className="wo-chev" />
        </button>
      </div>
    </li>
  )
}

/** The warm-up's steps, each opening its how-to. */
export function WarmUpSheet({ warmUp, figures, onClose, onBack }: { warmUp: WarmUp; figures: Record<string, Movement> | null; onClose: () => void; onBack?: () => void }) {
  const [howTo, setHowTo] = useState<WarmUpStep | null>(null)
  const look = useFeature('new_look')
  if (howTo) return <HowToSheet exerciseId={howTo.exercise_id} name={howTo.name} onClose={onClose} onBack={() => setHowTo(null)} />
  return (
    <Sheet title={t`Warm-up · ${warmUp.minutes} min`} look={look ? { title: t`Warm-up`, small: t`${warmUp.minutes} min` } : undefined} onClose={onClose} onBack={onBack}>
      <ol className="wo" data-testid="warm-up-steps">
        {warmUp.steps.map((s) => {
          const figure = figures?.[s.exercise_id]
          return (
            <li className="wo-block" key={s.exercise_id}>
              <div className="wo-ex">
                <button className="wo-row" aria-label={t`How to do ${s.name}`} onClick={() => setHowTo(s)}>
                  <span className="wo-thumb">{figure ? <FigureThumb id={s.exercise_id} movement={figure} /> : <Icon name="dumbbell" size={20} />}</span>
                  <span className="wo-main">
                    <span className="wo-line">
                      <span className="ex-name"><span className="ex-title">{s.name}</span></span>
                      <span className="ex-scheme num">{stepTime(s)}</span>
                    </span>
                    {s.kind === 'cardio' && <span className="wo-cue">{t`Easy pace`}</span>}
                  </span>
                  <Icon name="chevron" size={16} className="wo-chev" />
                </button>
              </div>
            </li>
          )
        })}
      </ol>
    </Sheet>
  )
}
