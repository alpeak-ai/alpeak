import { useStore } from '../../store'

/** A toast's button does its thing once, and the toast goes with the tap. */
export function Toasts() {
  const { toasts, dismissToast } = useStore()
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.kind}${t.action ? ' has-action' : ''}`}>
          <span>{t.text}</span>
          {t.action && <button type="button" className="toast-action" onClick={() => { dismissToast(t.id); t.action?.run() }}>{t.action.label}</button>}
        </div>
      ))}
    </div>
  )
}
