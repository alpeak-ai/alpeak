# The phone app (iOS and Android)

DESIGN.md §16 step 8. The store app is the same web build as the PWA, bundled into native
shells with [Capacitor](https://capacitorjs.com) 8. Nothing on the screens changes; the app
is the groundwork for Apple Health / Health Connect reads and the in-app Garmin login.

| Piece | Where |
| --- | --- |
| Shell config (bundle id, name, dev server) | `apps/web/capacitor.config.ts` |
| Native projects (committed, edited in Xcode / Android Studio) | `apps/web/ios/`, `apps/web/android/` |
| Native-only code paths (`isNative`) | `apps/web/src/native.ts`, `apps/web/src/nativeAuth.ts` |
| Android build check + debug APK, phone smoke tests (Android emulator, iOS simulator) | `.github/workflows/native.yml`, `apps/web/e2e-native/` |

App name **Alpeak** (`appName` in capacitor.config.ts, `app_name` in Android strings, `CFBundleDisplayName` in iOS Info.plist). Bundle id: **`ai.alpeak.app`** on both stores. It is also the sign-in return scheme.
It can change until the first store upload (search the repo for it), never after.

Renamed from the working name Kova (`app.kova.app`) on 2026-11-27. Phones and simulators
treat `ai.alpeak.app` as a different app: an installed Kova test build doesn't update, so
delete it and install `alpeak-debug.apk` fresh (sign in again). The sign-in provider's native
client needs the new redirect and post-logout URIs below; the old `app.kova.app:` ones can go.

Version: the repo-root `VERSION`, bumped on master after each merge (release.yml). Android
reads it at build time; `scripts/version.py` writes it into the Xcode project. The store build number is `major*1000000 + minor*1000 + patch`.

## How the app reaches the server

The bundled files have no proxy next to them, so the bundle is built with the server's
absolute API address:

```sh
cd apps/web
VITE_API_URL=https://gym.home.example/api npm run cap:sync     # build:native + cap sync
```

`build:native` refuses to build without an absolute `VITE_API_URL`, and leaves out the
service worker (the stores update the app). The API already answers any origin (CORS),
which covers the app's own origins (`capacitor://localhost` on iOS, `https://localhost` on
Android). In shared-token mode the web proxy at `/api` still adds `APP_TOKEN`, so the app
works without sign-in exactly like the browser does.

The phone must reach the server, as for the PWA: on the home network or the tailnet.

**Certificates.** Phones only trust certificates they know. If the server's certificate
comes from a local CA (a `.lan` domain usually does):

- iOS: install the CA profile, then turn it on under Settings → General → About →
  Certificate Trust Settings. The app then trusts it like Safari does.
- Android: install the CA under Settings → Security → Encryption & credentials. Debug
  builds trust it (`src/debug/res/xml/network_security_config.xml`); release builds trust only
  public CAs, so a store build needs a server with a public certificate.

## Sign-in inside the app (ZITADEL)

With accounts on (docs/auth.md), the app opens ZITADEL's page in the system browser sheet
(Safari view on iOS, Custom Tabs on Android), never inside the app, so passkeys work and
the app never sees a password (RFC 8252). ZITADEL sends the browser back to
`ai.alpeak.app:/auth/callback`; the phone hands that to the app, which finishes the
PKCE exchange and keeps the session (refresh token) on the phone. Sign out ends the
ZITADEL session the same way and returns to `ai.alpeak.app:/auth/signed-out`.

One-time setup in ZITADEL (the web app's client only allows https redirects):

1. In the same project as the web app: **New application → Native**, authentication
   method **PKCE**.
2. Redirect URI: `ai.alpeak.app:/auth/callback`.
   Post-logout URI: `ai.alpeak.app:/auth/signed-out`.
3. Token settings: auth token type **JWT**, refresh tokens on (same as the web app).
4. Copy its client id into the API's `OIDC_NATIVE_CLIENT_ID` (Coolify env, or
   `services/api/.env`) and redeploy the API. `GET /auth/config` then hands it to the app,
   and the API accepts tokens from either client. The same person gets the same data on
   the web and the phone.

Without `OIDC_NATIVE_CLIENT_ID` the app tries the web client, which ZITADEL refuses
(redirect not registered).

### Security of the sign-in on the phone

- **PKCE, no secret.** The native client must have authentication method **PKCE** (no
  client secret). That is what makes the private scheme safe enough: another app that
  registers `ai.alpeak.app:` could receive the sign-in code, but can't redeem it without the
  code verifier, which never leaves the app. A forged callback fails the `state` check.
