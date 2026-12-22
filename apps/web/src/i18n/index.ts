/** The language people read the app in (translation plan, PR 1).
 *
 *  English is written in the code: `t\`Build my plan\`` and `<Trans>` from
 *  `@lingui/react/macro` (a component), or `msg\`…\`` for text defined outside one and
 *  shown later with `i18n._(…)`. `npm run i18n` collects it into src/locales/<lang>/messages.po
 *  and compiles what the app loads; a sentence with no translation yet shows in English.
 *
 *  The choice is kept on the device (so sign-in and the privacy notice are already in it)
 *  and, once the person can save settings, on their account, which other devices follow.
 *  Every API call sends it as Accept-Language, so text the server writes matches. */
import { i18n } from '@lingui/core'
import { messages as en } from '../locales/en/messages'
import locales from './locales.json'

export { i18n }

export type Locale = string

export const SOURCE: Locale = locales.source
/** Offered to everyone. */
export const SHIPPED: Locale[] = locales.shipped
/** Offered only to admins (Admin > Languages being translated) while the translation is finished. */
export const PREVIEW: Locale[] = locales.preview

/** Each language's name in itself, as the picker shows it. */
export const LANGUAGE_NAMES: Record<Locale, string> = { en: 'English', fr: 'Français', de: 'Deutsch', it: 'Italiano' }

/** Regional formats for dates and numbers: Swiss French and Italian; German as in Germany
 *  (decimal comma, "62,5 kg", the format most German speakers read); English keeps the
 *  device's own (as before translations). */
const INTL: Record<Locale, string | undefined> = { en: undefined, fr: 'fr-CH', de: 'de-DE', it: 'it-CH' }

const STORED = 'alpeak.locale'

const loaders: Record<Locale, () => Promise<{ messages: Record<string, unknown> }>> = {
  fr: () => import('../locales/fr/messages'),
  de: () => import('../locales/de/messages'),
  it: () => import('../locales/it/messages'),
}

/** A language the app can show: a tag like "fr-CH" -> "fr", or null. */
export function supported(tag: string | null | undefined, { preview = true } = {}): Locale | null {
  if (!tag) return null
  const base = tag.trim().replace('_', '-').split('-')[0].toLowerCase()
  return SHIPPED.includes(base) || (preview && PREVIEW.includes(base)) ? base : null
}

/** The language to open in: the one chosen on this device, else the device's own
 *  language when we ship it, else English. */
export function initialLocale(): Locale {
  let stored: string | null = null
  try { stored = localStorage.getItem(STORED) } catch { /* storage blocked */ }
  const chosen = supported(stored)
  if (chosen) return chosen
  const device = (typeof navigator !== 'undefined' ? navigator.languages ?? [navigator.language] : [])
    .map((l) => supported(l, { preview: false }))
    .find(Boolean)
  return device ?? SOURCE
}

const PICKED = 'alpeak.locale.picked'

/** Switch the whole app to `locale` (loads its catalog first) and remember it here.
 *  `picked`: the person chose it on this device before their account could store it
 *  (signed out); the account takes it at the next sync instead of overriding it. */
export async function activate(locale: Locale, { picked = false } = {}): Promise<void> {
  const lang = supported(locale) ?? SOURCE
  const messages = lang === SOURCE ? en : (await loaders[lang]?.())?.messages ?? en
  i18n.load(lang, messages as never)
  i18n.activate(lang)
  document.documentElement.lang = lang
  try {
    localStorage.setItem(STORED, lang)
    if (picked) localStorage.setItem(PICKED, lang)
  } catch { /* storage blocked */ }
}

/** A language picked on this device and not saved on the account yet, or null. */
export function pickedHere(): Locale | null {
  try { return supported(localStorage.getItem(PICKED)) } catch { return null }
}
export function clearPickedHere(): void {
  try { localStorage.removeItem(PICKED) } catch { /* storage blocked */ }
}

/** Words that agree with the reader ("Fatigué" / "Fatiguée") are written in a translation
 *  as `{form, select, female {Fatiguée} other {Fatigué}}`; `form` is a global value, set
 *  from the sex the person gave in their profile. Anyone who didn't say reads `other`. */
export function setGrammaticalForm(sex: unknown): void {
  const form = sex === 'female' || sex === 'male' ? sex : undefined
  if (i18n.variables.form !== form) i18n.setVariable('form', form)
}

/** The current language. */
export function currentLocale(): Locale {
  return i18n.locale || SOURCE
}

/** The BCP 47 tag for `Intl` (dates, numbers) in the current language. English follows
 *  the device's own English (US or UK dates), but never another language's: an English
 *  screen on a French phone must not say "until 11 janvier" or "6,33 $US". */
export function intlLocale(): string | undefined {
  const locale = currentLocale()
  if (locale !== 'en') return INTL[locale]
  return englishFormat(typeof navigator === 'undefined' ? [] : navigator.languages ?? [navigator.language])
}

/** The device's first English variant, else British English. */
export function englishFormat(deviceLanguages: readonly string[]): string {
  return deviceLanguages.find((l) => /^en(-|$)/i.test(l)) ?? 'en-GB'
}

/** A number typed by the person: "62,5" and "62.5" both read as 62.5 (French writes a
 *  decimal comma). NaN when it isn't a number. */
export function parseDecimal(text: string): number {
  const t = text.trim().replace(/\s/g, '').replace(',', '.')
  return t === '' || !/^[-+]?\d*\.?\d+$/.test(t) ? NaN : Number(t)
}

/** A number in the current language's format ("62,5" in French). */
export function formatNumber(n: number, options?: Intl.NumberFormatOptions): string {
  return new Intl.NumberFormat(intlLocale(), options).format(n)
}

/** A number box's text as it is written here: a stored "22.5" shows as "22,5" in French, and
 *  what is being typed ("22,") stays as typed. Read it back with parseDecimal. */
export const typedNumber = (text: string): string => (formatNumber(0.5).includes(',') ? text.replace('.', ',') : text)

const WEEKDAY_INDEX: Record<string, number> = { monday: 0, tuesday: 1, wednesday: 2, thursday: 3, friday: 4, saturday: 5, sunday: 6 }

/** A weekday stored in English ("Monday") in the current language: "lun." / "lundi". */
export function weekdayName(day: string, width: 'short' | 'long' = 'long'): string {
  const i = WEEKDAY_INDEX[day.trim().toLowerCase()]
  if (i === undefined) return day
  // 2024-01-01 was a Monday.
  const name = new Date(2024, 0, 1 + i).toLocaleDateString(intlLocale() ?? 'en-GB', { weekday: width })
  return name.charAt(0).toUpperCase() + name.slice(1)
}
