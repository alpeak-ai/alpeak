import { useState } from 'react'
import { t } from '@lingui/core/macro'

import { currentTheme, setTheme, type Theme } from '../theme'
import { Icon } from './ui/Icon'
import { Sheet } from './ui/Sheet'

export function themeLabel(theme: Theme): string {
  return theme === 'light' ? t`Light` : theme === 'dark' ? t`Dark` : t`Automatic`
}

/** Light, dark, or the device's own setting; applies at once. */
export function AppearanceSheet({ onClose }: { onClose: (theme: Theme) => void }) {
  const [current] = useState(currentTheme)
  return (
    <Sheet title={t`Appearance`} onClose={() => onClose(current)}>
      <div className="settings-card">
        {(['auto', 'light', 'dark'] as const).map((theme) => (
          <button
            key={theme}
            className="setting"
            aria-pressed={theme === current}
            onClick={() => {
              setTheme(theme)
              onClose(theme)
            }}
          >
            <span className="grow">{themeLabel(theme)}</span>
            {theme === current && <Icon name="check" size={16} />}
          </button>
        ))}
      </div>
    </Sheet>
  )
}
