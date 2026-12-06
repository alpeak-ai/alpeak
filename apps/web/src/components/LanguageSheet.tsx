import { useState } from 'react'
import { t } from '@lingui/core/macro'

import { currentLocale, LANGUAGE_NAMES } from '../i18n'
import { chooseLocale } from '../i18n/account'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'

/** Pick the language the app is in: Settings offers the finished ones, the Admin page
 *  also the ones still being translated (parts of the app stay in English). */
export function LanguageSheet({ languages, onClose }: { languages: string[]; onClose: () => void }) {
  const [busy, setBusy] = useState(false)
  const current = currentLocale()
  return (
    <Sheet title={t`Language`} onClose={onClose}>
      <div className="settings-card">
        {languages.map((lang) => (
          <button
            key={lang}
            className="setting"
            aria-pressed={lang === current}
            disabled={busy}
            onClick={async () => {
              setBusy(true)
              await chooseLocale(lang)
              setBusy(false)
              onClose()
            }}
          >
            <span className="grow" lang={lang}>{LANGUAGE_NAMES[lang] ?? lang}</span>
            {lang === current && <Icon name="check" size={16} />}
          </button>
        ))}
      </div>
    </Sheet>
  )
}
