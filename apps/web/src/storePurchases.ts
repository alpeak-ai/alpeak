/** Buying in the phone app (payments: in-app purchases). Apple and Google require it to
 *  go through their own payment systems, so the app buys through RevenueCat's SDK, which
 *  checks every purchase with the store and tells our server (POST
 *  /billing/webhooks/revenuecat). Our server stays the one that decides who has Coach:
 *  after a purchase the app reads /me/plan again, like after paying on the website.
 *
 *  What's on sale comes from RevenueCat's current offering: one package per thing we
 *  sell, its identifier being our name for it ("monthly", "months_3", "months_6",
 *  "months_12"), with the store's own price. Native-only: the website never loads it. */
import { Capacitor } from '@capacitor/core'
import { Browser } from '@capacitor/browser'
import {
  INTRO_ELIGIBILITY_STATUS, PERIOD_UNIT, Purchases, RECURRENCE_MODE, type PurchasesPackage,
} from '@revenuecat/purchases-capacitor'

import { getBillingConfig } from './api'

export type StoreKind = 'monthly' | 'months_3' | 'months_6' | 'months_12'
const KINDS: StoreKind[] = ['monthly', 'months_3', 'months_6', 'months_12']

export interface StoreOption {
  kind: StoreKind
  /** The store's price, formatted by the store for this phone (e.g. "CHF 8.00"). */
  price: string
  /** The price as a number and its currency, for "a month" lines. */
  amount: number
  currency: string
  /** A lower price for the first months that the store will charge this person (the
   *  monthly's introductory offer, e.g. the New Year price): its formatted price and how
   *  many months it lasts. Absent when there is none or they've had it before. */
  intro?: { price: string; months: number }
  pkg: PurchasesPackage
}

let configured = false
let configuredFor: string | null = null

/** 'app_store' on an iPhone, 'play_store' on Android, null on the website. */
export function thisStore(): 'app_store' | 'play_store' | null {
  if (!Capacitor.isNativePlatform()) return null
  const p = Capacitor.getPlatform()
  return p === 'ios' ? 'app_store' : p === 'android' ? 'play_store' : null
}

/** Sets RevenueCat up for `userId` (our own id, so a purchase reaches the right person);
 *  false when this server sells nothing in the app on this platform. */
export async function readyToSell(userId: string): Promise<boolean> {
  const store = thisStore()
  if (!store || !userId) return false
  if (configuredFor === userId) return true
  const cfg = await getBillingConfig()
  const key = store === 'app_store' ? cfg.store_keys?.ios : cfg.store_keys?.android
  if (!key) return false
  if (!configured) {
    await Purchases.configure({ apiKey: key, appUserID: userId })
    configured = true
  } else {
    await Purchases.logIn({ appUserID: userId })
  }
  configuredFor = userId
  return true
}

/** What the store sells us, in our order; [] when it can't be read. */
export async function storeOptions(): Promise<StoreOption[]> {
  const offerings = await Purchases.getOfferings()
  const pkgs = offerings.current?.availablePackages ?? []
  const out: StoreOption[] = []
  for (const kind of KINDS) {
    const pkg = pkgs.find((p) => p.identifier === kind)
    if (pkg) {
      const intro = kind === 'monthly' ? await introFor(pkg) : undefined
      out.push({ kind, pkg, price: pkg.product.priceString, amount: pkg.product.price,
        currency: pkg.product.currencyCode, ...(intro ? { intro } : {}) })
    }
  }
  return out
}

/** The first-months price the store will actually charge for `pkg`, if any.
 *  Google only offers this person the offers they qualify for, and RevenueCat buys the
 *  default one, so its limited-time phase is the price. Apple shows the offer to
 *  everyone, so ask whether this person still qualifies (never had it before). */
