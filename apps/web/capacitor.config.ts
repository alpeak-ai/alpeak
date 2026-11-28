import type { CapacitorConfig } from '@capacitor/cli'

// The store app (DESIGN.md §16 step 8): the same web build, bundled into native iOS and
// Android shells. Build the bundle with `npm run build:native` (it needs VITE_API_URL,
// the server's absolute /api address), then `npx cap sync`. docs/native.md has the steps.
//
// appId is the bundle id on both stores and the sign-in return scheme (src/native.ts
// APP_ID, the Android intent filter, the iOS URL type). It can change freely until the
// first store upload, never after.
//
// CAP_SERVER_URL (optional, local testing only): point the app at a running dev server
// (e.g. http://192.168.1.20:5173) instead of the bundled files, for live reload.
const devServer = process.env.CAP_SERVER_URL
// CAP_E2E=1 (phone smoke tests only, e2e-native/): the bundle talks to a test API over
// plain http on the runner (10.0.2.2 / localhost), which the https app origin otherwise
// refuses as mixed content on Android. Never set it for a build you install for real.
const e2e = process.env.CAP_E2E === '1'

const config: CapacitorConfig = {
  appId: 'ai.alpeak.app',
  appName: 'Alpeak',
  webDir: 'dist',
  backgroundColor: '#f4f7f9',
  ios: { contentInset: 'never' },
  android: { allowMixedContent: e2e },
  ...(devServer ? { server: { url: devServer, cleartext: devServer.startsWith('http:') } } : {}),
}

export default config
