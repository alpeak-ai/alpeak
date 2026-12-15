// Runs before every `cap sync` (package.json "capacitor:sync:before").
//
// Capacitor 9's Android Gradle Plugin (9.x) refuses getDefaultProguardFile('proguard-android.txt')
// and stops the whole Android build. @capacitor-community/in-app-review 8.0.0 (its latest
// release) still uses it, with minifyEnabled false, so the file is never applied anyway: point
// it at the optimize variant AGP 9 accepts. Drop this once the plugin ships a fix.
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const FILES = ['node_modules/@capacitor-community/in-app-review/android/build.gradle']
const OLD = "getDefaultProguardFile('proguard-android.txt')"
const NEW = "getDefaultProguardFile('proguard-android-optimize.txt')"

for (const rel of FILES) {
  const path = fileURLToPath(new URL(`../${rel}`, import.meta.url))
  if (!existsSync(path)) continue
  const text = readFileSync(path, 'utf8')
  if (text.includes(OLD)) {
    writeFileSync(path, text.replaceAll(OLD, NEW))
    console.log(`patched ${rel} for Android Gradle Plugin 9`)
  }
}
