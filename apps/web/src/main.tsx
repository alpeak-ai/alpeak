import React from 'react'
import { createRoot } from 'react-dom/client'
import { I18nProvider } from '@lingui/react'
import { App } from './App'
import { ConsentGate } from './components/Consent'
import { AuthGate } from './components/SignIn'
import { UpdatingNotice } from './components/UpdatingNotice'
import { activate, i18n, initialLocale } from './i18n'
import { reloadOnStaleBuild } from './lib/updating'
import { applyWinterIcon } from './lib/season'
import '@fontsource-variable/bricolage-grotesque'
import './styles.css'

reloadOnStaleBuild()
applyWinterIcon()

// The language's catalog loads before the first paint, so nothing flashes in English.
void activate(initialLocale()).finally(() => {
  createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <I18nProvider i18n={i18n}>
        <UpdatingNotice />
        <AuthGate>
          <ConsentGate>
            <App />
          </ConsentGate>
        </AuthGate>
      </I18nProvider>
    </React.StrictMode>,
  )
})
