import { defineConfig, loadEnv } from 'vite'
import babel from '@rolldown/plugin-babel'
import react from '@vitejs/plugin-react'
import { VitePWA } from 'vite-plugin-pwa'
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { nativeShell } from './scripts/native-inputs.mjs'

// Single source of the app version: the repo-root VERSION file (scripts/version.py bumps it).
// Baked into the bundle so Settings shows which web build is running.
const appVersion = readFileSync(fileURLToPath(new URL('../../VERSION', import.meta.url)), 'utf8').trim()

/** The production security headers (nginx/security-headers.conf, filled the way
 *  nginx/security-headers.sh fills them) for `vite preview`, so the browser tests run the
 *  real bundle under the real Content-Security-Policy. */
function securityHeaders(apiUrl: string): Record<string, string> {
  const conf = readFileSync(fileURLToPath(new URL('./nginx/security-headers.conf', import.meta.url)), 'utf8')
  const api = /^https?:\/\//.test(apiUrl) ? ` ${new URL(apiUrl).origin}` : ''
  const headers: Record<string, string> = {}
  for (const [, name, value] of conf.matchAll(/^add_header ([\w-]+) "([^"]*)" always;$/gm)) {
    const filled = value.replace('__CONNECT_SRC__', api).replace('__FRAME_SRC__', '').replace('__HSTS__', '')
    if (filled) headers[name] = filled
  }
  if (!headers['Content-Security-Policy']) throw new Error('nginx/security-headers.conf: no Content-Security-Policy found')
  return headers
}

/** The compiled text catalogs (src/locales/<lang>/messages.ts) are made from the .po files
 *  at build time and never committed: two pull requests that change text would otherwise
 *  always clash on them. Every build and the dev server compile them first (and again
 *  when a .po file changes); `npm run typecheck` / `build` do too, before tsc. */
function compileCatalogs() {
  const compile = () => execFileSync(fileURLToPath(new URL('./node_modules/.bin/lingui', import.meta.url)),
    ['compile', '--typescript'], { cwd: fileURLToPath(new URL('.', import.meta.url)), stdio: 'ignore' })
  return {
    name: 'compile-text-catalogs',
    buildStart: compile,
    configureServer(server: { watcher: { on: (event: string, cb: (file: string) => void) => void } }) {
      server.watcher.on('change', (file) => { if (file.endsWith('.po')) compile() })
    },
  }
}

/** The store app has no server to send headers, so its page carries the policy itself:
 *  only its own bundled scripts run, and it talks only to its API and, over https, the
 *  sign-in provider (whose address the API tells it at run time). Pictures come from the
 *  bundle or the API (a connected app's tile, /integrations/<id>/tile.png). */
function nativePolicy(apiUrl: string) {
  // With VITE_OIDC_ISSUER set at build time the app may reach only its API and that
  // sign-in address; without it, any https host (the API names the provider at run time).
  const issuer = process.env.VITE_OIDC_ISSUER
  const signIn = issuer ? new URL(issuer).origin : 'https:'
  const api = new URL(apiUrl).origin
  const policy = [
    "default-src 'self'", "script-src 'self'", "style-src 'self' 'unsafe-inline'",
    `img-src 'self' data: blob: ${api}`, "font-src 'self' data:",
    `connect-src 'self' ${signIn} ${api}`,
    "object-src 'none'", "base-uri 'self'", "form-action 'none'",
  ].join('; ')
  return {
    name: 'native-content-security-policy',
    transformIndexHtml: () => [
      { tag: 'meta', attrs: { 'http-equiv': 'Content-Security-Policy', content: policy }, injectTo: 'head-prepend' as const },
    ],
  }
}

// `--mode native` builds the bundle for the store app (capacitor.config.ts): no service
// worker (the app updates its bundle itself, src/liveUpdate.ts, and iOS web views don't run one), and the
// API must be an absolute address since there is no proxy next to the files.
// host: true binds 0.0.0.0 so you can open the dev server on your phone over the LAN/tailnet.
export default defineConfig(({ mode }) => {
  const native = mode === 'native'
  if (native && !/^https?:\/\//.test(loadEnv(mode, process.cwd(), '').VITE_API_URL ?? '')) {
    throw new Error('npm run build:native needs VITE_API_URL, e.g. VITE_API_URL=https://gym.example.com/api')
  }
  return {
    server: { host: true, port: 5173 },
    preview: { headers: securityHeaders(loadEnv(mode, process.cwd(), '').VITE_API_URL ?? '') },
    define: {
      __APP_VERSION__: JSON.stringify(appVersion),
      // The native shell this bundle was built with: a live update installs only on an
      // app with the same one (scripts/native-inputs.mjs, src/liveUpdate.ts).
      __NATIVE_SHELL__: JSON.stringify(native ? nativeShell() : ''),
      // The public key the phone app checks its live updates with ('' for none).
      __UPDATE_KEY__: JSON.stringify(native ? (JSON.parse(readFileSync(new URL('./app-updates.json', import.meta.url), 'utf8')).key ?? '') : ''),
    },
    plugins: [
      compileCatalogs(),
      // Lingui's macros (`t\`…\``, `<Trans>`) turn the English in the code into catalog
      // lookups (src/i18n).
      babel({ plugins: ['@lingui/babel-plugin-lingui-macro'] }),
      react(),
      // /version.json: which release this web app is, so anyone can tell which one is live
      // (not precached: always the live one).
      {
        name: 'version-file',
        generateBundle() {
          this.emitFile({ type: 'asset', fileName: 'version.json', source: JSON.stringify({ version: appVersion }) })
        },
      },
      ...(native ? [nativePolicy(loadEnv(mode, process.cwd(), '').VITE_API_URL)] : []),
      VitePWA({
        disable: native,
        registerType: 'autoUpdate',
        manifest: {
          name: 'Alpeak',
          short_name: 'Alpeak',
          description: 'Your strength coach',
          theme_color: '#f4f7f9',
          background_color: '#f4f7f9',
          display: 'standalone',
          start_url: '/',
          icons: [
            { src: '/icon-192.png', sizes: '192x192', type: 'image/png' },
            { src: '/icon-512.png', sizes: '512x512', type: 'image/png' },
            { src: '/icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
          ],
        },
        workbox: {
          // The heading font ships with the app so it also works offline.
          globPatterns: ['**/*.{js,css,html,woff2,svg,png}'],
          // Big pictures only on the phones that show them, then kept for offline.
          runtimeCaching: [{
            urlPattern: ({ url, sameOrigin }) => sameOrigin && /^\/assets\/.*\.webp$/.test(url.pathname),
            handler: 'CacheFirst',
            options: { cacheName: 'pictures', expiration: { maxEntries: 12 } },
          }],
          navigateFallback: '/index.html',
          // Static pages next to the app (about, privacy
          // policy, terms) are plain HTML, not app routes; /api/ addresses opened in the
          // address bar (downloads, webhooks) must reach the server. Workbox tests these
          // against path + query, so "/terms.html?x" must match too.
          navigateFallbackDenylist: [/\.html(\?|$)/, /^\/api\//],
        },
      }),
    ],
  }
})
