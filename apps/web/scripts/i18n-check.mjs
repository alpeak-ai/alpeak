// CI check for the app's text catalogs (src/i18n): the committed catalogs match the code
// (`npm run i18n` was run after the last text change), and every language offered to
// everyone (locales.json "shipped") has a translation for every sentence. Languages in
// "preview" may still have gaps: those sentences show in English.
import { execSync } from 'node:child_process'
import { readFileSync } from 'node:fs'

const locales = JSON.parse(readFileSync(new URL('../src/i18n/locales.json', import.meta.url), 'utf8'))
const run = (cmd) => execSync(cmd, { stdio: ['ignore', 'pipe', 'inherit'] }).toString()

run('npx lingui extract --clean')
run('npx lingui compile --typescript')
const changed = run('git status --porcelain -- src/locales').trim()
if (changed) {
  console.error(`The text catalogs are out of date. Run \`npm run i18n\` in apps/web and commit:\n${changed}`)
  process.exit(1)
}

let missing = 0
for (const lang of locales.shipped.filter((l) => l !== locales.source)) {
  const po = readFileSync(new URL(`../src/locales/${lang}/messages.po`, import.meta.url), 'utf8')
  const entries = po.split(/\n\n+/).slice(1)
  for (const e of entries) {
    const id = e.match(/^msgid "(.*)"$/m)?.[1]
    if (id && /^msgstr ""$/m.test(e) && !/^"/m.test(e.split(/^msgstr/m)[1].split('\n').slice(1).join('\n'))) {
      console.error(`${lang}: no translation for "${id}"`)
      missing++
    }
  }
}
if (missing) process.exit(1)
console.log('Text catalogs up to date.')
