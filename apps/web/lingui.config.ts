import { defineConfig } from '@lingui/conf'
import { formatter } from '@lingui/format-po'
import locales from './src/i18n/locales.json'

/** The app's text catalogs (src/locales/<lang>/messages.po). English is written in the code
 *  (`t\`Build my plan\``, `<Trans>`); `npm run i18n` extracts it and compiles the catalogs
 *  the app loads (messages.ts: made at build time, never committed; vite.config.ts). */
export default defineConfig({
  sourceLocale: locales.source,
  locales: [locales.source, ...locales.shipped.filter((l) => l !== locales.source), ...locales.preview],
  fallbackLocales: { default: locales.source },
  catalogs: [{ path: '<rootDir>/src/locales/{locale}/messages', include: ['<rootDir>/src'] }],
  format: formatter({ lineNumbers: false }),
  compileNamespace: 'es',
})
