import { useLingui } from '@lingui/react'
import { LANGUAGE_NAMES, PREVIEW, SHIPPED } from '../../i18n'
import { chooseLocale } from '../../i18n/account'

/** The other languages, by their short name ("FR"), on every screen before the app's
 *  tabs (signing in, setup, the first-open welcome, which has no way to Settings yet).
 *  Languages still being translated are offered too: every setup screen is translated.
 *  Saved on the account when there is one, else when it signs in (i18n/account). */
export function LanguageSwitch({ className = '' }: { className?: string }) {
  const { i18n: { locale } } = useLingui()
  const others = [...SHIPPED, ...PREVIEW].filter((l) => l !== locale)
  if (!others.length) return <span className="flow-back placeholder" />
  return (
    <span className={`lang-switch ${className}`}>
      {others.map((l) => (
        <button key={l} className="lang-switch-btn" lang={l} aria-label={LANGUAGE_NAMES[l] ?? l}
          onClick={() => { void chooseLocale(l) }}>{l.toUpperCase()}</button>
      ))}
    </span>
  )
}
