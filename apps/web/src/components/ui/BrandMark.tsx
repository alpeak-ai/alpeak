import { BRAND } from '../../lib/brand'
import { isWinter, SNOW } from '../../lib/season'

/** The Alpeak mark (peak "A" on the teal tile), drawn in code. From 1 December to 6 January snow
 *  also settles below the crossbar: a few flakes drift down and the snow builds up once, then it
 *  stays still. */
export function BrandMark({ className = '' }: { className?: string }) {
  const winter = isWinter()
  return (
    <span className={`brand-mark ${className}`} aria-hidden="true">
      <svg viewBox="0 0 100 100">
        <rect width="100" height="100" rx="22" fill={BRAND.tile} />
        <polygon points={BRAND.cap} fill={BRAND.snow} />
        <polygon points={BRAND.body} fill={BRAND.ice} />
        {winter && (
          <g className="snow">
            <clipPath id="brand-snow-body"><polygon points={BRAND.body} /></clipPath>
            <g clipPath="url(#brand-snow-body)"><path className="snow-peak" d={SNOW.band} fill={BRAND.snow} /></g>
          </g>
        )}
      </svg>
      {winter && <span className="flakes"><i /><i /><i /><i /><i /></span>}
    </span>
  )
}
