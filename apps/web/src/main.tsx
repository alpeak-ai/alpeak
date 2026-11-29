import React from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { ConsentGate } from './components/Consent'
import { AuthGate } from './components/SignIn'
import { UpdatingNotice } from './components/UpdatingNotice'
import { reloadOnStaleBuild } from './lib/updating'
import '@fontsource-variable/bricolage-grotesque'
import './styles.css'

reloadOnStaleBuild()

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <UpdatingNotice />
    <AuthGate>
      <ConsentGate>
        <App />
      </ConsentGate>
    </AuthGate>
  </React.StrictMode>,
)
