import React from 'react'
import { createRoot } from 'react-dom/client'
import { I18nProvider, useLingui } from '@lingui/react'
import { App } from './App'
import { noteRef } from './cameFrom'
import { reportCrashes } from './crashReport'
import { ConsentGate } from './components/Consent'
import { AuthGate } from './components/SignIn'
import { GiftPage } from './components/GiftPage'
import { LoginPage } from './components/LoginPage'
import { UpdatingNotice } from './components/UpdatingNotice'
import { UpdateRequired } from './components/UpdateRequired'
import { activate, i18n, initialLocale } from './i18n'
import { startBack } from './lib/back'
import { reloadOnStaleBuild } from './lib/updating'
import { startLiveUpdates } from './liveUpdate'
import { isNative } from './native'
import { openNewTabLinksInBrowser } from './nativeLinks'
import { applyWinterIcon } from './lib/season'
import { initTheme } from './theme'
import '@fontsource-variable/bricolage-grotesque'
import './styles.css'
import './coach.css'

reportCrashes()
reloadOnStaleBuild()
noteRef()
applyWinterIcon()
initTheme()
startBack()

// The language's catalog loads before the first paint, so nothing flashes in English.
// Signing out with our own sign-in screen: ZITADEL may hand the end of it here
// (/auth/logout?post_logout_redirect=…); go back to the app, never elsewhere.
if (window.location.pathname === '/auth/logout') {
  const next = new URLSearchParams(window.location.search).get('post_logout_redirect') ?? '/'
  let to = '/'
  try { if (new URL(next, window.location.origin).origin === window.location.origin) to = next } catch { /* bad address */ }
  window.location.replace(to)
}

/** Everything on screen, drawn again whole when the language changes (a pick in Settings,
 *  or the account's language arriving after the first paint): text written with `t` is
 *  read while drawing, so a part left undrawn would stay in the old language while new
 *  text (the coach's status, its suggestions) comes in the new one. */
function Root() {
  useLingui()
  return (
    <>
      <UpdatingNotice />
      {/* Give Alpeak: open to anyone, signed in or not. */}
      {/* Our own sign-in screen, which ZITADEL hands its sign-ins to (app.own_login). */}
      {window.location.pathname.startsWith('/auth/login') ? <LoginPage /> : window.location.pathname === '/gift' ? <GiftPage /> : (
        <UpdateRequired>
          <AuthGate>
            <ConsentGate>
              <App />
            </ConsentGate>
          </AuthGate>
        </UpdateRequired>
      )}
    </>
  )
}

// The phone app: new-tab links (terms, privacy notice) open in the system browser sheet.
if (isNative) openNewTabLinksInBrowser()

void activate(initialLocale()).finally(() => {
  createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <I18nProvider i18n={i18n}>
        <Root />
      </I18nProvider>
    </React.StrictMode>,
  )
  // The phone app: this bundle started, so keep it; then look for a newer one.
  requestAnimationFrame(() => { void startLiveUpdates() })
})
