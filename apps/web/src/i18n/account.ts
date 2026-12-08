/** Keeps the device's language and the account's in step (src/i18n). The account's wins
 *  when it has one (chosen on another device); a choice made on this device before the
 *  account could store anything (sign-in, the privacy notice) is saved to it. */
import { getAccountSettings, saveAccountSettings } from '../api'
import { activate, clearPickedHere, currentLocale, pickedHere, supported } from '.'

export async function syncAccountLocale(): Promise<void> {
  try {
    const saved = await getAccountSettings()
    const theirs = supported(saved.locale)
    const picked = pickedHere()
    if (picked) {
      // Picked here before signing in: newer than the account's, so the account takes it
      // (the app is in it already). Otherwise the app would switch back under their eyes.
      if (picked !== currentLocale()) await activate(picked)
      if (theirs !== picked) await saveAccountSettings({ locale: picked })
      clearPickedHere()
    } else if (theirs && theirs !== currentLocale()) await activate(theirs)
    else if (!theirs) await saveAccountSettings({ locale: currentLocale() })
  } catch { /* an older server or offline: the device's choice stands */ }
}

/** The person picked a language: switch now, then save it on their account. Not saved
 *  (signed out, offline): the account takes it at the next sync. */
export async function chooseLocale(locale: string): Promise<void> {
  await activate(locale, { picked: true })
  try {
    await saveAccountSettings({ locale: currentLocale() })
    clearPickedHere()
  } catch { /* kept on the device until the next sync */ }
}
