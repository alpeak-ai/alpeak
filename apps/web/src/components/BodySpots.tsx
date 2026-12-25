import type { MessageDescriptor } from '@lingui/core'
import { msg, t } from '@lingui/core/macro'
import { useLingui } from '@lingui/react'
import './routine.css'

/** Where each area is on the drawing: circles [x, y, radius], on both sides of the body. */
const SPOTS: Record<string, [number, number, number][]> = {
  neck: [[60, 42, 11]],
  shoulder: [[36, 62, 13], [84, 62, 13]],
  upper_back: [[60, 79, 17]],
  low_back: [[60, 116, 15]],
  hip: [[45, 141, 12], [75, 141, 12]],
  knee: [[46, 193, 11], [74, 193, 11]],
  ankle: [[45, 242, 11], [75, 242, 11]],
  hand: [[17, 143, 11], [103, 143, 11]],
}
/** Their names, as a person says them. */
export const SPOT_NAMES: Record<string, MessageDescriptor> = {
  neck: msg`Neck`, shoulder: msg`Shoulders`, upper_back: msg`Upper back`, low_back: msg`Lower back`,
  hip: msg`Hips`, knee: msg`Knees`, ankle: msg`Ankles or feet`, hand: msg`Wrists or hands`,
}
/** Beside the drawing, top to bottom as on the body. */
const SIDES = [['neck', 'upper_back', 'low_back', 'hand'], ['shoulder', 'hip', 'knee', 'ankle']]

/** Someone seen from the back, to tap where they feel it. */
export function BodySpots({ on, disabled = false, onTap, onAll }: { on: string[]; disabled?: boolean; onTap: (id: string) => void; /** Nowhere in particular, where that is an answer. */ onAll?: () => void }) {
  const { i18n } = useLingui()
  const column = (ids: string[]) => (
    <div className="body-names">
      {ids.map((id) => <button key={id} type="button" aria-pressed={on.includes(id)} disabled={disabled} className={on.includes(id) ? 'on' : ''} onClick={() => onTap(id)}>{i18n._(SPOT_NAMES[id])}</button>)}
    </div>
  )
  return (
    <div className="body-pick">
    <div className="body-spots" role="group" aria-label={t`Where you feel it`}>
      {column(SIDES[0])}
      {/* The names beside it are the buttons a screen reader finds. */}
      <svg viewBox="0 0 120 262" aria-hidden="true">
        <g className="body-shape">
          <ellipse cx="60" cy="20" rx="13.5" ry="17" />
          <path d="M53 33h14v11c1 5 8 7 17 9 9 2 13 8 14 17l4 33 5 32c1 7-1 14-5 14s-5-5-6-11l-6-31-6-27c-1 13-3 22-3 31 1 9 5 17 5 29l-5 50 1 6-3 43c0 4 5 8 5 11 0 2-3 3-8 3-6 0-8-2-8-6l-2-49-3-51h-2l-3 51-2 49c0 4-2 6-8 6-5 0-8-1-8-3 0-3 5-7 5-11l-3-43 1-6-5-50c0-12 4-20 5-29 0-9-2-18-3-31l-6 27-6 31c-1 6-2 11-6 11s-6-7-5-14l5-32 4-33c1-9 5-15 14-17 9-2 16-4 17-9z" />
        </g>
        {Object.entries(SPOTS).map(([id, at]) => (
          <g key={id} className={`body-spot${on.includes(id) ? ' on' : ''}`} onClick={disabled ? undefined : () => onTap(id)}>
            {at.map(([x, y, r]) => <g key={x}><circle cx={x} cy={y} r={r} /><circle className="dot" cx={x} cy={y} r="3" /></g>)}
          </g>
        ))}
      </svg>
      {column(SIDES[1])}
    </div>
    {onAll && <div className="body-names"><button type="button" aria-pressed={!on.length} disabled={disabled} className={on.length ? '' : 'on'} onClick={onAll}>{t`All over`}</button></div>}
    </div>
  )
}
