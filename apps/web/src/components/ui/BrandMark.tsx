import { isWinter, SNOW } from '../../lib/season'

/** The Alpeak mark (peak "A" on the teal tile), drawn in code. From 1 December to 6 January a
 *  little snow settles on the A: a few flakes drift down and the snow builds up once, then it
 *  stays still. */
export function BrandMark({ className = '' }: { className?: string }) {
  const winter = isWinter()
  const legs = (c: string) => <path d={SNOW.legs} fill="none" stroke={c} strokeWidth="9" strokeLinejoin="round" strokeLinecap="round" />
  const bar = (c: string) => <path d={SNOW.bar} stroke={c} strokeWidth="6.5" strokeLinecap="round" />
  return (
    <span className={`brand-mark ${className}`} aria-hidden="true">
      <svg viewBox="0 0 100 100">
        <rect width="100" height="100" rx="22" fill="#0e5e74" />
        {winter ? (
          <g className="snow">
            <clipPath id="brand-snow-bar"><path className="snow-bar" d={SNOW.barTop} /></clipPath>
            <clipPath id="brand-snow-peak"><path className="snow-peak" d={SNOW.line} /></clipPath>
            {bar(SNOW.ice)}
            <g clipPath="url(#brand-snow-bar)">{bar('#fff')}</g>
            <path className="snow-mound" d={SNOW.mound} fill="#fff" />
            {legs(SNOW.ice)}
            <g clipPath="url(#brand-snow-peak)">{legs('#fff')}</g>
          </g>
        ) : (
          <>{bar('#fff')}{legs('#fff')}</>
        )}
      </svg>
      {winter && <span className="flakes"><i /><i /><i /><i /><i /></span>}
    </span>
  )
}
