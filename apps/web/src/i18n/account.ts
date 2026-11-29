/** Keeps the device's language and the account's in step (src/i18n). The account's wins
 *  when it has one (chosen on another device); a choice made on this device before the
 *  account could store anything (sign-in, the privacy notice) is saved to it. */
import { getAccountSettings, saveAccountSettings } from '../api'
import { activate, currentLocale, supported } from '.'

export async function syncAccountLocale(): Promise<void> {
  try {
    const saved = await getAccountSettings()
    const theirs = supported(saved.locale)
    if (theirs && theirs !== currentLocale()) await activate(theirs)
    else if (!theirs) await saveAccountSettings({ locale: currentLocale() })
  } catch { /* an older server or offline: the device's choice stands */ }
}

/** The person picked a language: switch now, then save it on their account. */
export async function chooseLocale(locale: string): Promise<void> {
  await activate(locale)
  try { await saveAccountSettings({ locale: currentLocale() }) } catch { /* kept on the device */ }
}
