import React from 'react'
import { createRoot } from 'react-dom/client'
import { I18nProvider } from '@lingui/react'
import { App } from './App'
import { ConsentGate } from './components/Consent'
import { AuthGate } from './components/SignIn'
import { GiftPage } from './components/GiftPage'
import { LoginPage } from './components/LoginPage'
import { UpdatingNotice } from './components/UpdatingNotice'
import { activate, i18n, initialLocale } from './i18n'
import { reloadOnStaleBuild } from './lib/updating'
import { applyWinterIcon } from './lib/season'
import { initTheme } from './theme'
import '@fontsource-variable/bricolage-grotesque'
import './styles.css'
import './coach.css'

reloadOnStaleBuild()
applyWinterIcon()
initTheme()

// The language's catalog loads before the first paint, so nothing flashes in English.
// Signing out with our own sign-in screen: ZITADEL may hand the end of it here
// (/auth/logout?post_logout_redirect=…); go back to the app, never elsewhere.
if (window.location.pathname === '/auth/logout') {
  const next = new URLSearchParams(window.location.search).get('post_logout_redirect') ?? '/'
  let to = '/'
  try { if (new URL(next, window.location.origin).origin === window.location.origin) to = next } catch { /* bad address */ }
  window.location.replace(to)
}

void activate(initialLocale()).finally(() => {
  createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <I18nProvider i18n={i18n}>
        <UpdatingNotice />
        {/* Give Alpeak: open to anyone, signed in or not. */}
        {/* Our own sign-in screen, which ZITADEL hands its sign-ins to (app.own_login). */}
        {window.location.pathname.startsWith('/auth/login') ? <LoginPage /> : window.location.pathname === '/gift' ? <GiftPage /> : (
          <AuthGate>
            <ConsentGate>
              <App />
            </ConsentGate>
          </AuthGate>
        )}
      </I18nProvider>
    </React.StrictMode>,
  )
})