- **Backups.** The web view's storage holds the session (refresh token) and the cached plan,
  so it is kept out of backups and phone-to-phone transfers: Android
  `allowBackup="false"` + `res/xml/data_extraction_rules.xml`, iOS marks `Library/WebKit`
  excluded from backup (`AppDelegate.keepWebStorageOutOfBackups`). After a restore the
  athlete signs in again; everything else comes back from the server.
- **Sign-out** revokes the refresh token at ZITADEL, sends any workout logged offline, then
  removes the cached plan and the offline queue (`src/localData.ts`). A session that ends on
  its own (refused token) keeps them, tagged with the account, so only that account sees or
  sends them.
- **App Links / Universal Links (assessed, not done yet).** Returning to a verified https
  address instead of the private scheme (RFC 8252 §7.2) would stop another app from
  receiving the callback at all. It needs, all at once: a public https domain for the app
  (once the app has its public address), `/.well-known/assetlinks.json` with the
  **release** signing key's SHA-256 (there is no release key yet, only the test one) and
  `/.well-known/apple-app-site-association` with the Apple team id, the Associated Domains
  entitlement (paid Apple Developer Program), `autoVerify` intent filters, and the new
  https redirect URIs in ZITADEL. With PKCE in place the private scheme is the accepted
  minimum, so this is planned for the store release, not before.

## iOS (needs a Mac with Xcode 26+)

```sh
cd apps/web
npm ci
VITE_API_URL=https://gym.home.example/api npm run cap:sync
npx cap open ios
```

Xcode resolves the Capacitor packages (Swift Package Manager, no CocoaPods). Then: target
**App** → Signing & Capabilities → pick your team (a free Apple ID runs it on your own
iPhone for 7 days; TestFlight and the App Store need the paid Developer Program) → choose
your iPhone → Run.

## Android (Android Studio, or none)

Easiest: every PR or master push that touches the native shell runs `Native app` on
GitHub, which publishes a debug APK (see "Installing a test build" below). Set
the repo variable `NATIVE_API_URL` to your server's `/api` address so that APK reaches it.
Install it on the phone (allow installs from your file manager or browser).

### Installing a test build on the phone

