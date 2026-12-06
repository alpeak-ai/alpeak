import { isWinter, SNOW_DRIFT } from '../../lib/season'

/** The Alpeak mark (peak "A" on the teal tile), drawn in code. From 1 December to 6 January a
 *  little snow settles on it: a few flakes drift down once, then it stays still. */
export function BrandMark({ className = '' }: { className?: string }) {
  const winter = isWinter()
  return (
    <span className={`brand-mark ${winter ? 'is-winter' : ''} ${className}`} aria-hidden="true">
      <svg viewBox="0 0 100 100">
        <rect width="100" height="100" rx="22" fill="#0e5e74" />
        <path d="M22 72 L50 28 L78 72" fill="none" stroke="#fff" strokeWidth="9" strokeLinejoin="round" strokeLinecap="round" />
        <path d="M35.5 55 L64.5 55" stroke="#fff" strokeWidth="6.5" strokeLinecap="round" />
        {winter && (
          <>
            <clipPath id="brand-mark-tile"><rect width="100" height="100" rx="22" /></clipPath>
            <g clipPath="url(#brand-mark-tile)">
              <g className="snow-drift">
                <path d={SNOW_DRIFT} fill="#c6dbe4" transform="translate(0 1.8)" />
                <path d={SNOW_DRIFT} fill="#fff" />
              </g>
            </g>
          </>
        )}
      </svg>
      {winter && <span className="flakes"><i /><i /><i /><i /><i /></span>}
    </span>
  )
}