async function introFor(pkg: PurchasesPackage): Promise<StoreOption['intro']> {
  const product = pkg.product
  if (thisStore() === 'play_store') {
    const phase = product.defaultOption?.pricingPhases.find((p) =>
      p.recurrenceMode === RECURRENCE_MODE.FINITE_RECURRING && (p.billingCycleCount ?? 0) > 0
      && p.billingPeriod.unit === PERIOD_UNIT.MONTH && p.billingPeriod.value === 1)
    return phase ? { price: phase.price.formatted, months: phase.billingCycleCount ?? 0 } : undefined
  }
  const intro = product.introPrice
  if (!intro || intro.price <= 0 || intro.periodUnit !== 'MONTH' || intro.periodNumberOfUnits !== 1
    || intro.cycles <= 0) return undefined
  try {
    const seen = await Purchases.checkTrialOrIntroductoryPriceEligibility({
      productIdentifiers: [product.identifier],
    })
    if (seen[product.identifier]?.status !== INTRO_ELIGIBILITY_STATUS.INTRO_ELIGIBILITY_STATUS_ELIGIBLE) {
      return undefined
    }
  } catch {
    return undefined
  }
  return { price: intro.priceString, months: intro.cycles }
}

// What the store sells, read once per account and kept: asking the store takes a few
// seconds, so it's read when the app opens (lib/membership) and the sheet opens with it.
let options: { userId: string; ready: Promise<StoreOption[] | null>; value?: StoreOption[] | null } | null = null

/** What the store sells `userId`, read once and kept; null when this server sells
 *  nothing in the app here. Throws when the store can't be reached (not kept then). */
export function loadStoreOptions(userId: string): Promise<StoreOption[] | null> {
  if (options?.userId === userId) return options.ready
  const entry: NonNullable<typeof options> = {
    userId,
    ready: (async () => (await readyToSell(userId)) ? await storeOptions() : null)(),
  }
  entry.ready.then((v) => { entry.value = v }, () => { if (options === entry) options = null })
  options = entry
  return entry.ready
}

/** Start reading them now (the app opening), for the Membership sheet later. */
export function prefetchStoreOptions(userId: string): void {
  loadStoreOptions(userId).catch(() => {})
}

/** Already read for `userId`: the sheet shows them at once. undefined while not read. */
export function keptStoreOptions(userId: string): StoreOption[] | null | undefined {
  return options?.userId === userId ? options.value : undefined
}

/** Forget them after a purchase or a restore: the first-months price may be gone. */
export function forgetStoreOptions(): void {
  options = null
}

/** Buys `option`. False when the person closed the store's sheet. */
export async function buyInStore(option: StoreOption): Promise<boolean> {
  try {
    await Purchases.purchasePackage({ aPackage: option.pkg })
    forgetStoreOptions()
    return true
  } catch (e) {
    if ((e as { userCancelled?: boolean | null }).userCancelled) return false
    throw e
  }
}

/** Asks the store for this account's purchases again (a new phone, a reinstall). False
 *  when the store has nothing current for this store account (nothing to restore). */
export async function restoreStorePurchases(): Promise<boolean> {
  const { customerInfo: c } = await Purchases.restorePurchases()
  forgetStoreOptions()
  return c.activeSubscriptions.length > 0 || Object.keys(c.entitlements.active).length > 0
    || c.nonSubscriptionTransactions.length > 0
}

/** The store's own page for the person's subscriptions (change or cancel there). */
export async function openStoreSubscriptions(): Promise<void> {
  const { customerInfo } = await Purchases.getCustomerInfo()
  const url = customerInfo.managementURL
    ?? (thisStore() === 'app_store'
      ? 'https://apps.apple.com/account/subscriptions'
      : 'https://play.google.com/store/account/subscriptions')
  await Browser.open({ url })
}

/** Signing out: purchases made after this belong to whoever signs in next. */
export async function forgetStoreUser(): Promise<void> {
  forgetStoreOptions()
  if (configuredFor === null) return
  configuredFor = null
  try {
    await Purchases.logOut()
  } catch { /* already anonymous */ }
}