Every build is also published as a GitHub release you open on the phone and tap to install
(signed in to GitHub in the phone's browser, since the repo is private):

- master's latest: `https://github.com/alpeak-ai/alpeak/releases/download/android-latest/alpeak-debug.apk`
- a PR's build: `https://github.com/alpeak-ai/alpeak/releases/download/android-pr-<number>/alpeak-debug.apk`
  (deleted when the PR closes)

Published builds are signed with one private test key (repo secrets
`ANDROID_TEST_KEYSTORE` = base64 of the `.jks`, `ANDROID_TEST_KEYSTORE_PASSWORD`; key alias
`alpeak-test`, or set `ANDROID_TEST_KEY_ALIAS`), so a new APK installs over the old one and
keeps you signed in. Without the secret nothing is published. The committed
`android/app/debug.keystore` only signs local and compile-check builds: it is public, so an
APK signed with it could be replaced by anyone's "update". Create the key once:

```sh
keytool -genkeypair -keystore alpeak-test.jks -alias alpeak-test -keyalg RSA -keysize 4096 \
  -validity 10000 -dname "CN=Alpeak test builds"
base64 -w0 alpeak-test.jks   # paste as the ANDROID_TEST_KEYSTORE secret
```

Switching from the old committed key to the private one needs one uninstall on the phone.
Allow "Install unknown
apps" for the browser the first time. Android refuses to install an older version over a
newer one: uninstall first to go back.

Locally, with Android Studio (bundles the SDK and Java 21):

```sh
cd apps/web
VITE_API_URL=https://gym.home.example/api npm run cap:sync
npx cap open android      # or: npx cap run android, with the phone plugged in
```

## Phone tests

`apps/web/e2e-native/` holds [Maestro](https://maestro.mobile.dev) flows, run in order
(`config.yaml`), each from a clean install:

1. **First open**: the welcome (proof the server answered), past it into the coach's
   onboarding, the tabs, Settings and the version; reopening skips the welcome.
2. **With a plan**: a plan built through the API (`scripts/api.js` answers onboarding the
   way the app would), then Today, a workout's details, Plan, Coach; on Android the system
   back button returns to the previous tab.
3. **Sign-in return link**: the phone opening `ai.alpeak.app:/auth/signed-out` lands back in
   the app (the scheme ZITADEL uses to hand sign-in back).

`native.yml` runs them on Android emulators (API 31, the oldest whose built-in WebView runs
the bundle, and API 36, the newest) on every master push that changes the phone app, plus
weekly and by hand (Actions → Native app → Run workflow). PRs only build the APK, to save
GitHub minutes, so a broken flow shows up on master right after merge. The iOS
simulator run (macOS runner, ~120 billed minutes on a private repo) is by hand: Actions →
Native app → Run workflow, tick "ios". Each run starts a fresh keyless API on the runner, the
same setup as the browser tests. Screenshots, a JUnit report and the API log land in the
run's artifacts (`phone-tests-android-31`, `phone-tests-android-36`, `phone-tests-ios`).
The `android` job also builds the release APK, so release-only build problems show up early.

The test bundle is built with `CAP_E2E=1` and an `http://` API (`10.0.2.2:8080` on the
emulator, `localhost:8080` on the simulator). Plain http is allowed only to those local
addresses, and only in the debug build the tests install
(`src/debug/res/xml/network_security_config.xml`; release builds never send plain http),
plus the iOS local-networking exception;
`CAP_E2E` is never used for a build you install for real.

Run it locally with Maestro installed (`brew install maestro` or the curl installer), an
emulator or simulator running with the test build installed:
`maestro test apps/web/e2e-native -e API_URL=http://localhost:8080` (the flows reset that
API's data, so never point them at a real server).

Sign-in at ZITADEL itself isn't tested (no test accounts; see docs/auth.md): try it on
a phone after changing `src/auth.ts` or `src/nativeAuth.ts`.

## Live reload while developing

Point the app at the Vite dev server instead of the bundled files:

```sh
cd apps/web
VITE_API_URL=http://<laptop LAN ip>:8080 npm run dev -- --port 5174   # any free port
CAP_SERVER_URL=http://<laptop LAN ip>:5174 npx cap sync && npx cap run ios   # or android
```

Run `npx cap sync` again without `CAP_SERVER_URL` before a real build, or the app keeps
loading the dev server.

## Apple Health and Health Connect

The phone's health stores have no web API, so the app reads them and uploads; the server
treats them as providers like Garmin (`services/api/app/integrations/phone_health.py`).

- `POST /integrations/{apple_health|health_connect}/connect`: the athlete allowed reading.
- `POST /integrations/{id}/upload`: `{workouts: [{id, start, end, sport, calories, origin}],
  days: [{day, sleep_hours, hrv_ms, resting_hr}]}`. `start`/`end` carry the phone's UTC
  offset (kept as local wall-clock time, like Garmin's); `sport` is the plugin's workout
  type. Idempotent. The app then starts the usual `POST /sync/jobs`, which matches the
  uploaded workouts into the plan.
- Garmin Connect copies its workouts and nights into both stores, so the coach reads each
  workout and night once (`services/api/app/data/dedupe.py`): a store workout overlapping a
  Garmin one (or a strength workout on a day logged by hand) is that workout; one value per
  day and signal, Garmin first; HRV from one source only (Apple's SDNN isn't Garmin's or
  Health Connect's RMSSD).
- The web app hides both stores (`apps/web/src/lib/integrations.ts`); the app shows each
  on its own phone only: Apple Health on iPhone, Health Connect on Android.

In the app (`apps/web/src/health.ts`, plugin `@capgo/capacitor-health`): Settings →
Integrations → the phone's store → Continue opens the system permission sheet (read only:
workouts, sleep, resting heart rate, HRV). Every Sync then reads the phone first (the last
90 days the first time, then the last 14) and uploads (`src/lib/healthUpload.ts`: local
times, hours asleep per night on the morning it ends, one HRV / resting HR value per day).

- **Android:** Health Connect is built into Android 14+; older phones install it from the
  Play Store (the app offers to open it). Min SDK is 26. The manifest declares only the
  read permissions used and removes the plugin's others. Reading older than 30 days needs
  the "history" access, asked in the same sheet. Health Connect's "Privacy policy" link
  opens `public/privacypolicy.html` (bundled).
- **iOS:** the HealthKit entitlement (`ios/App/App/App.entitlements`) and the purpose
  string (`NSHealthShareUsageDescription` in Info.plist) are committed. Check that
  **HealthKit** shows under Signing & Capabilities for your team; if Xcode refuses it for
  a free Personal Team, signing with the paid Developer Program team fixes it.

## Not done yet (later step 8 work)

Icons and splash screen (Capacitor's defaults for now; `@capacitor/assets` generates
them from one image), push notifications, syncing the health store in the background, the Garmin
login sheet, store listings, privacy labels and purpose strings.
