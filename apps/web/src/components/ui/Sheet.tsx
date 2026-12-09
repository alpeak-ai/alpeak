import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { Icon } from './Icon'
import { t } from '@lingui/core/macro'

/** Bottom sheet (modal on desktop widths). Closes on backdrop tap and Escape. */
/** `onBack`: a sheet opened from another sheet. Back returns to that one; Close (and the
 *  backdrop, and Escape) close them both, so one tap always gets out. */
export function Sheet({ title, onClose, onBack, children, footer }: { title: string; onClose: () => void; onBack?: () => void; children: ReactNode; footer?: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div className="sheet-backdrop" onClick={onClose}>
      <div className="sheet" role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}>
        <div className="sheet-head">
          {onBack && (
            <button className="icon-btn sheet-back" onClick={onBack} aria-label={t`Back`}>
              <Icon name="back" />
            </button>
          )}
          <h2>{title}</h2>
          <button className="icon-btn" onClick={onClose} aria-label={t`Close`}>
            <Icon name="close" />
          </button>
        </div>
        <div className="sheet-body">{children}</div>
        {footer && <div className="sheet-foot">{footer}</div>}
      </div>
    </div>
  )
}

/** Action menu rendered as a sheet of full-width rows. */
export function ActionSheet({ title, onClose, actions }: {
  title: string
  onClose: () => void
  actions: { label: string; onClick: () => void; danger?: boolean; disabled?: boolean; keepOpen?: boolean }[]
}) {
  return (
    <Sheet title={title} onClose={onClose}>
      <div className="action-list">
        {actions.map((a) => (
          <button
            key={a.label}
            className={`action-row${a.danger ? ' danger' : ''}`}
            disabled={a.disabled}
            onClick={() => { if (!a.keepOpen) onClose(); a.onClick() }}
          >
            {a.label}
          </button>
        ))}
      </div>
    </Sheet>
  )
}
